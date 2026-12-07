"""Run/shard statuses live in protops_core; protops_db re-exports the same objects."""

from protops_core import statuses
from protops_db import models


def test_terminal_statuses_are_statuses_and_cancelling_is_not_terminal():
    assert set(statuses.TERMINAL_RUN_STATUSES) < set(statuses.RUN_STATUSES)
    assert "cancelling" in statuses.RUN_STATUSES and "cancelling" not in statuses.TERMINAL_RUN_STATUSES


def test_the_db_models_use_the_same_tuples():
    assert models.RUN_STATUSES is statuses.RUN_STATUSES
    assert models.TERMINAL_RUN_STATUSES is statuses.TERMINAL_RUN_STATUSES
