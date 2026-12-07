"""`protops run logs`: runner + model logs from storage, merged by time."""

import io

import pytest

from protops_service.views.logs import parse, run_log_lines
from protops_cli.main import Context, main
from protops_db.runs import create_run, set_run_status
from protops_db.workloads import create_shard
from protops_storage.local import LocalStorage

RUNNER_LOG = """2026-10-08 13:04:22,656 INFO protops_runner.runner: RNR-1 claimed SHD-1 on device 0
2026-10-08 13:04:24,100 ERROR protops_orchestrator.orchestrator: model container unreachable
"""
MODEL_LOG = """2026-10-08T13:04:23.010123456Z Traceback (most recent call last):
  File "/app/models/mock_model/adapter.py", line 42, in score
2026-10-08T13:04:23.020000000Z RuntimeError: mock model failure after 2 output(s)
"""


def test_both_timestamp_styles_parse_and_a_traceback_keeps_its_time():
    model = parse(MODEL_LOG, "model SHD-1")
    assert [line.text for line in model] == ["Traceback (most recent call last):",
                                            '  File "/app/models/mock_model/adapter.py", line 42, in score',
                                            "RuntimeError: mock model failure after 2 output(s)"]
    assert model[0].time == model[1].time and model[0].format().startswith("2026-10-08 13:04:23,010 [model SHD-1] ")
    assert parse(RUNNER_LOG, "runner")[0].text.startswith("INFO protops_runner.runner: RNR-1 claimed")


@pytest.fixture
def logged_run(db_session, tmp_path):
    storage = LocalStorage(str(tmp_path))
    run = create_run(db_session, model_name="mock", model_version="0.1", task="score", params={})
    shard = create_shard(db_session, run.id, shard_index=0)
    run.log_uri = storage.put("runs/RUN-1/log.txt", RUNNER_LOG.encode(), "text/plain")
    shard.model_log_uri = storage.put("runs/RUN-1/SHD-1.model.log", MODEL_LOG.encode(), "text/plain")
    db_session.flush()
    return run, storage


pytestmark = pytest.mark.integration


def test_runner_and_model_lines_interleave_by_time(logged_run):
    run, storage = logged_run
    sources = [line.source for line in run_log_lines(storage, run)]
    assert sources == ["runner", f"model {run.shards[0].hid}", f"model {run.shards[0].hid}",
                       f"model {run.shards[0].hid}", "runner"]
    assert {line.source for line in run_log_lines(storage, run, runner=False)} == {f"model {run.shards[0].hid}"}


def test_a_log_not_written_yet_is_just_empty(db_session, tmp_path):
    run = create_run(db_session, model_name="mock", model_version="0.1", task="score", params={})
    create_shard(db_session, run.id, shard_index=0).model_log_uri = "runs/RUN-9/SHD-9.model.log"   # never uploaded
    assert run_log_lines(LocalStorage(str(tmp_path)), run) == []


def cli(db_session, storage, argv, sleep=lambda s: None):
    out = io.StringIO()
    code = main(argv, Context(out=out, make_session=lambda: db_session, make_storage=lambda: storage, sleep=sleep))
    return code, out.getvalue().splitlines()


def test_logs_shows_the_models_traceback_after_its_container_is_gone(db_session, logged_run):
    run, storage = logged_run
    set_run_status(db_session, run.id, "failed", error_summary="SHD-1: model container unreachable")

    code, lines = cli(db_session, storage, ["run", "logs", run.hid, "--model"])

    assert code == 0 and any("RuntimeError: mock model failure" in line for line in lines)
    assert not any("[runner]" in line for line in lines)


def test_follow_prints_new_lines_until_the_run_ends(db_session, logged_run):
    run, storage = logged_run
    set_run_status(db_session, run.id, "running")
    db_session.flush()

    def a_moment_later(seconds):   # the runner appends a line, then the run ends
        storage.put("runs/RUN-1/log.txt", (RUNNER_LOG + "2026-10-08 13:05:00,000 INFO x: done\n").encode(), "text/plain")
        set_run_status(db_session, run.id, "succeeded")
        db_session.flush()

    code, lines = cli(db_session, storage, ["run", "logs", run.hid, "-f", "--runner"], sleep=a_moment_later)

    assert code == 0 and len(lines) == 3 and lines[-1].endswith("[runner] INFO x: done")   # each line once


def test_repeated_identical_lines_all_print(db_session, tmp_path):
    """A recursive traceback repeats the same frame line, with the same (inherited) time."""
    storage = LocalStorage(str(tmp_path))
    run = create_run(db_session, model_name="mock", model_version="0.1", task="score", params={})
    shard = create_shard(db_session, run.id, shard_index=0)
    frames = "2026-10-08T13:04:23Z Traceback (most recent call last):\n" + '  File "x.py", line 3, in f\n' * 3
    shard.model_log_uri = storage.put("m.log", frames.encode(), "text/plain")
    set_run_status(db_session, run.id, "failed")
    db_session.flush()

    _, lines = cli(db_session, storage, ["run", "logs", run.hid])

    assert sum('File "x.py", line 3, in f' in line for line in lines) == 3


def test_shard_keeps_one_shards_model_log(db_session, tmp_path):
    storage = LocalStorage(str(tmp_path))
    run = create_run(db_session, model_name="mock", model_version="0.1", task="score", params={})
    for i in range(2):
        shard = create_shard(db_session, run.id, shard_index=i)
        shard.model_log_uri = storage.put(f"runs/RUN-1/SHD-{i}.model.log",
                                          f"2026-10-08T13:04:2{i}.000Z shard {i} says hi\n".encode(), "text/plain")
    db_session.flush()

    code, lines = cli(db_session, storage, ["run", "logs", run.hid, "--model", "--shard", "1"])

    assert code == 0 and len(lines) == 1 and lines[0].endswith("shard 1 says hi")


def test_an_unknown_shard_is_an_error_not_silence(db_session, logged_run, capsys):
    run, storage = logged_run
    code, _ = cli(db_session, storage, ["run", "logs", run.hid, "--shard", "9"])
    assert code == 2 and "has no shard 9 (it has 1)" in capsys.readouterr().err
