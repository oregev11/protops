"""Patience for a short outage of the server.

`ApiClient` retries for a few seconds and then raises `Unavailable`. A model that is mid-run must not be
failed for an API restart, so the runner wraps its port (and storage) in `Patient…`: an `Unavailable` waits and
tries the same call again, with a growing pause up to `max_pause_s`, until it works, `should_stop()` says the
runner is draining, or `max_wait_s` has passed in total (then the `Unavailable` is raised). Repeating a call
is safe: every `RunnerPort` call is idempotent, and a result page is compare-and-set on its cursor. Waiting
does not count as a model failure, because the model was never asked. The heartbeat is not patient: its loop
already tries again every few seconds, and a late answer must not delay the next beat.

    port = PatientPort(HttpRunnerPort(client), sleep=time.sleep, should_stop=runner.draining)
"""

import logging
import time
from collections.abc import Callable
from typing import Any, TypeVar

from protops_wire.errors import Unavailable

log = logging.getLogger(__name__)
T = TypeVar("T")
NOT_PATIENT = ("heartbeat", "ping")


def call_patiently(call: Callable[[], T], *, what: str, sleep: Callable[[float], None] = time.sleep,
                   clock: Callable[[], float] = time.monotonic, should_stop: Callable[[], bool] = lambda: False,
                   max_wait_s: float = 600.0, max_pause_s: float = 30.0) -> T:
    """`call()`, again after each `Unavailable` until it works, `should_stop()`, or `max_wait_s` is up."""
    started, pause = clock(), 1.0
    while True:
        try:
            return call()
        except Unavailable as exc:
            waited = clock() - started
            if should_stop() or waited + pause > max_wait_s:
                raise
            log.warning("%s: the server is unreachable (%s); trying again in %.0f s (waited %.0f s)",
                        what, exc, pause, waited)
            sleep(pause)
            pause = min(pause * 2, max_pause_s)


class PatientPort:
    """A `RunnerPort` that waits out an `Unavailable` instead of raising it (all calls but the heartbeat)."""

    def __init__(self, inner: Any, **patience):
        self._inner, self._patience = inner, patience

    def __getattr__(self, name: str):
        method = getattr(self._inner, name)
        if name in NOT_PATIENT or not callable(method):
            return method
        return lambda *args, **kwargs: call_patiently(lambda: method(*args, **kwargs), what=name, **self._patience)
