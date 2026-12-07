"""No personal data in tracked files (PRO-351): examples use `alice`, `/home/alice`, the documentation address range
203.0.113.0/24 and the account id 123456789012. The real clone URL (github.com/oregev11/protops) is allowed on purpose."""

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Personal data. The specific values (names, hosts, account ids, address ranges) are private, so they are NOT written in this
# public file: they come from the optional `.private-patterns` file (see load_private_patterns). Only the generic shape stays here,
# built from pieces so this file does not match itself.
# git ls-files prints repo-relative paths, so the self-exclusion below must be one too
# (comparing against the bare file name silently never matched).
THIS_FILE = str(Path(__file__).resolve().relative_to(ROOT))


def tracked_files() -> list[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}   # a pre-commit hook's GIT_DIR must not leak in
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, env=env, capture_output=True, text=True)
    if out.returncode != 0:
        import pytest   # lazy: scripts/check_public_tree.py imports this module and runs without pytest
        pytest.skip("not a git checkout")
    return [f for f in out.stdout.split("\0") if f and f not in SKIP]


def test_tracked_files_carry_no_personal_data():
    hits = []
    for name in tracked_files():
        try:
            text = (ROOT / name).read_text()
        except (UnicodeDecodeError, OSError):
            continue   # binary files (pdb is text; images and the like are not)
        hits += [f"{name}:{n}: {line.strip()[:80]}" for n, line in enumerate(text.splitlines(), 1) if FORBIDDEN.search(line)]
    assert not hits, "personal data in tracked files (use alice / 203.0.113.x / 123456789012):\n" + "\n".join(hits[:20])


# An AWS access key id is exactly `AKIA` + 16 more upper-case alphanumerics, standing on its own.
# The old pattern (`AKIA[0-9A-Z]{12}`, unanchored) also matched any protein sequence containing the
# residues A-K-I-A followed by twelve more, which research/ FASTA files do: 2JVD's wild type carries
# `...QISNAKIARINELAAKAKAG...`. Anchoring on non-alphanumeric boundaries and the real 16-char tail
# keeps the check while letting amino-acid strings through.
SECRET_SHAPES = re.compile(
    r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])"
    r"|BEGIN (RSA|OPENSSH|EC|PRIVATE)"
    r"|ghp_[A-Za-z0-9]{20}"
    r"|hf_[A-Za-z0-9]{30}"
)


def test_tracked_files_carry_no_secret_shaped_literals():
    hits = []
    for name in tracked_files():
        try:
            text = (ROOT / name).read_text()
        except (UnicodeDecodeError, OSError):
            continue
        if name == THIS_FILE:
            continue   # this file spells out the shapes it looks for, so it would flag itself
        hits += [f"{name}:{n}" for n, line in enumerate(text.splitlines(), 1) if SECRET_SHAPES.search(line)]
    assert not hits, "secret-shaped text in tracked files (config is env-var-only, docs/config-audit.md):\n" + "\n".join(hits[:20])


def test_license_is_mit_and_linked_from_the_readme():
    assert (ROOT / "LICENSE").read_text().startswith("MIT License")
    assert "(LICENSE)" in (ROOT / "README.md").read_text()


# Nothing public may point to a private thing (a ticket, a private document, the private repo, local notes): the
# pointer would lead nowhere. GENERIC rules are written here, built from pieces so this file does not match itself. Rules that name a
# private thing (its repo, its file names) are not written in this public file: they are read from `.private-patterns`, which exists
# only in the private repo and is absent here. Without it the generic rules still apply. One list, read by this test, by the CI job
# on every PR, and by the one-time publish script (scripts/publish.sh).
PRIVATE_PATTERNS_FILE = Path(os.environ.get("PROTOPS_PRIVATE_PATTERNS") or ROOT / ".private-patterns")


