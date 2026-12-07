"""protops-job-maker: submit() writes the job and starts nothing; start_job() starts a shard from the
rows alone. Input shapes and bleaching are checked end to end (submit → DB → items rebuilt and
sent). Compute + orchestrator boundaries mocked, real Postgres."""

import uuid
from pathlib import Path

import pytest

from protops_catalog.store import put_structure
from protops_compute import JobSpec, Started
from protops_config.version import code_version
from protops_db import kinds
from protops_db.handles import format_handle
from protops_core.gpus import GpuSpecError
from protops_db.models import Run, RunInput, RunShard, SequenceRow, Structure
from protops_db.runs import get_run, get_run_inputs, list_runs
from protops_job_maker import SubmitError, job_maker, start_job, submit
from protops_job_maker.inputs import InputError

from tests.support.ports import port_on, runner_on
from protops_storage.local import LocalStorage
from protops_wire.errors import Conflict

pytestmark = pytest.mark.integration

ENDPOINT = "http://localhost:8001"
PDB_1CRN = (Path(__file__).parents[1] / "protops_catalog/fixtures/pdb_1CRN.pdb").read_text()


MIXED_PDB = (Path(__file__).parents[1] / "protops_prep/fixtures/mixed.pdb").read_text()
STRUCTURE_RECIPE = [{"step": "keep_chains", "chains": "protein"}, {"step": "drop_water"}, {"step": "drop_hetatm"},
                    {"step": "strip_gaps"}, {"step": "reject_outside_alphabet"}]

def start_shard(db_session, storage, shard_id, compute):
    """What a runner does for a shard it owns: `start_job` through a port over the test session."""
    port = port_on(db_session, storage, db_session.get(RunShard, shard_id).run_id)
    return start_job(port, shard_id, runner_on(port), compute_factory=lambda ep: compute)



class FakeClient:
    def __init__(self, prep=None):
        self.prep = prep

    def metadata(self):
        meta = {"name": "mock-score", "version": "0.1.0", "tasks": ["score"], "contract_version": 2}
        return meta | ({"prep": self.prep} if self.prep is not None else {})


class FakeCompute:
    """Stands in for protops-compute; records what it was asked to run. `prep` is the model's recipe;
    `metadata` overrides what the started model answers (a different model behind the endpoint)."""

    def __init__(self, session, error=None, prep=None, metadata=None):
        self.session, self.error = session, error
        self.specs, self.torn_down, self.status_at_submit = [], [], None
        self.client_factory = lambda url: FakeClient(prep)
        self.metadata = metadata

    def start(self, model_image, task):
        self.status_at_submit = self.session.get(Run, list_runs(self.session)[0].id).status
        if self.error:
            raise self.error
        self.started_image = model_image
        return Started(ENDPOINT, self.metadata or self.client_factory(ENDPOINT).metadata())

    def send(self, endpoint, task, batch):
        self.specs.append(JobSpec(model_image=self.started_image, task=task, batch=batch))

    def teardown(self, job_id):
        self.torn_down.append(job_id)


@pytest.fixture(autouse=True)
def user(monkeypatch):
    """Every run here is submitted by `alice` (`PROTOPS_USER`)."""
    monkeypatch.setenv("PROTOPS_USER", "alice")


@pytest.fixture(autouse=True)
def pinned(monkeypatch):
    """No Docker here: an image pins to `<image>@sha256:pinned` (what `pin_image` reads from Docker)."""
    monkeypatch.setattr(job_maker, "pin_image", lambda image: f"{image}@sha256:pinned")


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(str(tmp_path))


@pytest.fixture
def add_sequences(db_session):
    def _add(*residues: str) -> list[uuid.UUID]:
        rows = [SequenceRow.new_reference(r) for r in residues]
        db_session.add_all(rows)
        db_session.flush()
        return [row.id for row in rows]
    return _add


