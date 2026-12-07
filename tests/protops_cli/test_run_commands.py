"""`run status/list/cancel/result` against real Postgres."""

import csv
import io
import json
import uuid
from datetime import datetime, timezone

import pytest

from protops_cli.main import Context, main
from protops_db import kinds
from protops_db.handles import format_handle
from protops_db.models import Score, SequenceRow, Structure
from protops_db.runs import InputItem, add_run_inputs, create_run, get_run, set_run_status
from protops_db.workloads import create_shard

pytestmark = pytest.mark.integration


def cli(db_session, argv):
    out = io.StringIO()
    code = main(argv, Context(out=out, make_session=lambda: db_session, make_storage=lambda: None,
                              now=lambda: datetime.now(timezone.utc)))
    return code, out.getvalue()


@pytest.fixture
def scored_run(db_session):
    ref = SequenceRow.new_reference("MKTAYIAK", source="test")
    db_session.add(ref)
    run = create_run(db_session, model_name="mock-score", model_version="0.1.0", task="score", params={})
    set_run_status(db_session, run.id, "running")
    db_session.add_all([Score(run_id=run.id, sequence=ref, metric="length", value=8.0),
                        Score(run_id=run.id, sequence=ref, metric="hydrophobic_fraction", value=0.5)])
    db_session.flush()
    return run, ref


@pytest.fixture
def generate_run(db_session):
    ref = SequenceRow.new_reference("MKTAYIAK", source="test")
    db_session.add(ref)
    run = create_run(db_session, model_name="mock-generate", model_version="0.1.0", task="generate", params={})
    db_session.flush()
    (item,) = add_run_inputs(db_session, run.id, [InputItem("1", ((kinds.SEQUENCE, ref.id),))])
    db_session.add(SequenceRow.new_derived("MKTAYIAR", run_id=run.id, input_item_id=item.id))
    db_session.flush()
    return run, ref


def test_status(db_session, scored_run):
    code, out = cli(db_session, ["run", "status", str(scored_run[0].id)])
    assert code == 0 and "status:  running" in out and "elapsed:" in out


def test_status_unknown_run(db_session, capsys):
    code, _ = cli(db_session, ["run", "status", "00000000-0000-0000-0000-000000000000"])
    assert code == 1 and "no run" in capsys.readouterr().err


def test_list_filters(db_session, scored_run, generate_run):
    _, out = cli(db_session, ["run", "list", "--status", "running"])
    assert str(scored_run[0].id) in out and str(generate_run[0].id) not in out
    _, out = cli(db_session, ["run", "list", "--model", "mock-generate"])
    assert str(generate_run[0].id) in out and str(scored_run[0].id) not in out


def test_cancel_sets_cancelling_and_refuses_finished_runs(db_session, scored_run, capsys):
    run = scored_run[0]
    assert cli(db_session, ["run", "cancel", str(run.id)])[0] == 0
    assert get_run(db_session, run.id).status == "cancelling"

    set_run_status(db_session, run.id, "cancelled")
    code, _ = cli(db_session, ["run", "cancel", str(run.id)])
    assert code == 2 and "already cancelled" in capsys.readouterr().err


def test_cancelling_a_run_nothing_started_cancels_it_at_once(db_session):
    from protops_db.workloads import create_shard

    run = create_run(db_session, model_name="mock", model_version="0.1", task="score", params={})
    shard = create_shard(db_session, run.id, shard_index=0)

    code, out = cli(db_session, ["run", "cancel", run.hid])
    assert code == 0 and "it had not started" in out
    assert (run.status, shard.status) == ("cancelled", "cancelled") and run.finished_at is not None


def test_result_score_run_as_csv(db_session, scored_run):
    run, ref = scored_run
    _, out = cli(db_session, ["run", "result", str(run.id), "--format", "csv"])
    [row] = list(csv.DictReader(io.StringIO(out)))
    assert row == {"id": str(ref.id), "parents": "", "sequence": "MKTAYIAK", "structure": "",
                   "hydrophobic_fraction": "0.5", "length": "8.0"}


def test_result_lists_the_inputs_bleaching_skipped_on_stderr(db_session, scored_run, capsys):
    run, _ = scored_run
    shard = create_shard(db_session, run.id, shard_index=0)
    shard.prep = {"notes": {}, "sent": 1,
                  "skipped": [{"input": "SEQ-9", "step": "max_length", "reason": "2,412 residues, over 2,000"}]}
    db_session.flush()

    _, out = cli(db_session, ["run", "result", str(run.id), "--format", "csv"])

    assert "SEQ-9" not in out                                       # stdout stays the data
    assert capsys.readouterr().err == ("protops: SEQ-9: skipped by bleaching (max_length: 2,412 residues, "
                                       "over 2,000), no result\n")


