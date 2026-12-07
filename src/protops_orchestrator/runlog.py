"""One full log per run, kept in protops-storage.

`RunLog` is a `logging.Handler` that collects every record from protops' own
loggers (`protops_orchestrator.*`, `protops_compute.*`, …) while it's attached,
and `publish()` uploads them all to one fixed key, `runs/<RUN-n>/log.txt`, the
same way the live report is re-rendered to one key. The orchestrator publishes
it after every poll and on every terminal status, so `RUN.log_uri` always
points at the whole story so far — for succeeded, cancelled and failed runs.
A shard whose model never starts never polls: the runner publishes this log itself
(`protops_runner.runner._keep_runner_log`).

Example:
    >>> run_log = RunLog("RUN-7")
    >>> with run_log.attached():
    ...     logging.getLogger("protops_orchestrator.x").info("hello")
    >>> run_log.publish(storage)
    'file:///…/runs/RUN-7/log.txt'
"""

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from protops_storage import StorageBackend

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"  # asctime in UTC (see RunLog): it interleaves with model logs
_LEVEL_LOCK = threading.Lock()  # RunLogs attach from several threads at once (a runner's slots)


def log_key(run_hid: str) -> str:
    """The run log's storage key, named by the run's handle: `runs/RUN-7/log.txt`."""
    return f"runs/{run_hid}/log.txt"


class RunLog(logging.Handler):
    _saved_level: int = logging.WARNING  # the root level before the first RunLog attached

    def __init__(self, run_hid: str):
        super().__init__(logging.INFO)
        self.run_hid = run_hid
        self.key = log_key(run_hid)
        self.lines: list[str] = []
        self._published: tuple[int, str] | None = None   # (how many lines, their uri) as of the last upload
        self.thread: int | None = None  # set on attach: a runner drives shards in parallel threads
        formatter = logging.Formatter(FORMAT)
        formatter.converter = time.gmtime  # UTC, like Docker's log timestamps: `run logs` merges the two by time
        self.setFormatter(formatter)
        self.addFilter(lambda record: record.name.startswith("protops_"))
        self.addFilter(lambda record: self.thread is None or record.thread == self.thread)

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))

    @contextmanager
    def attached(self) -> Iterator["RunLog"]:
        """Collect protops records logged by this thread while inside the block, so shards driven
        in parallel threads keep separate logs. Safe to nest (attaches once)."""
        root = logging.getLogger()
        if self in root.handlers:
            yield self
            return
        self.thread = threading.get_ident()
        with _LEVEL_LOCK:
            if not any(isinstance(h, RunLog) for h in root.handlers):  # the first one in saves the level
                RunLog._saved_level = root.level
            root.addHandler(self)
            if root.getEffectiveLevel() > logging.INFO:  # INFO records must reach the handler
                root.setLevel(logging.INFO)
        try:
            yield self
        finally:
            with _LEVEL_LOCK:
                root.removeHandler(self)
                if not any(isinstance(h, RunLog) for h in root.handlers):  # the last one out restores it
                    root.setLevel(RunLog._saved_level)

    def publish(self, storage: StorageBackend) -> str:
        """Upload everything collected so far to the run's log key; returns its storage URI. Nothing new since the
        last upload (a poll that logged nothing) uploads nothing: over the API each upload is a network call
        carrying the whole log."""
        if self._published is not None and self._published[0] == len(self.lines):
            return self._published[1]
        uri = storage.put(self.key, ("\n".join(self.lines) + "\n").encode(), "text/plain")
        self._published = (len(self.lines), uri)
        return uri
