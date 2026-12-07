"""The licence table covers every model folder, and the docs a stranger starts from exist and are linked."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_every_model_folder_has_a_row_in_the_licence_table():
    table = (ROOT / "docs/model-licences.md").read_text()
    missing = [m.name for m in (ROOT / "models").iterdir() if m.is_dir() and not m.name.startswith("_") and f"| `{m.name}` |" not in table]
    assert not missing, f"add {missing} to docs/model-licences.md (licence of its code and weights)"


def test_contributing_and_licences_are_linked_from_the_readme_and_their_local_links_resolve():
    assert "(CONTRIBUTING.md)" in (ROOT / "README.md").read_text() and "(docs/model-licences.md)" in (ROOT / "README.md").read_text()
    for name, base in (("CONTRIBUTING.md", ROOT), ("docs/model-licences.md", ROOT / "docs")):
        for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", (ROOT / name).read_text()):
            assert (base / target).exists(), f"{name} links to missing {target}"
