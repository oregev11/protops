"""The read commands against the API instead of the database."""

import io
import json

import httpx
import pytest

from protops_cli.main import Context, main
from protops_cli.remote import CliApiError, Remote


def api(routes: dict) -> tuple[Remote, list[httpx.Request]]:
    seen = []

    def handler(request):
        seen.append(request)
        answer = routes[request.url.path]
        if isinstance(answer, list):
            answer = answer.pop(0)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    return Remote("http://api:8000", "k3y", http=httpx.Client(transport=httpx.MockTransport(handler))), seen


def run(argv, remote, sleeps=None):
    out = io.StringIO()
    code = main(argv, Context(out=out, remote=remote, sleep=(sleeps.append if sleeps is not None else (lambda s: None))))
    return code, out.getvalue()


STATE = {"text": "", "hid": "RUN-7", "status": "running", "terminal": False, "produced_count": 0, "error_summary": None}


def test_run_status_prints_the_text_the_api_built_and_sends_the_key():
    remote, seen = api({"/api/v1/runs/RUN-7/status": {**STATE, "text": "run:     RUN-7\nstatus:  running"}})
    code, out = run(["run", "status", "RUN-7"], remote)
    assert code == 0 and out.startswith("run:     RUN-7\nstatus:  running\nweb:     ")
    assert seen[0].headers["authorization"] == "Bearer k3y"


def test_run_wait_polls_until_the_run_ends_and_says_the_same_words():
    done = {**STATE, "status": "succeeded", "terminal": True, "produced_count": 1234}
    remote, seen = api({"/api/v1/runs/RUN-7/status": [STATE, STATE, done]})
    sleeps = []
    assert run(["run", "wait", "RUN-7"], remote, sleeps) == (0, "RUN-7 succeeded — 1,234 produced\n")
    assert len(seen) == 3 and len(sleeps) == 2


def test_run_wait_exits_1_for_cancelled_and_raises_the_error_for_failed(capsys):
    cancelled = {**STATE, "status": "cancelled", "terminal": True}
    assert run(["run", "wait", "RUN-7"], api({"/api/v1/runs/RUN-7/status": cancelled})[0]) == (1, "RUN-7 cancelled — 0 produced\n")
    failed = {**STATE, "status": "failed", "terminal": True, "error_summary": "SHD-1: model container unreachable"}
    code, _ = run(["run", "wait", "RUN-7"], api({"/api/v1/runs/RUN-7/status": failed})[0])
    assert code == 1 and "RUN-7 failed: SHD-1: model container unreachable" in capsys.readouterr().err


def test_run_wait_times_out():
    remote, _ = api({"/api/v1/runs/RUN-7/status": [STATE] * 5})
    code, _ = run(["run", "wait", "RUN-7", "--timeout", "10s"], remote)
    assert code == 1


def test_run_wait_says_once_how_to_start_a_runner_when_the_run_stays_queued(capsys):
    queued = {**STATE, "status": "queued"}
    done = {**STATE, "status": "succeeded", "terminal": True}
    remote, _ = api({"/api/v1/runs/RUN-7/status": [queued] * 8 + [done]})
    code, out = run(["run", "wait", "RUN-7"], remote)
    err = capsys.readouterr().err
    assert code == 0 and out == "RUN-7 succeeded — 0 produced\n"
    assert err.count("protops runner start --run RUN-7") == 1


def test_run_result_writes_the_data_to_stdout_and_the_notes_to_stderr(capsys):
    remote, seen = api({"/api/v1/runs/RUN-7/result": {"body": "id,sequence\n1,MKT\n",
                                                      "notes": ["protops: SEQ-9: skipped by bleaching (x: y), no result"]}})
    assert run(["run", "result", "RUN-7", "--format", "csv"], remote) == (0, "id,sequence\n1,MKT\n")
    assert "SEQ-9: skipped by bleaching" in capsys.readouterr().err and seen[0].url.params["format"] == "csv"


