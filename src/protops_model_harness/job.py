"""`Job` — the one run a model container executes, and the paging of its results.

`app.py` creates one `Job` on `POST /run`:

- **`run()`** runs on a background thread. It iterates the run's task
  method (an adapter `@task` method) and appends each result to an
  in-memory list as soon as it's yielded.
- **`page(since, limit)`** is called by `GET /results`. It returns the
  results produced since `since`, up to `limit` of them. Both methods
  share a lock, so the orchestrator can poll while the model is still
  producing.

**Cursors.** The cursor is simply the item offset (0, 500, 1000, …),
passed around as a string because `run_shards.result_cursor` is a string column.
`next_cursor` is the offset to ask for next.

**Memory stays bounded.** The orchestrator only moves its cursor forward
after it has saved the previous page to the database. So a request for
`since=X` means "I have everything before X", and the job deletes those
items. The container holds only the not-yet-saved tail, even for a
100K-sequence run. Repeating the same cursor (e.g. after an
orchestrator restart) still works; asking for an older one raises
`ValueError` (400).

**`done`** is true only when the adapter finished **successfully** and
every item has been handed out. A failed run is never `done`.

**Failures.** Anything that stops the task method early is recorded in
`error` (and `failed` becomes true) instead of crashing the thread. That
covers an exception, even a `SystemExit`, or yielding something that
isn't a `SequenceRecord`. Items already produced still page out; once
they're all handed out, `app.py` turns `failed` into a 500.
"""

import logging
import threading
import time

from protops_core import SequenceRecord
from protops_model_harness.adapter import TaskMethod
from protops_model_harness.contract import ResultsPage
from protops_model_harness.device import describe_device

log = logging.getLogger(__name__)


class Job:
    def __init__(self, total_expected: int | None) -> None:
        self.total_expected = total_expected
        self.error: str | None = None
        self._items: list[SequenceRecord] = []  # items from offset `_acked` on
        self._acked = 0
        self._finished = False
        self._lock = threading.Lock()

    def run(self, method: TaskMethod, items: list[SequenceRecord], params: dict) -> None:
        started = time.monotonic()
        try:
            for item in method(items, params):
                if not isinstance(item, SequenceRecord):
                    raise TypeError(f"{method.__name__} yielded {type(item).__name__}, expected SequenceRecord")
                with self._lock:
                    self._items.append(item)
        except BaseException as exc:  # anything that stops the run early is a failure, never "done"
            log.exception("the model's %s task failed", getattr(method, "__name__", "?"))
            with self._lock:
                self.error = f"{type(exc).__name__}: {exc}"
        finally:
            with self._lock:
                self._finished = True
                produced = len(self._items)
            # the proof a GPU run used its GPU: the device, and the GPU memory this process allocated
            log.info("%s: %d items in %.1f s on %s", getattr(method, "__name__", "?"), produced, time.monotonic() - started, describe_device())

    @property
    def failed(self) -> bool:
        """The adapter stopped with an error (see `error`)."""
        with self._lock:
            return self.error is not None

    @property
    def buffered(self) -> int:
        """Items produced but not yet acknowledged — what the container is holding in memory."""
        with self._lock:
            return len(self._items)

    def page(self, since: int, limit: int) -> ResultsPage:
        """Items from offset `since`, freeing everything before it; `done`
        once finished successfully *and* fully paged out."""
        with self._lock:
            produced = self._acked + len(self._items)
            if not self._acked <= since <= produced:
                raise ValueError(f"cursor {since} out of range {self._acked}..{produced}")
            del self._items[: since - self._acked]
            self._acked = since
            items = self._items[:limit]
            succeeded = self._finished and self.error is None
        next_cursor = since + len(items)
        return ResultsPage(
            items=items,
            next_cursor=str(next_cursor),
            done=succeeded and next_cursor == produced,
            produced_count=produced,
            total_expected=self.total_expected,
        )
