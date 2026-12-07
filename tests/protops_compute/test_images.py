"""Image references: repository and "can another machine pull it"."""

import pytest

from protops_compute.images import expand_model_ref, missing_image_message, pullable, repository


@pytest.mark.parametrize("image, repo", [
    ("protops-model-esm-if:latest", "protops-model-esm-if"),
    ("localhost:5000/protops-model-esm2:v1", "localhost:5000/protops-model-esm2"),
    ("ghcr.io/x/protops@sha256:abc", "ghcr.io/x/protops"),
    ("protops", "protops"),
])
def test_repository_drops_the_tag_or_digest_not_a_registry_port(image, repo):
    assert repository(image) == repo


@pytest.mark.parametrize("image, expected", [
    ("ghcr.io/x/protops:abc", True), ("registry.lab:5000/esm-if:1", True), ("localhost:5000/esm-if:1", True),
    ("protops-model-mock-model:latest", False), ("protops-model-mock-model@sha256:ab", False),
    ("sha256:0081b4d7", False), ("someuser/image:1", False),   # Docker Hub user repos aren't our registry
])
def test_only_an_image_naming_a_registry_is_pullable_elsewhere(image, expected):
    assert pullable(image) is expected


def test_the_missing_image_message_says_how_to_get_it_there():
    assert missing_image_message("ghcr.io/x/protops-model-esm2:abc", "lab-1") == (
        "ghcr.io/x/protops-model-esm2:abc isn't on lab-1 and its registry doesn't have it: "
        "protops images push protops-model-esm2")
    assert "Ship it: protops images push protops-model-esm-if --to ssh:<lab-1>" in missing_image_message(
        "protops-model-esm-if@sha256:ab", "lab-1")


@pytest.mark.parametrize("ref, registry, expected", [
    ("mock_model", "r.io", "r.io/protops-model-mock-model:latest"),
    ("mock-model:8190f80b3c1d", "r.io/", "r.io/protops-model-mock-model:8190f80b3c1d"),
    ("mock-model@sha256:ab", "r.io", "r.io/protops-model-mock-model@sha256:ab"),
    ("mock-model", None, "protops-model-mock-model:latest"),
    # full references and old local image ids are used as written
    ("r.io/protops-model-mock-model@sha256:ab", "r.io", "r.io/protops-model-mock-model@sha256:ab"),
    ("protops-model-mock-model:latest", None, "protops-model-mock-model:latest"),
    # a local name as `protops models list` prints it: short when there is a registry (a rented machine can't pull it as written)
    ("protops-model-mock-model:latest", "r.io", "r.io/protops-model-mock-model:latest"),
    ("protops-model-mock-model:8190f80", "r.io", "r.io/protops-model-mock-model:8190f80"),
    ("sha256:0081b4d7", "r.io", "sha256:0081b4d7"),
    ("ghcr.io/x/y:1", "r.io", "ghcr.io/x/y:1"),
])
def test_a_short_model_name_expands_to_the_registry_image_and_a_full_reference_is_kept(ref, registry, expected):
    assert expand_model_ref(ref, registry) == expected
