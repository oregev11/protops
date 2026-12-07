"""The lab-box and cloud tutorials repeat the commands of docs/setup.md (B.4, C.3) on purpose, so a reader need not
jump between pages. Two copies drift; this keeps the `protops ...` lines of the tutorials the same as setup.md's, so a
renamed flag or a changed scale-up in one place fails here instead of in a reader's terminal."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TUTORIALS = (ROOT / "docs" / "tutorials.md").read_text()
SETUP = (ROOT / "docs" / "setup.md").read_text()

# The commands both pages must spell the same way. The model argument is written differently on purpose (a `$MODEL` variable
# in setup.md, "the image line printed above" in the tutorial), so it is masked.
SHARED = ("protops runner start", "protops runners list", "protops run status", "protops run result", "protops run cancel",
          "protops images push", "protops run submit")


def _section(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end, text.index(start))]


def _commands(text: str) -> set[str]:
    """Each `protops ...` command in the bash blocks, on one line, without its `# comment`."""
    found = set()
    for block in re.finditer(r"```bash\n(.*?)```", text, re.S):
        for command in re.sub(r"\\\n\s*", " ", block.group(1)).splitlines():
            command = re.sub(r"\s+#\s.*$", "", command.strip())
            command = re.sub(r"--model (\"\$MODEL\"|<[^>]*>)", "--model IMAGE", command)
            # The tutorials score crambin with ESM-IF; setup.md checks with the mock model. So the model, the input files
            # and a structure (the mock model needs none; ESM-IF scores a sequence against one) are masked too.
            command = re.sub(r"(--model|--sequences) \S+", r"\1 X", command)
            command = re.sub(r" --structures \S+| --param chain=\S+", "", command)
            command = re.sub(r"^(protops images push) \S+", r"\1 IMAGE", command)
            command = re.sub(r"ssh:\S+@", "ssh:USER@", command)   # the example user differs between the pages
            command = re.sub(r"\s+", " ", command)
            if command.startswith(SHARED):
                found.add(command)
            if pushed := re.search(r"\$\((protops images push [^|)]+)", command):   # export MODEL=$(protops images push NAME | …)
                found.add(pushed.group(1).strip())
    return found


def test_the_lab_box_tutorial_uses_the_commands_of_setup_b():
    tutorial = _commands(_section(TUTORIALS, "### Tutorial 2", "### Tutorial 3"))
    setup = _commands(_section(SETUP, "## B. Lab box setup", "## C. Cloud setup"))
    assert tutorial, "Tutorial 2 quotes no protops commands"
    assert tutorial <= setup, f"in Tutorial 2 but not in setup.md part B: {sorted(tutorial - setup)}"


def test_the_cloud_tutorial_uses_the_commands_of_setup_c():
    tutorial = _commands(_section(TUTORIALS, "### Tutorial 3", "### Tutorial 4"))
    setup = _commands(_section(SETUP, "### C.2.1", "### C.3.1"))
    assert tutorial, "Tutorial 3 quotes no protops commands"
    assert tutorial <= setup, f"in Tutorial 3 but not in setup.md C.2.1-C.3: {sorted(tutorial - setup)}"
