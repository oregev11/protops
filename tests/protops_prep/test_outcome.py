"""How a run's bleaching outcome reads in status, report and log."""

from protops_prep.outcome import detail_lines, merge, summary

PREP = {
    "recipe": [{"step": "drop_water"}, {"step": "reject_outside_alphabet"}],
    "notes": {"STR-31": ["drop_water: removed 3 HOH"]},
    "skipped": [{"input": "SEQ-9", "step": "reject_outside_alphabet", "reason": "X at position 6 …"}],
}


def test_summary_is_the_recipe_and_the_skip_count():
    assert summary(PREP) == "drop_water → reject_outside_alphabet; 1 input skipped"
    assert summary({**PREP, "skipped": []}) == "drop_water → reject_outside_alphabet"


def test_detail_lines_list_changes_then_skips():
    assert detail_lines(PREP) == [
        "STR-31: drop_water: removed 3 HOH",
        "SEQ-9 skipped by reject_outside_alphabet: X at position 6 …",
    ]


def test_merge_puts_the_runs_recipe_and_its_shards_notes_and_skips_together():
    run_prep = {"overrides": {}, "recipe": PREP["recipe"]}
    shards = [{"notes": PREP["notes"], "skipped": [], "sent": 2}, None,   # a shard not started yet
              {"notes": {}, "skipped": PREP["skipped"], "sent": 0}]

    assert merge(run_prep, shards) == {**PREP, "sent": 2}


def test_merge_is_none_until_a_shard_bleached_and_keeps_a_pre_pro_164_run_as_it_is():
    assert merge({"overrides": {}, "recipe": None}, [None, None]) is None
    assert merge(PREP, [None]) == PREP
