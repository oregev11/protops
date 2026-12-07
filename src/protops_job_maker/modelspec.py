"""What a runner and `submit` both need to know about a model, with no database in sight.

`SubmitError`, the compute for a `--model-endpoint`, the fingerprint a pin is compared with, and the
model's effective bleaching recipe (its own plus the run's `--prep` overrides). Moved out of
`job_maker.py` unchanged so the runner-side `start.py` imports no DB code (K8).
"""

from protops_compute import Compute, EndpointProvider
from protops_model_harness.contract import DEFAULT_PREP
from protops_prep import validate as validate_recipe
from protops_prep import with_overrides


class SubmitError(ValueError):
    pass


def default_compute(model_endpoint: str | None) -> Compute:
    """Compute for an already-running container (`--model-endpoint`). An image run's model is
    started by its runner, on the GPUs it leased (`LocalDockerProvider`), which passes its own."""
    if model_endpoint is None:
        raise SubmitError("an image run's model is started by a runner (LocalDockerProvider on its leased GPUs), "
                          "which passes its own compute_factory")
    return Compute(EndpointProvider(model_endpoint))


FINGERPRINT = ("name", "version", "prep", "contract_version", "tasks")


def fingerprint(metadata: dict) -> dict:
    """What makes a model "the same model" for a `--model-endpoint` run: the fields of
    its `/metadata` a shard compares with the pin taken at submit.

    Example:
        >>> fingerprint({"name": "esm-if", "version": "1.2", "tasks": ["score"], "prep": [], "contract_version": 2})
        {'name': 'esm-if', 'version': '1.2', 'prep': [], 'contract_version': 2, 'tasks': ['score']}
    """
    return {field: metadata.get(field) for field in FINGERPRINT}


def effective_recipe(meta: dict, overrides: dict[str, dict]) -> list[dict]:
    """The model's recipe with this run's `--prep` setting changes; `SubmitError` if either is invalid."""
    recipe = list(meta.get("prep") or DEFAULT_PREP)
    try:
        validate_recipe(recipe)
    except ValueError as exc:
        raise SubmitError(f"{meta.get('name')}'s bleaching recipe is invalid: {exc}") from None
    try:
        return with_overrides(recipe, overrides)
    except ValueError as exc:
        raise SubmitError(str(exc)) from None