def test_result_generate_run_as_fasta_and_json(db_session, generate_run):
    run, ref = generate_run
    _, fasta = cli(db_session, ["run", "result", str(run.id)])
    assert fasta.startswith(">") and f"parents={ref.hid}" in fasta and "MKTAYIAR" in fasta

    _, js = cli(db_session, ["run", "result", str(run.id), "--format", "json"])
    [record] = json.loads(js)
    assert (record["sequence"], record["parents"]) == ("MKTAYIAR", [ref.hid])  # human ids, not uuids


def _structure_score_run(db_session, pairs):
    """A finished score run with one `plddt` per (sequence | None, structure, value) in `pairs`."""
    run = create_run(db_session, model_name="mock-score", model_version="0.1.0", task="score", params={})
    db_session.add_all([Score(run_id=run.id, sequence=seq, structure=struct, metric="plddt", value=v)
                        for seq, struct, v in pairs])
    db_session.flush()
    return run


def _structures(db_session, count):
    rows = [Structure(storage_uri=f"file:///{n}.pdb", format="pdb") for n in range(count)]
    db_session.add_all(rows)
    db_session.flush()
    return rows


def test_one_sequence_against_two_structures_is_one_line_per_pair(db_session):
    seq = SequenceRow.new_reference("MKTAYIAK")
    db_session.add(seq)
    s, t = _structures(db_session, 2)
    run = _structure_score_run(db_session, [(seq, t, 0.2), (seq, s, 0.1)])

    _, out = cli(db_session, ["run", "result", format_handle(run), "--format", "csv"])

    rows = [(r["sequence"], r["structure"], r["plddt"]) for r in csv.DictReader(io.StringIO(out))]
    assert rows == [("MKTAYIAK", format_handle(s), "0.1"), ("MKTAYIAK", format_handle(t), "0.2")]  # STR order


def test_structure_only_scores_show_in_csv_and_json_and_are_named_in_fasta(db_session, capsys):
    seq = SequenceRow.new_reference("MKTAYIAK")
    db_session.add(seq)
    s, t = _structures(db_session, 2)
    run = _structure_score_run(db_session, [(None, s, 0.9), (None, t, 0.8), (seq, s, 0.5)])

    _, out = cli(db_session, ["run", "result", str(run.id), "--format", "csv"])
    rows = [(r["id"], r["sequence"], r["structure"], r["plddt"]) for r in csv.DictReader(io.StringIO(out))]
    assert rows == [(str(seq.id), "MKTAYIAK", format_handle(s), "0.5"),
                    ("", "", format_handle(s), "0.9"), ("", "", format_handle(t), "0.8")]

    _, js = cli(db_session, ["run", "result", str(run.id), "--format", "json"])
    assert [(r["sequence"], r["structure"]) for r in json.loads(js)][1:] == [
        (None, format_handle(s)), (None, format_handle(t))]

    _, fasta = cli(db_session, ["run", "result", str(run.id)])
    assert fasta.count(">") == 1 and f"structure={format_handle(s)} plddt=0.5" in fasta
    assert "2 structure-only result(s)" in capsys.readouterr().err


def test_runs_are_shown_and_accepted_as_run_handles(db_session, scored_run):
    run, _ = scored_run
    handle = format_handle(run)

    _, listing = cli(db_session, ["run", "list"])
    assert f"{handle:8}  running" in listing and str(run.id) in listing
    _, status = cli(db_session, ["run", "status", handle.lower()])
    assert status.startswith(f"run:     {handle}  ({run.id})")
    code, out = cli(db_session, ["run", "cancel", handle])
    assert code == 0 and out.startswith(f"cancelling {handle}")


def test_a_handle_of_another_kind_is_not_a_run(db_session, capsys):
    structure = Structure(storage_uri="file:///x.pdb", format="pdb")
    db_session.add(structure)
    db_session.flush()

    code, _ = cli(db_session, ["run", "status", format_handle(structure)])
    assert code == 1 and "is a structure, not a run" in capsys.readouterr().err