def load_private_patterns(path: Path = PRIVATE_PATTERNS_FILE) -> dict[str, list[str]]:
    """`{"references": [...], "personal": [...], "skip": [...]}` from the optional private-patterns file (empty lists if absent)."""
    found = {"references": [], "personal": [], "skip": []}
    if path.is_file():
        for line in path.read_text().splitlines():
            kind, _, regex = line.partition(": ")
            if kind in found and regex.strip():
                found[kind].append(regex.strip())
    return found


PRIVATE = load_private_patterns()
SKIP = set(PRIVATE["skip"])   # files the personal-data scan skips (instructions for the assistant that name the reviewer)
FORBIDDEN = re.compile("|".join(["@gm" + "ail"] + PRIVATE["personal"]), re.I)
GENERIC_REFERENCES = ["PRO" + r"-(\d+|x+)\b", r"\bJi" + r"ra\b"]
GENERIC_POINTER = re.compile("|".join(GENERIC_REFERENCES), re.I)
PRIVATE_REFERENCES = {"a ticket id": GENERIC_REFERENCES, "a private thing (from .private-patterns)": PRIVATE["references"]}
WIKILINK = re.compile(r"\[\[[a-z][\w-]*\]\]")     # a skill link; only in markdown (`[[source]]` is TOML, `[[e]]` is JS)
POINTER = re.compile("|".join(p for patterns in PRIVATE_REFERENCES.values() for p in patterns), re.I)
# a ticket id can also sit in a file name (`..._pro_355.py`, `PRO-6-report.md`)
PRIVATE_FILENAME = re.compile(r"(?<![a-z])pro[-_]\d+", re.I)
POINTER_ALLOWED = {
    "tests/test_repo_hygiene.py",          # spells the patterns above
    ".gitignore",                          # names the local-only folders it ignores
    "tests/docs/test_cli_commands.py",     # skips the design doc while it exists in the private repo
}


