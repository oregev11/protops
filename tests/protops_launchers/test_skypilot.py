"""The skypilot launcher against a fake SkyClient: the job it describes, the script every VM runs, and
its seam to SkyPilot. Provisional until the live spike: nothing here talks to a cloud."""

import sys
import types

import pytest

from protops_launchers import LauncherError, get_launcher
from protops_launchers.skyclient import JobSpec, RealSkyClient, SkyUnavailable
from protops_launchers.skypilot import APT_TRIES, INSTALL_AWS_CLI, SkyPilotLauncher, estimate_usd_per_hour
from tests.protops_launchers.fakes import FakeSkyClient

ENV = {"AWS_REGION": "eu-west-1", "PROTOPS_REGISTRY": "123.dkr.ecr.eu-west-1.amazonaws.com/protops"}
CALL = {"PROTOPS_API_URL": "https://api.example.org", "PROTOPS_API_TOKEN": "prt1.payload.mac", "PROTOPS_USER": "alice"}   # what the API hands over


def launcher(client, gpu="A10G", **env):
    return SkyPilotLauncher(client, gpu=gpu, image="123.dkr.ecr.eu-west-1.amazonaws.com/protops:abc123def456", env={**ENV, **env})


def test_n_parallel_is_num_nodes_and_the_run_s_gpu_is_the_accelerator():
    client = FakeSkyClient()

    ref = launcher(client).start("RUN-9", ["--run", "RUN-9", "--n-parallel", "4"], CALL)

    [(job, record)] = client.jobs.items()
    spec = record["spec"]
    assert ref == f"{job}/0" and job.startswith("protops-RUN-9-")
    assert (spec.nodes, spec.accelerators, spec.use_spot, spec.infra) == (4, "A10G:1", False, None)


@pytest.mark.parametrize("gpu, accelerators", [(None, None), ("any", "T4:1"), ("A10G", "A10G:1"), ("A100:4", "A100:4")])
def test_accelerators_follow_the_gpu_spec(gpu, accelerators):
    client = FakeSkyClient()
    launcher(client, gpu=gpu).start("RUN-9", ["--run", "RUN-9"], CALL)
    assert next(iter(client.jobs.values()))["spec"].accelerators == accelerators


def test_spot_and_infra_come_from_the_flag_and_env():
    client = FakeSkyClient()
    launcher(client, PROTOPS_SKY_INFRA="aws/us-east-1").start("RUN-9", ["--run", "RUN-9", "--spot"], CALL)
    spec = next(iter(client.jobs.values()))["spec"]
    assert spec.use_spot and spec.infra == "aws/us-east-1"
    assert "--spot" not in spec.run   # SkyPilot's flag, not the runner's


def test_every_vm_runs_one_plain_runner_that_knows_only_the_api():
    client = FakeSkyClient()
    launcher(client).start("RUN-9", ["--run", "RUN-9", "--n-parallel", "2", "--max-lifetime", "7200s"], CALL)
    script = next(iter(client.jobs.values()))["spec"].run

    assert 'RUNNER_HOST=protops-RUN-9-' in script and "$SKYPILOT_NODE_RANK" in script
    assert "aws ecr get-login-password --region eu-west-1 | docker login --username AWS --password-stdin 123.dkr.ecr.eu-west-1.amazonaws.com" in script
    docker_run = script.splitlines()[-1].strip()
    assert docker_run.startswith("docker run --rm --name protops-runner")             # in the foreground: the job lasts as long as the runner
    assert "--env-file /dev/stdin" in docker_run and "-e PROTOPS_LAUNCHER=skypilot" in docker_run
    assert "-e PROTOPS_API_URL=https://api.example.org" in docker_run
    assert docker_run.endswith("123.dkr.ecr.eu-west-1.amazonaws.com/protops:abc123def456 runner --run RUN-9 --max-lifetime 7200s")
    assert "--n-parallel" not in docker_run                                           # no parent: SkyPilot is the parallelism
    assert "DATABASE_URL" not in script and "STORAGE_" not in script and "ssm" not in script   # K8: no DB, no storage on a VM
    assert "prt1.payload.mac" not in script and "$PROTOPS_API_TOKEN" in script         # the token is a SkyPilot secret, read on the VM
    spec = next(iter(client.jobs.values()))["spec"]
    assert spec.secrets == {"PROTOPS_API_TOKEN": "prt1.payload.mac"} and "PROTOPS_API_TOKEN" not in spec.envs


