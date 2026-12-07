"""Run timing derived on read: duration formatting, elapsed, linear ETA. No DB needed."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from protops_db.models import Run
from protops_db.run_timing import elapsed_seconds, eta_seconds, format_duration

NOW = datetime(2026, 9, 27, 12, 0, 0, tzinfo=timezone.utc)


def run_(**fields) -> Run:
    return Run(**{"id": uuid.UUID(int=1), "status": "running", "produced_count": 0, "total_expected": None,
                  "started_at": None, "finished_at": None, **fields})


@pytest.mark.parametrize("seconds, text", [(0, "0s"), (59.9, "59s"), (372, "6m 12s"), (3725, "1h 02m 05s")])
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


def test_spec_example_eta_is_linear():
    run = run_(started_at=NOW - timedelta(seconds=372), produced_count=42_300, total_expected=100_000)
    assert format_duration(eta_seconds(run, NOW)) == "8m 27s"


def test_elapsed_stops_at_finished_at_and_is_none_before_start():
    assert elapsed_seconds(run_(), NOW) is None
    done = run_(status="succeeded", started_at=NOW - timedelta(hours=1), finished_at=NOW - timedelta(minutes=50))
    assert elapsed_seconds(done, NOW) == 600


@pytest.mark.parametrize("fields", [
    dict(total_expected=None, produced_count=5),   # open-ended generation
    dict(total_expected=10, produced_count=0),     # no rate yet
    dict(total_expected=10, produced_count=5, status="succeeded"),
])
def test_no_eta_when_nothing_to_extrapolate(fields):
    assert eta_seconds(run_(started_at=NOW - timedelta(seconds=30), **fields), NOW) is None


def test_a_run_under_a_second_reads_less_than_one_second_not_zero():
    assert (format_duration(0.25), format_duration(0), format_duration(1), format_duration(59.9)) == ("<1s", "0s", "1s", "59s")
