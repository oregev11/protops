"""`run status` output: elapsed/ETA derived on read."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from protops_service.views.status import format_status
from protops_db.run_timing import eta_seconds, format_duration
from protops_db.models import Run

NOW = datetime(2026, 9, 27, 12, 0, 0, tzinfo=timezone.utc)


def make_run(**fields) -> Run:
    defaults = dict(
        id=uuid.UUID(int=1), model_name="mock-score", model_version="0.1.0", task="score",
        status="running", processed_count=0, produced_count=0, total_expected=None,
        started_at=None, finished_at=None, error_summary=None, report_uri=None,
    )
    return Run(**{**defaults, **fields})


@pytest.mark.parametrize("seconds, text", [(0, "0s"), (59.9, "59s"), (372, "6m 12s"), (3725, "1h 02m 05s")])
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


def test_spec_example_elapsed_and_eta():
    # 42,300 / 100,000 produced after 6m 12s -> 8m 23s remaining at a linear rate
    run = make_run(
        started_at=NOW - timedelta(minutes=6, seconds=12),
        produced_count=42_300, processed_count=41_800, total_expected=100_000,
    )
    out = format_status(run, NOW)

    assert "42,300 / 100,000 produced" in out
    assert "orchestrator: 41,800 / 42,300 written  (500 behind)" in out
    assert "elapsed: 6m 12s" in out
    expected_eta = (100_000 - 42_300) / (42_300 / 372)
    assert eta_seconds(run, NOW) == pytest.approx(expected_eta)
    assert f"eta:     {format_duration(expected_eta)} remaining" in out


def test_eta_omitted_when_total_expected_is_null():
    run = make_run(started_at=NOW - timedelta(seconds=30), produced_count=10)
    out = format_status(run, NOW)
    assert "eta" not in out
    assert "10 produced" in out


def test_eta_omitted_before_anything_is_produced():
    run = make_run(started_at=NOW - timedelta(seconds=30), total_expected=10)
    assert eta_seconds(run, NOW) is None


def test_not_started_run():
    assert "elapsed: not started" in format_status(make_run(status="queued"), NOW)


def test_finished_run_elapsed_stops_at_finished_at_and_shows_error():
    run = make_run(
        status="failed", started_at=NOW - timedelta(hours=1), finished_at=NOW - timedelta(minutes=50),
        produced_count=5, total_expected=10, error_summary="container unreachable",
        report_uri="file:///reports/x.html",
    )
    out = format_status(run, NOW)
    assert "elapsed: 10m 00s" in out
    assert "eta" not in out
    assert "error:   container unreachable" in out
    assert "report:  file:///reports/x.html" in out


def test_shows_the_protops_commit_that_submitted_the_run():
    assert "code:    60a2b96f" in format_status(make_run(git_sha="60a2b96f"), NOW)
    assert "code:    unknown" in format_status(make_run(), NOW)  # runs from older versions


def test_shows_the_exact_image_once_it_is_pinned_but_not_before():
    ref = "123456789012.dkr.ecr.us-east-2.amazonaws.com/protops-model-mock-model@sha256:" + "a" * 64
    assert f"pinned:  {ref}" in format_status(make_run(model_image=ref, model_image_pinned=True), NOW)
    assert "pinned:" not in format_status(make_run(model_image=ref, model_image_pinned=False), NOW)


def test_shows_the_bleaching_recipe_and_skips_when_the_run_has_them():
    prep = {"recipe": [{"step": "drop_water"}], "notes": {}, "skipped": [{"input": "SEQ-9"}, {"input": "SEQ-10"}]}
    assert "bleaching: drop_water; 2 inputs skipped" in format_status(make_run(prep=prep), NOW)
    assert "bleaching" not in format_status(make_run(), NOW)  # runs from older versions


# --- gpu, shards and who runs them -------------------------


def _with_shard(status="running", runner=None) -> Run:
    from protops_db.models import RunShard

    run = make_run(gpu=None, n_shards=1, submitted_by="alice")
    run.hid = "RUN-7"
    run.shards = [RunShard(handle=7, hid="SHD-7", shard_index=0, status=status, runner=runner)]
    return run


def _runner(silent_s: float, status="running"):
    from protops_db.models import Runner

    return Runner(hid="RNR-5", status=status, heartbeat_at=NOW - timedelta(seconds=silent_s))


def test_a_run_without_shards_shows_no_workload_lines():
    assert "gpu:" not in format_status(make_run(), NOW)   # runs from before shards existed


@pytest.mark.parametrize("shard, line", [
    (_with_shard("queued"),
     "shard 0: SHD-7 queued — waiting for a runner — start it: protops runner start --run RUN-7 --shard 0"),
    (_with_shard(runner=_runner(2)), "shard 0: SHD-7 running — RNR-5 (alive)"),
    (_with_shard(runner=_runner(7380)),
     "shard 0: SHD-7 running — RNR-5 interrupted (no heartbeat for 2h 03m 00s) — "
     "resume: protops runner start --run RUN-7 --shard 0"),
    (_with_shard(runner=_runner(2, status="stopped")),
     "shard 0: SHD-7 running — RNR-5 stopped — resume: protops runner start --run RUN-7 --shard 0"),
    (_with_shard("succeeded", runner=_runner(9000, status="stopped")), "shard 0: SHD-7 succeeded — done by RNR-5"),
])
def test_status_says_who_works_on_each_shard_or_why_nobody_does(shard, line):
    out = format_status(shard, NOW)

    assert "gpu:     none (cpu) · 1 shard · submitted by alice" in out
    assert line in out.splitlines()


def test_status_shows_a_spot_wait_until_its_deadline_and_not_after():
    """A run waiting for spot capacity says so (and that the controller VM bills); nothing once the deadline is gone."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from protops_service.views import status

    now = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
    waiting = SimpleNamespace(hid="RUN-7", spot_wait_until=now + timedelta(hours=2))
    done = SimpleNamespace(hid="RUN-7", spot_wait_until=now - timedelta(minutes=1))

    line = status.spot_wait_line(waiting, now)

    assert "waiting for spot capacity until" in line and "controller VM" in line and "protops run cancel RUN-7" in line
    assert status.spot_wait_line(done, now) is None and status.spot_wait_line(SimpleNamespace(hid="x", spot_wait_until=None), now) is None


def test_the_source_repo_of_the_model_image_is_printed_next_to_the_commit():
    """`run status` prints where the image's commit can be fetched from."""
    record = {"git_sha": "37c0f909d73e3f1c", "dirty": False, "source": "https://github.com/alice/protops"}
    out = format_status(make_run(build_record=record), NOW)
    assert "image:   built from 37c0f909d73e" in out and "source:  https://github.com/alice/protops" in out
    assert "source:" not in format_status(make_run(build_record={"git_sha": "37c0f909d73e3f1c", "dirty": False}), NOW)
