"""`protops images push` and the runner image a launcher starts, with a fake Docker and
a fake shell: what is tagged, pushed and shipped, and how it fails."""

import subprocess

import pytest
from docker.errors import ImageNotFound

from protops_launchers import LauncherError
from botocore.exceptions import ClientError, NoCredentialsError

from protops_launchers.images import check_ecr_repository, commit_tag, ecr_login, ecr_login_for, local_image, push, runner_image

SHA = "60a2b96f41c3e0d8a1b2c3d4"


class FakeImage:
    def __init__(self):
        self.tags, self.attrs = [], {"RepoDigests": ["protops-model-esm-if@sha256:local"]}

    def tag(self, repo, tag):
        self.tags.append(f"{repo}:{tag}")

    def reload(self):
        self.attrs["RepoDigests"].append(f"{self.tags[-1].rsplit(':', 1)[0]}@sha256:pushed")


class FakeDocker:
    def __init__(self, have=("protops-model-esm-if:latest", "protops:latest"), push_error=None):
        self.have, self.push_error, self.image, self.pushed = set(have), push_error, FakeImage(), []
        self.images = self

    def get(self, name):
        if name not in self.have:
            raise ImageNotFound(name)
        return self.image

    def login(self, username, password, registry):
        pass

    def push(self, repo, tag, stream, decode):
        self.pushed.append(f"{repo}:{tag}")
        return [{"status": "Pushed"}] + ([{"error": self.push_error}] if self.push_error else [{"status": f"{tag}: digest: sha256:ab size: 1"}])


@pytest.fixture(autouse=True)
def no_real_aws(monkeypatch):
    """A push to an ECR registry asks AWS for a login token: never really, in a unit test."""
    def refuse(region):
        raise NoCredentialsError()
    monkeypatch.setattr("protops_launchers.images._ecr_token", refuse)


def test_a_model_is_tagged_with_the_commit_pushed_and_returned_by_digest():
    docker = FakeDocker()

    pushed = push("esm-if", env={"PROTOPS_REGISTRY": "ghcr.io/x/"}, client=docker, version=SHA)

    assert docker.image.tags == docker.pushed == ["ghcr.io/x/protops-model-esm-if:60a2b96f41c3", "ghcr.io/x/protops-model-esm-if:latest"]
    assert pushed == "ghcr.io/x/protops-model-esm-if@sha256:pushed"   # what a submit should name


def test_the_runner_goes_to_the_registry_as_protops():
    docker = FakeDocker()
    push("runner", "registry.lab:5000", env={}, client=docker, version=SHA)
    assert docker.pushed == ["registry.lab:5000/protops:60a2b96f41c3"]


@pytest.mark.parametrize("kwargs, message", [
    (dict(env={}), "where to\\? --to REGISTRY"),
    (dict(env={"PROTOPS_REGISTRY": "ghcr.io/x"}, version=f"{SHA}-dirty"), "uncommitted changes: commit them first"),
    (dict(env={"PROTOPS_REGISTRY": "ghcr.io/x"}, client=FakeDocker(have=())), "no image protops-model-esm-if:latest here"),
    (dict(env={"PROTOPS_REGISTRY": "ghcr.io/x"}, client=FakeDocker(push_error="denied")),
     "pushing ghcr.io/x/protops-model-esm-if:60a2b96f41c3 failed: denied \\(docker login ghcr.io\\?\\)"),
])
def test_a_push_that_cant_happen_says_why(kwargs, message):
    with pytest.raises(LauncherError, match=message):
        push("esm-if", **{"version": SHA, **kwargs})


def test_a_push_to_a_missing_ecr_repository_names_the_fix():
    docker = FakeDocker(push_error="The repository with name 'protops-model-esm-if' does not exist in the registry with id '1'")
    with pytest.raises(LauncherError, match=r"protops-model-esm-if has no repository in 1\.dkr\.ecr.*protops up --aws"):
        push("esm-if", env={"PROTOPS_REGISTRY": "1.dkr.ecr.us-east-2.amazonaws.com"}, client=docker, version=SHA)


