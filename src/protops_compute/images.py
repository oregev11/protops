"""Image references: which repository, and can another machine pull it.

Shared by whoever pins, ships or starts an image: the job maker (pinning at submit), the
launchers (`protops images push`, the runner image) and `LocalDockerProvider` (pulling a model
on the runner's machine), so they agree on what "pullable" means and say the same thing when an
image can't be found.
"""

import re


def repository(image: str) -> str:
    """`image` without its tag or digest (a registry port is not a tag).

    Example:
        >>> repository("localhost:5000/protops-model-esm2:v1"), repository("protops@sha256:ab")
        ('localhost:5000/protops-model-esm2', 'protops')
    """
    image = image.split("@", 1)[0]
    repo, _, tag = image.rpartition(":")
    return image if not repo or "/" in tag else repo


def pullable(image: str) -> bool:
    """Whether another machine can pull `image`: its first path part names a registry
    (`ghcr.io/…`, `registry.lab:5000/…`, `localhost:5000/…`). `protops-model-esm-if:latest` can't.

    Example:
        >>> pullable("ghcr.io/x/protops:abc"), pullable("protops-model-mock-model:latest")
        (True, False)
    """
    first, sep, _ = repository(image).partition("/")
    return bool(sep) and ("." in first or ":" in first or first == "localhost")


def missing_image_message(image: str, where: str) -> str:
    """What to do when `where` can't get `image`: push it to a registry, or ship it over ssh.

    Example:
        >>> missing_image_message("protops-model-esm-if@sha256:ab", "lab-1")[:60]
        "protops-model-esm-if@sha256:ab isn't on lab-1 and has no regi"
    """
    name = repository(image)
    if pullable(image):
        return f"{image} isn't on {where} and its registry doesn't have it: protops images push {name.rsplit('/', 1)[-1]}"
    return (f"{image} isn't on {where} and has no registry to come from: it was built on another machine. "
            f"Ship it: protops images push {name} --to ssh:<{where}>, or push it to a registry and submit with that")


def expand_model_ref(ref: str, registry: str | None = None) -> str:
    """A short model name made into the image reference it stands for: `mock_model`,
    `mock-model:latest`, `mock-model:8190f80b3c1d`, `mock-model@sha256:ab…` become
    `<registry>/protops-model-mock-model` + the tag or digest (no tag = `latest`); without a `registry`, the local
    `protops-model-…` name. A local name as `protops models list` prints it (`protops-model-mock-model:latest`) is
    short too when there is a registry: a rented machine could never pull it as written. A full reference (it has a
    `/`, or is a local image id `sha256:…`) is returned as written.

    Example:
        >>> expand_model_ref("mock_model", "1.dkr.ecr.eu-west-1.amazonaws.com")
        '1.dkr.ecr.eu-west-1.amazonaws.com/protops-model-mock-model:latest'
        >>> expand_model_ref("mock-model@sha256:ab", None)
        'protops-model-mock-model@sha256:ab'
        >>> expand_model_ref("ghcr.io/x/y:1", "r"), expand_model_ref("protops-model-mock-model:latest", None)
        ('ghcr.io/x/y:1', 'protops-model-mock-model:latest')
        >>> expand_model_ref("protops-model-mock-model:latest", "r")
        'r/protops-model-mock-model:latest'
    """
    if "/" in ref or ref.startswith("sha256:") or (ref.startswith("protops-model-") and not registry):
        return ref
    ref = ref.removeprefix("protops-model-")
    name, _, digest = ref.partition("@")
    name, _, tag = name.partition(":")
    repo = f"protops-model-{name.replace('_', '-')}"
    if registry:
        repo = f"{registry.rstrip('/')}/{repo}"
    return f"{repo}@{digest}" if digest else f"{repo}:{tag or 'latest'}"


def ecr_region(registry: str | None) -> str | None:
    """The AWS region an ECR registry address (`<account>.dkr.ecr.<region>.amazonaws.com`) names; None for any other.

    Example:
        >>> ecr_region("123456789012.dkr.ecr.us-east-2.amazonaws.com/protops"), ecr_region("ghcr.io/you")
        ('us-east-2', None)
    """
    match = re.match(r"^\d+\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com", registry or "")
    return match[1] if match else None
