"""Log lines carry a time: local for the general scripts, UTC (with a Z) for the cloud scripts."""

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def stamp(lib: str, env: dict | None = None) -> str:
    done = subprocess.run(["bash", "-c", f'REPO={REPO}; source {lib}; log hello'], capture_output=True, text=True,
                          cwd=REPO, env={"PATH": "/usr/bin:/bin", **(env or {})})
    return done.stderr.strip()


def test_the_general_scripts_log_local_time_without_a_zone_mark():
    assert re.match(r"^\d\d:\d\d:\d\d \[", stamp("scripts/lib.sh"))


def test_the_cloud_scripts_log_utc_marked_with_a_z():
    line = stamp("scripts/lib.sh", {"LOG_UTC": "1"})
    assert re.match(r"^\d\d:\d\d:\d\dZ \[", line)
    assert "LOG_UTC=1" in (REPO / "scripts/cloud/lib.sh").read_text()   # and the cloud scripts turn it on before sourcing lib.sh
