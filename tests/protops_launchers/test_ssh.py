"""The ssh launcher with a fake `ssh`: what it asks the lab box, what it starts there,
and how it fails. The real-ssh path is tested against an sshd container (test_ssh_sshd.py)."""

import subprocess

import pytest

from protops_launchers import LauncherError
from protops_launchers.ssh import SshLauncher

PROBE = """host=lab-1
uid=1001 gid=1001
socket_gid=998
env_file=/home/alice/.protops.env
env:PROTOPS_API_URL=http://lab-hub:8000
gpu:0, NVIDIA A10G
gpu:1, NVIDIA A10G
"""
TOKEN = "prt1.SECRETPAYLOAD.SIGNATURE"
ENV = {"PROTOPS_USER": "alice", "PROTOPS_API_TOKEN": TOKEN}   # what the API's launcher hands over: a run token


class FakeSsh:
    """Answers the probe with `probe`, then records every script it is asked to run."""

    def __init__(self, probe=PROBE, start_code=0, start_err=""):
        self.probe, self.start_code, self.start_err = probe, start_code, start_err
        self.calls = []

    def __call__(self, target, command, timeout=60, input=None):
        self.calls.append((target, command))
        self.inputs = [*getattr(self, "inputs", []), input]
        if "echo host=" in command:
            return subprocess.CompletedProcess([], 0 if self.probe is not None else 255, self.probe or "",
                                               "" if self.probe is not None else "ssh: connect to host lab-1: refused")
        if "docker run" in command:
            return subprocess.CompletedProcess([], self.start_code, "", self.start_err)
        if "docker inspect" in command:
            return subprocess.CompletedProcess([], 0, "running\n", "")
        if "docker logs" in command:
            return subprocess.CompletedProcess([], 0, "line 1\nline 2\n", "")
        return subprocess.CompletedProcess([], 0, "", "")


def started(fake):
    """The `docker run` line of the start script."""
    [script] = [command for _, command in fake.calls if "docker run" in command]
    return next(line for line in script.splitlines() if line.startswith("docker run"))


def test_start_runs_the_runner_on_the_lab_box_with_its_own_settings_and_gpus():
    fake = FakeSsh()
    launcher = SshLauncher("alice@lab-1", image="protops:abc", ssh=fake)

    ref = launcher.start("RUN-8", ["--run", "RUN-8", "--n-parallel", "2"],
                         {**ENV, "DATABASE_URL": "postgresql://laptop-only", "RUNNER_HOST": "laptop"})

    assert ref.startswith("alice@lab-1:protops-runner-RUN-8-")
    line = started(fake)
    assert "-e PROTOPS_API_URL=http://lab-hub:8000" in line                # the box says where the API is
    assert "laptop-only" not in line and "RUNNER_HOST=laptop" not in line   # nothing location-specific from here
    assert "-e RUNNER_HOST=lab-1" in line and "-e RUNNER_GPUS=0,1" in line and "-e RUNNER_GPU_TYPE=A10G" in line
    assert "-e PROTOPS_USER=alice" in line and "-e PROTOPS_LAUNCHER=ssh" in line
    assert f"-e PROTOPS_LAUNCH_REF={ref}" in line
    assert "--user 1001:1001" in line and "--group-add 998" in line
    assert "STORAGE" not in line and "DATABASE_URL" not in line             # no storage, no database (K8)
    assert line.endswith("protops:abc runner --run RUN-8 --n-parallel 2 >/dev/null")


def test_the_lab_boxs_env_file_wins_over_what_the_launcher_detects():
    fake = FakeSsh(PROBE + "env:RUNNER_GPUS=1\nenv:RUNNER_HOST=lab-1.lab\n")
    SshLauncher("alice@lab-1", ssh=fake).start("RUN-8", ["--run", "RUN-8"], ENV)

    line = started(fake)
    assert "-e RUNNER_GPUS=1" in line and "-e RUNNER_HOST=lab-1.lab" in line   # the file's lines, not the detected ones


def test_a_cpu_box_runs_with_no_gpus():
    probe = "\n".join(l for l in PROBE.splitlines() if not l.startswith("gpu:"))
    fake = FakeSsh(probe)
    SshLauncher("alice@lab-1", ssh=fake).start("RUN-8", ["--run", "RUN-8"], ENV)

    assert "-e RUNNER_GPUS=none" in started(fake) and "RUNNER_GPU_TYPE" not in started(fake)


