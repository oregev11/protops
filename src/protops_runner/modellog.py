"""A model container's stdout/stderr, kept in storage per shard.

Untested models fail in ways only their own output explains: a traceback, CUDA out of memory.
The runner follows its shard's model container and re-uploads what it said to one fixed key,
`runs/RUN-7/SHD-1.model.log` (`run_shards.model_log_uri`), every `FLUSH_S` and once more at the
end, so it outlives the container and the machine. `protops run logs` reads it back.

    pump = ModelLogPump(lambda: provider.logs(follow=True, timestamps=True), storage, model_log_key(run.hid, shard.hid))
    shard.model_log_uri = pump.start()      # an empty file at once, so readers find it
    ...                                     # the orchestrator loop
    pump.stop()                             # final upload
"""

import logging
import threading
from collections import deque
from collections.abc import Callable, Iterator

from protops_storage import StorageBackend

log = logging.getLogger(__name__)

FLUSH_S = 5.0
MAX_LINES = 20_000   # the tail a chatty model keeps; older lines are dropped from the stored log


def model_log_key(run_hid: str, shard_hid: str) -> str:
    """`runs/RUN-7/SHD-1.model.log`: next to the run log, named by readable ids."""
    return f"runs/{run_hid}/{shard_hid}.model.log"


class ModelLogPump:
    """Follows a model's output (an iterator of lines) on one thread and uploads it on another.

    Example:
        >>> pump = ModelLogPump(lambda: iter(["2026-10-08T10:00:00Z boom"]), storage, "runs/RUN-7/SHD-1.model.log")
        >>> pump.start(); pump.stop(); storage.get("runs/RUN-7/SHD-1.model.log")
        b'2026-10-08T10:00:00Z boom\\n'
    """

    def __init__(self, lines: Callable[[], Iterator[str]], storage: StorageBackend, key: str,
                 flush_s: float = FLUSH_S, max_lines: int = MAX_LINES):
        self._lines, self.storage, self.key, self.flush_s = lines, storage, key, flush_s
        self._buffer: deque[str] = deque(maxlen=max_lines)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.uri: str | None = None

    def start(self) -> str:
        """Begin following; returns the storage URI the log is kept at."""
        self.uri = self._upload()
        for target in (self._read, self._flush_loop):
            thread = threading.Thread(target=target, name=f"modellog-{self.key}", daemon=True)
            thread.start()
            self._threads.append(thread)
        return self.uri

    def stop(self) -> None:
        """Stop flushing and upload what was read. The reader ends by itself with the container."""
        self._stop.set()
        self._threads[0].join(timeout=2)  # a container just torn down: its stream ends in a moment
        self._upload()

    def _read(self) -> None:
        try:
            for line in self._lines():
                with self._lock:
                    self._buffer.append(line)
        except Exception:
            log.warning("model log %s: stream ended with an error", self.key, exc_info=True)

    def _flush_loop(self) -> None:
        while not self._stop.wait(self.flush_s):
            try:
                self._upload()
            except Exception:
                log.warning("model log %s: upload failed", self.key, exc_info=True)

    def _upload(self) -> str:
        with self._lock:
            text = "".join(f"{line}\n" for line in self._buffer)
        return self.storage.put(self.key, text.encode(), "text/plain")
