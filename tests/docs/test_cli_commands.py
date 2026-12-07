"""Every `protops <group> <command> …` written in the docs is a command and flags the CLI still has.

Looks at fenced code blocks and `inline code` in every tracked *.md. It only fails on a command or flag the parser does not know
("invalid choice", "unrecognized arguments"): a missing required argument is fine, docs often show half a command. Skipped:
`docs/PROJECT_SPEC.md` (describes planned and renamed commands), dated reports (`docs/test-reports/`), `plans/`, and any line using
`…`, `[optional]`, `<placeholder>`, `$(…)` or an arrow, which are notation and not something to type. Limit: a first word that is not a
command group is read as prose, so a removed group (`protops worker …`) is not caught;
argparse reports a missing required argument first, so a wrong flag on a half-written command is not caught either.
"""

import contextlib
import io
import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest

from protops_cli.main import build_parser

ROOT = Path(__file__).resolve().parents[2]
SKIP = ("docs/PROJECT_SPEC.md", "docs/test-reports/", "plans/")
NOTATION = re.compile(r"[…\[<]|\$\(|──|>>|\{")
FENCE = re.compile(r"```[a-z]*\n(.*?)```", re.S)
INLINE = re.compile(r"`([^`\n]+)`")
GROUPS = set(build_parser()._subparsers._group_actions[0].choices)


def markdown_files() -> list[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    out = subprocess.run(["git", "ls-files", "-z", "*.md"], cwd=ROOT, env=env, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return [f for f in out.stdout.split("\0") if f and not f.startswith(SKIP)]


def commands(text: str):
    """Candidate command lines: fenced lines (backslash continuations joined) and inline code."""
    for block in FENCE.findall(text):
        yield from (line.strip().lstrip("$ ") for line in block.replace("\\\n", " ").splitlines())
    yield from INLINE.findall(FENCE.sub("", text))


def problem(line: str) -> str | None:
    if not line.startswith("protops ") or NOTATION.search(line):
        return None
    line = re.split(r"\s#\s|\s&&\s|\s\|\s|;\s|\s>\s|\s2>", line)[0]
    try:
        argv = shlex.split(line)[1:]
    except ValueError:
        return None
    if not argv or argv[0] not in GROUPS:
        return None
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            build_parser().parse_args(argv)
    except SystemExit as exit:
        message = err.getvalue().strip().splitlines()[-1] if err.getvalue().strip() else ""
        if exit.code not in (0, None) and ("invalid choice" in message or "unrecognized arguments" in message):
            return message
    return None


def test_the_docs_only_show_commands_the_cli_has():
    found = [f"{name}: {line}\n    {why}" for name in markdown_files()
             for line in commands((ROOT / name).read_text()) if (why := problem(line))]
    assert not found, "commands in the docs the CLI does not accept:\n" + "\n".join(found)


@pytest.mark.parametrize("line", ["protops run cancel RUN-1", "protops runners stop RNR-5 --now", "protops run submit"])
def test_a_real_or_half_written_command_passes(line):
    assert problem(line) is None


@pytest.mark.parametrize("line", ["protops runner stop", "protops run cancel RUN-1 --nope"])
def test_a_removed_command_or_flag_is_caught(line):
    assert problem(line)