def test_run_result_out_saves_a_file_and_says_so(capsys, tmp_path):
    remote, _ = api({"/api/v1/runs/RUN-7/result": {"body": "id,sequence\n1,MKT\n", "notes": []}})
    target = tmp_path / "scores.csv"
    assert run(["run", "result", "RUN-7", "--format", "csv", "--out", str(target)], remote) == (0, "")
    assert target.read_text() == "id,sequence\n1,MKT\n" and f"saved csv to {target}" in capsys.readouterr().err


def test_run_status_ends_with_the_web_page_of_the_run():
    remote, _ = api({"/api/v1/runs/RUN-7/status": {**STATE, "text": "run:     RUN-7"}})
    code, out = run(["run", "status", "RUN-7"], remote)
    assert out.splitlines()[-1].startswith("web:     http://api:8000/#/runs/RUN-7")


def test_run_list_and_runners_list_pass_their_filters():
    remote, seen = api({"/api/v1/runs": {"text": "run  status\nRUN-7  running"}, "/api/v1/runners": {"text": "no runners"}})
    assert run(["run", "list", "--status", "running", "--model", "mock"], remote)[1] == "run  status\nRUN-7  running\n"
    assert dict(seen[0].url.params) == {"status": "running", "model": "mock"}
    assert run(["runners", "list", "--run", "RUN-7", "--alive"], remote)[1] == "no runners\n"
    assert dict(seen[1].url.params) == {"run": "RUN-7", "alive": "true"}


def test_an_unknown_run_is_a_lookup_error_the_user_reads_and_a_refusal_says_to_set_the_key(capsys):
    remote, _ = api({"/api/v1/runs/RUN-9/status": httpx.Response(404, json={"detail": "no run 'RUN-9'"}),
                     "/api/v1/runs/RUN-8/status": httpx.Response(401, json={"detail": "an API key is required"})})
    assert run(["run", "status", "RUN-9"], remote)[0] == 1 and "no run 'RUN-9'" in capsys.readouterr().err
    assert run(["run", "status", "RUN-8"], remote)[0] == 1 and "PROTOPS_API_KEY" in capsys.readouterr().err


def test_a_route_the_api_does_not_have_says_the_api_is_older_than_the_cli(capsys):
    remote, _ = api({"/api/v1/runs/RUN-7/build": httpx.Response(404, json={"detail": "Not Found"}),
                     "/api/v1/runs/RUN-8/status": httpx.Response(405, json={"detail": "Method Not Allowed"})})
    assert run(["run", "reproduce", "RUN-7"], remote)[0] == 1
    err = capsys.readouterr().err
    assert "has no /api/v1/runs/RUN-7/build: it is older than this CLI" in err and "restart_api.sh aws" in err
    assert run(["run", "status", "RUN-8"], remote)[0] == 1 and "older than this CLI" in capsys.readouterr().err


def test_a_key_the_api_rejects_is_told_apart_from_no_key(capsys):
    reply = {"/api/v1/runs/RUN-8/status": httpx.Response(401, json={"detail": "x"})}
    for key, text in [(None, "set PROTOPS_API_KEY to its key"), ("stale", "key in PROTOPS_API_KEY is not accepted")]:
        remote, _ = api(reply)
        remote._key = key
        assert run(["run", "status", "RUN-8"], remote)[0] == 1 and text in capsys.readouterr().err


def test_an_unreachable_api_is_an_error_naming_it(capsys):
    def down(request):
        raise httpx.ConnectError("refused")

    remote = Remote("http://api:8000", http=httpx.Client(transport=httpx.MockTransport(down)))
    assert run(["run", "status", "RUN-7"], remote)[0] == 1 and "can't reach the API at http://api:8000" in capsys.readouterr().err


def test_the_remote_exists_only_when_there_is_an_api_url():
    assert Remote.from_env({}) is None
    assert Remote.from_env({"PROTOPS_API_URL": "http://api:8000/", "PROTOPS_API_KEY": "k"}).url == "http://api:8000"


