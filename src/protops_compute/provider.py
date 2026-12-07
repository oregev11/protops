"""Where a model container runs.

One small interface, per the project's design idiom. `EndpointProvider` is
the local-dev `--model-endpoint` path: the container is already running, so
provisioning just hands back its URL, and teardown leaves it alone (we
didn't start it). `LocalDockerProvider` (local_docker.py) starts the model itself.
"""

from typing import Protocol, runtime_checkable

from protops_compute.client import ModelClient


@runtime_checkable
class ComputeProvider(Protocol):
    def provision(self, model_image: str) -> str:
        """Start `model_image` somewhere; return the container's base URL."""
        ...

    def status(self, endpoint: str) -> str:
        """queued | running | succeeded | failed, as far as the provider knows."""
        ...

    def teardown(self, endpoint: str) -> None:
        """Stop the model container. May raise; callers treat it as best-effort."""
        ...


class EndpointProvider:
    """For a model endpoint that is already up and running, created outside protops
    (e.g. `docker compose up mock-model`, then passed via `--model-endpoint`), and
    used for the job as-is.

    protops didn't start this container, so it can't pick its image either:
    `provision` returns the given endpoint regardless of `model_image`, and
    `teardown` leaves the container running. `Compute.submit` still checks the
    container's contract version and task via /metadata before sending the batch.

    Example:
        >>> EndpointProvider("http://localhost:8001/").provision("any-image:tag")
        'http://localhost:8001'
    """

    def __init__(self, endpoint: str):
        self.endpoint = endpoint.rstrip("/")

    def provision(self, model_image: str) -> str:
        """Return the given endpoint; `model_image` is ignored (see the class docstring)."""
        return self.endpoint

    def adopt(self) -> str | None:
        """The endpoint if it still answers /health (a takeover by another runner), else None."""
        return self.endpoint if ModelClient(self.endpoint).is_healthy() else None

    def status(self, endpoint: str) -> str:
        return "running" if ModelClient(endpoint).is_healthy() else "failed"

    def teardown(self, endpoint: str) -> None:
        pass
