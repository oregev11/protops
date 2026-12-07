"""Every relative link in a markdown file points to a file that exists, so a stranger never lands on a 404.

Absolute URLs, mailto links and bare anchors (#section) are not checked; links inside code are skipped.
One-liner: `pipenv run pytest tests/test_docs_links.py -q`. Also used by the one-time publish check (scripts/check_public_tree.py).
"""

import re
from pathlib import Path
from urllib.parse import unquote

from tests.test_repo_hygiene import ROOT, public_files

LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|!\[[^\]\n]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^(\s*)(```|~~~)")


def broken_links(tree: Path) -> list[str]:
    """`file:line: target` for every relative link in a markdown file whose target is not in the tree.

    Absolute URLs, mailto links and bare anchors (#section) are not checked; code blocks are skipped.
    """
    out = []
    for md in sorted(tree.rglob("*.md")):
        in_code = False
        for n, line in enumerate(md.read_text(errors="replace").splitlines(), 1):
            if FENCE.match(line):
                in_code = not in_code
            if in_code:
                continue
            for m in LINK.finditer(re.sub(r"`[^`\n]*`", "", line)):
                target = unquote((m.group(1) or m.group(2)).split("#")[0])
                if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("//"):
                    continue
                dest = (tree / target.lstrip("/")) if target.startswith("/") else (md.parent / target)
                if not dest.resolve().is_relative_to(tree.resolve()) or not dest.exists():
                    out.append(f"{md.relative_to(tree)}:{n}: broken link: {target}")
    return out


def test_every_relative_markdown_link_in_the_repo_resolves():
    """Checks the tracked markdown files of this checkout, as if it were the tree a stranger clones."""
    tree = ROOT
    found = [line for line in broken_links(tree) if line.split(":")[0] in set(public_files())]
    assert found == [], "broken links:\n" + "\n".join(found[:20])


def test_the_checker_finds_a_broken_link_and_spares_code_urls_and_anchors(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ok.md").write_text("fine\n")
    (tmp_path / "a.md").write_text("[ok](docs/ok.md) [anchor](#x) [url](https://example.org/x) `[code](nope.md)`\n```\n[fenced](nope.md)\n```\n[bad](docs/missing.md)\n")
    assert broken_links(tmp_path) == ["a.md:5: broken link: docs/missing.md"]
