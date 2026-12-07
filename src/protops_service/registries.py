"""Where a model image is looked up, by launcher: ECR in the cloud, the API's Docker for `local`, the target
machine's Docker over ssh. All three answer `ImageRegistry.lookup`; `registry_for` picks one.
"""

import json
import logging
import os
import re
import shlex
import subprocess
from collections.abc import Callable

from botocore.exceptions import BotoCoreError, ClientError

from protops_compute.image_registry import ImageInfo, ImageRegistry, Unchecked, grouped, info_from_labels
from protops_compute.images import pullable, repository
from protops_config.config import LaunchConfig

log = logging.getLogger(__name__)
NOT_THERE = ("RepositoryNotFoundException", "ImageNotFoundException")
ECR_HOST = re.compile(r"^(\d+)\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com$")
MANIFEST_TYPES = ["application/vnd.docker.distribution.manifest.v2+json",
                  "application/vnd.docker.distribution.manifest.list.v2+json",
                  "application/vnd.oci.image.manifest.v1+json", "application/vnd.oci.image.index.v1+json"]
INDEX_TYPES = ("application/vnd.docker.distribution.manifest.list.v2+json", "application/vnd.oci.image.index.v1+json")


def _local_ref(repo_digests: list[str], image_id: str) -> str:
    """The reference to run for a local image: its registry digest when it was pushed, else its id."""
    return next((d for d in repo_digests if pullable(d)), None) or image_id


class DockerRegistry:
    """The Docker of the machine this runs on (the `local` launcher: the runner is a sibling container).

    Example:
        >>> DockerRegistry().lookup("protops-model-mock-model:latest")
        ImageInfo(ref='sha256:0081…', git_sha='8190f80…', dirty=False)
    """

    def __init__(self, client=None):
        self._client = client

    def lookup(self, ref: str) -> ImageInfo | None:
        import docker
        from docker.errors import DockerException, ImageNotFound

        from docker.errors import NotFound

        client = self._client or docker.from_env()
        try:
            image = client.images.get(ref)
        except ImageNotFound:   # not pulled yet: a runner pulls what is missing, so ask the image's registry
            if not pullable(ref):
                return None
            try:
                return ImageInfo(f"{repository(ref)}@{client.images.get_registry_data(ref).id}")
            except NotFound:
                return None
            except DockerException as exc:
                raise Unchecked(f"can't ask {ref}'s registry from this machine: {exc}") from None
        except DockerException as exc:
            raise Unchecked(f"can't reach Docker: {exc}") from None
        return info_from_labels(_local_ref(image.attrs.get("RepoDigests") or [], image.id), image.labels)

    def models(self) -> list[tuple[str, list[str]]]:
        import docker
        from docker.errors import DockerException

        try:
            images = (self._client or docker.from_env()).images.list(filters={"reference": "protops-model-*"})
        except DockerException as exc:
            raise Unchecked(f"can't reach Docker: {exc}") from None
        return grouped([tag for image in images for tag in image.tags])


class SshDockerRegistry:
    """The Docker of the machine an ssh launcher starts runners on: `docker image inspect` over ssh.

    Example:
        >>> SshDockerRegistry("alice@lab-1").lookup("protops-model-mock-model:latest")
        ImageInfo(ref='sha256:0081…', git_sha='8190f80…', dirty=False)
    """

    def __init__(self, target: str, ssh: Callable | None = None, timeout: float = 15):
        from protops_launchers.ssh import run_ssh

        self.target, self._ssh, self.timeout = target, ssh or run_ssh, timeout

    def lookup(self, ref: str) -> ImageInfo | None:
        command = ("docker image inspect --format '{{.Id}}|{{json .RepoDigests}}|{{json .Config.Labels}}' "
                   + shlex.quote(ref))
        try:
            result = self._ssh(self.target, command, timeout=self.timeout)
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise Unchecked(f"ssh {self.target}: {exc}") from None
        if result.returncode == 255:
            raise Unchecked(f"can't ssh to {self.target}: {result.stderr.strip()}")
        if result.returncode != 0:
            if "No such image" in (result.stderr or ""):
                if pullable(ref):   # the box's runner pulls what is missing; the box's registry login is not ours to test
                    raise Unchecked(f"{ref} is not on {self.target} yet; its runner pulls it from the registry")
                return None
            raise Unchecked(f"docker on {self.target} said: {(result.stderr or result.stdout).strip()}")
        image_id, digests, labels = result.stdout.strip().split("|", 2)
        return info_from_labels(_local_ref(json.loads(digests or "[]"), image_id), json.loads(labels or "null"))

    def models(self) -> list[tuple[str, list[str]]]:
        command = "docker images --filter 'reference=protops-model-*' --format '{{.Repository}}:{{.Tag}}'"
        try:
            result = self._ssh(self.target, command, timeout=self.timeout)
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise Unchecked(f"ssh {self.target}: {exc}") from None
        if result.returncode != 0:
            raise Unchecked(f"can't list the images on {self.target}: {(result.stderr or result.stdout).strip()}")
        return grouped([line for line in result.stdout.splitlines() if line and not line.endswith(":<none>")])


