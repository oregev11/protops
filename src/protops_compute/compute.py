"""protops-compute job contract.

`submit` provisions, waits for `GET /health`, checks the contract version,
then `POST /run`s the batch. It tears the container down if any step after
provisioning fails. It is `start` (up to `/metadata`) then `send` (`POST /run`):
a caller that must see the model's `/metadata` before it builds the batch (the job
maker bleaches with the model's own recipe) calls
the two itself. The job id is the container's endpoint URL: that's what
`RUN.model_endpoint` persists, so a separate orchestrator process can
`poll_results`/`teardown` it knowing only the RUN row.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from protops_compute.client import ModelClient
from protops_compute.provider import ComputeProvider
from protops_core import SequenceBatch
from protops_model_harness.contract import CONTRACT_VERSION, ResultsPage

log = logging.getLogger(__name__)


class ComputeError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class JobSpec:
    """What to run: the model image, the run's task, and the input batch (with its params)."""

    model_image: str
    task: str  # a registered task the model must list on /metadata (protops_core.tasks)
    batch: SequenceBatch


@dataclass(frozen=True, slots=True)
class Started:
    """A model that is up and checked, not yet sent anything: where it answers, and its `/metadata`."""

    endpoint: str
    metadata: dict


class Compute:
    def __init__(
        self,
        provider: ComputeProvider,
        client_factory: Callable[[str], ModelClient] = ModelClient,
        health_timeout_s: float = 600.0,
        health_interval_s: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.provider = provider
        self.client_factory = client_factory
        self.health_timeout_s = health_timeout_s
        self.health_interval_s = health_interval_s
        self._sleep = sleep
        self._clock = clock

    def submit(self, job_spec: JobSpec) -> str:
        """Provision, wait for /health, check contract + task, POST /run. Returns the job id (the endpoint URL).

        Tears the container down and re-raises if anything after provisioning fails.

        Example:
            >>> Compute(EndpointProvider("http://localhost:8001")).submit(JobSpec("mock", "score", batch))
            'http://localhost:8001'
        """
        started = self.start(job_spec.model_image, job_spec.task)
        self.send(started.endpoint, job_spec.task, job_spec.batch)
        return started.endpoint

    def start(self, model_image: str, task: str) -> Started:
        """Provision, wait for /health, read /metadata and check its contract and `task`. Nothing is
        sent yet. Tears the container down and re-raises if anything after provisioning fails.

        Example:
            >>> Compute(EndpointProvider("http://localhost:8001")).start("mock", "score").metadata["prep"]
            [{'step': 'strip_gaps'}, …]
        """
        endpoint = self.provider.provision(model_image)
        try:
            client = self.client_factory(endpoint)
            self._wait_healthy(client)
            metadata = client.metadata()
            self._check_model(client.base_url, metadata, task)
        except Exception:
            self.teardown(endpoint)
            raise
        return Started(endpoint, metadata)

    def send(self, endpoint: str, task: str, batch: SequenceBatch) -> None:
        """`POST /run` the batch to a started model; tears it down and re-raises if that fails."""
        try:
            self.client_factory(endpoint).start_run(task, batch)
        except Exception:
            self.teardown(endpoint)
            raise

    def status(self, job_id: str) -> str:
        return self.provider.status(job_id)

    def poll_results(self, job_id: str, since: str) -> ResultsPage:
        """One `/results` page from cursor `since` (the caller keeps the cursor; compute stays stateless)."""
        return self.client_factory(job_id).results(since)

    def teardown(self, job_id: str) -> None:
        """Best-effort: the model container may already be gone."""
        try:
            self.provider.teardown(job_id)
        except Exception:
            log.warning("teardown of %s failed; ignoring", job_id, exc_info=True)

    def _wait_healthy(self, client: ModelClient) -> None:
        deadline = self._clock() + self.health_timeout_s
        while not client.is_healthy():
            if self._clock() >= deadline:
                raise ComputeError(f"{client.base_url} not healthy after {self.health_timeout_s:.0f}s")
            self._sleep(self.health_interval_s)

    @staticmethod
    def _check_model(base_url: str, meta: dict, task: str) -> None:
        if meta.get("contract_version") != CONTRACT_VERSION:
            raise ComputeError(
                f"{base_url} speaks contract {meta.get('contract_version')!r}, protops speaks {CONTRACT_VERSION}"
            )
        tasks = meta.get("tasks") or []
        if task not in tasks:
            raise ComputeError(
                f"{base_url} ({meta.get('name')}) doesn't do {task!r}; its tasks: {', '.join(tasks) or 'none'}"
            )
