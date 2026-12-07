"""Sequence bleaching steps: tidy, never change a residue silently."""

import pytest

from protops_core import SequenceRecord
from protops_prep import Prepared, Rejected, Skipped, apply
from protops_prep.sequence import max_length, reject_outside_alphabet, strip_gaps


@pytest.mark.parametrize("raw, clean, note", [
    ("mkt-ay\n*", "MKTAY", "removed 1 gap, 1 stop (*), 1 whitespace; uppercased"),
    ("MK--T.A", "MKTA", "removed 3 gaps"),
    ("mkt", "MKT", "uppercased"),
    ("MKTAY", "MKTAY", None),
])
def test_strip_gaps_only_removes_non_residues(raw, clean, note):
    assert strip_gaps(raw) == (clean, note)


def test_a_stop_inside_the_sequence_is_kept_for_the_alphabet_check_to_reject():
    assert strip_gaps("MK*TA") == ("MK*TA", None)


def test_reject_outside_alphabet_names_the_letter_and_position():
    with pytest.raises(Rejected, match=r"X at position 6 is not in the model's alphabet \(ACDEFGHIKLMNPQRSTVWY\)"):
        reject_outside_alphabet("MKTAYX")
    assert reject_outside_alphabet("MKTAYX", alphabet="ACDEFGHIKLMNPQRSTVWYX") == ("MKTAYX", None)


def test_max_length_skips_what_the_model_cannot_take():
    assert max_length("M" * 5, limit=5) == ("M" * 5, None)
    with pytest.raises(Rejected, match="6 residues is longer than the model's limit of 5"):
        max_length("M" * 6, limit=5)


def test_the_default_recipe_tidies_then_skips_an_unreadable_letter():
    recipe = [{"step": "strip_gaps"}, {"step": "reject_outside_alphabet"}]

    tidy = apply(recipe, SequenceRecord(item_id="1", sequence="mkt-ay"))
    unreadable = apply(recipe, SequenceRecord(item_id="2", sequence="mkt-ayx"))

    assert isinstance(tidy, Prepared) and tidy.item.sequence == "MKTAY"
    assert isinstance(unreadable, Skipped) and unreadable.step == "reject_outside_alphabet"
    assert unreadable.reason.startswith("X at position 6") and unreadable.notes == [
        "strip_gaps: removed 1 gap; uppercased"]