@pytest.fixture
def add_structures(db_session, storage):
    def _add(count: int = 1) -> list[uuid.UUID]:
        rows = [put_structure(db_session, storage, None, PDB_1CRN, "pdb") for _ in range(count)]
        db_session.flush()
        return [row.id for row in rows]
    return _add


def manifest(session, run_id) -> list[tuple[str, uuid.UUID | None, uuid.UUID | None]]:
    """The run's manifest as (item_id, sequence_id, structure_id) — the two kinds it uses today."""
    return [(i.item_id, i.one(kinds.SEQUENCE), i.one(kinds.STRUCTURE))
            for i in get_run_inputs(session, run_id).values()]


def run_submit(db_session, storage, compute, **kwargs):
    """Submit, then start its shard (`start_job`, what a runner does), so tests see the items the
    model is sent."""
    defaults = dict(task="score", params={"delay_s": 0}, model_endpoint=ENDPOINT)
    run_id = submit(db_session, storage, compute_factory=lambda ep: compute, **{**defaults, **kwargs})
    start_shard(db_session, storage, get_run(db_session, run_id).shards[0].id, compute)
    return run_id


# --- submit: writes the job, starts nothing ---------------------------------


def test_submit_writes_the_whole_job_with_one_cpu_shard_and_starts_nothing(db_session, storage, add_sequences):
    compute = FakeCompute(db_session)
    sequence_ids = add_sequences("MKTAYIAK", "GGGGSS")

    run_id = submit(db_session, storage, task="score", params={"delay_s": 0}, model_endpoint=ENDPOINT,
                    sequence_ids=sequence_ids, request={"--sequences": "in.fasta"}, compute_factory=lambda ep: compute)

    run = get_run(db_session, run_id)
    assert compute.specs == []                                   # no /run, no container, no process
    assert (run.status, run.gpu, run.n_shards, run.submitted_by) == ("queued", None, 1, "alice")
    assert (run.model_endpoint, run.model_image, run.request) == (ENDPOINT, None, {"--sequences": "in.fasta"})
    assert (run.model_name, run.model_version, run.task) == ("mock-score", "0.1.0", "score")
    assert run.git_sha == code_version() and run.git_sha       # this checkout's commit
    [shard] = run.shards
    assert shard.hid.startswith("SHD-")
    assert (shard.shard_index, shard.status, shard.runner_id, shard.item_from) == (0, "queued", None, None)
    assert manifest(db_session, run_id) == [("1", sequence_ids[0], None), ("2", sequence_ids[1], None)]


def test_the_build_record_of_the_model_image_is_stored_on_the_run(db_session, storage, add_sequences):
    record = {"git_sha": "37c0f909d73e3f1c", "dirty": False}
    run_id = submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT, build_record=record,
                    sequence_ids=add_sequences("MKTAYIAK"), compute_factory=lambda ep: FakeCompute(db_session))
    assert get_run(db_session, run_id).build_record == record


def test_a_run_without_a_build_record_has_none(db_session, storage, add_sequences):
    run_id = submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT,
                    sequence_ids=add_sequences("MKTAYIAK"), compute_factory=lambda ep: FakeCompute(db_session))
    assert get_run(db_session, run_id).build_record is None


def test_the_gpu_is_stored_in_its_canonical_form(db_session, storage, add_sequences):
    run_id = submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT, gpu="a100:4",
                    sequence_ids=add_sequences("MKT"), compute_factory=lambda ep: FakeCompute(db_session))

    assert get_run(db_session, run_id).gpu == "A100:4"


def test_a_bad_gpu_is_refused_before_any_run(db_session, storage, add_sequences):
    with pytest.raises(GpuSpecError, match="bad --gpu 'A10G:0'"):
        submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT, gpu="A10G:0",
               sequence_ids=add_sequences("MKT"), compute_factory=lambda ep: FakeCompute(db_session))
    assert list_runs(db_session) == []