def test_without_a_registry_the_image_is_shipped_over_ssh():
    ran = []

    def run(argv, **kwargs):
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, "Loaded image: protops-model-esm-if:latest\n", "")

    shipped = push("esm-if", "ssh:alice@lab-1", env={"PROTOPS_SSH_OPTIONS": "-p 2222"}, run=run)

    assert shipped == "ssh:alice@lab-1 protops-model-esm-if:latest"
    assert ran == [["bash", "-o", "pipefail", "-c", "docker save protops-model-esm-if:latest | ssh -o BatchMode=yes "
                    "-o ConnectTimeout=10 -p 2222 alice@lab-1 docker load"]]


def test_a_failed_ssh_shipment_says_so():
    run = lambda argv, **kw: subprocess.CompletedProcess(argv, 255, "", "ssh: Could not resolve hostname lab-1")
    with pytest.raises(LauncherError, match="shipping protops:latest to lab-1 failed: ssh: Could not resolve"):
        push("runner", "ssh:lab-1", env={}, run=run)


def test_the_runner_image_is_this_commits_with_a_registry_else_latest():
    version = lambda: SHA
    assert runner_image({"PROTOPS_IMAGE": "mine:1", "PROTOPS_REGISTRY": "ghcr.io/x"}, version) == "mine:1"
    assert runner_image({"PROTOPS_REGISTRY": "ghcr.io/x"}, version) == "ghcr.io/x/protops:60a2b96f41c3"
    assert runner_image({"PROTOPS_REGISTRY": "ghcr.io/x"}, lambda: f"{SHA}-dirty") == "protops:latest"
    assert runner_image({}, version) == "protops:latest"


def test_names_and_tags():
    assert (local_image("runner"), local_image("mock_model")) == ("protops:latest", "protops-model-mock-model:latest")
    assert commit_tag(SHA) == "60a2b96f41c3"


ECR = "123456789012.dkr.ecr.us-east-2.amazonaws.com"


class LoginDocker(FakeDocker):
    def __init__(self, **kwargs):
        super().__init__(have=("protops-model-esm-if:latest",), **kwargs)
        self.logins = []

    def login(self, username, password, registry):
        self.logins.append((username, password, registry))


def test_an_ecr_push_logs_in_with_the_aws_credentials_first():
    import base64

    docker = LoginDocker()
    assert ecr_login(ECR + "/", docker, token=lambda region: base64.b64encode(f"AWS:pw-{region}".encode()).decode())
    assert docker.logins == [("AWS", "pw-us-east-2", ECR)]


def test_other_registries_and_missing_credentials_leave_the_login_to_docker():
    docker = LoginDocker()
    assert ecr_login("ghcr.io/x", docker) is False and docker.logins == []

    def no_credentials(region):
        raise NoCredentialsError()

    assert ecr_login(ECR, docker, token=no_credentials) is False and docker.logins == []


def test_push_logs_in_to_ecr_before_pushing(monkeypatch):
    import base64
    from protops_launchers import images

    monkeypatch.setattr(images, "_ecr_token", lambda region: base64.b64encode(b"AWS:pw").decode())
    docker = LoginDocker()
    push("esm-if", env={"PROTOPS_REGISTRY": ECR}, client=docker, version=SHA)
    assert docker.logins == [("AWS", "pw", ECR)] and docker.pushed[0].startswith(f"{ECR}/protops-model-esm-if:")


def test_ecr_login_for_an_image_logs_in_to_the_registry_it_names(monkeypatch):
    import base64

    docker = LoginDocker()
    monkeypatch.setattr("protops_launchers.images.docker.from_env", lambda: docker)
    monkeypatch.setattr("protops_launchers.images._ecr_token", lambda region: base64.b64encode(b"AWS:pw").decode())
    assert ecr_login_for(ECR + "/protops-model-mock-model:latest") is True and docker.logins == [("AWS", "pw", ECR)]
    assert ecr_login_for("protops-model-mock-model:latest") is False   # a local name has no registry to log in to


