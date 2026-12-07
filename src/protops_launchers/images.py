"""Getting images to where runners run.

A runner on the lab box (or a cloud node) must run exactly the code and model the run recorded.
Two images get there: the **runner image** (`protops`, what a launcher starts) and the run's
**model image** (`protops-model-<name>`). They travel one of two ways:

    protops images push runner                       → $PROTOPS_REGISTRY/protops:<git sha>       (registry)
    protops images push esm-if                       → $PROTOPS_REGISTRY/protops-model-esm-if:<git sha>
    protops images push esm-if --to ssh:alice@lab-1   → docker save … | ssh alice@lab-1 docker load  (no registry)

With a registry, a submit pins the model to its **registry digest**, which any machine can pull
(`protops_compute.images.pullable`), and launchers start the runner image of this commit
(`runner_image`: `$PROTOPS_REGISTRY/protops:<sha>`). Without one, images are local to the machine
that has them: ship them over ssh, and the run's pin must exist there too.
"""

import base64
import logging
import os
import shlex
import subprocess
from collections.abc import Callable

import docker
from botocore.exceptions import BotoCoreError, ClientError
from docker.errors import APIError, DockerException

from protops_compute.images import ecr_region, pullable, repository
from protops_config.version import code_version
from protops_launchers.base import LauncherError

log = logging.getLogger(__name__)
RUNNER_REPO = "protops"
LOCAL_RUNNER_IMAGE = "protops:latest"   # what `docker compose build` tags


def _docker_client():
    import docker

    return docker.from_env()


def local_image(name: str) -> str:
    """The local image `protops images push NAME` ships: `runner` → `protops:latest`, a model name →
    `protops-model-<name>:latest` (`_` → `-`), a full image reference as it is.

    Example:
        >>> local_image("runner"), local_image("esm_if"), local_image("ghcr.io/x/y:1")
        ('protops:latest', 'protops-model-esm-if:latest', 'ghcr.io/x/y:1')
    """
    if name == "runner":
        return LOCAL_RUNNER_IMAGE
    if ":" in name or "/" in name:
        return name
    return f"protops-model-{name.replace('_', '-')}:latest"


def commit_tag(version: str | None = None) -> str:
    """The tag images are pushed under: this checkout's commit, 12 characters. A checkout with
    uncommitted changes is refused: a pushed tag must name code anyone can check out.

    Example:
        >>> commit_tag("60a2b96f41c3e0d8a1b2")
        '60a2b96f41c3'
    """
    version = version if version is not None else code_version()
    if not version:
        raise LauncherError("can't tell this checkout's commit: images are tagged by it")
    if version.endswith("-dirty"):
        raise LauncherError("this checkout has uncommitted changes: commit them first, so the pushed tag names "
                            "code anyone can check out")
    return version[:12]


def runner_image(env: dict = os.environ, version: Callable[[], str | None] = code_version) -> str:
    """The runner image a launcher starts: `PROTOPS_IMAGE` if set; else, with a registry
    (`PROTOPS_REGISTRY`) and a clean checkout, this commit's pushed image; else `protops:latest`.

    Example:
        >>> runner_image({"PROTOPS_REGISTRY": "ghcr.io/x"}, version=lambda: "60a2b96f41c3e0d8")
        'ghcr.io/x/protops:60a2b96f41c3'
    """
    if env.get("PROTOPS_IMAGE"):
        return env["PROTOPS_IMAGE"]
    sha = version()
    if env.get("PROTOPS_REGISTRY") and sha and not sha.endswith("-dirty"):
        return f"{env['PROTOPS_REGISTRY'].rstrip('/')}/{RUNNER_REPO}:{sha[:12]}"
    return LOCAL_RUNNER_IMAGE