def test_shards_split_the_items_into_numbered_ranges(db_session, storage, add_sequences):
    run_id = submit(db_session, storage, task="score", params={}, model="protops-model-mock:1", shards=2,
                    sequence_ids=add_sequences("MKT", "GGG", "AAA"), compute_factory=lambda ep: FakeCompute(db_session))

    run = get_run(db_session, run_id)
    assert run.n_shards == 2
    assert [(s.shard_index, s.item_from, s.item_to) for s in run.shards] == [(0, 1, 2), (1, 3, 3)]


def test_more_shards_than_items_is_refused_before_any_run(db_session, storage, add_sequences):
    with pytest.raises(SubmitError, match=r"--shards 3 is more than the run's 2 input item\(s\)$"):
        submit(db_session, storage, task="score", params={}, model="protops-model-mock:1", shards=3,
               sequence_ids=add_sequences("MKT", "GGG"), compute_factory=lambda ep: FakeCompute(db_session))
    assert list_runs(db_session) == []


def test_a_run_without_inputs_is_one_shard(db_session, storage):
    with pytest.raises(SubmitError, match="--shards needs input items"):
        submit(db_session, storage, task="generate", params={}, model="protops-model-mock:1", shards=2,
               compute_factory=lambda ep: FakeCompute(db_session))
    assert list_runs(db_session) == []


# --- start_job: a shard started from the rows alone --------------------------


def test_start_job_starts_the_shard_from_the_rows(db_session, storage, add_sequences):
    compute = FakeCompute(db_session)

    run_id = run_submit(db_session, storage, compute, sequence_ids=add_sequences("MKTAYIAK", "GGGGSS"))

    run = get_run(db_session, run_id)
    assert compute.status_at_submit == "queued"
    assert (run.status, run.model_endpoint, run.shards[0].status, run.shards[0].model_endpoint) == (
        "running", ENDPOINT, "running", ENDPOINT)
    assert run.started_at is not None and run.finished_at is None
    [spec] = compute.specs
    assert spec.task == "score" and spec.batch.params == {"delay_s": 0}
    assert [(i.item_id, i.sequence) for i in spec.batch.items] == [("1", "MKTAYIAK"), ("2", "GGGGSS")]  # opaque per-run keys


def test_start_job_sends_only_its_shards_items(db_session, storage, add_sequences):
    compute = FakeCompute(db_session)
    run_id = submit(db_session, storage, task="score", params={}, model="protops-model-mock:1", shards=2,
                    sequence_ids=add_sequences("MKT", "GGG", "AAA"), compute_factory=lambda ep: compute)

    start_shard(db_session, storage, get_run(db_session, run_id).shards[1].id, compute)

    [spec] = compute.specs
    assert [(i.item_id, i.sequence) for i in spec.batch.items] == [("3", "AAA")]


def test_compute_failure_marks_shard_and_run_failed(db_session, storage, add_sequences):
    compute = FakeCompute(db_session, error=RuntimeError("not healthy after 600s"))

    with pytest.raises(RuntimeError):
        run_submit(db_session, storage, compute, sequence_ids=add_sequences("MKT"))

    run = list_runs(db_session)[0]
    assert (run.status, run.shards[0].status) == ("failed", "failed")
    assert "not healthy after 600s" in run.error_summary


def test_start_job_refuses_a_shard_that_is_not_queued(db_session, storage, add_sequences):
    compute = FakeCompute(db_session)
    run_id = run_submit(db_session, storage, compute, sequence_ids=add_sequences("MKT"))

    with pytest.raises(Conflict, match=r"SHD-\d+ is running, not queued"):
        start_shard(db_session, storage, get_run(db_session, run_id).shards[0].id, compute)


# --- shapes --------------------------------------------------


