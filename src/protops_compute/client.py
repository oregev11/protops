"""HTTP client for a model container's 4-endpoint contract.

The platform side of `protops_model_harness`: same shapes, parsed back into
protops-core types. Used by protops-compute (health, metadata, run) and
protops-orchestrator (results).
"""

import dataclasses

import httpx

from protops_core import ScoreValue, SequenceBatch, SequenceRecord
from protops_model_harness.contract import ResultsPage

_RECORD_FIELDS = {f.name for f in dataclasses.fields(SequenceRecord)}


class ModelEndpointError(RuntimeError):
    """The container was unreachable or answered with an error status."""


class ModelRunFailedError(ModelEndpointError):
    """The container is fine, but the model's own task raised: retrying won't help.
    `model_error` is what the model said, e.g. `RuntimeError: CUDA out of memory`."""

    def __init__(self, message: str, model_error: str):
        super().__init__(message)
        self.model_error = model_error


RUN_FAILED_PREFIX = "model run failed: "  # protops_model_harness.app's 500 detail for a crashed task


def _detail(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", ""))
    except ValueError:
        return ""


def record_from_json(data: dict) -> SequenceRecord:
    fields = {k: v for k, v in data.items() if k in _RECORD_FIELDS}
    fields["scores"] = [ScoreValue(**s) for s in fields.get("scores") or []]
    return SequenceRecord(**fields)


class ModelClient:
    """Typed client for one model container's 4 endpoints. Transport errors and error
    statuses become `ModelEndpointError`; `is_healthy()` never raises.

    Example:
        >>> ModelClient("http://localhost:8001").metadata()["contract_version"]
        1
    """

    def __init__(self, base_url: str, http: httpx.Client | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._http = http or httpx.Client(timeout=timeout)

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = self._http.request(method, f"{self.base_url}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise ModelEndpointError(f"{method} {self.base_url}{path}: {exc}") from exc
        if response.is_error:
            message = f"{method} {self.base_url}{path} -> {response.status_code}: {response.text}"
            detail = _detail(response)
            if response.status_code == 500 and detail.startswith(RUN_FAILED_PREFIX):
                raise ModelRunFailedError(message, detail.removeprefix(RUN_FAILED_PREFIX))
            raise ModelEndpointError(message)
        return response

    def is_healthy(self) -> bool:
        try:
            self._request("GET", "/health")
        except ModelEndpointError:
            return False
        return True

    def metadata(self) -> dict:
        return self._request("GET", "/metadata").json()

    def start_run(self, task: str, batch: SequenceBatch) -> None:
        """`POST /run {task, items, params}` (contract v2): start `task` on `batch`."""
        self._request("POST", "/run", json={"task": task, **dataclasses.asdict(batch)})

    def results(self, since: str) -> ResultsPage:
        """`GET /results?since=<cursor>`, parsed into protops-core types. Asking for `since`
        acknowledges everything before it (the container frees those items).

        Example:
            >>> page = ModelClient("http://localhost:8001").results("0")
            >>> page.next_cursor, page.done
            ('3', True)
        """
        body = self._request("GET", "/results", params={"since": since}).json()
        return ResultsPage(
            items=[record_from_json(item) for item in body["items"]],
            next_cursor=body["next_cursor"],
            done=body["done"],
            produced_count=body["produced_count"],
            total_expected=body["total_expected"],
        )