def test_run_logs_merges_the_sources_by_time_and_follows_until_the_run_ends():
    def entry(time, text):
        return {"time": time, "text": text}

    first = {"ended": False, "sources": {"runner": [entry("2026-10-15T10:00:01", "started")],
                                         "model SHD-1": [entry("2026-10-15T10:00:00", "loading")]}}
    second = {"ended": True, "sources": {"runner": [entry("2026-10-15T10:00:01", "started"), entry("2026-10-15T10:00:05", "done")],
                                         "model SHD-1": [entry("2026-10-15T10:00:00", "loading")]}}
    remote, seen = api({"/api/v1/runs/RUN-7/logs": [first, second]})
    code, out = run(["run", "logs", "RUN-7", "-f", "--shard", "0"], remote)
    assert code == 0 and out.splitlines() == [
        "2026-10-15 10:00:00,000 [model SHD-1] loading", "2026-10-15 10:00:01,000 [runner] started",
        "2026-10-15 10:00:05,000 [runner] done"]                     # earlier lines are not printed twice
    assert len(seen) == 2 and seen[0].url.params["shard"] == "0"


def test_run_logs_without_follow_prints_once_and_passes_the_side_filters():
    remote, seen = api({"/api/v1/runs/RUN-7/logs": {"ended": False, "sources": {"runner": []}}})
    assert run(["run", "logs", "RUN-7", "--model"], remote) == (0, "")
    assert seen[0].url.params["model_only"] == "true" and "runner_only" not in seen[0].url.params and len(seen) == 1


def test_run_cancel_prints_the_apis_line_and_a_refusal_is_an_error(capsys):
    remote, seen = api({"/api/v1/runs/RUN-7/cancel": {"text": "cancelling RUN-7 — the orchestrator stops at its next poll"}})
    assert run(["run", "cancel", "RUN-7"], remote) == (0, "cancelling RUN-7 — the orchestrator stops at its next poll\n")
    assert seen[0].method == "POST" and seen[0].headers["authorization"] == "Bearer k3y"
    refused, _ = api({"/api/v1/runs/RUN-7/cancel": httpx.Response(409, json={"detail": "RUN-7 is already failed"})})
    assert run(["run", "cancel", "RUN-7"], refused)[0] == 2 and "already failed" in capsys.readouterr().err


def test_runners_stop_passes_now():
    remote, seen = api({"/api/v1/runners/RNR-3/stop": {"text": "RNR-3 draining"}})
    assert run(["runners", "stop", "RNR-3"], remote) == (0, "RNR-3 draining\n") and "now" not in seen[0].url.params
    assert run(["runners", "stop", "RNR-3", "--now"], remote)[0] == 0 and seen[1].url.params["now"] == "true"


def test_run_shell_opens_what_the_api_names(monkeypatch):
    remote, seen = api({"/api/v1/runs/RUN-7/shell-target": {"shard": "SHD-1", "host": "box", "launcher": "local",
                                                            "container": "protops-model-RUN-7-SHD-1", "where": None}})
    opened = []
    code = main(["run", "shell", "RUN-7", "--shard", "0"], Context(out=io.StringIO(), remote=remote,
                                                                   interactive=lambda argv: opened.append(argv) or 0))
    assert code == 0 and "protops-model-RUN-7-SHD-1" in opened[0] and seen[0].url.params["shard"] == "0"


def test_run_submit_reads_the_files_and_lets_the_api_write_the_run_without_docker(tmp_path, monkeypatch):
    fasta = tmp_path / "in.fasta"
    fasta.write_text(">a\nMKT\n")
    monkeypatch.setattr("protops_job_maker.job_maker.pin_image", lambda image: pytest.fail("the API pins; submit needs no Docker"))
    remote, seen = api({"/api/v1/runs": {"run_id": "5b0c0000-0000-0000-0000-000000000001", "hid": "RUN-7", "n_shards": 2,
                                        "gpu": "A10G", "warnings": ["m:1 is not in the registry yet: protops images push m"]}})
    code, out = run(["run", "submit", "--model", "m:1", "--task", "score", "--sequences", str(fasta), "--shards", "2",
                     "--gpu", "A10G"], remote)
    body = json.loads(seen[0].content)
    assert code == 0 and "pinned_image" not in body and body["model"] == "m:1" and body["files"] == {str(fasta): ">a\nMKT\n"}
    assert "WARNING: m:1 is not in the registry yet" in out
    assert body["shards"] == 2 and body["request"]["model"] == "m:1" and body["submitted_by"]
    assert out.splitlines()[1] == "RUN-7  5b0c0000-0000-0000-0000-000000000001"   # the warning comes first
    assert "queued: 2 shards · gpu A10G" in out and "protops runner start --run RUN-7 [--n-parallel 2]" in out


