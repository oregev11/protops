"""The `skypilot` launcher: rent cloud GPU VMs for one run.

    API (PROTOPS_LAUNCHER=skypilot):  POST /runs/RUN-9/start  {runner_args: [--run RUN-9 --n-parallel 4 --spot]}
      └─ SkyPilot managed job "protops-RUN-9-3f2a9c": num_nodes=4 on the run's GPU (A10G → A10G:1)
           each VM:  docker login ECR  →  docker run protops:<sha> runner --run RUN-9      (PROTOPS_API_URL + the run token)
                     → claim the next free shard → model → … → none left → exit → SkyPilot ends the VM

`--n-parallel K` is SkyPilot's `num_nodes=K` (no parent runner): every VM runs a plain runner and they
cooperate through the API like any runners of one run. A reclaimed spot node is relaunched by SkyPilot; its new
runner takes a free shard (its old model is gone, so the shard restarts). The cost guards (`protops_service.guards`)
are applied by the API before this is called; the runner enforces `--max-lifetime` itself.

K8: a VM holds **no database, storage or SSM setting**. It gets two things: where the API is
(`PROTOPS_API_URL`, which must be reachable from the internet: not localhost) and a token for this run
(`PROTOPS_API_TOKEN`, sent as a SkyPilot *secret* and handed to the container on stdin, never in a command line).

Where things come from (flags + env of the API, never baked in):
- the run's GPU: the API passes it (`gpu=`); `any` → `PROTOPS_SKY_ANY_GPU` (default `T4:1`);
- `PROTOPS_SKY_INFRA` (`aws`, `aws/us-east-1`; default: SkyPilot's cheapest), `--spot` / `PROTOPS_SKY_SPOT=1`;
- the image: `PROTOPS_IMAGE` or this commit's pushed image (`images.runner_image`), pulled from `PROTOPS_REGISTRY` (ECR);
- `PROTOPS_SKY_START_TIMEOUT` (default `30m`): how long `runner start` waits for a runner to register; the CLI then
  stops the job, so a failed start never leaves VMs billing;
- the price the budget counts: `PROTOPS_SKY_USD_PER_HOUR` per VM, else a coarse planning estimate (`USD_PER_HOUR`).

A launch ref is `<job>/<rank>` (every node's runner registers its own); `stop` / `alive` / `logs` act on the whole
job. `run shell` goes through the node's ssh to `docker exec` (`PROTOPS_SKY_SSH_USER`, `PROTOPS_SKY_SSH_KEY`).
**Provisional until the live spike:** written from SkyPilot 0.14.0/0.14.1's API and run only against a fake client.
"""

import os
import shlex
import uuid
from urllib.parse import urlsplit

from protops_core.durations import parse_duration
from protops_core.gpus import gpu_count, parse_gpu
from protops_launchers.base import LOCAL_HOSTS, LauncherError, split_n_parallel
from protops_launchers.container import HOST_ALIAS, runner_container
from protops_launchers.images import runner_image
from protops_launchers.local import DEFAULT_NETWORK
from protops_launchers.skyclient import ACTIVE_STATUSES, JobSpec, RealSkyClient, SkyClient, SkyUnavailable

DEFAULT_START_TIMEOUT = "30m"
DEFAULT_ANY_GPU = "T4:1"
VM_DOCKER_CONFIG = "/home/ubuntu/.docker"   # where the VM script's `docker login` keeps the ECR login (SkyPilot's AWS image: user ubuntu)
# Planning estimates, $/h per GPU on-demand (us-east-1 list prices, rounded up); spot counts 40%. They only feed the budget guard:
# set PROTOPS_SKY_USD_PER_HOUR to your real price. The AWS bill, not this, is the truth (AWS Budgets).
# A run with no --gpu rents a plain CPU VM of this size (the mock model needs little; ESM-IF on CPU wants the memory):
DEFAULT_CPUS, DEFAULT_MEMORY = "4+", "8+"
USD_PER_HOUR = {"T4": 0.9, "L4": 1.2, "A10G": 1.6, "V100": 3.7, "A100": 6.0, "H100": 12.0, None: 0.4}
SPOT_FACTOR = 0.4


