"""Where a model image is looked up: ECR, the API's Docker, a machine's Docker over ssh."""

import json
import subprocess
from types import SimpleNamespace

import pytest
from docker.errors import ImageNotFound

from protops_compute.image_registry import REVISION_LABEL, Unchecked
from protops_config.config import LaunchConfig
from protops_service.registries import DockerRegistry, EcrRegistry, SshDockerRegistry, registry_for

ECR = "123456789012.dkr.ecr.us-east-2.amazonaws.com"
DIGEST = "sha256:" + "7" * 64
CONFIG = "sha256:" + "c" * 64


class FakeDocker:
    def __init__(self, image=None):
        self.images = SimpleNamespace(get=self._get)
        self._image = image

    def _get(self, ref):
        if self._image is None:
            raise ImageNotFound(ref)
        return self._image


def test_a_local_image_is_pinned_to_its_registry_digest_else_its_id():
    pushed = SimpleNamespace(id="sha256:id", labels={REVISION_LABEL: "abc"}, attrs={"RepoDigests": [f"{ECR}/protops-model-x@{DIGEST}"]})
    built = SimpleNamespace(id="sha256:id", labels={}, attrs={"RepoDigests": []})
    assert DockerRegistry(FakeDocker(pushed)).lookup("protops-model-x:latest").ref == f"{ECR}/protops-model-x@{DIGEST}"
    info = DockerRegistry(FakeDocker(built)).lookup("protops-model-x:latest")
    assert (info.ref, info.build_record) == ("sha256:id", None)
    assert DockerRegistry(FakeDocker(None)).lookup("protops-model-x:latest") is None


def ssh_returning(returncode=0, stdout="", stderr=""):
    return lambda target, command, timeout=60: subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_ssh_asks_the_target_machines_docker_and_reads_the_labels():
    out = f'sha256:id|[]|{json.dumps({REVISION_LABEL: "abc", "protops.build.dirty": "true"})}\n'
    info = SshDockerRegistry("o@lab", ssh_returning(stdout=out)).lookup("protops-model-x:latest")
    assert (info.ref, info.git_sha, info.dirty) == ("sha256:id", "abc", True)


def test_ssh_missing_image_is_none_and_an_unreachable_box_is_unchecked():
    assert SshDockerRegistry("o@lab", ssh_returning(1, stderr="Error: No such image: x")).lookup("x") is None
    with pytest.raises(Unchecked, match="can't ssh"):
        SshDockerRegistry("o@lab", ssh_returning(255, stderr="refused")).lookup("x")


class FakeEcr:
    """Just enough of boto3's ecr client: one image tagged `latest`, a manifest list in front of it when `index`."""

    def __init__(self, index=False, present=True):
        self.index, self.present, self.calls = index, present, []

    def batch_get_image(self, repositoryName, imageIds, acceptedMediaTypes):
        self.calls.append(imageIds[0])
        if not self.present:
            return {"images": [], "failures": [{"failureCode": "ImageNotFound"}]}
        sub = {"mediaType": "application/vnd.oci.image.manifest.v1+json", "config": {"digest": CONFIG}}
        if self.index and "imageTag" in imageIds[0]:
            top = {"mediaType": "application/vnd.oci.image.index.v1+json",
                   "manifests": [{"digest": "sha256:" + "a" * 64, "platform": {"architecture": "arm64"}},
                                 {"digest": "sha256:" + "b" * 64, "platform": {"architecture": "amd64"}}]}
            return {"images": [{"imageId": {"imageDigest": DIGEST}, "imageManifest": json.dumps(top)}]}
        digest = imageIds[0].get("imageDigest", DIGEST)
        return {"images": [{"imageId": {"imageDigest": digest}, "imageManifest": json.dumps(sub)}]}

    def get_download_url_for_layer(self, repositoryName, layerDigest):
        assert layerDigest == CONFIG
        return {"downloadUrl": "https://blob"}


def ecr(fake):
    return EcrRegistry(client_for=lambda region: fake, fetch=lambda url: json.dumps({"config": {"Labels": {REVISION_LABEL: "8190f80"}}}).encode())


@pytest.mark.parametrize("index", [False, True])
def test_ecr_pins_a_tag_to_its_digest_and_reads_the_commit_from_the_config_blob(index):
    fake = FakeEcr(index=index)
    info = ecr(fake).lookup(f"{ECR}/protops-model-x:latest")
    assert info.ref == f"{ECR}/protops-model-x@{DIGEST}" and info.git_sha == "8190f80"
    if index:   # a multi-platform push: the amd64 manifest holds the config
        assert fake.calls[-1] == {"imageDigest": "sha256:" + "b" * 64}


def test_ecr_looks_up_an_exact_digest_and_reports_a_missing_image():
    fake = FakeEcr()
    assert ecr(fake).lookup(f"{ECR}/protops-model-x@{DIGEST}").ref == f"{ECR}/protops-model-x@{DIGEST}"
    assert fake.calls[0] == {"imageDigest": DIGEST}
    assert ecr(FakeEcr(present=False)).lookup(f"{ECR}/protops-model-x:latest") is None


def test_ecr_cannot_answer_for_another_registry():
    with pytest.raises(Unchecked, match="not an ECR registry"):
        ecr(FakeEcr()).lookup("ghcr.io/x/protops-model-x:1")


def test_the_registry_follows_the_launcher():
    assert isinstance(registry_for(LaunchConfig(), ECR), EcrRegistry)
    assert isinstance(registry_for(LaunchConfig(launcher="ssh", ssh_target="o@lab"), None), SshDockerRegistry)
    assert isinstance(registry_for(LaunchConfig(), None), DockerRegistry)