class EcrRegistry:
    """The account's ECR, with the API's own role (`BatchGetImage` + `GetDownloadUrlForLayer`): no push time, no login.
    The image's labels are in its config blob, so that is fetched too.

    Example:
        >>> EcrRegistry().lookup("1.dkr.ecr.us-east-2.amazonaws.com/protops-model-mock-model:latest")
        ImageInfo(ref='1.dkr.ecr.us-east-2.amazonaws.com/protops-model-mock-model@sha256:7ff6…', git_sha='8190f80…')
    """

    def __init__(self, client_for: Callable | None = None, fetch: Callable[[str], bytes] | None = None, host: str | None = None):
        self._client_for, self._fetch, self.host = client_for, fetch or _http_get, host

    def lookup(self, ref: str) -> ImageInfo | None:
        repo_ref = repository(ref)
        host, _, repo = repo_ref.partition("/")
        match = ECR_HOST.match(host)
        if not match:
            raise Unchecked(f"{host} is not an ECR registry: use a reference with @sha256 to pin it yourself")
        client = self._client(match.group(2))
        image_id = {"imageDigest": ref.split("@", 1)[1]} if "@" in ref else {"imageTag": ref.rpartition(":")[2]
                                                                                if ":" in ref.rpartition("/")[2] else "latest"}
        try:
            image = self._get(client, repo, image_id)
            if image is None:
                return None
            manifest = json.loads(image["imageManifest"])
            if manifest.get("mediaType") in INDEX_TYPES or "manifests" in manifest:   # BuildKit provenance pushes an index
                amd64 = next((m for m in manifest["manifests"] if (m.get("platform") or {}).get("architecture") == "amd64"), None)
                if amd64 is None:
                    log.warning("%s is an index without an amd64 image: pinned, but its build commit is unknown", ref)
                sub = self._get(client, repo, {"imageDigest": amd64["digest"]}) if amd64 else None
                manifest = json.loads(sub["imageManifest"]) if sub else {}
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in NOT_THERE:
                return None
            raise Unchecked(f"ECR said: {exc}") from None
        except BotoCoreError as exc:   # no credentials, no network
            raise Unchecked(f"can't reach ECR: {exc}") from None
        pinned = f"{repo_ref}@{image['imageId']['imageDigest']}"
        try:
            labels = self._labels(client, repo, manifest)
        except (ClientError, BotoCoreError, OSError, ValueError) as exc:   # the image is there; only its commit is unknown
            log.warning("%s is there, but its labels could not be read (%s): pinned without a build commit", ref, exc)
            labels = {}
        return info_from_labels(pinned, labels)

    def models(self) -> list[tuple[str, list[str]]]:
        """Every `protops-model-*` repository's tagged images. Untagged ones (BuildKit's attestation manifests) are not models."""
        match = ECR_HOST.match((self.host or "").split("/", 1)[0])
        if not match:
            raise Unchecked("no ECR registry is set (PROTOPS_REGISTRY)")
        client = self._client(match.group(2))
        try:
            refs = []
            for page in client.get_paginator("describe_repositories").paginate(registryId=match.group(1)):
                for repo in (r["repositoryName"] for r in page["repositories"] if r["repositoryName"].startswith("protops-model-")):
                    for details in client.get_paginator("describe_images").paginate(repositoryName=repo, filter={"tagStatus": "TAGGED"}):
                        refs += [f"{repo}:{tag}" for image in details["imageDetails"] for tag in image.get("imageTags", [])]
        except ClientError as exc:
            raise Unchecked(f"ECR said: {exc}") from None
        except BotoCoreError as exc:
            raise Unchecked(f"can't reach ECR: {exc}") from None
        return grouped(refs)

    def _client(self, region: str):
        if self._client_for:
            return self._client_for(region)
        import boto3

        return boto3.client("ecr", region_name=region)

    @staticmethod
    def _get(client, repo: str, image_id: dict) -> dict | None:
        reply = client.batch_get_image(repositoryName=repo, imageIds=[image_id], acceptedMediaTypes=MANIFEST_TYPES)
        return (reply.get("images") or [None])[0]

    def _labels(self, client, repo: str, manifest: dict) -> dict:
        digest = (manifest.get("config") or {}).get("digest")
        if not digest:
            return {}
        url = client.get_download_url_for_layer(repositoryName=repo, layerDigest=digest)["downloadUrl"]
        return (json.loads(self._fetch(url)).get("config") or {}).get("Labels") or {}


def _http_get(url: str) -> bytes:
    import httpx

    response = httpx.get(url, timeout=15, follow_redirects=True)
    response.raise_for_status()
    return response.content


def get_image_registry() -> tuple[ImageRegistry, str | None]:
    """The registry this API looks model images up in, and the registry host short names expand to (a FastAPI
    dependency, so tests replace it): `PROTOPS_REGISTRY` and the launcher decide (`registry_for`)."""
    host = os.environ.get("PROTOPS_REGISTRY")
    return registry_for(LaunchConfig.from_env(), host), host


def registry_for(launch: LaunchConfig, registry_host: str | None) -> ImageRegistry:
    """Where this API's runners get their model from: ECR when the API has a registry (cloud), else the machine of its
    launcher (`ssh` -> the target's Docker over ssh, otherwise the API's own Docker).

    Example:
        >>> type(registry_for(LaunchConfig(launcher="ssh", ssh_target="alice@lab-1"), None)).__name__
        'SshDockerRegistry'
    """
    if registry_host and ECR_HOST.match(registry_host.split("/", 1)[0]):
        return EcrRegistry(host=registry_host)
    if launch.launcher == "ssh" and launch.ssh_target:
        return SshDockerRegistry(launch.ssh_target)
    return DockerRegistry()