class SkyPilotLauncher:
    """Starts a runner on each VM of a SkyPilot managed job.

    Example:
        >>> SkyPilotLauncher(client, gpu="A10G").start("RUN-9", ["--run", "RUN-9", "--n-parallel", "2"], {"PROTOPS_API_URL": "https://api.example.org", "PROTOPS_API_TOKEN": "prt1.…"})
        'protops-RUN-9-3f2a9c/0'
    """

    name = "skypilot"
    rents_machines = True   # the API applies the cost guards (protops_service.guards) before `start`

    def __init__(self, client: SkyClient | None = None, *, gpu: str | None = None, image: str | None = None,
                 target: str | None = None, env: dict = os.environ):
        self._client, self.gpu, self.env = client, parse_gpu(gpu), env
        self.target = target   # `<job>/<rank>`: the node `shell_command` opens (from the shard's runner)
        self.image = image or runner_image()
        self.infra = env.get("PROTOPS_SKY_INFRA") or None
        self.registry = env.get("PROTOPS_REGISTRY") or None
        # How long `runner start` waits for a runner to register: the controller, the VM boot and the image pull take minutes.
        self.start_timeout_s = float(parse_duration(env.get("PROTOPS_SKY_START_TIMEOUT") or DEFAULT_START_TIMEOUT))

    @property
    def client(self) -> SkyClient:
        if self._client is None:
            try:
                self._client = RealSkyClient()
            except SkyUnavailable as exc:
                raise LauncherError(str(exc)) from None
        return self._client

    def start(self, run_hid: str, runner_args: list[str], env: dict[str, str]) -> str:
        """Submit the managed job (one VM per `--n-parallel`); returns `<job>/0`, the first node's launch ref.
        `env` carries `PROTOPS_API_URL` (public) and `PROTOPS_API_TOKEN`."""
        api_url, token = env.get("PROTOPS_API_URL"), env.get("PROTOPS_API_TOKEN")
        if not api_url or not token:
            raise LauncherError("a cloud runner needs PROTOPS_API_URL and a run token: start it through the API")
        if urlsplit(api_url).hostname in LOCAL_HOSTS | {HOST_ALIAS}:
            raise LauncherError(f"cloud VMs can't reach {api_url}: set PROTOPS_RUNNER_API_URL on the API to its public "
                                "https address (infra/aws creates the host)")
        nodes, args = split_n_parallel(runner_args)
        spot = "--spot" in args or self.env.get("PROTOPS_SKY_SPOT", "").lower() in ("1", "true", "yes")
        args = [arg for arg in args if arg != "--spot"]
        job = f"protops-{run_hid}-{uuid.uuid4().hex[:6]}"
        accelerators, gpu_type = self.accelerators()
        cpus, memory = self._cpu_size() if accelerators is None else (None, None)
        spec = JobSpec(name=job, nodes=nodes, accelerators=accelerators, use_spot=spot, infra=self.infra, cpus=cpus, memory=memory,
                       run=self.node_script(job, run_hid, args, env, gpu_type=gpu_type, spot=spot),
                       secrets={"PROTOPS_API_TOKEN": token})
        try:
            self.client.launch(spec)
        except LauncherError:
            raise
        except Exception as exc:
            raise LauncherError(f"SkyPilot refused the job for {run_hid}: {exc}") from exc
        return f"{job}/0"

    def stop(self, launch_ref: str) -> bool:
        """Cancel the whole job (SkyPilot tears its VMs down, the runners get SIGTERM first); False when SkyPilot
        has no such job. One node can't be stopped alone: that is `runners stop` on a `--n-parallel` job."""
        return self.client.cancel(self._job(launch_ref))

    def stop_run(self, run_hid: str) -> int:
        """Cancel every active job of the run and say how many: `run cancel` must stop VMs even when no runner ever
        registered, so protops never learned the job's name (such a job kept relaunching a T4 for 20 minutes)."""
        names = self.client.job_names(f"protops-{run_hid}-")
        return sum(self.client.cancel(name) for name in names)

    def alive(self, launch_ref: str) -> bool:
        return self.client.status(self._job(launch_ref)) in ACTIVE_STATUSES

    def logs(self, launch_ref: str) -> list[str]:
        return self.client.logs(self._job(launch_ref), 50)

    def shell_command(self, container: str) -> list[str]:
        """`ssh -t <user>@<node> docker exec -it <container>` with bash, or sh in an image without it, for the node
        in `target` (`<job>/<rank>`).

        Example:
            >>> SkyPilotLauncher(client, target="protops-RUN-9-3f2a9c/1").shell_command("protops-model-RUN-9-SHD-2")[:3]
            ['ssh', '-t', '-o']
        """
        if not self.target:
            raise LauncherError("a shell on a SkyPilot VM needs to know which node: it comes from the shard's runner")
        job, _, rank = self.target.rpartition("/")
        address = self.client.node_address(job, int(rank))
        if not address:
            raise LauncherError(f"{self.target} has no address to ssh to: is the job still running? (protops runners list)")
        key = self.env.get("PROTOPS_SKY_SSH_KEY") or os.path.expanduser("~/.ssh/sky-key")
        return ["ssh", "-t", "-o", "StrictHostKeyChecking=accept-new", "-i", key,
                f"{self.env.get('PROTOPS_SKY_SSH_USER') or 'ubuntu'}@{address}", "docker", "exec", "-it", container, "sh", "-c",
                shlex.quote("command -v bash >/dev/null && exec bash || exec sh")]

    # ---- what each VM runs ------------------------------------------------------------------

    def node_script(self, job: str, run_hid: str, runner_args: list[str], env: dict[str, str], *, gpu_type: str | None,
                    spot: bool) -> str:
        """The bash every VM runs (the same on all K): a registry login, then the runner container in the
        foreground, so the job lasts exactly as long as the runner. `$PROTOPS_API_TOKEN` is the SkyPilot secret."""
        region = self.env.get("AWS_REGION") or self.env.get("AWS_DEFAULT_REGION") or "us-east-1"
        price = self.env.get("PROTOPS_SKY_USD_PER_HOUR") or f"{estimate_usd_per_hour(gpu_type, spot, self.gpu):.2f}"
        static = {"PROTOPS_API_URL": env["PROTOPS_API_URL"], "PROTOPS_USER": env.get("PROTOPS_USER", ""),
                  "PROTOPS_LAUNCHER": self.name, "PROTOPS_MODEL_NETWORK": DEFAULT_NETWORK,
                  "RUNNER_SPOT": "1" if spot else "0", "RUNNER_USD_PER_HOUR": price, "RUNNER_GPU_TYPE": gpu_type or "",
                  **{key: env[key] for key in ("RUNNER_DRAIN_TIMEOUT_S",) if env.get(key)}}
        container = runner_container(self.image, run_hid, runner_args, {k: v for k, v in static.items() if v},
                                     name="protops-runner", network=DEFAULT_NETWORK, uid=0, gid=0, socket_gid=0,
                                     stdin_env=True, docker_config=VM_DOCKER_CONFIG)
        lines = [
            "set -euo pipefail",
            "GPUS=$(nvidia-smi --query-gpu=index --format=csv,noheader 2>/dev/null | paste -sd, - || true)",
            *([f"command -v aws >/dev/null || {{ {INSTALL_AWS_CLI}; }}",   # SkyPilot's image has Docker and drivers, no AWS CLI
               f"aws ecr get-login-password --region {shlex.quote(region)} | docker login --username AWS "
               f"--password-stdin {shlex.quote(self.registry.split('/')[0])}"] if self.registry else []),
            "docker network inspect protops >/dev/null 2>&1 || docker network create protops >/dev/null",
            f"docker pull -q {shlex.quote(self.image)} >/dev/null",
            # the per-node settings and the token reach the container on stdin (--env-file /dev/stdin), in no command line
            "{ echo \"PROTOPS_API_TOKEN=$PROTOPS_API_TOKEN\"; echo \"RUNNER_HOST=" + job + "-$SKYPILOT_NODE_RANK\"; "
            "echo \"PROTOPS_LAUNCH_REF=" + job + "/$SKYPILOT_NODE_RANK\"; echo \"RUNNER_GPUS=${GPUS:-none}\"; } | \\",
            "  " + shlex.join(container.docker_argv(detach=False)),
        ]
        return "\n".join(lines)

    def _cpu_size(self) -> tuple[str, str]:
        """The VM size of a run with no GPU: a small CPU machine, not SkyPilot's larger default (`'4+'` = at least 4)."""
        return self.env.get("PROTOPS_SKY_CPUS") or DEFAULT_CPUS, self.env.get("PROTOPS_SKY_MEMORY") or DEFAULT_MEMORY

    def accelerators(self) -> tuple[str | None, str | None]:
        """`('A10G:1', 'A10G')` for the run's GPU; `(None, None)` for a CPU run (a plain VM)."""
        if self.gpu is None:
            return None, None
        if self.gpu == "any":
            accelerators = self.env.get("PROTOPS_SKY_ANY_GPU") or DEFAULT_ANY_GPU
        else:
            accelerators = f"{self.gpu}:1" if ":" not in self.gpu else self.gpu
        return accelerators, accelerators.split(":")[0].upper()

    @staticmethod
    def _job(launch_ref: str) -> str:
        return launch_ref.rpartition("/")[0] or launch_ref