def test_structures_only_gives_structure_only_items(db_session, storage, add_structures):
    compute = FakeCompute(db_session)
    [structure_id] = add_structures()

    run_id = run_submit(db_session, storage, compute, structure_ids=[structure_id])

    [item] = compute.specs[0].batch.items
    assert (item.item_id, item.sequence, item.structure, item.structure_format) == ("1", None, PDB_1CRN, "pdb")
    assert manifest(db_session, run_id) == [("1", None, structure_id)]


def test_n_by_n_pairs_by_position(db_session, storage, add_sequences, add_structures):
    compute = FakeCompute(db_session)
    sequence_ids, structure_ids = add_sequences("MKT", "GGS"), add_structures(2)

    run_id = run_submit(db_session, storage, compute, sequence_ids=sequence_ids, structure_ids=structure_ids)

    items = compute.specs[0].batch.items
    assert [(i.sequence, i.structure) for i in items] == [("MKT", PDB_1CRN), ("GGS", PDB_1CRN)]
    assert manifest(db_session, run_id) == [("1", sequence_ids[0], structure_ids[0]),
                                            ("2", sequence_ids[1], structure_ids[1])]
    # the run's pairing never links the structure to the sequence
    assert all(db_session.get(Structure, i).sequence_id is None for i in structure_ids)


def test_n_by_1_copies_the_structure_into_every_item(db_session, storage, add_sequences, add_structures):
    compute = FakeCompute(db_session)
    sequence_ids, [target] = add_sequences("MKT", "GGS", "AAA"), add_structures()

    run_id = run_submit(db_session, storage, compute, sequence_ids=sequence_ids, structure_ids=[target])

    items = compute.specs[0].batch.items
    assert [i.sequence for i in items] == ["MKT", "GGS", "AAA"]
    assert all(i.structure == PDB_1CRN for i in items)
    assert manifest(db_session, run_id) == [(str(n), s, target) for n, s in enumerate(sequence_ids, start=1)]


def test_no_inputs_is_a_params_only_run(db_session, storage):
    compute = FakeCompute(db_session)

    run_id = run_submit(db_session, storage, compute, task="generate", params={"num_samples": 3})

    assert compute.specs[0].batch.items == []
    assert manifest(db_session, run_id) == []


def test_a_repeated_sequence_is_two_items_but_one_input_ref(db_session, storage, add_sequences):
    [sequence_id] = add_sequences("MKT")
    run_id = run_submit(db_session, storage, FakeCompute(db_session), sequence_ids=[sequence_id, sequence_id])
    assert manifest(db_session, run_id) == [("1", sequence_id, None), ("2", sequence_id, None)]


def test_the_manifest_is_rolled_back_with_the_run_when_submit_fails_before_its_commit(
    db_session, storage, add_sequences, monkeypatch
):
    def commit_fails():
        raise RuntimeError("database went away")

    sequence_ids = add_sequences("MKT")
    monkeypatch.setattr(db_session, "commit", commit_fails)
    # the savepoint stands in for the caller's rollback, inside the fixture's outer transaction
    with pytest.raises(RuntimeError, match="went away"), db_session.begin_nested():
        run_submit(db_session, storage, FakeCompute(db_session), sequence_ids=sequence_ids)

    assert list_runs(db_session) == [] and db_session.query(RunInput).count() == 0


@pytest.mark.parametrize("kwargs, match", [
    (dict(model="img:1"), "exactly one of"),
    (dict(model_endpoint=None), "exactly one of"),
    (dict(sequence_ids=[uuid.uuid4()]), "not a cataloged sequence"),
    (dict(structure_ids=[uuid.uuid4()]), "not a cataloged structure"),
    (dict(task="fold"), "unknown task 'fold'; registered: generate, score"),  # registry
    (dict(task="score"), "task 'score' needs inputs \\(--sequences, --structures\\); it takes"),  # a shape the task doesn't accept
])
def test_bad_input_is_rejected_before_any_run_is_created(db_session, storage, kwargs, match):
    with pytest.raises(ValueError, match=match):
        run_submit(db_session, storage, FakeCompute(db_session), **kwargs)
    assert list_runs(db_session) == []


