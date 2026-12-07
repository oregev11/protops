"""`protops models list / inspect`: local Docker only,
no protops-db involved — a smoke test before wiring an image into a run."""

import subprocess
import time
from collections.abc import Callable

from protops_compute import ModelClient
from protops_compute.image_registry import grouped, short_name   # noqa: F401  (`protops models list` and the API's list share them)

Runner = Callable[[list[str]], str]


def docker(args: list[str]) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def list_images(run: Runner = docker) -> list[str]:
    out = run(["images", "--filter", "reference=protops-model-*", "--format", "{{.Repository}}:{{.Tag}}"])
    return sorted(line for line in out.splitlines() if line and not line.endswith(":<none>"))


def resolve_image(name: str, images: list[str]) -> str:
    """The local image `name` means: a full image as listed, or a short name as `--model` takes it.

    Example:
        >>> images = ["protops-model-mock-model:abc123", "protops-model-mock-model:latest"]
        >>> resolve_image("mock-model", images), resolve_image("mock-model:abc123", images)
        ('protops-model-mock-model:latest', 'protops-model-mock-model:abc123')
    """
    short = name if ":" in name else f"{name}:latest"
    for candidate in (name, f"protops-model-{short}"):
        if candidate in images:
            return candidate
    raise LookupError(f"no local image '{name}'; `protops models list` shows the ones you have (build one: protops build <name>)")


def inspect_image(
    image: str,
    run: Runner = docker,
    client_factory: Callable[[str], ModelClient] = ModelClient,
    timeout_s: float = 60.0,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Start `image` on a free local port, wait for /health, return its /metadata, stop it."""
    try:
        container = run(["run", "-d", "--rm", "-p", "127.0.0.1::8000", image]).strip()
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"docker could not start {image}: {(exc.stderr or '').strip() or f'exit status {exc.returncode}'}") from exc
    try:
        port = run(["port", container, "8000"]).strip().splitlines()[0].rsplit(":", 1)[1]
        client = client_factory(f"http://127.0.0.1:{port}")
        waited = 0.0
        while not client.is_healthy():
            if waited >= timeout_s:
                raise TimeoutError(f"{image} not healthy after {timeout_s:.0f}s")
            sleep(0.5)
            waited += 0.5
        return client.metadata()
    finally:
        run(["stop", container])