APT_TRIES = 10
# Several VMs booting at once all ask the regional Ubuntu mirror for the same packages, and it answers some with 503; one failure
# would end the whole job (`set -e`), so the install is tried `APT_TRIES` times with a growing, jittered pause.
INSTALL_AWS_CLI = (f"for try in $(seq 1 {APT_TRIES}); do "
                   "sudo apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=300 update -qq "
                   "&& sudo apt-get -o Acquire::Retries=5 -o DPkg::Lock::Timeout=300 install -y -qq awscli && break; "
                   f"[ \"$try\" -ge {APT_TRIES} ] && {{ echo \"apt could not install awscli after {APT_TRIES} tries\" >&2; exit 1; }}; "
                   "sleep $((try * 3 + RANDOM % 10)); done")


def estimate_usd_per_hour(gpu_type: str | None, spot: bool, gpu: str | None = None) -> float:
    """A coarse $/h for one VM, for the budget guard (not a bill): the GPU type's list price × its count, spot at 40%.

    Example:
        >>> estimate_usd_per_hour("A10G", spot=True, gpu="A10G:2")
        1.28
    """
    per_gpu = USD_PER_HOUR.get(gpu_type, USD_PER_HOUR["A100"]) if gpu_type else USD_PER_HOUR[None]
    price = per_gpu * max(gpu_count(gpu), 1)
    return round(price * (SPOT_FACTOR if spot else 1.0), 4)
