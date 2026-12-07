"""The `serve` image must carry SkyPilot or the cloud API answers 503 "needs SkyPilot"."""

import re
from pathlib import Path

REPO = Path(__file__).parents[2]


def test_the_image_installs_the_skypilot_version_the_client_was_written_against():
    dockerfile = (REPO / "Dockerfile").read_text()
    pinned = re.search(r'"skypilot\[aws\]==([\d.]+)"', dockerfile)
    assert pinned, "the Dockerfile must pin skypilot[aws]"
    assert f"SkyPilot {pinned[1]}" in (REPO / "src/protops_launchers/skyclient.py").read_text() or f"({pinned[1]}" in (REPO / "src/protops_launchers/skyclient.py").read_text()
    assert "pip check" in dockerfile and "-c /tmp/locked.txt" in dockerfile   # a conflict fails the build, never an API pin silently


def test_the_image_has_the_tools_skypilot_shells_out_to():
    """SkyPilot refuses a job without rsync and reaches its VMs over ssh; the slim Python base has neither."""
    dockerfile = (REPO / "Dockerfile").read_text()
    for package in ("rsync", "openssh-client"):
        assert re.search(rf"apt-get install[^\n]*\b{package}\b", dockerfile), package