def client_error(code):
    from botocore.exceptions import ClientError

    return ClientError({"Error": {"Code": code, "Message": "x"}}, "BatchGetImage")


class RaisingEcr(FakeEcr):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def batch_get_image(self, **kwargs):
        raise self.error


def test_ecr_errors_are_an_answer_not_a_server_error():
    ref = f"{ECR}/protops-model-x:latest"
    assert ecr(RaisingEcr(client_error("RepositoryNotFoundException"))).lookup(ref) is None   # a typo'd model name
    with pytest.raises(Unchecked, match="ECR said"):
        ecr(RaisingEcr(client_error("AccessDeniedException"))).lookup(ref)
    from botocore.exceptions import NoCredentialsError

    with pytest.raises(Unchecked, match="can't reach ECR"):
        ecr(RaisingEcr(NoCredentialsError())).lookup(ref)


def test_a_config_blob_that_cannot_be_read_still_pins_the_image_without_a_commit():
    broken = EcrRegistry(client_for=lambda region: FakeEcr(), fetch=lambda url: (_ for _ in ()).throw(OSError("blob down")))
    info = broken.lookup(f"{ECR}/protops-model-x:latest")
    assert info.ref == f"{ECR}/protops-model-x@{DIGEST}" and info.git_sha is None


def test_ssh_without_an_ssh_binary_is_unchecked_not_a_crash():
    def no_ssh(target, command, timeout=60):
        raise FileNotFoundError("ssh")

    with pytest.raises(Unchecked):
        SshDockerRegistry("o@lab", no_ssh).lookup("x")


def test_an_image_the_box_has_not_pulled_yet_is_not_missing_when_a_registry_has_it():
    stderr = "Error: No such image: r.io/protops-model-x:latest"
    with pytest.raises(Unchecked, match="pulls it from the registry"):
        SshDockerRegistry("o@lab", ssh_returning(1, stderr=stderr)).lookup("r.io/protops-model-x:latest")
    assert SshDockerRegistry("o@lab", ssh_returning(1, stderr=stderr)).lookup("protops-model-x:latest") is None   # local-only: really missing


def test_the_api_docker_asks_the_registry_for_a_registry_image_it_has_not_pulled():
    class Images:
        def get(self, ref):
            raise ImageNotFound(ref)

        def get_registry_data(self, ref):
            return SimpleNamespace(id=DIGEST)

    client = SimpleNamespace(images=Images())
    assert DockerRegistry(client).lookup(f"r.io/protops-model-x:latest").ref == f"r.io/protops-model-x@{DIGEST}"
    assert DockerRegistry(client).lookup("protops-model-x:latest") is None


def test_the_api_docker_lists_its_model_images():
    images = [SimpleNamespace(tags=["protops-model-esm-if:latest", "protops-model-esm-if:3ee27a2"]), SimpleNamespace(tags=[])]
    docker = SimpleNamespace(images=SimpleNamespace(list=lambda filters: images if filters == {"reference": "protops-model-*"} else []))
    assert DockerRegistry(docker).models() == [("esm-if", ["latest", "3ee27a2"])]


def test_ssh_lists_the_target_machines_model_images_and_an_unreachable_box_is_unchecked():
    out = "protops-model-b:latest\nprotops-model-a:3ee27a2\nprotops-model-a:<none>\nprotops-model-a:latest\n"
    assert SshDockerRegistry("o@lab", ssh_returning(stdout=out)).models() == [("a", ["latest", "3ee27a2"]), ("b", ["latest"])]
    with pytest.raises(Unchecked, match="can't list the images on o@lab"):
        SshDockerRegistry("o@lab", ssh_returning(255, stderr="refused")).models()


class ListingEcr:
    """boto3's paginators for describe_repositories / describe_images: two pages of repositories, one untagged image."""

    def __init__(self):
        self.asked = []

    def get_paginator(self, operation):
        return SimpleNamespace(paginate=lambda **kwargs: self._pages(operation, kwargs))

    def _pages(self, operation, kwargs):
        self.asked.append((operation, kwargs))
        if operation == "describe_repositories":
            return [{"repositories": [{"repositoryName": "protops"}, {"repositoryName": "protops-model-esm2"}]},
                    {"repositories": [{"repositoryName": "protops-model-mock-model"}]}]
        tags = {"protops-model-esm2": [["3ee27a2", "latest"], ["old"]], "protops-model-mock-model": [["latest"]]}[kwargs["repositoryName"]]
        return [{"imageDetails": [{"imageTags": t} for t in tags]}]


def test_ecr_lists_the_tagged_images_of_every_model_repository_but_not_the_runners():
    fake = ListingEcr()
    registry = EcrRegistry(client_for=lambda region: fake, host=ECR)

    assert registry.models() == [("esm2", ["latest", "3ee27a2", "old"]), ("mock-model", ["latest"])]
    assert ("describe_images", {"repositoryName": "protops-model-esm2", "filter": {"tagStatus": "TAGGED"}}) in fake.asked


def test_ecr_without_a_registry_cant_list():
    with pytest.raises(Unchecked, match="PROTOPS_REGISTRY"):
        EcrRegistry(client_for=lambda region: ListingEcr()).models()


def test_the_registry_the_api_picks_for_ecr_knows_its_host():
    assert registry_for(LaunchConfig(launcher="local"), ECR).host == ECR
