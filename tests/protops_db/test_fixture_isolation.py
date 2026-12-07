"""Demonstrates db_session's per-test transaction-rollback isolation.

Two tests, run in sequence, each inserting a row and asserting the
table is otherwise empty. If db_session did not roll back between
tests, the second test would see the first test's leftover row and
fail with count == 1 instead of 0.
"""

import pytest

from protops_db.models import SequenceRow

pytestmark = pytest.mark.integration


def _sequence_count(session) -> int:
    return session.query(SequenceRow).count()


def test_first_test_writes_a_row(db_session):
    assert _sequence_count(db_session) == 0
    db_session.add(SequenceRow.new_reference("MKT..."))
    db_session.flush()
    assert _sequence_count(db_session) == 1


def test_second_test_does_not_see_first_tests_row(db_session):
    # Would fail with count == 1 (the row the previous test inserted)
    # if the fixture's per-test rollback weren't actually happening.
    assert _sequence_count(db_session) == 0
