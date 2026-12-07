"""Mock adapter for driving the harness with no real model."""

import threading
import time

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import task


class ScoreLengthAdapter:
    """Scores each input by sequence length. `gate`, if set, holds the run
    after `hold_after` items so tests can observe a job mid-run."""

    def __init__(self, fail_after: int | None = None, hold_after: int | None = None):
        self.loaded = False
        self.fail_after = fail_after
        self.hold_after = hold_after
        self.gate = threading.Event()
        self.stopped = threading.Event()  # set once the run ends, normally or not

    def load(self) -> None:
        self.loaded = True

    @task("score")
    def score(self, items, params):
        try:
            for i, item in enumerate(items):
                if i == self.hold_after:
                    self.gate.wait(timeout=5)
                if i == self.fail_after:
                    raise RuntimeError("boom")
                yield SequenceRecord(
                    item_id=item.item_id,
                    sequence=item.sequence,
                    scores=[ScoreValue(metric="length", value=float(len(item.sequence)))],
                )
        finally:
            self.stopped.set()


class ScoreAndGenerateAdapter(ScoreLengthAdapter):
    """Two tasks on one loaded model, like ESM-IF: `score` (inherited) and `generate`."""

    def __init__(self):
        super().__init__()
        self.loads = 0

    def load(self) -> None:
        self.loads += 1
        super().load()

    @task("generate")
    def generate(self, items, params):
        for item in items:
            yield SequenceRecord(item_id=None, parent_id=item.item_id, sequence=item.sequence + "K")


def records(n: int) -> list[SequenceRecord]:
    return [SequenceRecord(item_id=f"s{i}", sequence="M" * (i + 1)) for i in range(n)]


def wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise TimeoutError("condition not met")
        time.sleep(0.01)
