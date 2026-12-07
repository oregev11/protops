"""The model-container wire contract: the shapes that cross the HTTP
boundary between a model container and the platform.

Both sides import this one file, so the shapes are defined once rather
than mirrored:

- **the container side** — `app.py` serves these shapes;
- **the platform side** — protops-compute's `ModelClient` parses
  `/results` back into `ResultsPage`, and checks `CONTRACT_VERSION`
  against `/metadata` before sending a batch.

What's here:

- **`CONTRACT_VERSION`** — a plain integer. It's bumped only when the
  wire *shape* changes (a new endpoint, a changed field, changed paging
  rules), never for bug fixes. Adapters never see it. Version 2:
  one model, many tasks (`/metadata` lists `tasks`, `POST /run` names one).
- **`ModelInfo`** — what a model says about itself on `/metadata`: name,
  version, and its **bleaching recipe** (`prep`): the
  ordered cleaning steps protops runs on every input before sending it. Set
  once in the model's `main.py`. Its tasks aren't listed here: the harness
  reads them from the adapter's `@task` methods.
- **`RunRequest`** — the `POST /run` body: the task, the items, the params.
- **`ResultsPage`** — one `GET /results` response.

The items inside a page are protops-core `SequenceRecord`s, the same
type the rest of protops uses, not a separate dict format.
"""

from dataclasses import dataclass, field

from protops_core import STANDARD_AMINO_ACIDS, SequenceRecord

# Bumped only when the wire *shape* changes — never for harness bug
# fixes. Adapters never see it; `/metadata` adds it.
CONTRACT_VERSION = 2

# What a protops build supports: exactly its own version. Bump rule: the version is an integer and every bump
# is breaking (a "major"); there is no compatible minor. Widen this set only when a runner really serves two versions.
SUPPORTED_CONTRACTS = frozenset({CONTRACT_VERSION})
# The image label a build writes (scripts/build_model.sh) so a runner can refuse an incompatible image before starting it.
CONTRACT_LABEL = "protops.contract"


def contract_problem(labels: dict | None, image: str) -> str | None:
    """Why a runner must not start `image` given its labels, or None (supported, or an image from before the label).

    Example:
        >>> contract_problem({"protops.contract": "1"}, "protops-model-x:latest")
        'protops-model-x:latest implements model contract 1, this protops supports 2: rebuild the image from this checkout (scripts/build_model.sh x) or run the protops release that matches it'
    """
    declared = (labels or {}).get(CONTRACT_LABEL)
    if declared is None or (declared.isdigit() and int(declared) in SUPPORTED_CONTRACTS):
        return None
    supported = ", ".join(map(str, sorted(SUPPORTED_CONTRACTS)))
    name = image.split("/")[-1].split(":")[0].removeprefix("protops-model-")
    return (f"{image} implements model contract {declared}, this protops supports {supported}: rebuild the image from this checkout "
            f"(scripts/build_model.sh {name}) or run the protops release that matches it")


# What a model gets when it declares no recipe: tidy the sequence, and skip anything
# with a letter outside the 20 standard amino acids.
DEFAULT_PREP: tuple[dict, ...] = (
    {"step": "strip_gaps"},
    {"step": "reject_outside_alphabet", "alphabet": STANDARD_AMINO_ACIDS},
)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """What `/metadata` reports about the wrapped model; set in its `main.py`.

    `prep` is the model's bleaching recipe: an ordered list of
    `{"step": <registered step>, **settings}` (the steps live in protops_prep, on the
    platform side; the model only declares them). Omitted: `DEFAULT_PREP`.

    Example:
        >>> ModelInfo("esm-if", "v1", prep=[{"step": "drop_water"}, {"step": "strip_gaps"}]).prep[0]
        {'step': 'drop_water'}
    """

    name: str
    version: str
    prep: tuple[dict, ...] = DEFAULT_PREP

    def __post_init__(self) -> None:
        # Shape only: model images don't contain protops_prep, so the steps themselves are
        # checked against its registry on the platform (`protops models inspect`, submit).
        object.__setattr__(self, "prep", tuple(dict(entry) for entry in self.prep))
        for position, entry in enumerate(self.prep, start=1):
            if not isinstance(entry.get("step"), str):
                raise ValueError(f"prep entry {position} needs a 'step' name: {entry}")


@dataclass(slots=True)
class RunRequest:
    """`POST /run`: which task to run (one the model declares), on which items, with which params."""

    task: str
    items: list[SequenceRecord]
    params: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ResultsPage:
    """One `GET /results` response."""

    items: list[SequenceRecord]
    next_cursor: str            # pass as `since` next time; also acknowledges everything before it
    done: bool                  # adapter finished successfully AND every item handed out
    produced_count: int         # items the adapter has yielded so far (acknowledged or not)
    total_expected: int | None  # input count for `score`; None for `generate` (open-ended)
