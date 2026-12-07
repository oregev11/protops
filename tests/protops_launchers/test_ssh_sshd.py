"""The ssh launcher against a real sshd: a container standing in for the lab box.

The stand-in (`tests/fixtures/sshd`) is sshd + the docker CLI on the host's Docker socket, like a
lab box, so the runner containers it starts are the host's. The "runner image" is a tiny sleeper
(it prints its environment and waits) or an image without a `runner` command (it dies at once),
so this tests the launcher, not protops' runner. Needs Docker; skipped without it.
"""

import os
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from protops_launchers import LauncherError
from protops_launchers.ssh import SshLauncher

pytestmark = pytest.mark.integration

FIXTURE = Path(__file__).parents[1] / "fixtures" / "sshd"
# The box's env file: where the API is, and (left on the box) lines no runner may receive.
LAB_ENV = "PROTOPS_API_URL=http://lab-hub:8000\nRUNNER_GPUS=none\nDATABASE_URL=postgresql+psycopg2://u:p@db.lab:5432/protops\nSTORAGE_TARGET=s3\nSTORAGE_S3_BUCKET=lab"
ENV = {"PROTOPS_USER": "alice", "PROTOPS_API_TOKEN": "prt1.stdin.TOKEN"}   # what the API's launcher hands over


def docker(*args, check=True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=300)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def images():
    if shutil.which("docker") is None or docker("info", check=False).returncode != 0:
        pytest.skip("needs Docker")
    tag = uuid.uuid4().hex[:6]
    sshd, sleeper, crasher = (f"protops-test-{kind}:{tag}" for kind in ("sshd", "sleeper", "crasher"))
    docker("build", "-q", "-t", sshd, str(FIXTURE))
    for image, script in ((sleeper, 'echo runner args: \\"$@\\"; env | sort; exec sleep 300'),
                          (crasher, "echo protops runner: lab-1 can not reach the DB; exit 1")):
        subprocess.run(["docker", "build", "-q", "-t", image, "-"], text=True, check=True, capture_output=True,
                       timeout=300, input=f'FROM alpine:3.20\nENTRYPOINT ["sh", "-c", "{script}", "--"]\n')
    yield sshd, sleeper, crasher
    docker("rmi", "-f", sshd, sleeper, crasher, check=False)


@pytest.fixture
def lab(images, tmp_path):
    """A running stand-in lab box; returns `(launcher factory, network)`. Cleans up every runner it started."""
    sshd, sleeper, crasher = images
    key = tmp_path / "id"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    name, network = f"protops-test-lab-{uuid.uuid4().hex[:6]}", f"protops-test-{uuid.uuid4().hex[:6]}"
    old = os.environ.get("PROTOPS_SSH_OPTIONS")

    def start_box(lab_env: str) -> None:
        # Docker Desktop (WSL) sometimes refuses a free-looking host port: "ports are not available ... /forwards/expose
        # returned unexpected status: 500". Pick another port and try again; any other failure is a real one.
        for attempt in range(5):
            port = _free_port()
            ran = docker("run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:22", "-v", "/var/run/docker.sock:/var/run/docker.sock",
                         "-e", f"AUTHORIZED_KEY={(tmp_path / 'id.pub').read_text().strip()}", "-e", f"LAB_ENV={lab_env}", sshd, check=False)
            if ran.returncode == 0:
                break
            docker("rm", "-f", name, check=False)
            if "ports are not available" not in ran.stderr or attempt == 4:
                raise RuntimeError(f"docker run of the stand-in lab box failed: {ran.stderr}")
        os.environ["PROTOPS_SSH_OPTIONS"] = (f"-p {port} -i {key} -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
                                             f"-o LogLevel=ERROR")
        for _ in range(150):
            if subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o",
                               "UserKnownHostsFile=/dev/null", "-p", str(port), "-i", str(key), "lab@127.0.0.1",
                               "true"], capture_output=True).returncode == 0:
                return
            time.sleep(0.2)
        raise RuntimeError(f"sshd never came up: {docker('logs', name, check=False).stderr}")

    started = []

    def make(image=sleeper, lab_env=LAB_ENV):
        image = crasher if image == "crasher" else image
        if not started:
            start_box(lab_env)
            started.append(name)
        return SshLauncher("lab@127.0.0.1", image=image, network=network)

    yield make, network
    for container in docker("ps", "-aq", "--filter", f"network={network}", check=False).stdout.split():
        docker("rm", "-f", container, check=False)
    docker("rm", "-f", name, check=False)
    docker("network", "rm", network, check=False)
    if old is None:
        os.environ.pop("PROTOPS_SSH_OPTIONS", None)
    else:
        os.environ["PROTOPS_SSH_OPTIONS"] = old


