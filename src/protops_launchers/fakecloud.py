"""The `fakecloud` launcher: a cloud, pretended, on this machine's Docker.

It behaves like the `skypilot` launcher without renting anything, so cloud behaviour is tested on
every PR at $0:

    POST /runs/RUN-7/start  {runner_args: [--run RUN-7 --n-parallel 3]}   (API with PROTOPS_LAUNCHER=fakecloud in a test)
      → 3 "VMs" = 3 independent runner containers, no parent, each a plain `runner --run RUN-7`
        host fakecloud-3f2a9c-0 … -2, spot, $0.35/h, one fake GPU each (a model per VM, as in the cloud)
    reclaim(ref, 1)    # a spot loss: the VM dies without draining, a new one (new host name) takes its place

A launch ref is the first node's container name (`protops-runner-RUN-7-3f2a9c-n0`); `stop`, `alive` and
`logs` act on the whole job, like a managed job. Not registered in `LAUNCHERS`: tests add it
(`tests/protops_launchers/conftest.py`), so it never shows up for a user.
"""

import uuid

from protops_launchers.base import split_n_parallel
from protops_launchers.local import LocalLauncher

FAKE_USD_PER_HOUR = "0.35"
FAKE_GPU_TYPE = "T4"


class FakeCloudLauncher(LocalLauncher):
    """K runner containers per start, each its own host; `reclaim` kills one and relaunches it.

    Example:
        >>> FakeCloudLauncher().start("RUN-7", ["--run", "RUN-7", "--n-parallel", "2"], {})
        'protops-runner-RUN-7-3f2a9c-n0'
    """

    name = "fakecloud"
    rents_machines = True   # so the cost guards apply to it, as to `skypilot`

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._jobs: dict[str, tuple[str, list[str], dict[str, str]]] = {}   # job prefix → how to relaunch a node
        self._generation: dict[tuple[str, int], int] = {}

    def start(self, run_hid: str, runner_args: list[str], env: dict[str, str]) -> str:
        self._remove_finished()
        self._ensure_network()
        nodes, args = split_n_parallel(runner_args)
        job = f"protops-runner-{run_hid}-{uuid.uuid4().hex[:6]}"
        self._jobs[job] = (run_hid, args, env)
        refs = [self._launch_node(job, rank) for rank in range(nodes)]
        return refs[0]

    def reclaim(self, launch_ref: str, rank: int) -> str:
        """A spot loss and its replacement at once; returns the new container name."""
        self.kill_node(launch_ref, rank)
        return self.relaunch_node(launch_ref, rank)

    def kill_node(self, launch_ref: str, rank: int) -> None:
        """The VM of node `rank` is gone at once: no SIGTERM drain, nothing handed back. (Its models, which
        the real VM would take with it, are the test's to remove: this launcher doesn't know them.)"""
        victim = self._get(self.node_name(launch_ref, rank))
        if victim is not None:
            victim.kill()

    def relaunch_node(self, launch_ref: str, rank: int) -> str:
        """A replacement for node `rank` on a new host (SkyPilot relaunches a reclaimed node); returns its container name."""
        job = self._job(launch_ref)
        self._generation[job, rank] = self._generation.get((job, rank), 0) + 1
        return self._launch_node(job, rank)

    def node_name(self, launch_ref: str, rank: int) -> str:
        """The container of node `rank` now (its latest incarnation)."""
        job = self._job(launch_ref)
        generation = self._generation.get((job, rank), 0)
        return f"{job}-n{rank}" + (f"r{generation}" if generation else "")

    def stop(self, launch_ref: str) -> bool:
        nodes = self._nodes(launch_ref)
        for container in nodes:
            container.stop(timeout=30)
            container.remove(force=True)
        return bool(nodes)

    def alive(self, launch_ref: str) -> bool:
        for container in self._nodes(launch_ref):
            container.reload()
            if container.status in ("created", "running", "restarting"):
                return True
        return False

    def logs(self, launch_ref: str) -> list[str]:
        nodes = self._nodes(launch_ref)
        return [line for container in nodes for line in container.logs(tail=50).decode(errors="replace").splitlines()]

    def _launch_node(self, job: str, rank: int) -> str:
        run_hid, args, env = self._jobs[job]
        generation = self._generation.get((job, rank), 0)
        node_env = {**env, "RUNNER_HOST": f"fakecloud-{job.rsplit('-', 1)[1]}-{rank}" + (f"r{generation}" if generation else ""),
                    "RUNNER_SPOT": "1", "RUNNER_USD_PER_HOUR": FAKE_USD_PER_HOUR, "RUNNER_INSTANCE_TYPE": "fakecloud.gpu",
                    "RUNNER_GPUS": env.get("RUNNER_GPUS") or "0", "RUNNER_GPU_TYPE": env.get("RUNNER_GPU_TYPE") or FAKE_GPU_TYPE}
        return self._start_one(run_hid, args, node_env, self.node_name(job, rank))

    def _nodes(self, launch_ref: str) -> list:
        return list(self.client.containers.list(all=True, filters={"name": self._job(launch_ref)}))

    @staticmethod
    def _job(launch_ref: str) -> str:
        return launch_ref.rsplit("-n", 1)[0]


def fakecloud_factory(**options) -> FakeCloudLauncher:
    """For `LAUNCHERS["fakecloud"]` (tests register it; users never see it)."""
    return FakeCloudLauncher()