def push(name: str, to: str | None = None, *, env: dict = os.environ, client=None,
         version: str | None = None, run: Callable = subprocess.run, say: Callable[[str], None] = lambda line: None,
         repo_check: Callable[[str, str], None] | None = None) -> str:
    """Ship image `name` (`runner`, a model name, or an image) to a registry or over ssh; returns
    what a run or launcher should use: the pushed image by digest (`ghcr.io/x/protops-model-esm-if@sha256:…`),
    or `ssh:<target> <image>` for the ssh fallback.

    `to` is a registry (`ghcr.io/you`, default `PROTOPS_REGISTRY`) or `ssh:user@host`. An ECR registry is logged in
    to with your AWS credentials (`ecr_login`); any other registry is `docker login`'s business. An ECR
    repository that is missing is reported before anything is uploaded (`check_ecr_repository`), and `say` gets
    one line per layer as it lands, so a long push shows it is moving.

    Example:
        >>> push("esm-if", env={"PROTOPS_REGISTRY": "ghcr.io/x"})
        'ghcr.io/x/protops-model-esm-if@sha256:5b0c…'
    """
    image = local_image(name)
    destination = to or env.get("PROTOPS_REGISTRY")
    if not destination:
        raise LauncherError("where to? --to REGISTRY (or PROTOPS_REGISTRY, e.g. ghcr.io/you) or --to ssh:user@host")
    if destination.startswith("ssh:"):
        return _push_over_ssh(image, destination[4:], env, run)
    client = client or _docker_client()
    ecr_login(destination, client)
    repo = repository(image).rsplit("/", 1)[-1]
    (repo_check or check_ecr_repository)(destination, repo)
    return _push_to_registry(image, destination.rstrip("/"), client, commit_tag(version),
                             also_latest=repo.startswith("protops-model-"), say=say)


def check_ecr_repository(registry: str, repo: str, client_for: Callable[[str], object] | None = None) -> None:
    """Fail now, not after minutes of upload, when `repo` has no repository in an ECR `registry` (ECR never creates one on
    push; terraform does: `protops up --aws`). Any other registry, or an answer we can't get (no boto3, no credentials, no
    permission), is let through: the push itself then says what is wrong.

    Example:
        >>> check_ecr_repository("123456789012.dkr.ecr.us-east-2.amazonaws.com", "protops-model-esm-if")   # there: silent
    """
    host = registry.split("/")[0]
    region = ecr_region(host)
    if not region:
        return
    try:
        import boto3

        client = client_for(region) if client_for else boto3.client("ecr", region_name=region)
        client.describe_images(repositoryName=repo, registryId=host.split(".")[0], maxResults=1)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "RepositoryNotFoundException":
            raise LauncherError(f"{repo} has no repository in {host}: run `protops up --aws` again (it creates one repository "
                                "per model in models/; docs/setup.md C.2.1), then push again") from None
        log.warning("could not check for the %s repository (%s); pushing anyway", repo, exc)
    except (ImportError, BotoCoreError) as exc:
        log.warning("could not check for the %s repository (%s); pushing anyway", repo, exc)


def ecr_login(registry: str, client, token: Callable[[str], str] | None = None) -> bool:
    """Log `client` in to an ECR registry with the caller's AWS credentials (the 12-hour password `aws ecr
    get-login-password` would give), so a push needs no `docker login` step. False when the registry is not ECR or no
    AWS credentials are at hand: the push then goes ahead with whatever `docker login` stored.

    Example:
        >>> ecr_login("123456789012.dkr.ecr.us-east-2.amazonaws.com", client)
        True
    """
    region = ecr_region(registry)
    if not region:
        return False
    try:
        user, _, password = base64.b64decode((token or _ecr_token)(region)).decode().partition(":")
        client.login(username=user, password=password, registry=registry.split("/")[0])
    except (ImportError, ValueError, KeyError, IndexError, BotoCoreError, ClientError, APIError) as exc:   # no boto3, no credentials, no network, a refusal
        log.warning("could not log in to %s with your AWS credentials (%s); using the docker login you have", registry, exc)
        return False
    return True


def ecr_login_for(image: str) -> bool:
    """`ecr_login` for the registry an image reference names (`<registry>/name:tag`), before pulling it; False for a local
    name, a registry that is not ECR, or no Docker to log in with (the pull then says what it needs).

    Example:
        >>> ecr_login_for("123456789012.dkr.ecr.us-east-2.amazonaws.com/protops-model-mock-model:latest")
        True
    """
    if "/" not in image:
        return False
    try:
        client = docker.from_env()
    except DockerException:
        return False
    return ecr_login(image.split("/")[0], client)