def test_start_alive_logs_stop_on_the_lab_box_and_the_token_arrives_on_stdin_only(lab):
    """A real ssh and a real `docker run --env-file /dev/stdin`: the token is in the container's environment, was in
    no command line, and the box's DATABASE_URL / STORAGE lines stay on the box (K8)."""
    make, _ = lab
    launcher = make()

    ref = launcher.start("RUN-8", ["--run", "RUN-8", "--n-parallel", "2"], {**ENV, "DATABASE_URL": "postgresql://laptop"})

    assert ref.startswith("lab@127.0.0.1:protops-runner-RUN-8-")
    for _ in range(60):   # generous: Docker is slow while the rest of the suite runs
        lines = launcher.logs(ref)
        if any(line.startswith("PROTOPS_API_TOKEN=") for line in lines):
            break
        time.sleep(0.5)
    assert launcher.alive(ref)
    assert "runner args: runner --run RUN-8 --n-parallel 2" in lines
    assert "PROTOPS_API_TOKEN=prt1.stdin.TOKEN" in lines and "PROTOPS_API_URL=http://lab-hub:8000" in lines
    assert not any(line.startswith(("DATABASE_URL=", "STORAGE_")) for line in lines)   # neither the box's nor the laptop's
    assert "PROTOPS_USER=alice" in lines and "PROTOPS_LAUNCHER=ssh" in lines and f"PROTOPS_LAUNCH_REF={ref}" in lines
    assert "RUNNER_GPUS=none" in lines and any(line.startswith("RUNNER_HOST=") for line in lines)
    ps = docker("exec", "-i", docker("ps", "-q", "--filter", "name=protops-test-lab").stdout.split()[0], "ps", "aux",
                check=False).stdout
    assert "prt1.stdin.TOKEN" not in ps                                   # nobody on the box can read it off a command line

    assert launcher.stop(ref) and not launcher.alive(ref)
    assert not launcher.stop(ref)   # nothing left to stop


def test_a_runner_that_dies_at_startup_leaves_its_last_lines(lab):
    make, _ = lab
    launcher = make(image="crasher")   # prints why, then exits 1

    ref = launcher.start("RUN-8", ["--run", "RUN-8"], ENV)

    for _ in range(60):
        if not launcher.alive(ref):
            break
        time.sleep(0.5)
    assert not launcher.alive(ref)
    assert launcher.logs(ref) == ["protops runner: lab-1 can not reach the DB"]


def test_a_box_that_does_not_say_where_the_api_is_is_refused(lab):
    make, _ = lab
    with pytest.raises(LauncherError, match="lab@127.0.0.1 doesn't say where the API is"):
        make(lab_env="").start("RUN-8", ["--run", "RUN-8"], ENV)


def test_a_missing_runner_image_on_the_box_says_how_to_ship_it(lab):
    make, _ = lab
    with pytest.raises(LauncherError, match="protops-nonexistent:0 isn't on lab@127.0.0.1 and has no registry to "
                                            "come from: .* Ship it: protops images push protops-nonexistent --to ssh:"):
        make(image="protops-nonexistent:0").start("RUN-8", ["--run", "RUN-8"], ENV)


def test_an_image_is_shipped_to_the_box_over_ssh(lab, images):
    from protops_launchers.images import push

    make, _ = lab
    make()   # the box is up
    _, sleeper, _ = images

    assert push(sleeper, "ssh:lab@127.0.0.1") == f"ssh:lab@127.0.0.1 {sleeper}"   # docker save | ssh … docker load
