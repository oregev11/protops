"""K8: nothing a GPU machine runs may reach Postgres or a storage
backend directly. This scans the runner-side modules' imports and fails on a forbidden one that is
not in `KNOWN`. `KNOWN` was the list of violations while the epic was in progress; it is empty now. It stays so a
future exception has to be written down (and explained) here.
"""

import ast
from pathlib import Path

SRC = Path(__file__).parents[2] / "src"

# Runner-side code: runs on the GPU machine (the launchers' container description included).
RUNNER_SIDE = [
    "protops_runner", "protops_orchestrator", "protops_compute", "protops_wire",
    "protops_launchers/container.py", "protops_job_maker/start.py", "protops_storage/api.py",
]
FORBIDDEN = ("sqlalchemy", "protops_db", "protops_service", "protops_catalog", "boto3",
             "protops_storage.local", "protops_storage.s3")

# file (relative to src/) -> the forbidden modules it imports today. Empty now: the guard is absolute.
KNOWN: dict[str, set[str]] = {}


def runner_side_files() -> list[Path]:
    files: list[Path] = []
    for entry in RUNNER_SIDE:
        path = SRC / entry
        files += sorted(path.rglob("*.py")) if path.is_dir() else [path] if path.exists() else []
    return files


def forbidden_imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
        found |= {name for name in names if any(name == f or name.startswith(f + ".") for f in FORBIDDEN)}
    return found


def violations() -> dict[str, set[str]]:
    found = {str(p.relative_to(SRC)): forbidden_imports(p) for p in runner_side_files()}
    return {file: modules for file, modules in found.items() if modules}


def test_runner_side_code_imports_no_db_or_storage_backend_beyond_the_known_list():
    new = {f: m - KNOWN.get(f, set()) for f, m in violations().items() if m - KNOWN.get(f, set())}
    assert not new, f"runner-side code must not import the DB or a storage backend (K8): {new}"


def test_the_known_list_only_holds_violations_that_still_exist():
    now = violations()
    stale = {f: m - now.get(f, set()) for f, m in KNOWN.items() if m - now.get(f, set())}
    assert not stale, f"remove these from KNOWN, they are fixed: {stale}"
