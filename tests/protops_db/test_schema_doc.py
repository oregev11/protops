"""The generated "DB tables" section (protops_db.schema_doc)."""

from protops_db import schema_doc
from protops_db.models import Base


def test_render_lists_every_table_and_column():
    out = schema_doc.render()
    for table in Base.metadata.tables.values():
        assert f"### `{table.name}`" in out
        for col in table.columns:
            assert f"| `{col.name}` |" in out


def test_render_marks_keys_and_generated_columns():
    out = schema_doc.render()
    assert "| `id` | UUID | no | PK |" in out
    assert "FK → `runs.id`" in out
    assert r"generated: `'RUN-' \|\| handle`" in out


def test_update_readme_replaces_only_the_block(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(f"intro\n{schema_doc.START}\nold\n{schema_doc.END}\noutro\n")
    assert schema_doc.update_readme(readme) is True
    assert readme.read_text() == f"intro\n{schema_doc.render()}\noutro\n"
    assert schema_doc.update_readme(readme) is False


def test_readme_block_is_up_to_date():
    """Fails after a model change until `python -m protops_db.schema_doc` is rerun."""
    assert schema_doc.render() in schema_doc.README.read_text()