def test_mismatched_shape_is_rejected_before_any_run_is_created(db_session, storage, add_sequences, add_structures):
    with pytest.raises(InputError, match="3 sequences × 2 structures"):
        run_submit(db_session, storage, FakeCompute(db_session),
                   sequence_ids=add_sequences("A", "C", "D"), structure_ids=add_structures(2))
    assert list_runs(db_session) == []


def test_an_image_runs_model_is_started_by_its_runner_not_by_default_compute():
    with pytest.raises(SubmitError, match="started by a runner"):
        job_maker.default_compute(None)


@pytest.mark.parametrize("image, expected", [
    ("protops-model-mock-score:abc123", ("protops-model-mock-score", "abc123")),
    ("protops-model-mock-score", ("protops-model-mock-score", "latest")),
    ("localhost:5000/protops-model-esm2", ("localhost:5000/protops-model-esm2", "latest")),
    ("localhost:5000/protops-model-esm2:v1", ("localhost:5000/protops-model-esm2", "v1")),
    ("ghcr.io/you/protops-model-esm2:v1", ("ghcr.io/you/protops-model-esm2", "v1")),
])
def test_parse_image_ref_does_not_mistake_a_registry_port_for_a_tag(image, expected):
    assert job_maker.parse_image_ref(image) == expected


# --- bleaching -----------------------------------------


@pytest.fixture
def add_mixed_structure(db_session, storage):
    """A cataloged structure with waters, a HEM, an SO4 and a DNA chain."""
    def _add() -> uuid.UUID:
        row = put_structure(db_session, storage, None, MIXED_PDB, "pdb")
        db_session.flush()
        return row.id
    return _add


def test_inputs_are_bleached_when_the_shard_starts_and_the_outcome_is_stored(db_session, storage, add_mixed_structure):
    compute = FakeCompute(db_session, prep=STRUCTURE_RECIPE)
    structure_id = add_mixed_structure()

    run_id = run_submit(db_session, storage, compute, structure_ids=[structure_id])

    [item] = compute.specs[0].batch.items
    assert "HOH" not in item.structure and " DA " not in item.structure  # the model gets the clean copy
    assert "HOH" in storage.get(db_session.get(Structure, structure_id).storage_uri).decode()  # catalog untouched
    run = get_run(db_session, run_id)
    assert run.prep == {"overrides": {}, "recipe": STRUCTURE_RECIPE}   # the recipe on the run
    label = format_handle(db_session.get(Structure, structure_id))
    assert run.shards[0].prep == {"notes": {label: ["keep_chains: dropped chain C (DNA)", "drop_water: removed 3 HOH",
                                                    "drop_hetatm: removed 1 HEM, 1 SO4"]},
                                  "skipped": [], "sent": 1}             # what it did, on the shard


def test_submit_bleaches_nothing_and_stores_every_input(db_session, storage, add_sequences):
    good, bad = add_sequences("MKTAY", "MKTAYX")

    run_id = submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT, sequence_ids=[good, bad],
                    compute_factory=lambda ep: FakeCompute(db_session))

    run = get_run(db_session, run_id)
    assert manifest(db_session, run_id) == [("1", good, None), ("2", bad, None)]  # the shard bleaches, later
    assert run.prep == {"overrides": {}, "recipe": None} and run.shards[0].prep is None


def test_an_input_bleaching_cannot_clean_is_left_out_with_its_reason(db_session, storage, add_sequences):
    good, bad = add_sequences("MKTAY", "MKTAYX")
    compute = FakeCompute(db_session)

    run_id = run_submit(db_session, storage, compute, sequence_ids=[good, bad])

    assert [i.item_id for i in compute.specs[0].batch.items] == ["1"]
    shard = get_run(db_session, run_id).shards[0]
    [skipped] = shard.prep["skipped"]
    assert skipped["input"] == format_handle(db_session.get(SequenceRow, bad))
    assert (skipped["step"], skipped["reason"][:13]) == ("reject_outside_alphabet", "X at position")
    assert shard.prep["sent"] == 1