def test_run_submit_refused_by_the_api_is_an_error_and_a_missing_file_stops_before_asking(capsys, tmp_path):
    remote, seen = api({"/api/v1/runs": httpx.Response(422, json={"detail": "task 'score' doesn't take that input"})})
    assert run(["run", "submit", "--model", "m:1", "--task", "score", "--sequences", "seq:MKT"], remote)[0] == 2
    assert "doesn't take that input" in capsys.readouterr().err
    assert run(["run", "submit", "--model", "m:1", "--task", "score", "--sequences", str(tmp_path / "gone.fasta")], remote)[0] == 1
    assert len(seen) == 1   # the missing file never reached the API


def test_runner_start_asks_the_api_for_the_runs_handle(monkeypatch):
    remote, _ = api({"/api/v1/runs/5b0c0000-0000-0000-0000-000000000001/status": {**STATE, "hid": "RUN-7"}})
    started = []
    out = io.StringIO()
    code = main(["runner", "start", "--run", "5b0c0000-0000-0000-0000-000000000001"],
                Context(out=out, remote=remote, start_runner=lambda handle, flags, *a: started.append((handle, flags)) or ("RNR-1", "local", "c")))
    assert code == 0 and started[0][0] == "RUN-7" and out.getvalue() == "RNR-1 started (local, c)\n"


def test_runner_run_in_your_terminal_asks_the_api_for_its_token(monkeypatch, capsys):
    seen = {}
    monkeypatch.setenv("PROTOPS_API_URL", "http://api:8000")
    monkeypatch.delenv("PROTOPS_API_TOKEN", raising=False)
    monkeypatch.setattr("protops_launchers.api.mint_runner_token", lambda env, run: seen.update(run=run) or "prt1.x.y")
    monkeypatch.setattr("protops_app.runner_main.run_over_api", lambda args, env: seen.update(token=env["PROTOPS_API_TOKEN"]) or "done")
    out = io.StringIO()
    assert main(["runner", "run", "--run", "RUN-7"], Context(out=out)) == 0
    assert seen == {"run": "RUN-7", "token": "prt1.x.y"} and out.getvalue() == "runner stopped: done\n"


def test_sequences_import_uploads_the_file_and_prints_the_same_lines(tmp_path):
    (tmp_path / "np.fasta").write_text(">a\nMKTAYIAK\n")
    remote, seen = api({"/api/sequences/import": httpx.Response(201, json={"items": [{"hid": "SEQ-3", "sequence": "MKTAYIAK", "organism": None}]})})
    code, out = run(["sequences", "import", str(tmp_path / "np.fasta")], remote)
    assert code == 0 and out == "SEQ-3         8 aa  -\nimported 1 sequence (fasta)\n"
    assert seen[0].url.params["format"] == "fasta" and b"MKTAYIAK" in seen[0].content and seen[0].headers["authorization"] == "Bearer k3y"


def test_a_bad_import_is_a_one_line_error_and_the_size_limit_names_itself(capsys, tmp_path):
    (tmp_path / "bad.fasta").write_text("not a fasta")
    for status, detail in ((422, "no records found"), (413, "upload exceeds 10000000 bytes")):
        remote, _ = api({"/api/sequences/import": httpx.Response(status, json={"detail": detail})})
        assert run(["sequences", "import", str(tmp_path / "bad.fasta")], remote)[0] == 2
        assert detail in capsys.readouterr().err