def test_no_env_file_on_the_lab_box_is_refused_with_what_to_do():
    probe = "\n".join(l for l in PROBE.splitlines() if not l.startswith(("env_file", "env:")))
    with pytest.raises(LauncherError, match=r"lab-1 doesn't say where the API is.*PROTOPS_API_URL=http://<api host>:8000"):
        SshLauncher("alice@lab-1", ssh=FakeSsh(probe)).start("RUN-8", ["--run", "RUN-8"], ENV)


def test_an_unreachable_box_says_so():
    with pytest.raises(LauncherError, match="can't ssh to alice@lab-1 to look at the machine: ssh: connect"):
        SshLauncher("alice@lab-1", ssh=FakeSsh(probe=None)).start("RUN-8", ["--run", "RUN-8"], ENV)


def test_a_missing_runner_image_on_the_box_says_how_to_ship_it():
    fake = FakeSsh(start_code=3, start_err="protops:latest isn't on alice@lab-1 and has no registry to come from: …")
    with pytest.raises(LauncherError, match="couldn't start a runner: protops:latest isn't on alice@lab-1"):
        SshLauncher("alice@lab-1", ssh=fake).start("RUN-8", ["--run", "RUN-8"], ENV)


def test_stop_alive_and_logs_go_to_the_box_in_the_launch_ref():
    fake = FakeSsh()
    launcher = SshLauncher("someone@elsewhere", ssh=fake)
    ref = "alice@lab-1:protops-runner-RUN-8-abc123"

    assert launcher.alive(ref) and launcher.logs(ref) == ["line 1", "line 2"] and launcher.stop(ref)
    assert {target for target, _ in fake.calls} == {"alice@lab-1"}
    assert all("protops-runner-RUN-8-abc123" in command for _, command in fake.calls)


def test_shell_opens_a_terminal_on_the_box():
    argv = SshLauncher("alice@lab-1").shell_command("protops-model-RUN-8-SHD-1")
    assert argv[:7] == ["ssh", "-t", "alice@lab-1", "docker", "exec", "-it", "protops-model-RUN-8-SHD-1"]


def test_an_unreachable_box_is_never_mistaken_for_a_stopped_runner():
    def down(target, command, timeout=60):
        return subprocess.CompletedProcess([], 255, "", "ssh: connect to host lab-1 port 22: No route to host")

    launcher = SshLauncher("alice@lab-1", ssh=down)
    for check in (launcher.alive, launcher.stop, launcher.logs):
        with pytest.raises(LauncherError, match="can't ssh to alice@lab-1: ssh: connect to host lab-1"):
            check("alice@lab-1:protops-runner-RUN-8-abc123")


# ---- the run token: the box holds a token and an address, nothing else ----------------------

def test_the_token_goes_to_the_box_on_stdin_and_is_in_no_command_line():
    fake = FakeSsh()
    SshLauncher("alice@lab-1", image="protops:abc", ssh=fake).start("RUN-8", ["--run", "RUN-8"], ENV)

    assert all(TOKEN not in command and "SECRETPAYLOAD" not in command for _, command in fake.calls)   # not in argv
    [stdin] = [given for given in fake.inputs if given]
    assert stdin == f"PROTOPS_API_TOKEN={TOKEN}\n"
    assert "--env-file /dev/stdin" in started(fake)


def test_the_box_passes_its_own_address_not_the_callers_and_never_the_rest_of_its_env_file():
    fake = FakeSsh(PROBE + "env:STORAGE_TARGET=local\nenv:DATABASE_URL=postgresql://box-only\n")
    SshLauncher("alice@lab-1", ssh=fake).start("RUN-8", ["--run", "RUN-8"],
                                             {**ENV, "PROTOPS_API_URL": "http://localhost:8000"})   # the caller's own, not for the box
    line = started(fake)
    assert "-e PROTOPS_API_URL=http://lab-hub:8000" in line and "localhost:8000" not in line
    assert "STORAGE" not in line and "box-only" not in line and "--env-file /home/alice/.protops.env" not in line


def test_without_a_run_token_nothing_is_started():
    fake = FakeSsh()
    with pytest.raises(LauncherError, match="needs a run token"):
        SshLauncher("alice@lab-1", ssh=fake).start("RUN-8", ["--run", "RUN-8"], {"PROTOPS_USER": "alice"})
    assert fake.calls == []   # not even a probe
