"""`LocalDockerProvider`: start the model as a sibling container on the leased GPUs.

A runner starts each shard's model **next to itself** through the host's Docker socket: the
same code on a laptop, a lab box and a cloud VM. One provider per shard, behind the usual
`ComputeProvider` Protocol, so `Compute` and its callers don't change.

    provider = LocalDockerProvider(container_name_for("RUN-7", "SHD-1"), devices=["0"], shard_id=str(shard.id),
                                   run_id=str(run.id), runner_id=str(runner.id))
    endpoint = Compute(provider).submit(JobSpec("protops-model-mock:abc123", "score", batch))
    provider.adopt()            # a takeover runner: the endpoint if the container is still running
    provider.teardown(endpoint)

Data goes over HTTP only, never host-path mounts. The endpoint is the container's name on the
runner's own network: `PROTOPS_MODEL_NETWORK`, else, for a runner in a container, the network it
is on (it looks itself up). For a runner started as a plain process it is a published port on
127.0.0.1.
"""

import codecs
import os
import socket
from collections.abc import Iterator, Sequence

from protops_compute.compute import ComputeError
from protops_compute.images import missing_image_message, pullable
from protops_model_harness.contract import contract_problem

MODEL_PORT = 8000


def container_name_for(run_hid: str, shard_hid: str) -> str:
    """The deterministic name of a shard's model container, so a takeover runner can find it.

    Example:
        >>> container_name_for("RUN-7", "SHD-1")
        'protops-model-RUN-7-SHD-1'
    """
    return f"protops-model-{run_hid}-{shard_hid}"


def _docker_client():
    import docker  # the Docker SDK; imported here so code that never starts containers doesn't need it

    return docker.from_env()


