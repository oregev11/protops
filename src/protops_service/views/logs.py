"""`protops run logs RUN-n`: the runner's log and each shard's
model log, read from storage and merged by time — so it works wherever the run ran, from anywhere,
with nothing but DB + storage config, even after the model's container and machine are gone.

    2026-10-08 13:04:22,656 [runner] INFO protops_runner.runner: RNR-1 claimed SHD-1 on device 0
    2026-10-08 13:04:23,010 [model SHD-1] Traceback (most recent call last):
    2026-10-08 13:04:23,010 [model SHD-1]   File "/app/models/…", line 42, in score

Both sources are UTC (`runlog.RunLog`, Docker's `--timestamps`). A line without a timestamp of
its own (a traceback's next line) keeps the previous line's, so it stays with it.
"""

import re
from datetime import datetime
from typing import NamedTuple

from protops_db.models import Run
from protops_storage import StorageBackend
from protops_storage.backend import StorageObjectNotFoundError

RUNNER = "runner"
_RUNNER_TIME = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) ?(.*)$")   # RunLog's asctime
_DOCKER_TIME = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z ?(.*)$")  # docker logs --timestamps


class LogLine(NamedTuple):
    time: datetime
    source: str       # "runner" or "model SHD-n"
    text: str

    def format(self) -> str:
        return f"{self.time:%Y-%m-%d %H:%M:%S},{self.time.microsecond // 1000:03d} [{self.source}] {self.text}"


def parse(text: str, source: str) -> list[LogLine]:
    """One source's lines, each with its time (inherited when it has none of its own).

    Example:
        >>> parse("2026-10-08T13:04:23.010000000Z Traceback (most recent call last):\\n  File x", "model SHD-1")[1].text
        '  File x'
    """
    out, last = [], datetime.min
    for raw in text.splitlines():
        if match := _RUNNER_TIME.match(raw):
            last = datetime.fromisoformat(f"{match[1]}.{match[2]}")
            raw = match[3]
        elif match := _DOCKER_TIME.match(raw):
            last = datetime.fromisoformat(f"{match[1]}.{(match[2] or '0')[:6].ljust(6, '0')}")
            raw = match[3]
        out.append(LogLine(last, source, raw))
    return out


def _read(storage: StorageBackend, uri: str | None) -> str:
    if uri is None:
        return ""
    try:
        return storage.get(uri).decode(errors="replace")
    except (StorageObjectNotFoundError, FileNotFoundError):
        return ""   # not written yet


def read_sources(storage: StorageBackend, run: Run, *, model: bool = True, runner: bool = True,
                 shard_index: int | None = None) -> dict[str, list[LogLine]]:
    """Each log of the run, by source: the runner's (`runs.log_uri`) and each shard's model
    (`run_shards.model_log_uri`). `model` / `runner` keep only that side; `shard_index` keeps only
    that shard's model log (the runner's log covers the whole run).

    Example:
        >>> list(read_sources(storage, run))
        ['runner', 'model SHD-1']
    """
    sources = [(RUNNER, run.log_uri)] if runner else []
    if model:
        sources += [(f"model {shard.hid}", shard.model_log_uri) for shard in run.shards
                    if shard_index is None or shard.shard_index == shard_index]
    return {source: parse(_read(storage, uri), source) for source, uri in sources}


def merge(lines: list[LogLine]) -> list[LogLine]:
    """By time; stable, so each source keeps its own order within one timestamp."""
    return sorted(lines, key=lambda line: line.time)


def run_log_lines(storage: StorageBackend, run: Run, *, model: bool = True, runner: bool = True,
                  shard_index: int | None = None) -> list[LogLine]:
    """Every line of the run's logs, merged by time (`read_sources`, then `merge`).

    Example:
        >>> [line.source for line in run_log_lines(storage, run)][:2]
        ['runner', 'model SHD-1']
    """
    sources = read_sources(storage, run, model=model, runner=runner, shard_index=shard_index)
    return merge([line for lines in sources.values() for line in lines])
