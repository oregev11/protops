"""The task registry: every job a model can be asked to do.

A task is a platform-level contract, defined once here, not per model:

- the **input shapes** it accepts (which mixes of sequences and structures a run may
  send);
- its **output kind** (what the model gives back), which decides how the
  orchestrator stores it;
- whether it gives **one output per input item** (so a run's total is known up front).

A model implements a task with one `@task("<name>")` method on its adapter
(`protops_model_harness.adapter`). Adding a task (e.g. `fold`, `embed`)
is one `register_task(...)` here, plus an orchestrator writer only if its output
kind is new. Models, the CLI and the endpoints don't change.

Dependency-light on purpose: model images import it too.

Example:
    >>> sorted(get_task("score").accepts)
    ['n_by_1', 'n_by_n', 'sequences', 'structures']
    >>> get_task("fold")
    Traceback (most recent call last):
    UnknownTaskError: unknown task 'fold'; registered: generate, score
"""

from dataclasses import dataclass
from typing import Literal

# The input shapes a run may send, as `protops_job_maker.inputs` names them.
InputShape = Literal["sequences", "structures", "n_by_n", "n_by_1", "none"]
INPUT_SHAPES: tuple[InputShape, ...] = ("sequences", "structures", "n_by_n", "n_by_1", "none")
SHAPE_LABELS: dict[InputShape, str] = {
    "sequences": "sequences only", "structures": "structures only", "n_by_n": "N × N pairs",
    "n_by_1": "N sequences × 1 structure", "none": "no inputs",
}

# What a task's outputs are; each kind has one orchestrator writer.
OutputKind = Literal["sequences", "scores"]


class UnknownTaskError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """One registered task: what it accepts and what it produces."""

    name: str
    description: str
    accepts: frozenset[InputShape]
    output: OutputKind
    one_output_per_item: bool  # True: the run's total is the input count (`total_expected`)


_REGISTRY: dict[str, TaskSpec] = {}


def register_task(spec: TaskSpec) -> TaskSpec:
    """Add a task to the registry; a name can be registered once."""
    if spec.name in _REGISTRY:
        raise ValueError(f"task {spec.name!r} is already registered")
    unknown = spec.accepts - set(INPUT_SHAPES)
    if unknown:
        raise ValueError(f"task {spec.name!r}: unknown input shapes {sorted(unknown)}")
    _REGISTRY[spec.name] = spec
    return spec


def get_task(name: str) -> TaskSpec:
    """The registered task `name`; raises `UnknownTaskError` naming the registered ones."""
    try:
        return _REGISTRY[name]
    except KeyError:
        raise UnknownTaskError(f"unknown task {name!r}; registered: {', '.join(task_names())}") from None


def task_names() -> list[str]:
    """Registered task names, sorted."""
    return sorted(_REGISTRY)


register_task(TaskSpec(
    name="generate",
    description="new sequences from the inputs (or from nothing); each output names its input in parent_id",
    accepts=frozenset(INPUT_SHAPES),
    output="sequences",
    one_output_per_item=False,
))
register_task(TaskSpec(
    name="score",
    description="metric values for each input item: a sequence, a structure, or the pair",
    accepts=frozenset({"sequences", "structures", "n_by_n", "n_by_1"}),
    output="scores",
    one_output_per_item=True,
))
