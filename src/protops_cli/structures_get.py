"""`protops structures get`: download structure files from the hub, by id and/or by run.

    protops structures get STR-12 STR-13 --out dir/        by id
    protops structures get --run RUN-5 --out dir/          everything a run produced
    protops structures get STR-3 --run RUN-5 --out dir/    both (the union, each once)

Everything goes through the API (`GET /api/v1/structures`): no storage credentials. Files land as `dir/STR-n.pdb|cif`.
"""

from pathlib import Path
from typing import Callable

from protops_cli.remote import Remote


def get_structures(remote: Remote, ids: list[str], run: str | None, out: Path, overwrite: bool, say: Callable[[str], None]) -> int:
    """Download what `ids` and `run` name into `out`; returns the exit code (1 when any id is unknown or a file failed).

    An unknown id is reported by name and the rest still download. A file already in `out` is skipped unless `overwrite`."""
    reply = remote.get("/api/v1/structures", run=run, ids=",".join(ids) or None)
    rows, failed = reply["structures"], list(reply["missing"])
    for name in failed:
        say(f"{name}: no such structure")
    if not rows and not failed:
        say(f"{run}: no structures" if run else "nothing to download")
    out.mkdir(parents=True, exist_ok=True)
    for number, row in enumerate(rows, 1):
        target = out / f"{row['hid']}.{row['format']}"
        progress = f"[{number}/{len(rows)}] {target}"
        if target.exists() and not overwrite:
            say(f"{progress}  exists, skipped (--overwrite to replace)")
            continue
        try:
            target.write_bytes(remote.get_bytes(f"/api/v1/structures/{row['hid']}"))
        except (LookupError, RuntimeError) as exc:   # CliApiError is a RuntimeError; keep going with the others
            say(f"{progress}  FAILED: {exc}")
            failed.append(row["hid"])
        else:
            say(progress)
    if failed:
        say(f"{len(failed)} of {len(rows) + len(reply['missing'])} not downloaded: {', '.join(failed)}")
    return 1 if failed else 0
