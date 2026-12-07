"""A `;` inside a mermaid sequence diagram ends the statement and breaks the diagram when GitHub renders it (found earlier:
`C->>A: plain HTTP; localhost` failed to parse). A full compile needs Node and a browser (`npx @mermaid-js/mermaid-cli`), so this
cheap check keeps the one mistake that is easy to make out of the README and docs."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]


def test_no_sequence_diagram_line_contains_a_semicolon():
    bad = []
    for page in PAGES:
        for block in re.finditer(r"```mermaid\n(.*?)```", page.read_text(), re.S):
            if not block.group(1).lstrip().startswith("sequenceDiagram"):
                continue
            bad += [f"{page.name}: {line.strip()}" for line in block.group(1).splitlines() if ";" in line]
    assert not bad, "a ';' ends a mermaid statement; use ',' or 'and':\n" + "\n".join(bad)
