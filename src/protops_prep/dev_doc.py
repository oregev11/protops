"""**Developer utility, never used at run time**: regenerates the docs that are built from
code, so they can't drift from it. Nothing in protops (CLI, job maker, harness, model images)
imports this module; you run it by hand, and its test catches when you forgot.

It renders the bleaching docs:

- **which steps exist**: the table in `src/protops_prep/README.md`, between
  `<!-- steps:start -->` and `<!-- steps:end -->`;
- **what each model does**: its recipe in `models/<name>/README.md`, between
  `<!-- recipe:start -->` and `<!-- recipe:end -->`, read from `INFO` in the model's
  `main.py` (and validated against the registry while rendering).

Both blocks are generated, never hand-edited; `tests/protops_prep/test_dev_doc.py` fails
when one is stale. Regenerate after adding a step or changing a model's recipe:

    PYTHONPATH=src:models pipenv run python -m protops_prep.dev_doc
"""

import importlib
from pathlib import Path

from protops_prep import get_step, step_names, validate

START = "<!-- steps:start -->"
END = "<!-- steps:end -->"
RECIPE_START = "<!-- recipe:start -->"
RECIPE_END = "<!-- recipe:end -->"
README = Path(__file__).resolve().parent / "README.md"
MODELS = Path(__file__).resolve().parents[2] / "models"


def _settings(settings: dict[str, object]) -> str:
    return ", ".join(f"`{name}={default!r}`" for name, default in settings.items()) or "—"


def render() -> str:
    """The generated block, markers included."""
    rows = [
        f"| `{s.name}` | {s.kind} | {s.summary.replace('|', chr(92) + '|')} | {_settings(s.settings)} |"
        for s in map(get_step, step_names())
    ]
    table = ["| Step | Works on | What it does | Settings (default) |", "|---|---|---|---|", *rows]
    return f"{START}\n" + "\n".join(table) + f"\n{END}"


def render_recipe(recipe: list[dict]) -> str:
    """One model's recipe as a numbered table, markers included; raises `ValueError` if it's invalid."""
    validate(list(recipe))
    rows = []
    for n, entry in enumerate(recipe, start=1):
        settings = {k: v for k, v in entry.items() if k != "step"}
        spec = get_step(entry["step"])
        shown = ", ".join(f"`{k}={v!r}`" for k, v in settings.items()) or "defaults"
        rows.append(f"| {n} | `{spec.name}` | {spec.kind} | {shown} | {spec.summary.replace('|', chr(92) + '|')} |")
    table = ["| # | Step | Works on | Settings | What it does |", "|---|---|---|---|---|", *rows]
    return f"{RECIPE_START}\n" + "\n".join(table) + f"\n{RECIPE_END}"


def model_recipe(model_dir: str) -> list[dict]:
    """The recipe declared in `models/<model_dir>/main.py` (`INFO.prep`), without starting the server."""
    return list(importlib.import_module(f"{model_dir}.main").INFO.prep)


def model_readmes() -> list[Path]:
    """Every model README with a recipe block."""
    return sorted(p for p in MODELS.glob("*/README.md") if RECIPE_START in p.read_text())


def _replace_block(path: Path, start: str, end: str, block: str) -> bool:
    text = path.read_text()
    head, rest = text.split(start, 1)
    _, tail = rest.split(end, 1)
    new = head + block + tail
    path.write_text(new)
    return new != text


def update_readme(path: Path = README) -> bool:
    """Rewrite the steps table in `path`; True if anything changed."""
    return _replace_block(path, START, END, render())


def update_model_readme(path: Path) -> bool:
    """Rewrite the recipe block in a model's README from its `main.py`; True if anything changed."""
    return _replace_block(path, RECIPE_START, RECIPE_END, render_recipe(model_recipe(path.parent.name)))


if __name__ == "__main__":
    print("protops_prep README steps table:", "updated" if update_readme() else "already up to date")
    for readme in model_readmes():
        print(f"{readme.parent.name} recipe:", "updated" if update_model_readme(readme) else "already up to date")