def test_the_vm_reports_its_price_for_the_budget():
    client = FakeSkyClient()
    launcher(client, gpu="A10G").start("RUN-9", ["--run", "RUN-9", "--spot"], CALL)
    run = next(iter(client.jobs.values()))["spec"].run
    assert "-e RUNNER_SPOT=1" in run and "-e RUNNER_USD_PER_HOUR=0.64" in run and "-e RUNNER_GPU_TYPE=A10G" in run

    client = FakeSkyClient()
    launcher(client, gpu="A10G", PROTOPS_SKY_USD_PER_HOUR="1.10").start("RUN-9", ["--run", "RUN-9"], CALL)
    assert "-e RUNNER_USD_PER_HOUR=1.10" in next(iter(client.jobs.values()))["spec"].run


def test_estimates_are_per_gpu_and_spot_is_cheaper():
    assert estimate_usd_per_hour("A10G", spot=False, gpu="A10G") == 1.6
    assert estimate_usd_per_hour("A10G", spot=True, gpu="A10G:2") == 1.28
    assert estimate_usd_per_hour(None, spot=False, gpu=None) == 0.4          # a CPU VM
    assert estimate_usd_per_hour("MYSTERY", spot=False, gpu="MYSTERY") == 6.0   # unknown GPUs count as the dearest common one


def test_alive_follows_the_job_status_and_stop_cancels_the_whole_job():
    client = FakeSkyClient()
    sky = launcher(client)
    ref = sky.start("RUN-9", ["--run", "RUN-9", "--n-parallel", "2"], CALL)
    job = ref.rpartition("/")[0]

    for status, alive in (("PENDING", True), ("RUNNING", True), ("RECOVERING", True), ("SUCCEEDED", False),
                          ("FAILED", False), ("FAILED_NO_RESOURCE", False)):
        client.jobs[job]["status"] = status
        assert sky.alive(ref) is alive, status
    assert sky.alive(f"{job}/1") is False                  # (FAILED_NO_RESOURCE above)
    client.jobs[job]["status"] = "RUNNING"
    assert sky.alive(f"{job}/1") and sky.stop(f"{job}/1") and client.jobs[job]["cancelled"]   # any node's ref reaches the job
    assert not sky.stop(ref.replace(job, "protops-gone")) and not sky.alive("protops-gone/0") and sky.logs("protops-gone/0") == []


def test_logs_are_the_jobs_last_lines():
    client = FakeSkyClient()
    sky = launcher(client)
    ref = sky.start("RUN-9", ["--run", "RUN-9"], CALL)
    client.end(ref.rpartition("/")[0], "FAILED", log=["pulling image", "protops runner: can't reach the DB"])
    assert sky.logs(ref) == ["pulling image", "protops runner: can't reach the DB"]


def test_a_refused_job_is_a_launcher_error_and_a_missing_skypilot_says_how_to_install(monkeypatch):
    client = FakeSkyClient()
    client.fail_with = RuntimeError("no GPU quota in us-east-1")
    with pytest.raises(LauncherError, match="SkyPilot refused the job for RUN-9: no GPU quota"):
        launcher(client).start("RUN-9", ["--run", "RUN-9"], CALL)

    monkeypatch.setitem(sys.modules, "sky", None)   # `import sky` fails
    with pytest.raises(LauncherError, match=r'pip install "skypilot\[aws\]"'):
        SkyPilotLauncher(gpu=None, env=ENV).start("RUN-9", ["--run", "RUN-9"], CALL)


@pytest.mark.parametrize("url", ["http://localhost:8000", "http://host.docker.internal:8000", "http://127.0.0.1:8000"])
def test_a_local_api_address_is_refused_because_a_cloud_vm_cannot_reach_it(url):
    client = FakeSkyClient()
    with pytest.raises(LauncherError, match="cloud VMs can't reach .*PROTOPS_RUNNER_API_URL"):
        launcher(client).start("RUN-9", ["--run", "RUN-9"], {**CALL, "PROTOPS_API_URL": url})
    assert client.jobs == {}                              # nothing rented


def test_without_a_token_nothing_is_rented():
    client = FakeSkyClient()
    with pytest.raises(LauncherError, match="needs PROTOPS_API_URL and a run token"):
        launcher(client).start("RUN-9", ["--run", "RUN-9"], {"PROTOPS_API_URL": "https://api.example.org"})
    assert client.jobs == {}


def test_run_shell_is_ssh_to_the_node_then_docker_exec():
    sky = SkyPilotLauncher(FakeSkyClient(), target="protops-RUN-9-3f2a9c/1", env={"PROTOPS_SKY_SSH_KEY": "/k/sky-key"})

    argv = sky.shell_command("protops-model-RUN-9-SHD-2")

    assert argv[:7] == ["ssh", "-t", "-o", "StrictHostKeyChecking=accept-new", "-i", "/k/sky-key", "ubuntu@203.0.113.11"]
    assert argv[7:11] == ["docker", "exec", "-it", "protops-model-RUN-9-SHD-2"]
    assert "exec bash || exec sh" in argv[-1]


