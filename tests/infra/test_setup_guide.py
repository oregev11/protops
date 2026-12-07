"""docs/setup.md part C (cloud) stays true to the scripts and the CLI it quotes.

The part is written from the scripts, not from a run on AWS, so the cheapest honest check is that every script it
names exists and every `protops …` command in its bash blocks parses with the real CLI parser.
"""

import re
import shlex
from pathlib import Path

from protops_cli.main import build_parser

ROOT = Path(__file__).resolve().parents[2]
SETUP = (ROOT / "docs" / "setup.md").read_text()
PART_C = SETUP[SETUP.index("## C. Cloud setup"):SETUP.index("## Switching between")]


def part_c_commands() -> list[list[str]]:
    """argv (after `protops`) of each `protops` command in part C's bash blocks."""
    found = []
    for block in re.finditer(r"```bash\n(.*?)```", PART_C, re.S):
        for line in block.group(1).replace("\\\n", " \n").splitlines():
            for part in re.split(r"&&|;|\|", line):
                words = shlex.split(re.sub(r"\$\{?\w+\}?", "x", part), comments=True)
                if words[:1] == ["protops"]:
                    found.append(words[1:])
    return found


def test_every_script_part_c_names_exists_and_is_executable():
    names = set(re.findall(r"scripts/cloud/[\w.-]+\.sh", PART_C))
    assert {"scripts/cloud/apply.sh", "scripts/cloud/smoke.sh", "scripts/cloud/destroy.sh"} <= names
    for name in names:
        assert (ROOT / name).stat().st_mode & 0o111, f"{name} is not an executable script"


def test_every_protops_command_in_part_c_parses():
    commands = part_c_commands()
    assert commands, "part C quotes no protops commands"
    parser = build_parser()
    for argv in commands:
        parser.parse_args(argv)   # a renamed command or flag exits here, naming itself
