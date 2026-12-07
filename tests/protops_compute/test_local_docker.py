"""LocalDockerProvider: the docker calls it makes, against a fake Docker
client. One integration test starts the real mock model (marked; needs Docker + its image)."""

import pytest
from docker.errors import ImageNotFound, NotFound
from docker.types import DeviceRequest

from protops_compute import ComputeError, LocalDockerProvider, container_name_for

NAME = container_name_for("RUN-7", "SHD-1")


class FakeContainer:
    def __init__(self, name, status="running", exit_code=0, port="49153", log=b"", labels=None):
        self.name, self.status, self.removed, self._log = name, status, False, log
        self.id = f"id-of-{name}"
        self.labels = labels or {}
        self.attrs = {"State": {"ExitCode": exit_code}}
        self.ports = {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": port}]}

    def reload(self):
        pass

    def remove(self, force=False):
        self.removed = force

    def logs(self, stream=False, follow=False, timestamps=False):
        if not stream:
            return self._log
        return iter([self._log[i:i + 7] for i in range(0, len(self._log), 7)])  # chunks split mid-line


class FakeDocker:
    """The two collections of the Docker SDK client the provider uses, recording what it does."""

    def __init__(self, containers=(), images=("protops-model-mock:1",)):
        self.existing = {c.name: c for c in containers}
        self.local_images, self.pulled, self.runs = set(images), [], []
        self.containers, self.images = self, self

    def get(self, name):  # containers.get and images.get
        if name in self.existing:
            return self.existing[name]
        if name in self.local_images:
            return name
        raise (NotFound if name.startswith("protops-model-RUN") else ImageNotFound)(name)

    def pull(self, image):
        self.pulled.append(image)

    def run(self, image, detach, **options):
        self.runs.append((image, options))
        container = FakeContainer(options["name"], labels=options["labels"])
        self.existing[options["name"]] = container
        return container


def test_a_gpu_shard_gets_its_device_and_a_local_port():
    docker = FakeDocker()

    endpoint = LocalDockerProvider(NAME, devices=["1"], network="", client=docker).provision("protops-model-mock:1")

    [(image, options)] = docker.runs
    assert endpoint == "http://127.0.0.1:49153" and image == "protops-model-mock:1"
    assert options["name"] == "protops-model-RUN-7-SHD-1" and options["labels"] == {"protops.role": "model"}
    assert options["device_requests"] == [DeviceRequest(device_ids=["1"], capabilities=[["gpu"]])]
    assert options["ports"] == {"8000/tcp": ("127.0.0.1", None)} and "volumes" not in options  # HTTP only


def test_a_cpu_shard_on_the_runners_network_gets_no_gpu_and_a_name_endpoint():
    docker = FakeDocker()

    endpoint = LocalDockerProvider(NAME, devices=[], network="protops_default", client=docker).provision(
        "protops-model-mock:1")

    [(_, options)] = docker.runs
    assert endpoint == "http://protops-model-RUN-7-SHD-1:8000"
    assert options["network"] == "protops_default" and "device_requests" not in options and "ports" not in options


def test_a_multi_gpu_shard_gets_all_its_gpus_in_one_container():
    docker = FakeDocker()

    LocalDockerProvider(NAME, devices=["0", "1", "2", "3"], network="", client=docker).provision("protops-model-mock:1")

    [(_, options)] = docker.runs
    assert options["device_requests"] == [DeviceRequest(device_ids=["0", "1", "2", "3"], capabilities=[["gpu"]])]


def test_the_container_says_whose_model_it_is_in_readable_ids():
    """`docker ps --filter label=protops.run=RUN-7` finds a run's models as well as its runners."""
    docker = FakeDocker()

    LocalDockerProvider(NAME, shard_id="s-1", run_hid="RUN-7", shard_hid="SHD-1", runner_hid="RNR-5", network="",
                        client=docker).provision("protops-model-mock:1")

    [(_, options)] = docker.runs
    assert options["labels"] == {"protops.role": "model", "protops.run": "RUN-7", "protops.shard": "SHD-1",
                                 "protops.runner": "RNR-5", "protops.shard-id": "s-1"}


def test_the_network_comes_from_the_env(monkeypatch):
    monkeypatch.setenv("PROTOPS_MODEL_NETWORK", "protops_default")
    assert LocalDockerProvider(NAME, client=FakeDocker()).network == "protops_default"


def test_a_local_only_image_this_machine_lacks_says_how_to_ship_it():
    """`protops-model-esm-if@sha256:…` was built on the laptop; no registry can provide it here."""
    with pytest.raises(ComputeError, match=r"isn't on .* and has no registry to come from: it was built on another "
                                           r"machine\. Ship it: protops images push protops-model-esm-if --to ssh:"):
        LocalDockerProvider(NAME, client=FakeDocker(images=())).provision("protops-model-esm-if@sha256:ab")


def test_an_image_its_registry_lacks_says_to_push_it():
    docker = FakeDocker(images=())
    docker.pull = lambda image: (_ for _ in ()).throw(NotFound("manifest unknown"))
    with pytest.raises(ComputeError, match="its registry doesn't have it: protops images push protops-model-esm2"):
        LocalDockerProvider(NAME, client=docker).provision("ghcr.io/x/protops-model-esm2:abc")


def test_a_missing_image_is_pulled_first():
    docker = FakeDocker(images=())
    LocalDockerProvider(NAME, client=docker).provision("ghcr.io/x/protops-model-esm2:abc")
    assert docker.pulled == ["ghcr.io/x/protops-model-esm2:abc"]


def test_a_running_container_of_that_name_is_adopted_not_restarted():
    running = FakeContainer(NAME, port="50000")
    docker = FakeDocker(containers=[running])
    provider = LocalDockerProvider(NAME, network="", client=docker)

    assert provider.adopt() == "http://127.0.0.1:50000"
    assert provider.provision("protops-model-mock:1") == "http://127.0.0.1:50000"
    assert docker.runs == [] and not running.removed


def test_a_stopped_container_of_that_name_is_replaced():
    stopped = FakeContainer(NAME, status="exited", exit_code=137)
    docker = FakeDocker(containers=[stopped])
    provider = LocalDockerProvider(NAME, network="", client=docker)

    assert provider.adopt() is None
    provider.provision("protops-model-mock:1")
    assert stopped.removed and len(docker.runs) == 1


def test_a_same_named_container_of_another_shard_is_replaced_not_adopted():
    """Handles restart after a DB is recreated: RUN-7/SHD-1 of an older DB must not be adopted."""
    stale = FakeContainer(NAME, labels={"protops.shard-id": "uuid-of-an-old-db"})
    docker = FakeDocker(containers=[stale])
    provider = LocalDockerProvider(NAME, shard_id="uuid-now", network="", client=docker)

    assert provider.adopt() is None
    provider.provision("protops-model-mock:1")

    [(_, options)] = docker.runs
    assert stale.removed and options["labels"] == {"protops.role": "model", "protops.shard-id": "uuid-now"}
    assert provider.adopt() == "http://127.0.0.1:49153"   # its own container now


def test_a_model_started_before_readable_labels_is_still_adopted():
    """In older versions `protops.shard` held the shard's uuid; such a running model is still this shard's."""
    running = FakeContainer(NAME, port="50000", labels={"protops.shard": "uuid-now"})
    provider = LocalDockerProvider(NAME, shard_id="uuid-now", network="", client=FakeDocker(containers=[running]))

    assert provider.adopt() == "http://127.0.0.1:50000"


@pytest.mark.parametrize("status, exit_code, expected", [
    ("running", 0, "running"), ("created", 0, "queued"), ("exited", 0, "succeeded"), ("exited", 1, "failed"),
])
def test_status_follows_the_container(status, exit_code, expected):
    docker = FakeDocker(containers=[FakeContainer(NAME, status=status, exit_code=exit_code)])
    assert LocalDockerProvider(NAME, client=docker).status("ignored") == expected


def test_teardown_removes_and_is_idempotent():
    container = FakeContainer(NAME)
    docker = FakeDocker(containers=[container])
    provider = LocalDockerProvider(NAME, client=docker)

    provider.teardown("http://x")
    del docker.existing[NAME]
    provider.teardown("http://x")   # already gone: no error

    assert container.removed
    assert provider.status("http://x") == "failed"


def test_logs_come_out_as_whole_lines():
    docker = FakeDocker(containers=[FakeContainer(NAME, log=b"Traceback (most recent call last):\n  boom\nCUDA OOM")])
    assert list(LocalDockerProvider(NAME, client=docker).logs()) == [
        "Traceback (most recent call last):", "  boom", "CUDA OOM"]
    assert list(LocalDockerProvider("protops-model-RUN-9-SHD-9", client=docker).logs()) == []


def test_a_character_split_across_log_chunks_survives():
    log = "123456µ ok ✓\n".encode()   # 7-byte chunks: the first ends inside µ, the second inside ✓
    assert log[:7].decode(errors="replace").endswith("\ufffd")
    docker = FakeDocker(containers=[FakeContainer(NAME, log=log)])
    assert list(LocalDockerProvider(NAME, client=docker).logs()) == ["123456µ ok ✓"]


def test_a_runner_in_a_container_starts_models_on_its_own_network(monkeypatch):
    import os
    import socket

    me = FakeContainer(socket.gethostname())
    me.attrs["NetworkSettings"] = {"Networks": {"protops-sprint_default": {}}}
    monkeypatch.delenv("PROTOPS_MODEL_NETWORK", raising=False)
    monkeypatch.setattr(os.path, "exists", lambda path: path == "/.dockerenv")

    assert LocalDockerProvider(NAME, client=FakeDocker(containers=[me])).network == "protops-sprint_default"
    monkeypatch.setattr(os.path, "exists", lambda path: False)   # a plain process: a published port instead
    assert LocalDockerProvider(NAME, client=FakeDocker(containers=[me])).network is None


def test_teardown_keeps_what_its_own_container_said():
    """A model that dies at startup is torn down by Compute.submit: its last words must survive it."""
    docker = FakeDocker(containers=[FakeContainer(NAME, log=b"ImportError: no module named torch\n")])
    provider = LocalDockerProvider(NAME, client=docker)

    provider.teardown("http://x")

    assert provider.final_logs == ["ImportError: no module named torch"]


def test_teardown_keeps_last_words_when_docker_returns_a_new_object_per_lookup():
    """docker-py builds a fresh Container on every `containers.get`; ownership is by id, not identity."""
    import copy

    class FreshDocker(FakeDocker):
        def get(self, name):
            found = super().get(name)
            return copy.copy(found) if isinstance(found, FakeContainer) else found

    provider = LocalDockerProvider(NAME, client=FreshDocker(containers=[FakeContainer(NAME, log=b"OOM killed\n")]))

    provider.teardown("http://x")

    assert provider.final_logs == ["OOM killed"]


def test_an_image_with_an_unsupported_contract_label_is_refused_before_it_starts():
    """`protops.contract` is the model contract the image implements; a runner supports exactly its own."""
    from protops_model_harness.contract import contract_problem

    assert contract_problem({"protops.contract": "2"}, "protops-model-x:latest") is None
    assert contract_problem({}, "protops-model-x:latest") is None   # built before the label: the /metadata check still applies
    assert "implements model contract 1, this protops supports 2" in contract_problem({"protops.contract": "1"}, "r.io/protops-model-x:abc")
    assert "scripts/build_model.sh x" in contract_problem({"protops.contract": "junk"}, "protops-model-x:latest")


def test_provision_refuses_an_image_of_another_contract_before_starting_any_container():
    """The runner refuses an incompatible model image with a clear message, and starts nothing."""
    from types import SimpleNamespace

    class LabelledDocker(FakeDocker):
        def get(self, name):
            return SimpleNamespace(labels={"protops.contract": "1"}) if name in self.local_images else super().get(name)

    docker = LabelledDocker()
    with pytest.raises(ComputeError, match="implements model contract 1, this protops supports 2"):
        LocalDockerProvider(NAME, devices=[], network="", client=docker).provision("protops-model-mock:1")
    assert docker.runs == []
