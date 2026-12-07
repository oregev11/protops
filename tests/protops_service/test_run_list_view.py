"""`run list` says its times are UTC: the machine's clock and the list differed by the UTC offset with nothing saying why."""
from datetime import datetime, timezone

from protops_db.models import Run
from protops_service.views.runs import format_run_list


def test_the_run_list_labels_its_created_column_utc_and_prints_the_utc_time():
    run = Run(handle=3, status="succeeded", task="score", model_name="mock-model",
              created_at=datetime(2026, 10, 29, 9, 43, tzinfo=timezone.utc))
    lines = format_run_list([run]).splitlines()
    assert "created (UTC)" in lines[0]
    assert "2026-10-29 09:43" in lines[1]