def test_a_model_without_a_recipe_gets_the_default(db_session, storage, add_sequences):
    run_id = run_submit(db_session, storage, FakeCompute(db_session), sequence_ids=add_sequences("MKT"))
    assert [e["step"] for e in get_run(db_session, run_id).prep["recipe"]] == ["strip_gaps", "reject_outside_alphabet"]


def test_an_image_run_bleaches_with_the_images_own_recipe(db_session, storage, add_mixed_structure):
    """The regression: an image run used to get the default recipe, so waters reached the model."""
    compute = FakeCompute(db_session, prep=STRUCTURE_RECIPE)
    structure_id = add_mixed_structure()
    run_id = submit(db_session, storage, task="score", params={}, model="protops-model-mock:1",
                    structure_ids=[structure_id], prep_overrides={"drop_hetatm": {"keep": ["HEM"]}},
                    compute_factory=lambda ep: compute)

    start_shard(db_session, storage, get_run(db_session, run_id).shards[0].id, compute)

    [item] = compute.specs[0].batch.items
    assert "HOH" not in item.structure and "HEM" in item.structure    # its recipe, with this run's override
    run = get_run(db_session, run_id)
    assert compute.started_image == run.model_image == "protops-model-mock:1@sha256:pinned"
    assert (run.model_name, run.model_version) == ("mock-score", "0.1.0")  # from /metadata, not the tag


def test_a_shard_with_nothing_left_to_send_succeeds_and_stops_its_model(db_session, storage, add_sequences):
    compute = FakeCompute(db_session)
    run_id = submit(db_session, storage, task="score", params={}, model="protops-model-mock:1", shards=2,
                    sequence_ids=add_sequences("MKTX", "GGG"), compute_factory=lambda ep: compute)
    first, second = get_run(db_session, run_id).shards

    assert start_shard(db_session, storage, first.id, compute) is None

    assert (first.status, first.produced_count, first.prep["sent"]) == ("succeeded", 0, 0)
    assert compute.torn_down == [ENDPOINT] and compute.specs == []
    start_shard(db_session, storage, second.id, compute)
    assert get_run(db_session, run_id).status == "running"           # the other shard still sends its item


def test_a_run_that_sent_nothing_at_all_fails(db_session, storage, add_sequences):
    compute = FakeCompute(db_session)

    run_id = run_submit(db_session, storage, compute, sequence_ids=add_sequences("MKTX"))

    run = get_run(db_session, run_id)
    assert run.status == "failed"
    assert run.error_summary == "bleaching left nothing to send: all 1 inputs were skipped (protops run result)"


def test_prep_overrides_change_a_setting_for_this_run(db_session, storage, add_mixed_structure):
    compute = FakeCompute(db_session, prep=STRUCTURE_RECIPE)
    structure_id = add_mixed_structure()

    run_id = run_submit(db_session, storage, compute, structure_ids=[structure_id],
                        prep_overrides={"drop_hetatm": {"keep": ["HEM"]}})

    assert "HEM" in compute.specs[0].batch.items[0].structure
    assert {"step": "drop_hetatm", "keep": ["HEM"]} in get_run(db_session, run_id).prep["recipe"]


@pytest.mark.parametrize("overrides, match", [
    ({"polish": {}}, "--prep polish: unknown bleaching step 'polish'"),
    ({"drop_hetatm": {"color": "red"}}, "--prep drop_hetatm: step 'drop_hetatm' has no setting color"),
])
def test_an_override_naming_no_known_step_or_setting_is_refused_at_submit(db_session, storage, add_sequences,
                                                                         overrides, match):
    with pytest.raises(SubmitError, match=match):
        submit(db_session, storage, task="score", params={}, model="protops-model-mock:1",
               sequence_ids=add_sequences("MKT"), prep_overrides=overrides,
               compute_factory=lambda ep: FakeCompute(db_session))
    assert list_runs(db_session) == []


