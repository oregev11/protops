"""Pure dataclass tests for protops-core's in-memory sequence shape.

No ORM, no DB — these are just value objects.
"""

from protops_core.sequence import ScoreValue, SequenceBatch, SequenceRecord


def test_sequence_record_defaults():
    record = SequenceRecord(item_id=None, sequence="MKT...")
    assert record.item_id is None
    assert record.sequence == "MKT..."
    assert record.structure is None
    assert record.structure_format is None
    assert record.scores == []
    assert record.status == "ok"
    assert record.error is None
    assert record.source is None
    assert record.organism is None
    assert record.annotations is None
    assert record.parent_id is None


def test_sequence_record_is_frozen():
    record = SequenceRecord(item_id=None, sequence="MKT...")
    try:
        record.sequence = "other"
    except AttributeError:
        pass
    else:
        raise AssertionError("SequenceRecord should be immutable")


def test_sequence_record_holds_scores():
    record = SequenceRecord(
        item_id="abc",
        sequence="MKT...",
        scores=[ScoreValue(metric="esm_pll", value=-12.3)],
    )
    assert record.scores == [ScoreValue(metric="esm_pll", value=-12.3)]


def test_sequence_batch_holds_items_and_params():
    items = [
        SequenceRecord(item_id=None, sequence="MKT..."),
        SequenceRecord(item_id=None, sequence="GHI..."),
    ]
    batch = SequenceBatch(items=items, params={"temperature": 0.5})
    assert batch.items == items
    assert batch.params == {"temperature": 0.5}


def test_sequence_batch_params_default_to_empty_dict():
    batch = SequenceBatch(items=[])
    assert batch.params == {}
