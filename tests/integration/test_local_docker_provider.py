"""LocalDockerProvider against real Docker: the mock model starts as a container of
the shard's name, answers /health, and is gone after teardown."""

import shutil
import subprocess
import time
import uuid

import pytest

from protops_compute import LocalDockerProvider, ModelClient, container_name_for

from .conftest import REPO

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("docker") is None, reason="needs Docker"),
]

IMAGE = "protops-model-mock-model:latest"  # what the compose `mock-model` service builds


@pytest.fixture(scope="module")
def mock_image() -> str:
    subprocess.run(["docker", "compose", "--profile", "models", "build", "mock-model"], cwd=REPO, check=True,
                   capture_output=True, text=True)
    return IMAGE


def test_the_mock_model_starts_as_the_shards_container_and_is_torn_down(mock_image):
    name = container_name_for(f"RUN-t{uuid.uuid4().hex[:6]}", "SHD-1")   # unique: never adopts a leftover
    provider = LocalDockerProvider(name, shard_id=str(uuid.uuid4()), network="")
    endpoint = provider.provision(mock_image)
    try:
        client, deadline = ModelClient(endpoint), time.monotonic() + 60
        while not client.is_healthy():
            assert time.monotonic() < deadline, f"{name} never became healthy: {list(provider.logs())[-5:]}"
            time.sleep(0.3)

        assert provider.adopt() == endpoint and provider.status(endpoint) == "running"
        assert client.metadata()["name"] == "mock-model"
    finally:
        provider.teardown(endpoint)

    assert provider.adopt() is None and provider.status(endpoint) == "failed"   # gone