def public_files() -> list[str]:
    """Tracked files that go into the public repo: those `.gitattributes` does not mark `export-ignore`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    names = tracked_files()
    out = subprocess.run(["git", "check-attr", "--stdin", "-z", "export-ignore"], cwd=ROOT, env=env,
                         input="\0".join(names), capture_output=True, text=True, check=True)
    fields = out.stdout.split("\0")   # path, attribute, value, path, ...
    ignored = {fields[i] for i in range(0, len(fields) - 2, 3) if fields[i + 2] == "set"}
    return [n for n in names if n not in ignored]


def pointer_hits(texts: dict[str, str], pointer: re.Pattern = POINTER) -> list[str]:
    """`path:line: text` for every line that points to a private thing; `path: file name` for a ticket id in a name.

    `texts` maps a path to its content; `pointer` is the pattern to look for (the generic rules plus `.private-patterns`).
    """
    hits = [f"{name}: file name carries a ticket id" for name in texts if PRIVATE_FILENAME.search(name)]
    return hits + [f"{name}:{n}: {line.strip()[:80]}" for name, text in texts.items() if name not in POINTER_ALLOWED
                   for n, line in enumerate(text.splitlines(), 1)
                   if pointer.search(line) or (name.endswith(".md") and WIKILINK.search(line))]


def test_pointer_check_catches_the_generic_forms_and_spares_ordinary_text():
    caught = {"f.py": "# PRO" "-180 added this", "g.md": "tracked in Ji" "ra", "h.md": "the PRO" "-xxx ticket", "l.md": "[[to-" "tickets]]"}
    spared = {"n.py": "a run's GPU spec", "o.py": "spec = get_task(task)", "p.md": "TaskSpec", "q.py": "x[[0, 1], :]", "u.toml": "[[source]]",
              "x.md": "[`/research`](.claude/skills/research/SKILL.md)", "r.md": "residue PRO A 123", "s.py": "PRO = 'proline'",
              "t.md": "merged in PR #12 (a public PR is fine)"}
    assert len(pointer_hits(caught, GENERIC_POINTER)) == len(caught)
    assert pointer_hits(spared, GENERIC_POINTER) == []


def test_private_patterns_are_read_from_the_optional_file_and_missing_file_means_generic_rules_only(tmp_path):
    """The mechanism with stand-in patterns: no real private name is written in this public test."""
    patterns = tmp_path / "patterns"
    patterns.write_text("# a comment\n\nreferences: secret-repo\nreferences: \\bhidden/\npersonal: Alice Example\nnonsense line\n")
    loaded = load_private_patterns(patterns)
    assert loaded == {"references": ["secret-repo", r"\bhidden/"], "personal": ["Alice Example"], "skip": []}
    pointer = re.compile("|".join(loaded["references"]), re.I)
    assert pointer_hits({"a.md": "clone secret-repo", "b.md": "see hidden/notes"}, pointer) != []
    assert pointer_hits({"a.md": "an ordinary line"}, pointer) == []
    assert load_private_patterns(tmp_path / "missing") == {"references": [], "personal": [], "skip": []}


def test_the_public_guard_file_names_no_private_thing():
    """What the private patterns hide must not be spelled in this file (even in pieces): checked against the patterns, when present."""
    source = Path(__file__).read_text()
    for regex in PRIVATE["references"] + PRIVATE["personal"]:
        literal = re.sub(r"\\b|\\", "", regex)
        if len(literal) > 3 and not re.search(r"[()\[\]?*+|{}\s]", literal):   # names only, not phrases like "the spec"
            assert literal.lower() not in source.lower(), f"this public file spells a private pattern: {literal[:12]}..."


def test_pointer_check_catches_a_ticket_id_in_a_file_name():
    assert pointer_hits({"docs/PRO" "-6-report.md": "x", "alembic/versions/ab_from_pro" "_355.py": "x"}) != []
    assert pointer_hits({"src/protops_db/models.py": "x", "docs/protocol.md": "x"}) == []


def test_git_archive_ships_exactly_the_public_files():
    """The release export (`git archive`) and the guard must agree on what is public: one list, two readers."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    tree = subprocess.run(["git", "write-tree"], cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout.strip()
    archive = subprocess.run(f"git archive --worktree-attributes {tree} | tar -t", shell=True, cwd=ROOT, env=env,
                             capture_output=True, text=True, check=True).stdout.split("\n")
    shipped = {n for n in archive if n and not n.endswith("/")}
    public = set(public_files()) - SKIP    # tracked_files() skips these for the personal-data checks
    assert shipped == public, f"archive-only: {sorted(shipped - public)[:10]}  guard-only: {sorted(public - shipped)[:10]}"


def test_public_tree_does_not_point_to_private_files():
    texts = {}
    for name in public_files():
        try:
            texts[name] = (ROOT / name).read_text()
        except (UnicodeDecodeError, OSError):
            continue
    hits = pointer_hits(texts)
    assert not hits, ("public files point to something private (write the reason in place, or link a public doc):\n"
                      + "\n".join(hits[:20]))


def test_the_secret_shapes_catch_real_keys_and_not_protein_sequences():
    """The AWS branch must still fire on a key id, and must stay quiet on a FASTA line.

    Protein sequences are upper-case A-Z strings, so an unanchored `AKIA...` pattern matches
    them by accident -- `research/esm2_ddg/.../2JVD.fasta` is a real example from this repo.
    One-liner: `pipenv run pytest tests/test_repo_hygiene.py -q`.
    """
    caught = [
        "aws_access_key_id = AKIA" + "IOSFODNN7EXAMPLE",
        "-----BEGIN RSA PRIVATE KEY-----",
        "token: ghp_" + "a" * 20,
        "HF_TOKEN=hf_" + "b" * 30,
    ]
    for line in caught:
        assert SECRET_SHAPES.search(line), f"should have been flagged: {line[:40]}"

    allowed = [
        ">2JVD_wt",
        "QISNAKIARINELAAKAKAGVITEEEKAEQQKLRQEYLK",   # the sequence that used to fail the suite
        "MAKIAGGLYFQGSHHHHHH",
    ]
    for line in allowed:
        assert not SECRET_SHAPES.search(line), f"false positive on a protein sequence: {line}"
