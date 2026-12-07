"""The `Launcher` interface and its registry (the repo's design idiom: one small
interface, dispatched by name).

`protops runner start --run RUN-n --launcher <name>` picks one; it starts a runner for that run
on a machine and can stop it. Laptop, lab box and cloud differ only here: the runner is the same.
Settings come from flags and env, never a table.

    launcher = get_launcher("local")
    ref = launcher.start("RUN-7", ["--run", "RUN-7"], env)   # a launch ref: a container name, an ssh target …
    launcher.logs(ref)[-5:]                                  # its last lines, when it doesn't come up
    launcher.alive(ref)                                      # False once it has exited (e.g. a failed start)
    launcher.shell_command("protops-model-RUN-7-SHD-1")      # `protops run shell`: argv to run in a terminal
    launcher.stop(ref)

`local` runs the runner in a container here; `ssh` in a container on the lab box
(`get_launcher("ssh", target="alice@lab-1")`); `skypilot` rents cloud VMs (`get_launcher("skypilot", gpu="A10G")`). Adding one: implement the
five methods and register it in `LAUNCHERS`. A launcher that spends money also sets the class attribute
`rents_machines = True`: the API then applies the cost guards (`protops_service.guards`) before `start`.
"""

from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit, urlunsplit


class LauncherError(RuntimeError):
    pass


@runtime_checkable
class Launcher(Protocol):
    name: str

    def start(self, run_hid: str, runner_args: list[str], env: dict[str, str]) -> str:
        """Start one runner for `run_hid` with `runner_args` (`--run …` and its flags); return its launch ref."""
        ...

    def stop(self, launch_ref: str) -> bool:
        """Stop that runner now (best effort); False when there was nothing of that name to stop."""
        ...

    def logs(self, launch_ref: str) -> list[str]:
        """The runner's own output so far (for when it never comes up)."""
        ...

    def alive(self, launch_ref: str) -> bool:
        """Whether that runner is still starting or running (False once it has exited)."""
        ...

    def shell_command(self, container: str) -> list[str]:
        """The command that opens an interactive shell in `container` on this launcher's machine
        (`protops run shell`)."""
        ...


def _local(**options):
    from protops_launchers.local import LocalLauncher

    return LocalLauncher()


def _ssh(target: str | None = None, **options):
    from protops_launchers.ssh import SshLauncher

    return SshLauncher(target)


def _skypilot(gpu: str | None = None, target: str | None = None, **options):
    from protops_launchers.skypilot import SkyPilotLauncher

    return SkyPilotLauncher(gpu=gpu, target=target)


# Registered by name; a factory each, so a launcher's dependencies load only when it is used.
LAUNCHERS = {"local": _local, "ssh": _ssh, "skypilot": _skypilot}
PLANNED: dict[str, str] = {}


def launcher_names() -> list[str]:
    return sorted(LAUNCHERS)


def get_launcher(name: str, **options) -> Launcher:
    """The launcher called `name`, given its `options` (`target=` for `ssh` and `skypilot`, `gpu=` for `skypilot`; ignored by the others);
    a planned one or an unknown name is a `LauncherError` saying so.

    Example:
        >>> get_launcher("ssh", target="alice@lab-1").target
        'alice@lab-1'
    """
    if name in LAUNCHERS:
        return LAUNCHERS[name](**options)
    if name in PLANNED:
        raise LauncherError(f"the {name} launcher arrives in {PLANNED[name]}; available now: {', '.join(LAUNCHERS)}")
    raise LauncherError(f"unknown launcher {name!r}; available: {', '.join(LAUNCHERS)}")


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def localhost_alias(url: str | None, alias: str | None) -> str | None:
    """`url` with a localhost host replaced by `alias`: inside a container, `localhost` is the
    container itself, and the DB or a `--model-endpoint` typed on the laptop lives on the host
    (`host.docker.internal`). Anything else is returned as it is.

    Example:
        >>> localhost_alias("postgresql+psycopg2://u:p@localhost:5544/protops", "host.docker.internal")
        'postgresql+psycopg2://u:p@host.docker.internal:5544/protops'
    """
    if not url or not alias:
        return url
    parts = urlsplit(url)
    if parts.hostname not in LOCAL_HOSTS:
        return url
    userinfo, _, hostport = parts.netloc.rpartition("@")
    port = f":{parts.port}" if parts.port else ""
    netloc = f"{userinfo}@{alias}{port}" if userinfo else f"{alias}{port}"
    return urlunsplit(parts._replace(netloc=netloc))


def split_n_parallel(runner_args: list[str]) -> tuple[int, list[str]]:
    """`(K, args without --n-parallel)`: a cloud launcher gives `--n-parallel K` to the cloud (K machines,
    each running a plain runner), not to a parent process.

    Example:
        >>> split_n_parallel(["--run", "RUN-7", "--n-parallel", "3", "--gpu", "T4"])
        (3, ['--run', 'RUN-7', '--gpu', 'T4'])
    """
    args, count, i = [], 1, 0
    while i < len(runner_args):
        if runner_args[i] == "--n-parallel" and i + 1 < len(runner_args):
            count, i = int(runner_args[i + 1]), i + 2
        elif runner_args[i].startswith("--n-parallel="):
            count, i = int(runner_args[i].split("=", 1)[1]), i + 1
        else:
            args.append(runner_args[i])
            i += 1
    return count, args