def _ecr_token(region: str) -> str:
    import boto3

    return boto3.client("ecr", region_name=region).get_authorization_token()["authorizationData"][0]["authorizationToken"]


def _push_to_registry(image: str, registry: str, client, tag: str, also_latest: bool = False,
                      say: Callable[[str], None] = lambda line: None) -> str:
    """Push `image` as `<registry>/<name>:<tag>`; a model image also moves `:latest` to it, so
    `--model <name>` finds the newest push. The runner image is only ever used by its commit tag. `say` gets a line per
    layer of the first push; moving `:latest` is one more line (its layers are all there already). A tag whose push stream
    ends without the registry's digest line is an error, not a success."""
    from docker.errors import ImageNotFound

    try:
        found = client.images.get(image)
    except ImageNotFound:
        raise LauncherError(f"no image {image} here: build it first (protops build <name>, or "
                            "docker compose build for the runner)") from None
    target = f"{registry}/{repository(image).rsplit('/', 1)[-1]}"
    for pushed_tag in (tag, "latest") if also_latest else (tag,):
        found.tag(target, pushed_tag)
        landed = _LayerProgress(say if pushed_tag == tag else lambda line: None)
        confirmed = False
        for line in client.images.push(target, tag=pushed_tag, stream=True, decode=True):
            landed.see(line)
            confirmed = confirmed or "digest:" in str(line.get("status", "")) or "Digest" in (line.get("aux") or {})
            if "error" in line:
                if "does not exist" in line["error"]:   # ECR never creates a repository on push
                    raise LauncherError(f"{target.rsplit('/', 1)[-1]} has no repository in {registry.split('/')[0]}: run `protops up --aws` again "
                                        f"(it creates one repository per model in models/; docs/setup.md C.2.1), then push again; {line['error']}")
                raise LauncherError(f"pushing {target}:{pushed_tag} failed: {line['error']} (docker login {registry.split('/')[0]}?)")
        if not confirmed:   # a stream that just stops: the tag may not exist in the registry (`:latest` was missing after a push)
            raise LauncherError(f"the registry never confirmed {target}:{pushed_tag} (the push stream ended without a digest): "
                                "push again, and check the tags with `aws ecr describe-images` or `docker manifest inspect`")
        say(f"pushed {target.rsplit('/', 1)[-1]}:{pushed_tag}" if pushed_tag == tag else f"{target.rsplit('/', 1)[-1]}:latest now points at it")
    found.reload()
    digest = next((d for d in found.attrs.get("RepoDigests") or [] if repository(d) == target), None)
    return digest or f"{target}:{tag}"


class _LayerProgress:
    """Turns Docker's push stream (many lines per layer) into one line per finished layer: `layer 3f2a… done (3/7)`."""

    DONE = ("Pushed", "Layer already exists", "Mounted from")

    def __init__(self, say: Callable[[str], None]):
        self.say, self.layers, self.done = say, set(), set()

    def see(self, line: dict) -> None:
        layer = line.get("id")
        if not layer or "error" in line:
            return
        self.layers.add(layer)
        if layer not in self.done and str(line.get("status", "")).startswith(self.DONE):
            self.done.add(layer)
            self.say(f"layer {layer[:12]} {'already there' if 'exist' in line['status'] or 'Mounted' in line['status'] else 'pushed'} "
                     f"({len(self.done)}/{len(self.layers)})")


def _push_over_ssh(image: str, target: str, env: dict, run: Callable) -> str:
    """`docker save IMAGE | ssh TARGET docker load`: no registry needed; the image keeps its name there."""
    from protops_launchers.ssh import ssh_argv

    command = f"docker save {shlex.quote(image)} | {shlex.join(ssh_argv(target, env=env))} docker load"
    result = run(["bash", "-o", "pipefail", "-c", command], capture_output=True, text=True)
    if result.returncode != 0:
        raise LauncherError(f"shipping {image} to {target} failed: {(result.stderr or result.stdout).strip()}")
    return f"ssh:{target} {image}"
