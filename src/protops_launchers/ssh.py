"""The `ssh` launcher: a runner container on a machine you reach over ssh, the lab box.

    laptop:  protops runner start --run RUN-8 --n-parallel 2 --launcher ssh --ssh alice@lab-1
      ──ssh──► lab-1: hostname, nvidia-smi, id, the Docker socket's group, ~/.protops.env?   (one probe)
      ──ssh──► lab-1: docker run -d --env-file /dev/stdin … protops:latest runner --run RUN-8 --n-parallel 2   (the token on stdin)

The runner and its models then live on the lab box, next to its GPUs if it has any (a CPU-only box
works): close the laptop and the run goes on. It is the same container the `local` launcher starts (`container.runner_container`),
with three differences:
- **Settings come from the lab box**, from its env file (`PROTOPS_SSH_ENV_FILE`, default
  `~/.protops.env`): only `PROTOPS_API_URL` (the API as the box reaches it) and its own `RUNNER_*`. The runner
  holds no database or storage setting (K8); its run token arrives on ssh's stdin, never in a command line.
- **The machine is the lab box**: `RUNNER_HOST` is its hostname and `RUNNER_GPUS` / `RUNNER_GPU_TYPE`
  come from its `nvidia-smi`, so every user's runners there share one host row and its GPU
  leases. The env file may set them itself; it wins.
- **The launch ref is `user@host:container`**, so `stop`, `logs` and `alive` find it again over ssh.

The target comes from `--ssh` or `PROTOPS_SSH_TARGET` (`user@host`, or a `Host` from your
`~/.ssh/config`); `PROTOPS_SSH_OPTIONS` adds ssh flags (`-p 2222 -i ~/.ssh/lab -J gateway`). It uses
your own ssh keys/agent (`BatchMode`: it never prompts) and stores nothing.
The runner image must already be on the lab box (`docker save protops:latest | ssh lab-1 docker load`;
`protops images push`).
"""

import os
import shlex
import subprocess
from collections.abc import Callable

from protops_compute.images import missing_image_message
from protops_launchers.base import LauncherError
from protops_launchers.container import DOCKER_SOCKET, runner_container
from protops_launchers.images import runner_image
from protops_launchers.local import DEFAULT_NETWORK, new_runner_name

DEFAULT_ENV_FILE = "~/.protops.env"
# What the caller passes on: who submitted, and the runner's own knobs. Never a database or storage setting, nor
# RUNNER_HOST/GPUS (they describe the caller's machine, not the box).
FORWARDED_ENV = ("PROTOPS_USER", "RUNNER_DRAIN_TIMEOUT_S")
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]


def ssh_argv(target: str, *, tty: bool = False, env: dict = os.environ) -> list[str]:
    """`ssh` with protops' options and yours (`PROTOPS_SSH_OPTIONS`, e.g. `-p 2222 -i ~/.ssh/lab -J gateway`),
    up to the target.

    Example:
        >>> ssh_argv("alice@lab-1", env={"PROTOPS_SSH_OPTIONS": "-p 2222"})
        ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-p', '2222', 'alice@lab-1']
    """
    return ["ssh", *(["-t"] if tty else SSH_OPTIONS), *shlex.split(env.get("PROTOPS_SSH_OPTIONS", "")), target]


def run_ssh(target: str, command: str, timeout: float = 60, input: str | None = None) -> subprocess.CompletedProcess:
    """Run `command` (one shell string) on `target` over ssh; never prompts for a password. `input` goes to the
    command's stdin: the way a secret reaches the box without being in any command line."""
    return subprocess.run([*ssh_argv(target), command], capture_output=True, text=True, timeout=timeout, input=input)