class FakeEcr:
    def __init__(self, error=None):
        self.error, self.asked = error, []

    def describe_images(self, **kwargs):
        self.asked.append(kwargs)
        if self.error:
            raise self.error
        return {"imageDetails": []}


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "DescribeImages")


def test_a_missing_ecr_repository_is_reported_before_anything_is_uploaded():
    docker = FakeDocker()
    ecr = FakeEcr(_client_error("RepositoryNotFoundException"))

    with pytest.raises(LauncherError, match=r"protops-model-esm-if has no repository in 1\.dkr\.ecr.*protops up --aws"):
        push("esm-if", env={"PROTOPS_REGISTRY": "1.dkr.ecr.us-east-2.amazonaws.com"}, client=docker, version=SHA,
             repo_check=lambda registry, repo: check_ecr_repository(registry, repo, lambda region: ecr))

    assert docker.pushed == [] and ecr.asked == [{"repositoryName": "protops-model-esm-if", "registryId": "1", "maxResults": 1}]


@pytest.mark.parametrize("registry, ecr", [
    ("ghcr.io/x", FakeEcr(_client_error("RepositoryNotFoundException"))),   # not ECR: never asked
    ("1.dkr.ecr.us-east-2.amazonaws.com", FakeEcr()),                      # there
    ("1.dkr.ecr.us-east-2.amazonaws.com", FakeEcr(_client_error("AccessDeniedException"))),   # can't tell: the push says
    ("1.dkr.ecr.us-east-2.amazonaws.com", FakeEcr(NoCredentialsError())),
])
def test_the_repository_check_lets_a_push_through_unless_it_knows_the_repo_is_missing(registry, ecr):
    check_ecr_repository(registry, "protops-model-esm-if", lambda region: ecr)


def test_a_registry_push_reports_one_line_per_layer_and_one_for_latest():
    class Layers(FakeDocker):
        def push(self, repo, tag, stream, decode):
            self.pushed.append(f"{repo}:{tag}")
            return [{"status": "Preparing", "id": "aaaaaaaaaaaaaa"}, {"status": "Preparing", "id": "bbbbbbbbbbbbbb"},
                    {"status": "Pushing", "id": "aaaaaaaaaaaaaa", "progressDetail": {}},
                    {"status": "Layer already exists", "id": "bbbbbbbbbbbbbb"}, {"status": "Pushed", "id": "aaaaaaaaaaaaaa"},
                    {"status": "Pushed", "id": "aaaaaaaaaaaaaa"},   # a repeated line counts once
                    {"status": f"{tag}: digest: sha256:ab size: 1"}]

    said = []
    push("esm-if", env={"PROTOPS_REGISTRY": "ghcr.io/x"}, client=Layers(), version=SHA, say=said.append)

    assert said == ["layer bbbbbbbbbbbb already there (1/2)", "layer aaaaaaaaaaaa pushed (2/2)",
                    "pushed protops-model-esm-if:60a2b96f41c3", "protops-model-esm-if:latest now points at it"]


def test_a_tag_the_registry_never_confirms_is_an_error_not_a_success():
    """A push stream that stops after the commit tag (no digest line, no error) left no `:latest` in ECR and still exited 0."""
    class Cut(FakeDocker):
        def push(self, repo, tag, stream, decode):
            self.pushed.append(f"{repo}:{tag}")
            return [{"status": "Pushed", "id": "aaaaaaaaaaaa"}] + ([{"status": f"{tag}: digest: sha256:ab size: 1"}] if tag != "latest" else [])

    docker = Cut()
    with pytest.raises(LauncherError, match=r"never confirmed .*protops-model-esm-if:latest"):
        push("esm-if", env={"PROTOPS_REGISTRY": "ghcr.io/x"}, client=docker, version=SHA)
    assert docker.pushed[-1].endswith(":latest")   # the commit tag went through first