def test_run_shell_says_why_it_cannot_reach_a_node():
    with pytest.raises(LauncherError, match="needs to know which node"):
        SkyPilotLauncher(FakeSkyClient(), env={}).shell_command("c")

    class Gone(FakeSkyClient):
        def node_address(self, name, rank):
            return None

    with pytest.raises(LauncherError, match="has no address to ssh to: is the job still running"):
        SkyPilotLauncher(Gone(), target="protops-RUN-9-x/0", env={}).shell_command("c")


def test_it_is_a_registered_launcher_that_rents():
    sky = get_launcher("skypilot", gpu="A10G", target="ignored")
    assert sky.name == "skypilot" and sky.rents_machines and sky.gpu == "A10G"


def test_the_real_client_speaks_skypilot_0_14s_api(monkeypatch):
    """A stub `sky` with 0.14.0's shapes: Task/Resources keyword arguments, request ids resolved by `sky.get`."""
    calls = []

    class Status:
        name = "RUNNING"

    sky = types.SimpleNamespace(
        Resources=lambda **kw: ("resources", kw), Task=lambda **kw: ("task", kw),
        get=lambda request: request(),
        jobs=types.SimpleNamespace(
            launch=lambda task, name: lambda: calls.append(("launch", task, name)),
            queue=lambda refresh: lambda: [types.SimpleNamespace(job_name="protops-RUN-9-abc", status=Status())],
            cancel=lambda name: lambda: calls.append(("cancel", name)),
            tail_logs=lambda name, follow, tail, output_stream: output_stream.write("one\ntwo\n")))
    monkeypatch.setitem(sys.modules, "sky", sky)
    client = RealSkyClient()

    client.launch(JobSpec(name="protops-RUN-9-abc", nodes=2, run="echo hi", accelerators="T4:1", use_spot=True, infra="aws"))
    [(_, (kind, task), name)] = calls
    assert (kind, name) == ("task", "protops-RUN-9-abc")
    assert task["num_nodes"] == 2 and task["run"] == "echo hi"
    assert task["resources"] == ("resources", {"infra": "aws", "accelerators": "T4:1", "cpus": None, "memory": None, "use_spot": True})
    calls.clear()
    client.launch(JobSpec(name="protops-RUN-9-cpu", nodes=1, run="echo hi", cpus="4+", memory="8+"))   # a CPU run
    assert calls[0][1][1]["resources"] == ("resources", {"infra": None, "accelerators": None, "cpus": "4+", "memory": "8+", "use_spot": None})
    assert client.status("protops-RUN-9-abc") == "RUNNING" and client.status("other") is None
    assert client.logs("protops-RUN-9-abc", 2) == ["one", "two"] and client.logs("other") == []
    assert client.cancel("protops-RUN-9-abc") and not client.cancel("other")
    Status.name = "STARTING"   # a job that has not started has no logs, and tail_logs would block until it does
    [line] = client.logs("protops-RUN-9-abc", 2)
    assert "STARTING" in line and "no logs yet" in line


def test_a_hub_that_never_rented_a_vm_has_no_jobs_instead_of_an_error(monkeypatch):
    """Before the first rented run SkyPilot has no jobs controller and `queue` raises; cancelling a queued run must still work."""
    class ClusterNotUpError(Exception):
        pass

    def queue(refresh):
        def request():
            raise ClusterNotUpError("No in-progress managed jobs.")
        return request

    sky = types.SimpleNamespace(get=lambda request: request(), jobs=types.SimpleNamespace(queue=queue))
    monkeypatch.setitem(sys.modules, "sky", sky)
    client = RealSkyClient()

    assert client.cancel("protops-RUN-9-abc") is False
    assert client.status("protops-RUN-9-abc") is None and client.job_names("protops-RUN-9") == []


def test_the_vm_script_is_valid_bash():
    import subprocess

    client = FakeSkyClient()
    launcher(client).start("RUN-9", ["--run", "RUN-9", "--n-parallel", "2"], CALL)
    script = next(iter(client.jobs.values()))["spec"].run

    assert subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).returncode == 0


