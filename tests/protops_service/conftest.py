"""Helpers for the protops_service tests."""

from protops_db.models import RunInput


def item_of(session, row) -> str | None:
    """The model's item id (`run_inputs.item`) an output came out of, via its `input_item_id`."""
    return session.get(RunInput, row.input_item_id).item if row.input_item_id else None