def test_structures_import_prints_the_handle_and_the_chains_and_copes_with_an_older_api(tmp_path):
    (tmp_path / "x.pdb").write_text("ATOM")
    chains = [{"id": "A", "sequence": "MKT", "is_protein": True}, {"id": "B", "sequence": "G", "is_protein": False}]
    new = {"structure_id": "uuid-1", "hid": "STR-4", "metadata": {"title": "CRAMBIN"}, "chains": chains}
    assert run(["structures", "import", str(tmp_path / "x.pdb")], api({"/api/structures/import": httpx.Response(201, json=new)})[0])[1] == (
        "STR-4  CRAMBIN\n  chain A:    3 residues\n  chain B:    1 residues (not protein)\n")
    old = {k: v for k, v in new.items() if k != "hid"}   # a hub that still runs the code in older versions
    assert run(["structures", "import", str(tmp_path / "x.pdb")], api({"/api/structures/import": httpx.Response(201, json=old)})[0])[1].startswith("uuid-1  CRAMBIN")


def test_run_prep_with_an_endpoint_sends_the_files_and_the_endpoints_metadata(tmp_path, monkeypatch):
    (tmp_path / "in.fasta").write_text(">a\nMKT\n")
    meta = {"name": "m", "version": "1", "tasks": ["score"], "contract_version": 2, "prep": []}
    monkeypatch.setattr("protops_job_maker.modelspec.default_compute",
                        lambda endpoint: type("C", (), {"client_factory": staticmethod(lambda url: type("M", (), {"metadata": staticmethod(lambda: meta)}))})())
    remote, seen = api({"/api/v1/runs/prep": {"text": "recipe: none\n  nothing to change\n1 of 1 input would be sent"}})
    code, out = run(["run", "prep", "--model-endpoint", "http://m:8001", "--sequences", str(tmp_path / "in.fasta")], remote)
    sent = json.loads(seen[0].content)
    assert code == 0 and out.startswith("recipe: none") and sent["metadata"] == meta and sent["files"] == {str(tmp_path / "in.fasta"): ">a\nMKT\n"}


def test_run_prep_with_a_short_model_name_reads_the_recipe_of_the_hubs_image(monkeypatch):
    seen_images = []
    monkeypatch.setenv("PROTOPS_REGISTRY", "1.dkr.ecr.eu-west-1.amazonaws.com")
    monkeypatch.setattr("protops_job_maker.job_maker.read_image_metadata", lambda image: seen_images.append(image) or {"name": "m"})
    monkeypatch.setattr("protops_launchers.images.ecr_login_for", lambda image: seen_images.append(f"login {image.split('/')[0]}"))
    remote, seen = api({"/api/v1/runs/prep": {"text": "recipe: none"}})
    assert run(["run", "prep", "--model", "mock-model", "--sequences", "seq:MKT"], remote)[0] == 0
    assert seen_images == ["login 1.dkr.ecr.eu-west-1.amazonaws.com", "1.dkr.ecr.eu-west-1.amazonaws.com/protops-model-mock-model:latest"]
    assert json.loads(seen[0].content)["model"].endswith("/protops-model-mock-model:latest")


def test_run_prep_refused_by_the_api_is_an_error_line(capsys, monkeypatch):
    monkeypatch.setattr("protops_job_maker.modelspec.default_compute",
                        lambda endpoint: type("C", (), {"client_factory": staticmethod(lambda url: type("M", (), {"metadata": staticmethod(lambda: {})}))})())
    remote, _ = api({"/api/v1/runs/prep": httpx.Response(422, json={"detail": "SEQ-9: no such sequence"})})
    assert run(["run", "prep", "--model-endpoint", "http://m", "--sequences", "SEQ-9"], remote)[0] == 2
    assert "SEQ-9: no such sequence" in capsys.readouterr().err


def test_structures_export_reads_the_file_through_the_api(tmp_path):
    remote, seen = api({"/api/v1/structures/STR-4/file": {"hid": "STR-4", "format": "pdb", "content": "ATOM fold\n"}})
    assert run(["structures", "export", "STR-4"], remote) == (0, "ATOM fold\n")
    code, out = run(["structures", "export", "STR-4", "--out", str(tmp_path / "d" / "fold.pdb")], remote)
    assert code == 0 and out == f"wrote {tmp_path / 'd' / 'fold.pdb'} (STR-4, pdb)\n"
    assert (tmp_path / "d" / "fold.pdb").read_text() == "ATOM fold\n"