class LocalDockerProvider:
    """One shard's model container on this machine's Docker.

    `devices` are the GPUs the runner leased for the shard: `['0']` gives `--gpus device=0`,
    `['0', '1', '2', '3']` one container on four GPUs (`A100:4`), `[]` a CPU run with no GPU.
    `shard_id` (the shard's uuid) is written as the `protops.shard-id` label, and only a container
    carrying it is this shard's: handles restart after a DB is recreated, so a leftover
    `protops-model-RUN-7-SHD-1` from an older DB is replaced, never adopted. `network` defaults to
    `PROTOPS_MODEL_NETWORK`, else the runner's own (see the module docstring). `run_hid` /
    `shard_hid` / `runner_hid` become the readable `protops.run` / `protops.shard` / `protops.runner`
    labels (`RUN-7`, `SHD-1`, `RNR-5`, as on the runner containers), so
    `docker ps --filter label=protops.run=RUN-7` lists a run's runners and models together.
    `protops.runner` is the runner that *started* the container: labels can't change, so after a
    takeover the current owner is `run_shards.runner_id` in the DB, not this label. `client` is a
    Docker SDK client (tests pass a fake).

    Example:
        >>> LocalDockerProvider("protops-model-RUN-7-SHD-1").provision("protops-model-mock:abc123")   # CPU
        'http://127.0.0.1:49153'
    """

    def __init__(self, container_name: str, *, devices: Sequence[str] = (), shard_id: str | None = None,
                 network: str | None = None, client=None, run_hid: str | None = None, shard_hid: str | None = None,
                 runner_hid: str | None = None):
        self.container_name = container_name
        self.devices = list(devices)
        self.shard_id = shard_id
        self.run_hid, self.shard_hid, self.runner_hid = run_hid, shard_hid, runner_hid
        self.final_logs: list[str] = []  # what the container said before `teardown` removed it
        self._client = client
        self.network = network if network is not None else (os.environ.get("PROTOPS_MODEL_NETWORK")
                                                            or self._own_network())

    @property
    def client(self):
        if self._client is None:
            self._client = _docker_client()
        return self._client

    def provision(self, model_image: str) -> str:
        """Start `model_image` as this shard's container and return its endpoint. A running
        container of this name is adopted as it is; a stopped one is removed and started fresh.
        The image is pulled when it isn't on this machine yet."""
        endpoint = self.adopt()
        if endpoint is not None:
            return endpoint
        self._remove()
        self._ensure_image(model_image)
        container = self.client.containers.run(model_image, detach=True, **self._run_options(model_image))
        return self._endpoint(container)

    def adopt(self) -> str | None:
        """The endpoint of this shard's container if it is running (a takeover after the old
        runner died), else None.

        Example:
            >>> LocalDockerProvider(container_name_for("RUN-7", "SHD-1")).adopt()
            'http://protops-model-RUN-7-SHD-1:8000'
        """
        container = self._find()
        if container is None or container.status != "running":
            return None
        return self._endpoint(container)

    def status(self, endpoint: str) -> str:
        """`running`, `queued` (created, not started), `succeeded` (exited 0) or `failed` (gone, or exited ≠ 0)."""
        container = self._find()
        if container is None:
            return "failed"
        if container.status in ("running", "restarting"):
            return "running"
        if container.status == "created":
            return "queued"
        return "succeeded" if container.attrs.get("State", {}).get("ExitCode") == 0 else "failed"

    def teardown(self, endpoint: str) -> None:
        """Stop and remove this shard's container; nothing happens if it is already gone."""
        self._remove()

    def logs(self, follow: bool = False, timestamps: bool = False) -> Iterator[str]:
        """The container's stdout/stderr, line by line; `follow` keeps streaming until it stops,
        `timestamps` starts each line with Docker's RFC 3339 UTC time.

        Example:
            >>> next(LocalDockerProvider(container_name_for("RUN-7", "SHD-1")).logs())
            'INFO:     Uvicorn running on http://0.0.0.0:8000'
        """
        container = self._find()
        if container is None:
            return
        decode = codecs.getincrementaldecoder("utf-8")(errors="replace").decode  # a character may span two chunks
        buffer = ""
        for chunk in container.logs(stream=True, follow=follow, timestamps=timestamps):
            buffer += decode(chunk)
            *lines, buffer = buffer.split("\n")
            yield from lines
        if buffer:
            yield buffer

    def _run_options(self, model_image: str) -> dict:
        options = {
            "name": self.container_name,
            "labels": self._labels(),
        }
        if self.devices:
            from docker.types import DeviceRequest

            options["device_requests"] = [DeviceRequest(device_ids=self.devices, capabilities=[["gpu"]])]
        if self.network:
            options["network"] = self.network
        else:
            options["ports"] = {f"{MODEL_PORT}/tcp": ("127.0.0.1", None)}  # a free port on this machine only
        return options

    def _own_network(self) -> str | None:
        """The network of the container this runner runs in, so its models join it; None outside one."""
        if not os.path.exists("/.dockerenv"):
            return None
        try:
            me = self.client.containers.get(socket.gethostname())  # a container's hostname is its id
            return next(iter(me.attrs["NetworkSettings"]["Networks"]), None)
        except Exception:  # can't see itself: fall back to a published port
            return None

    def _labels(self) -> dict[str, str]:
        """`docker ps --filter label=protops.role=model` finds every model; run, shard and runner say
        whose it is, readably; `protops.shard-id` tells this shard's container from a stale one."""
        labels = {"protops.role": "model", "protops.run": self.run_hid, "protops.shard": self.shard_hid,
                  "protops.runner": self.runner_hid, "protops.shard-id": self.shard_id}
        return {key: value for key, value in labels.items() if value}

    def _endpoint(self, container) -> str:
        if self.network:
            return f"http://{self.container_name}:{MODEL_PORT}"
        container.reload()
        port = container.ports[f"{MODEL_PORT}/tcp"][0]["HostPort"]
        return f"http://127.0.0.1:{port}"

    def _ensure_image(self, model_image: str) -> None:
        """Pull the image if this machine doesn't have it; when nothing can provide it (a local-only
        image built elsewhere, or a tag its registry lacks), say how to ship it. An image whose `protops.contract` label is
        not a supported contract version is refused."""
        from docker.errors import APIError, ImageNotFound, NotFound

        try:
            image = self.client.images.get(model_image)
        except ImageNotFound:
            if not pullable(model_image):
                raise ComputeError(missing_image_message(model_image, socket.gethostname())) from None
            try:
                image = self.client.images.pull(model_image)
            except (NotFound, APIError):
                raise ComputeError(missing_image_message(model_image, socket.gethostname())) from None
        problem = contract_problem(getattr(image, "labels", None), model_image)   # an incompatible image: refuse before it starts
        if problem:
            raise ComputeError(problem)

    def _named(self):
        """The container with this shard's name, whoever started it."""
        from docker.errors import NotFound

        try:
            return self.client.containers.get(self.container_name)
        except NotFound:
            return None

    def _find(self):
        """This shard's own container: the name matches and, given a `shard_id`, so does its label."""
        container = self._named()
        # `protops.shard` held the uuid in older versions: a model started then is still adoptable (remove after 2.6b).
        mine = container is not None and container.labels.get("protops.shard-id",
                                                               container.labels.get("protops.shard")) == self.shard_id
        if container is None or (self.shard_id and not mine):
            return None
        return container

    def _remove(self) -> None:
        container = self._named()  # ours, or a stale one squatting on our name
        if container is not None:
            found = self._find()  # a fresh object per lookup (docker-py): compare ids, not identity
            if found is not None and found.id == container.id:  # ours: keep its last words (a model that died at startup)
                self.final_logs = container.logs(timestamps=True).decode(errors="replace").splitlines()
            container.remove(force=True)