def run_install(tmp_path, failures):
    """Run the AWS CLI install step with a `sudo` that fails `failures` times (a mirror answering 503), then works; no real pauses."""
    (tmp_path / "sudo").write_text('#!/bin/bash\necho x >> "$CALLS"\n[ "$(wc -l < "$CALLS")" -gt "$FAIL_FIRST" ]\n')
    (tmp_path / "sleep").write_text("#!/bin/bash\n")
    for name in ("sudo", "sleep"):
        (tmp_path / name).chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    import os
    import subprocess
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALLS": str(calls), "FAIL_FIRST": str(failures)}
    done = subprocess.run(["bash", "-c", f"set -euo pipefail; {INSTALL_AWS_CLI}; echo installed"], env=env, text=True, capture_output=True)
    return done, len(calls.read_text().splitlines())


def test_the_vm_installs_the_aws_cli_through_mirror_errors_by_trying_again(tmp_path):
    done, calls = run_install(tmp_path, failures=3)   # `update` fails 3 times, then both steps work: 3 failed tries, then update + install

    assert done.returncode == 0 and "installed" in done.stdout
    assert calls == 3 + 2


def test_the_vm_gives_up_after_ten_tries_with_a_message_and_a_failed_job(tmp_path):
    done, calls = run_install(tmp_path, failures=10**6)

    assert APT_TRIES == 10 and done.returncode == 1 and "installed" not in done.stdout
    assert calls == 10 and "apt could not install awscli after 10 tries" in done.stderr


def test_the_script_only_installs_the_cli_when_it_is_missing():
    client = FakeSkyClient()
    launcher(client).start("RUN-9", ["--run", "RUN-9"], CALL)
    script = next(iter(client.jobs.values()))["spec"].run

    assert "command -v aws >/dev/null || { for try in $(seq 1 10);" in script and "Acquire::Retries=5" in script


def test_the_start_wait_is_long_by_default_and_set_by_env():
    assert SkyPilotLauncher(FakeSkyClient(), env={}).start_timeout_s == 1800.0
    assert SkyPilotLauncher(FakeSkyClient(), env={"PROTOPS_SKY_START_TIMEOUT": "45m"}).start_timeout_s == 2700.0


def test_stop_run_cancels_every_active_job_of_the_run_even_when_protops_never_learned_their_names():
    """`run cancel` for a start that never registered a runner left a job relaunching a T4 for 20 minutes."""
    client = FakeSkyClient()
    sky = launcher(client)
    first = sky.start("RUN-9", ["--run", "RUN-9"], CALL).rpartition("/")[0]
    second = sky.start("RUN-9", ["--run", "RUN-9"], CALL).rpartition("/")[0]
    other = sky.start("RUN-10", ["--run", "RUN-10"], CALL).rpartition("/")[0]
    client.jobs[first]["status"] = "PENDING"
    client.jobs[second]["status"] = "FAILED"

    assert sky.stop_run("RUN-9") == 1                       # the failed one is over; RUN-10 is not RUN-9's
    assert client.jobs[first]["cancelled"] and not client.jobs[other]["cancelled"]
    assert sky.stop_run("RUN-9") == 0


def test_the_vm_installs_the_aws_cli_before_it_logs_in_to_ecr():
    """SkyPilot's VM image has Docker and drivers but no `aws`; the first run died on `aws: command not found`."""
    client = FakeSkyClient()
    launcher(client).start("RUN-9", ["--run", "RUN-9"], CALL)
    script = next(iter(client.jobs.values()))["spec"].run
    assert script.index("command -v aws") < script.index("aws ecr get-login-password") < script.index("docker pull")


def test_the_vm_runner_mounts_the_vm_registry_login_so_it_can_pull_the_model():
    client = FakeSkyClient()
    launcher(client).start("RUN-9", ["--run", "RUN-9"], CALL)
    assert "/home/ubuntu/.docker:/root/.docker:ro" in next(iter(client.jobs.values()))["spec"].run


def test_a_run_without_a_gpu_rents_a_small_cpu_vm_and_a_gpu_run_leaves_the_size_to_the_gpu():
    client = FakeSkyClient()
    launcher(client, gpu=None).start("RUN-9", ["--run", "RUN-9"], CALL)
    launcher(client, gpu="T4").start("RUN-10", ["--run", "RUN-10"], CALL)
    cpu, gpu = (job["spec"] for job in client.jobs.values())
    assert (cpu.accelerators, cpu.cpus, cpu.memory) == (None, "4+", "8+")
    assert (gpu.accelerators, gpu.cpus, gpu.memory) == ("T4:1", None, None)


def test_the_cpu_vm_size_can_be_set_on_the_api():
    client = FakeSkyClient()
    launcher(client, gpu=None, PROTOPS_SKY_CPUS="8+", PROTOPS_SKY_MEMORY="32+").start("RUN-9", ["--run", "RUN-9"], CALL)
    spec = next(iter(client.jobs.values()))["spec"]
    assert (spec.cpus, spec.memory) == ("8+", "32+")
