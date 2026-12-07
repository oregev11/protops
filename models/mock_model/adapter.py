"""The mock model (one model with two tasks): proves the
plumbing, no ML. It shows the contract-v2 shape of a real multi-task model like ESM-IF:
one adapter, `load()` once, one `@task` method per task.

- **score**: every input gets `length` and `hydrophobic_fraction`.
- **generate**: `num_per_input` point mutants per input, each linked back to it by
  `parent_id`. Deterministic for a given `seed`.

`delay_s` sleeps before each output in both tasks, so a run lasts long enough to watch
progress or cancel it. `fail_after` makes the task raise after that many outputs: an
"untested model" that crashes mid-run, for exercising logs and failure handling. Defaults are the `DEFAULT_*`
constants below; each can be
overridden per run with `--param`.
"""

import random
import time
from typing import Iterator

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import task

AMINO_ACIDS = "ACDEFGHIKLMNPQRSTVWY"
HYDROPHOBIC = set("AVILMFWC")

# Param defaults, used when a run doesn't pass `--param <name>=…`.
DEFAULT_NUM_PER_INPUT = 2  # generate: mutants per input sequence
DEFAULT_SEED = 0           # generate: same seed + same inputs -> same mutants
DEFAULT_DELAY_S = 0.0      # both: seconds to sleep before each output


def fail_after(outputs: Iterator[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
    """`outputs`, until `params["fail_after"]` of them have been yielded; then it raises.

    Example:
        >>> list(fail_after(iter([SequenceRecord("a", "M")] * 3), {"fail_after": 1}))
        Traceback (most recent call last):
        RuntimeError: mock model failure after 1 output(s) (--param fail_after=1)
    """
    limit = params.get("fail_after")
    for count, output in enumerate(outputs):
        if limit is not None and count >= int(limit):
            raise RuntimeError(f"mock model failure after {limit} output(s) (--param fail_after={limit})")
        yield output


def point_mutant(sequence: str, rng: random.Random) -> str:
    """`sequence` with one residue swapped for a different amino acid."""
    pos = rng.randrange(len(sequence))
    new = rng.choice(AMINO_ACIDS.replace(sequence[pos], ""))
    return sequence[:pos] + new + sequence[pos + 1 :]


class MockAdapter:
    """Scores inputs by `length` and `hydrophobic_fraction`, or generates point mutants of them.

    Example:
        >>> [s.metric for s in next(MockAdapter().score([SequenceRecord("a", "MK")], {})).scores]
        ['length', 'hydrophobic_fraction']
        >>> [r.parent_id for r in MockAdapter().generate([SequenceRecord("a", "MKT")], {"num_per_input": 2})]
        ['a', 'a']
    """

    def load(self) -> None:
        pass

    @task("score")
    def score(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """One record per input, keeping its `item_id`; an input without a sequence scores 0."""
        return fail_after(self._score(items, params), params)

    def _score(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        delay = float(params.get("delay_s", DEFAULT_DELAY_S))
        for item in items:
            time.sleep(delay)
            seq = item.sequence or ""
            yield SequenceRecord(
                item_id=item.item_id,
                scores=[
                    ScoreValue(metric="length", value=float(len(seq))),
                    ScoreValue(
                        metric="hydrophobic_fraction",
                        value=sum(c in HYDROPHOBIC for c in seq) / len(seq) if seq else 0.0,
                    ),
                ],
            )

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """`num_per_input` mutants per input. An empty input can't be mutated: it yields one
        `status="error"` item (the per-item error path) instead of failing the whole run."""
        return fail_after(self._generate(items, params), params)

    def _generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        n = int(params.get("num_per_input", DEFAULT_NUM_PER_INPUT))
        seed = params.get("seed", DEFAULT_SEED)
        delay = float(params.get("delay_s", DEFAULT_DELAY_S))
        for item in items:
            if not item.sequence:
                yield SequenceRecord(item_id=None, parent_id=item.item_id, status="error", error="empty sequence")
                continue
            rng = random.Random(f"{seed}:{item.item_id}:{item.sequence}")
            for _ in range(n):
                time.sleep(delay)
                yield SequenceRecord(item_id=None, parent_id=item.item_id, sequence=point_mutant(item.sequence, rng))
