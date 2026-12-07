"""A clear warning when the CLI runs on a Python other than the one this checkout pins.

`pipenv install --dev` builds its virtualenv from whichever `python` it finds first. In a shell where pyenv is not set up
(a script, an agent, CI) that is the system Python, and the failures that follow look unrelated. The pinned version is the
`python_version` in the Pipfile; a test keeps the two in step.

    python_warning((3, 12, 3))   # -> "protops expects Python 3.11 ..."
    python_warning((3, 11, 7))   # -> None
"""

PINNED = (3, 11)


def python_warning(version_info) -> str | None:
    """The warning text for a `sys.version_info`-like tuple, or None when it is the pinned Python."""
    if tuple(version_info[:2]) == PINNED:
        return None
    pinned = ".".join(map(str, PINNED))
    found = ".".join(map(str, version_info[:3]))
    return (
        f"protops expects Python {pinned} but is running on {found}. Is pyenv set up in this shell? "
        f"Fix: `pyenv local 3.11.7 && pipenv --rm && pipenv install --dev` (run it from the repo folder, in a new terminal)."
    )