class SshLauncher:
    """Starts runners as containers on another machine's Docker, over ssh.

    Example:
        >>> SshLauncher("alice@lab-1").start("RUN-8", ["--run", "RUN-8"], {"PROTOPS_USER": "alice"})
        'alice@lab-1:protops-runner-RUN-8-3f2a9c'
    """

    name = "ssh"

    def __init__(self, target: str | None = None, *, image: str | None = None, network: str | None = None,
                 env_file: str | None = None, ssh: Callable[[str, str], subprocess.CompletedProcess] = run_ssh):
        self.target = target or os.environ.get("PROTOPS_SSH_TARGET")
        if not self.target:
            raise LauncherError("the ssh launcher needs a target: --ssh user@host (or PROTOPS_SSH_TARGET)")
        self.image = image or runner_image()   # PROTOPS_IMAGE, else this commit's pushed image, else protops:latest
        self.network = network or os.environ.get("PROTOPS_MODEL_NETWORK") or DEFAULT_NETWORK
        self.env_file = env_file or os.environ.get("PROTOPS_SSH_ENV_FILE") or DEFAULT_ENV_FILE
        self._ssh = ssh

    def start(self, run_hid: str, runner_args: list[str], env: dict[str, str]) -> str:
        """Start a runner container for `run_hid` on the target; returns `target:container`.

        The run token in `env["PROTOPS_API_TOKEN"]` goes to the container on ssh's stdin, never in a command line;
        the box's env file says where the API is (`PROTOPS_API_URL=`, as the box reaches it) and may set its own
        `RUNNER_*`. Nothing else in that file reaches the runner."""
        token = env.get("PROTOPS_API_TOKEN")
        if not token:
            raise LauncherError("a runner on the box needs a run token for its run: start it through the API "
                                "(`protops runner start`), which makes one")
        box = self.probe()
        name = new_runner_name(run_hid)
        environment = {key: env[key] for key in FORWARDED_ENV if env.get(key)}
        for key, value in (("RUNNER_HOST", box["host"]), ("RUNNER_GPUS", ",".join(box["gpus"]) or "none"),
                           ("RUNNER_GPU_TYPE", box["gpu_type"])):
            if value and key not in box["env"]:   # the lab box's env file wins
                environment[key] = value
        if "PROTOPS_API_URL" not in box["env"]:
            raise LauncherError(f"{self.target} doesn't say where the API is: put PROTOPS_API_URL=http://<api host>:8000 "
                                f"in {self.env_file} on the box (the address the box reaches it at)")
        environment.update({k: v for k, v in box["env"].items() if k.startswith("RUNNER_") or k == "PROTOPS_API_URL"})
        environment.update(PROTOPS_LAUNCHER=self.name, PROTOPS_LAUNCH_REF=f"{self.target}:{name}",
                           PROTOPS_MODEL_NETWORK=self.network, PROTOPS_LOCALHOST_ALIAS="host.docker.internal")
        spec = runner_container(self.image, run_hid, runner_args, environment, name=name, network=self.network,
                                uid=box["uid"], gid=box["gid"], socket_gid=box["socket_gid"], stdin_env=True)
        script = "\n".join([
            "set -e",
            f"docker image inspect {shlex.quote(self.image)} >/dev/null 2>&1 || docker pull -q {shlex.quote(self.image)} "
            f">/dev/null 2>&1 || {{ echo {shlex.quote(missing_image_message(self.image, self.target))} >&2; exit 3; }}",
            f"docker network inspect {shlex.quote(self.network)} >/dev/null 2>&1 || "
            f"docker network create {shlex.quote(self.network)} >/dev/null",
            "docker ps -aq --filter label=protops.role=runner --filter status=exited | xargs -r docker rm >/dev/null",
            shlex.join(spec.docker_argv()) + " >/dev/null",
        ])
        self._run(script, "start a runner", input=f"PROTOPS_API_TOKEN={token}\n")
        return f"{self.target}:{name}"

    def probe(self) -> dict:
        """What the target says about itself, in one ssh call: hostname, GPUs and their type, uid/gid,
        the Docker socket's group, and its env file (only the `PROTOPS_API_URL` and `RUNNER_*` lines are read
        back, so its own settings win; the rest stays on the box)."""
        from protops_core.gpus import detect_gpus

        env_file = self._expand_home(self.env_file)
        out = self._run("\n".join([
            "echo host=$(hostname)",
            "echo uid=$(id -u) gid=$(id -g)",
            f"echo socket_gid=$(stat -c %g {DOCKER_SOCKET})",
            f"if [ -f {env_file} ]; then echo env_file={env_file}; "
            f"grep -E '^(PROTOPS_API_URL|RUNNER_HOST|RUNNER_GPUS|RUNNER_GPU_TYPE)=' {env_file} "
            "| sed 's/^/env:/' || true; fi",
            "nvidia-smi --query-gpu=index,name --format=csv,noheader 2>/dev/null | sed 's/^/gpu:/' || true",
        ]), "look at the machine")
        facts, env, gpu_lines = {}, {}, []
        for line in out.splitlines():
            if line.startswith("env:"):
                key, _, value = line[4:].partition("=")
                env[key] = value.strip().strip("'\"")
            elif line.startswith("gpu:"):
                gpu_lines.append(line[4:])
            else:
                facts.update(part.split("=", 1) for part in line.split() if "=" in part)
        gpus, gpu_type = detect_gpus({k: v for k, v in env.items() if k.startswith("RUNNER_GPU")},
                                     run=lambda *a, **k: subprocess.CompletedProcess(a, 0, "\n".join(gpu_lines), ""))
        return {"host": facts.get("host"), "uid": int(facts["uid"]), "gid": int(facts["gid"]),
                "socket_gid": int(facts["socket_gid"]), "env_file": facts.get("env_file"), "env": env,
                "gpus": gpus, "gpu_type": gpu_type}

    def stop(self, launch_ref: str) -> bool:
        """SIGTERM (the runner drains, then hands back what's left), then remove the container.
        False when the target has no such container; `LauncherError` when the box can't be reached
        (the runner may still be running there)."""
        container = self._container(launch_ref)
        result = self._reach(launch_ref, f"docker stop -t 30 {container} >/dev/null && docker rm -f {container} >/dev/null")
        return result.returncode == 0

    def alive(self, launch_ref: str) -> bool:
        """Whether the runner container is still starting or running; `LauncherError` when the box
        can't be reached, so an unreachable box never reads as a runner that exited."""
        result = self._reach(launch_ref, f"docker inspect -f '{{{{.State.Status}}}}' {self._container(launch_ref)}")
        return result.returncode == 0 and result.stdout.strip() in ("created", "running", "restarting")

    def logs(self, launch_ref: str) -> list[str]:
        result = self._reach(launch_ref, f"docker logs --tail 50 {self._container(launch_ref)} 2>&1")
        return result.stdout.splitlines() if result.returncode == 0 else []

    def _reach(self, launch_ref: str, command: str) -> subprocess.CompletedProcess:
        """`command` on the box in `launch_ref`; ssh's own failure (exit 255) is a `LauncherError`."""
        target = self._target(launch_ref)
        result = self._ssh(target, command)
        if result.returncode == 255:
            raise LauncherError(f"can't ssh to {target}: {result.stderr.strip()}")
        return result

    def shell_command(self, container: str) -> list[str]:
        """`ssh -t <target> docker exec -it <container>` with bash, or sh in an image without it.

        Example:
            >>> SshLauncher("alice@lab-1").shell_command("protops-model-RUN-8-SHD-1")[:3]
            ['ssh', '-t', 'alice@lab-1']
        """
        return [*ssh_argv(self.target, tty=True), "docker", "exec", "-it", container, "sh", "-c",
                shlex.quote("command -v bash >/dev/null && exec bash || exec sh")]

    def _run(self, script: str, doing: str, input: str | None = None) -> str:
        try:
            result = self._ssh(self.target, script) if input is None else self._ssh(self.target, script, input=input)
        except subprocess.TimeoutExpired:
            raise LauncherError(f"ssh {self.target} timed out trying to {doing}") from None
        if result.returncode == 255:  # ssh's own failure: unreachable, no key, unknown host
            raise LauncherError(f"can't ssh to {self.target} to {doing}: {result.stderr.strip()}")
        if result.returncode != 0:
            raise LauncherError(f"on {self.target}, couldn't {doing}: {(result.stderr or result.stdout).strip()}")
        return result.stdout

    def _target(self, launch_ref: str) -> str:
        return launch_ref.rpartition(":")[0] or self.target

    @staticmethod
    def _container(launch_ref: str) -> str:
        return shlex.quote(launch_ref.rpartition(":")[2])

    @staticmethod
    def _expand_home(path: str) -> str:
        """`~/x` → `"$HOME"/x` for the remote shell (a quoted `~` isn't expanded)."""
        return f'"$HOME"/{shlex.quote(path[2:])}' if path.startswith("~/") else shlex.quote(path)
