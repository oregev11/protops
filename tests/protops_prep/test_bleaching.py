"""bleach_items: items in, cleaned items and a record of what happened out."""

from protops_core import SequenceRecord
from protops_prep import bleach_items

RECIPE = [{"step": "strip_gaps"}, {"step": "reject_outside_alphabet", "alphabet": "ACDEFGHIKLMNPQRSTVWY"}]


def item(item_id, sequence):
    return SequenceRecord(item_id=item_id, sequence=sequence)


def test_clean_items_pass_and_are_counted():
    kept, prep = bleach_items([item("1", "MKT-AY")], ["SEQ-1"], RECIPE)
    assert [i.sequence for i in kept] == ["MKTAY"] and prep["sent"] == 1 and prep["skipped"] == []
    assert prep["recipe"] == RECIPE


def test_an_item_the_recipe_rejects_is_left_out_with_its_reason_and_label():
    kept, prep = bleach_items([item("1", "MKT"), item("2", "MKXT")], ["SEQ-1", "SEQ-2"], RECIPE)
    assert [i.item_id for i in kept] == ["1"] and prep["sent"] == 1
    assert prep["skipped"][0]["input"] == "SEQ-2" and prep["skipped"][0]["step"] == "reject_outside_alphabet"


def test_notes_are_kept_under_the_items_label():
    _, prep = bleach_items([item("1", "MK-T")], ["SEQ-9 + STR-3"], RECIPE)
    assert "SEQ-9 + STR-3" in prep["notes"]


def test_no_items_is_not_an_error():
    assert bleach_items([], [], RECIPE) == ([], {"recipe": RECIPE, "notes": {}, "skipped": [], "sent": 0})
