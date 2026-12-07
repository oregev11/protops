"""The README's generated steps table (protops_prep.dev_doc, a developer utility)."""

import pytest

from protops_prep import dev_doc, step_names


def test_render_has_a_row_per_registered_step():
    out = dev_doc.render()
    for name in step_names():
        assert f"| `{name}` |" in out


def test_readme_steps_table_is_up_to_date():
    """Fails after adding or changing a step until `python -m protops_prep.dev_doc` is rerun."""
    assert dev_doc.render() in dev_doc.README.read_text()


def test_every_model_readme_recipe_is_up_to_date_and_valid():
    """Fails after changing a model's recipe in its main.py until `python -m protops_prep.dev_doc` is rerun."""
    readmes = dev_doc.model_readmes()
    assert {p.parent.name for p in readmes} >= {"mock_model", "esm_if"}
    for readme in readmes:
        assert dev_doc.render_recipe(dev_doc.model_recipe(readme.parent.name)) in readme.read_text(), readme


def test_an_invalid_recipe_cannot_be_documented():
    with pytest.raises(ValueError, match="unknown bleaching step 'polish'"):
        dev_doc.render_recipe([{"step": "polish"}])