@pytest.mark.parametrize("prep, overrides, match", [
    (STRUCTURE_RECIPE, {"first_altloc": {}}, "not in the model's recipe"),         # can't add a step
    ([{"step": "polish"}], {}, "mock-score's bleaching recipe is invalid: unknown bleaching step 'polish'"),
])
def test_an_override_the_models_recipe_rejects_fails_the_whole_run(db_session, storage, add_sequences, prep,
                                                                   overrides, match):
    compute = FakeCompute(db_session, prep=prep)
    run_id = submit(db_session, storage, task="score", params={}, model="protops-model-mock:1", shards=2,
                    sequence_ids=add_sequences("MKT", "GGG"), prep_overrides=overrides,
                    compute_factory=lambda ep: compute)
    first, second = get_run(db_session, run_id).shards

    with pytest.raises(SubmitError, match=match):
        start_shard(db_session, storage, first.id, compute)

    run = get_run(db_session, run_id)
    assert run.status == "failed" and run.error_summary.startswith(f"{first.hid}: ")
    assert (first.status, second.status) == ("failed", "failed")       # the other shard never starts
    assert second.error_summary.startswith("not started: ")
    assert compute.torn_down == [ENDPOINT] and compute.specs == []


@pytest.mark.parametrize("field, value", [("version", "0.2.0"), ("prep", [{"step": "strip_gaps"}]),
                                          ("tasks", ["score", "generate"]), ("contract_version", 3),
                                          ("name", "other")])
def test_an_endpoint_serving_another_model_than_at_submit_fails_the_run(db_session, storage, add_sequences,
                                                                        field, value):
    compute = FakeCompute(db_session)
    run_id = submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT,
                    sequence_ids=add_sequences("MKT"), compute_factory=lambda ep: compute)
    assert get_run(db_session, run_id).model_pin["version"] == "0.1.0"
    compute.metadata = {**FakeClient(None).metadata(), "prep": None, field: value}

    with pytest.raises(SubmitError, match=f"no longer serves the model pinned at submit: {field} was"):
        start_shard(db_session, storage, get_run(db_session, run_id).shards[0].id, compute)

    assert get_run(db_session, run_id).status == "failed"


def test_preview_shows_what_would_be_sent_without_creating_a_run(db_session, storage, add_mixed_structure,
                                                               add_sequences):
    compute = FakeCompute(db_session, prep=STRUCTURE_RECIPE)

    result = job_maker.preview(db_session, storage, model_endpoint=ENDPOINT, sequence_ids=add_sequences("MKTAX"),
                               compute_factory=lambda ep: compute)

    assert result.items == [] and result.prep["skipped"][0]["step"] == "reject_outside_alphabet"
    assert list_runs(db_session) == []


def test_preview_of_an_image_reads_its_recipe_without_starting_it(db_session, storage, add_mixed_structure):
    asked = []

    def read_metadata(image):
        asked.append(image)
        return {"name": "mock-model", "version": "0.2.0", "prep": STRUCTURE_RECIPE}

    result = job_maker.preview(db_session, storage, model="protops-model-mock:1", structure_ids=[add_mixed_structure()],
                               metadata_reader=read_metadata)

    assert asked == ["protops-model-mock:1"]
    assert "HOH" not in result.items[0].structure and result.prep["recipe"] == STRUCTURE_RECIPE


def test_shards_need_their_own_models_not_one_endpoint(db_session, storage, add_sequences):
    with pytest.raises(SubmitError, match="--shards needs --model"):
        submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT, shards=2,
               sequence_ids=add_sequences("MKT", "GGG"), compute_factory=lambda ep: FakeCompute(db_session))
    assert list_runs(db_session) == []
