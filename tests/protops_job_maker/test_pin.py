"""`pin_image`: the exact image a run's shards start, with a fake Docker."""

from types import SimpleNamespace

import docker
import pytest
from docker.errors import ImageNotFound, NotFound

from protops_job_maker import SubmitError
from protops_job_maker.job_maker import image_build_record, pin_image


class FakeImages:
    def __init__(self, local=None, registry=None):
        self.local, self.registry = local or {}, registry or {}

    def get(self, image):
        if image not in self.local:
            raise ImageNotFound(image)
        return self.local[image]

    def get_registry_data(self, image):
        if image not in self.registry:
            raise NotFound("manifest unknown")
        return SimpleNamespace(id=self.registry[image])


@pytest.fixture
def docker_with(monkeypatch):
    def install(**images):
        monkeypatch.setattr(docker, "from_env", lambda: SimpleNamespace(images=FakeImages(**images)))
    return install


def image(id_, *digests, labels=None):
    return SimpleNamespace(id=id_, attrs={"RepoDigests": list(digests)}, labels=labels or {})


def test_a_pushed_image_pins_to_its_registry_digest_any_machine_can_pull(docker_with):
    docker_with(local={"esm-if:1": image("sha256:id", "esm-if@sha256:local", "ghcr.io/x/esm-if@sha256:pushed")})
    assert pin_image("esm-if:1") == "ghcr.io/x/esm-if@sha256:pushed"


def test_a_local_build_pins_to_its_local_digest_else_its_id(docker_with):
    docker_with(local={"a:1": image("sha256:id-a", "a@sha256:local"), "b:1": image("sha256:id-b")})
    assert (pin_image("a:1"), pin_image("b:1")) == ("a@sha256:local", "sha256:id-b")


def test_a_registry_image_this_machine_never_pulled_pins_to_the_registrys_digest(docker_with):
    docker_with(registry={"ghcr.io/x/esm-if:60a2b96f41c3": "sha256:remote"})
    assert pin_image("ghcr.io/x/esm-if:60a2b96f41c3") == "ghcr.io/x/esm-if@sha256:remote"


@pytest.mark.parametrize("ref, message", [
    ("esm-if:1", "no image esm-if:1 on this machine: build or pull it first"),
    ("ghcr.io/x/esm-if:nope", r"no image ghcr.io/x/esm-if:nope here or in its registry \(.*\): protops images push esm-if"),
])
def test_an_image_nobody_has_is_refused_with_what_to_do(docker_with, ref, message):
    docker_with()
    with pytest.raises(SubmitError, match=message):
        pin_image(ref)


# --- image_build_record: what the image's labels say about its build -----------------------------------------


def test_a_labelled_image_records_the_commit_it_was_built_from(docker_with):
    docker_with(local={"m:1": image("sha256:id", labels={"org.opencontainers.image.revision": "37c0f909d73e3f1c"})})
    assert image_build_record("m:1") == {"git_sha": "37c0f909d73e3f1c", "dirty": False}


def test_an_image_built_from_uncommitted_changes_says_so(docker_with):
    docker_with(local={"m:1": image("sha256:id", labels={"org.opencontainers.image.revision": "37c0", "protops.build.dirty": "true"})})
    assert image_build_record("m:1")["dirty"] is True


def test_an_unlabelled_or_absent_image_records_nothing(docker_with):
    docker_with(local={"old:1": image("sha256:id"), "empty:1": image("sha256:id", labels={"org.opencontainers.image.revision": ""})})
    assert [image_build_record(name) for name in ("old:1", "empty:1", "elsewhere:1")] == [None, None, None]


def test_the_source_repo_label_is_recorded_next_to_the_commit(docker_with):
    """`org.opencontainers.image.source` says where the commit can be fetched from."""
    labels = {"org.opencontainers.image.revision": "37c0f909d73e3f1c", "org.opencontainers.image.source": "https://github.com/alice/protops"}
    docker_with(local={"m:1": image("sha256:id", labels=labels)})
    assert image_build_record("m:1") == {"git_sha": "37c0f909d73e3f1c", "dirty": False, "source": "https://github.com/alice/protops"}
