"""Recipes: validation against the registry, and running one on an item."""

import pytest

from protops_core import SequenceRecord
from protops_prep import Prepared, Skipped, apply, get_step, step, step_names, validate, with_overrides

ESM_IF_STRUCTURE_STEPS = [
    {"step": "keep_chains", "chains": "protein"}, {"step": "first_altloc"},
    {"step": "drop_water"}, {"step": "drop_hetatm"},
]


def test_the_structure_steps_are_registered():
    assert {"keep_chains", "first_altloc", "drop_water", "drop_hetatm"} <= set(step_names())
    assert get_step("drop_hetatm").settings == {"keep": ()}


def test_a_recipe_runs_in_order_and_notes_each_change(mixed_pdb):
    result = apply(ESM_IF_STRUCTURE_STEPS, SequenceRecord(item_id="1", structure=mixed_pdb))

    assert isinstance(result, Prepared)
    assert result.notes == [
        "keep_chains: dropped chain C (DNA)",
        "first_altloc: dropped 1 alternate atom position",
        "drop_water: removed 3 HOH",
        "drop_hetatm: removed 1 HEM, 1 SO4",
    ]
    assert result.item.item_id == "1"  # everything but the cleaned part is kept


def test_a_rejecting_step_skips_the_item_and_keeps_the_earlier_notes(mixed_pdb):
    result = apply([{"step": "drop_water"}, {"step": "keep_chains", "chains": "B"}],
                   SequenceRecord(item_id="1", structure=mixed_pdb))

    assert isinstance(result, Skipped)
    assert (result.step, result.notes) == ("keep_chains", ["drop_water: removed 3 HOH"])
    assert "chain B not in the structure" in result.reason


def test_structure_steps_pass_over_a_sequence_only_item():
    item = SequenceRecord(item_id="1", sequence="MKT")
    assert apply(ESM_IF_STRUCTURE_STEPS, item) == Prepared(item, [])


@pytest.mark.parametrize("recipe, match", [
    ([{"step": "polish"}], "unknown bleaching step 'polish'"),
    ([{"step": "drop_water", "keep": ["HEM"]}], "step 'drop_water' has no setting keep; its settings: none"),
    ([{"chains": "A"}], "recipe entry 1 has no 'step'"),
])
def test_a_bad_recipe_fails_before_touching_any_input(recipe, match):
    with pytest.raises(ValueError, match=match):
        validate(recipe)


def test_a_step_needs_defaults_for_its_settings_and_a_unique_name():
    with pytest.raises(TypeError, match="every setting needs a default"):
        @step("needs_value", kind="sequence")
        def needs_value(text, alphabet): ...
    with pytest.raises(ValueError, match="already registered"):
        @step("drop_water", kind="structure")
        def again(text): ...


def test_overrides_change_settings_of_the_recipes_own_steps():
    recipe = [{"step": "keep_chains", "chains": "protein"}, {"step": "drop_hetatm"}]
    changed = with_overrides(recipe, {"keep_chains": {"chains": "B"}, "drop_hetatm": {"keep": ["HEM"]}})
    assert changed == [{"step": "keep_chains", "chains": "B"}, {"step": "drop_hetatm", "keep": ["HEM"]}]
    assert recipe[0]["chains"] == "protein"  # the model's recipe is untouched


def test_overrides_cannot_add_a_step_or_invent_a_setting():
    recipe = [{"step": "drop_water"}]
    with pytest.raises(ValueError, match=r"--prep keep_chains: not in the model's recipe \(drop_water\)"):
        with_overrides(recipe, {"keep_chains": {"chains": "B"}})
    with pytest.raises(ValueError, match="step 'drop_water' has no setting keep"):
        with_overrides(recipe, {"drop_water": {"keep": ["HOH"]}})
