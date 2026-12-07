"""A rebuilt image should start from the same base: every Dockerfile's python base is pinned by digest (or is an empty `scratch` stage or our own base), and
a model that downloads weights at build time pins their revision."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
DOCKERFILES = [REPO / "Dockerfile", REPO / "docker" / "hf-base.Dockerfile", *sorted((REPO / "models").glob("*/Dockerfile"))]


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: str(p.relative_to(REPO)))
def test_a_dockerfile_starts_from_a_base_pinned_by_digest_or_from_our_own_base(dockerfile):
    froms = re.findall(r"^FROM\s+(\S+)", dockerfile.read_text(), re.M)
    assert froms and all(ref in ("protops-hf-base", "scratch") or re.search(r"@sha256:[0-9a-f]{64}$", ref) for ref in froms), froms


def test_esm2_downloads_its_weights_at_a_pinned_revision():
    assert re.search(r"snapshot_download\('facebook/esm2_t33_650M_UR50D', revision='[0-9a-f]{40}'", (REPO / "models/esm2/Dockerfile").read_text())