def test_submit_goes_cli_to_sources_to_submit_and_prints_the_run_handle(db_session, tmp_path, monkeypatch):
    """The real chain; only compute is faked. Submit queues, starts nothing."""
    from functools import partial

    from protops_job_maker import submit
    from protops_storage.local import LocalStorage

    class Client:
        def metadata(self):
            return {"name": "mock-score", "version": "0.1.0"}

    class Compute:
        def __init__(self):
            self.specs = []
            self.client_factory = lambda url: Client()

        def submit(self, spec):
            self.specs.append(spec)
            return "http://localhost:8001"

    compute, fasta = Compute(), tmp_path / "variants.fasta"
    fasta.write_text(">a\nMKT\n>b\nGGS\n")
    out = io.StringIO()
    ctx = Context(out=out, make_session=lambda: db_session, make_storage=lambda: LocalStorage(str(tmp_path / "s")),
                  submit=partial(submit, compute_factory=lambda ep: compute))

    code = main(["run", "submit", "--model-endpoint", "http://localhost:8001", "--task", "score",
                 "--sequences", str(fasta), "--structures", "seq:MKT"], ctx)
    assert code == 1  # seq: is a sequences-only value

    code = main(["run", "submit", "--model-endpoint", "http://localhost:8001", "--task", "score",
                 "--sequences", str(fasta)], ctx)
    first, *hint = out.getvalue().splitlines()
    handle, run_id = first.split()
    run = get_run(db_session, uuid.UUID(run_id))
    assert code == 0 and handle == format_handle(run) and (run.status, run.n_shards) == ("queued", 1)
    assert compute.specs == []   # nothing started
    assert hint == ["queued: 1 shard · gpu none (cpu)", f"start it:  protops runner start --run {handle}"]


def test_wait_blocks_until_the_run_ends_and_fails_unless_it_succeeded(db_session, scored_run, capsys):
    run = scored_run[0]
    polls = []

    def runner_finishes_it(seconds):  # stands in for a runner elsewhere
        polls.append(seconds)
        set_run_status(db_session, run.id, "failed", error_summary="SHD-1: CUDA OOM")
        db_session.flush()  # a real runner commits; `run wait` re-reads after expire_all

    out = io.StringIO()
    code = main(["run", "wait", run.hid], Context(out=out, make_session=lambda: db_session, sleep=runner_finishes_it))

    assert code == 1 and polls == [2.0]
    assert out.getvalue() == f"{run.hid} failed — 0 produced\n"
    assert "SHD-1: CUDA OOM" in capsys.readouterr().err


def test_wait_on_a_cancelled_run_prints_only_its_status_line_and_exits_1(db_session, scored_run, capsys):
    run = scored_run[0]
    set_run_status(db_session, run.id, "cancelled")
    db_session.flush()
    out = io.StringIO()

    code = main(["run", "wait", run.hid], Context(out=out, make_session=lambda: db_session, sleep=lambda s: None))

    assert code == 1 and out.getvalue() == f"{run.hid} cancelled — 0 produced\n"
    assert capsys.readouterr().err == ""   # no "error: … no error recorded"


def test_wait_gives_up_after_its_timeout(db_session, scored_run, capsys):
    out = io.StringIO()
    code = main(["run", "wait", scored_run[0].hid, "--timeout", "4s"],
                Context(out=out, make_session=lambda: db_session, sleep=lambda s: None))
    assert code == 1 and "still running after 4s" in capsys.readouterr().err


def test_cancel_on_a_failed_run_ends_its_runners_hold_and_status_shows_the_hold(db_session, scored_run):
    """The run is over, but a --hold-on-failure runner keeps its failed model: status says
    so (with `run shell`), and `run cancel` ends the hold instead of refusing."""
    from datetime import timedelta

    from protops_db.workloads import (claim_next_shard, db_now, register_host, register_runner, roll_up_run,
                                      set_shard_status)

    run = scored_run[0]
    shard = create_shard(db_session, run.id, shard_index=0)
    host = register_host(db_session, name="lab-1", devices=[])
    holder = register_runner(db_session, host_id=host.id, run_id=run.id)
    claim_next_shard(db_session, holder.id)
    set_shard_status(db_session, shard.id, "failed", error_summary="CUDA out of memory")
    roll_up_run(db_session, run.id)
    holder.holding_until = db_now(db_session) + timedelta(minutes=30)
    db_session.flush()

    _, status = cli(db_session, ["run", "status", run.hid])
    assert f"shard 0: {shard.hid} failed — model held by {holder.hid} until" in status
    assert f"protops run shell {run.hid} --shard 0 (protops run cancel {run.hid} ends it)" in status

    code, out = cli(db_session, ["run", "cancel", run.hid])
    assert code == 0 and out == (f"{run.hid} is already failed; ended the hold of {holder.hid}: its model is "
                                 "stopped at its next look\n")
    assert holder.holding_until is None
    assert cli(db_session, ["run", "cancel", run.hid])[0] == 2   # nothing held any more: an ordinary refusal
