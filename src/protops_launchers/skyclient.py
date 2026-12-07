"""The thin seam to SkyPilot: the only module that imports `sky`.

The `skypilot` launcher talks to a `SkyClient`; tests give it a fake one (`tests/protops_launchers/fakes.py`),
so cloud behaviour is tested at $0 and a SkyPilot API change touches only this file. It is shaped by SkyPilot 0.14.1's
real signatures (an offline spike, 2026-10-13), **not yet run against a cloud** (the live spike).

SkyPilot is an optional extra (heavy: pandas, asyncpg, aiohttp, …), installed on the laptop that launches:
`pip install "skypilot[aws]"`. Nothing else in protops imports it.

    client = RealSkyClient()
    client.launch(JobSpec(name="protops-RUN-9-3f2a9c", nodes=2, accelerators="T4:1", use_spot=True, run=script))
    client.status("protops-RUN-9-3f2a9c")     # 'RUNNING' · None when SkyPilot has no such job
    client.logs("protops-RUN-9-3f2a9c", 50)   # the job's last lines
    client.cancel("protops-RUN-9-3f2a9c")     # True when it was there
    client.node_address("protops-RUN-9-3f2a9c", 1)   # the public IP of node 1, for `run shell` (ssh)
"""

from dataclasses import dataclass, field
from typing import Protocol

# SkyPilot's ManagedJobStatus values; the runner is still starting or working in these.
ACTIVE_STATUSES = frozenset({"PENDING", "STARTING", "RUNNING", "RECOVERING"})
# ... and these have no log yet: reading them would block until the job starts (.
NOT_STARTED_STATUSES = frozenset({"PENDING", "SUBMITTED", "STARTING", "RECOVERING"})


class SkyUnavailable(RuntimeError):
    """SkyPilot isn't installed, or can't be reached."""


@dataclass(frozen=True)
class JobSpec:
    """One managed job: `nodes` VMs that each run `run` (a bash script) on `accelerators` (`'T4:1'`, None = CPU)."""

    name: str
    nodes: int
    run: str
    accelerators: str | None = None
    cpus: str | None = None                       # a CPU run's VM size: '4+' = at least 4 vCPUs (None: SkyPilot's default, which is larger)
    memory: str | None = None                     # '8+' = at least 8 GB
    use_spot: bool = False
    infra: str | None = None                      # 'aws', 'aws/us-east-1' … (None: SkyPilot picks the cheapest)
    envs: dict[str, str] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)   # SkyPilot hides these in its logs and dashboards (the run token)


class SkyClient(Protocol):
    def launch(self, spec: JobSpec) -> None:
        """Submit the managed job `spec.name`; returns once SkyPilot accepted it (the VMs come up after)."""
        ...

    def status(self, name: str) -> str | None:
        """The managed job's `ManagedJobStatus` name, or None when SkyPilot has no job of that name."""
        ...

    def cancel(self, name: str) -> bool:
        """Cancel the job (SkyPilot tears its VMs down); False when there was no such job."""
        ...

    def job_names(self, prefix: str) -> list[str]:
        """The names of the ACTIVE jobs that start with `prefix` (a run's jobs, even when protops lost track of them)."""
        ...

    def logs(self, name: str, tail: int = 50) -> list[str]:
        """The job's last `tail` output lines ([] when it has none yet or isn't known)."""
        ...

    def node_address(self, name: str, rank: int) -> str | None:
        """The address to ssh to node `rank` of the job, or None when it has none (not running, unknown)."""
        ...


class RealSkyClient:
    """`SkyClient` over the installed `sky` package (0.14.1: calls return a request id; `sky.get` waits for it)."""

    def __init__(self):
        try:
            import sky
        except ImportError:
            raise SkyUnavailable('the skypilot launcher needs SkyPilot: pip install "skypilot[aws]"') from None
        self.sky = sky

    def launch(self, spec: JobSpec) -> None:
        sky = self.sky
        resources = sky.Resources(infra=spec.infra, accelerators=spec.accelerators, cpus=spec.cpus, memory=spec.memory,
                                  use_spot=spec.use_spot or None)
        task = sky.Task(name=spec.name, run=spec.run, envs=spec.envs or None, secrets=spec.secrets or None,
                        num_nodes=spec.nodes, resources=resources)
        sky.get(sky.jobs.launch(task, name=spec.name))

    def status(self, name: str) -> str | None:
        record = self._record(name)
        return None if record is None else record.status.name

    def cancel(self, name: str) -> bool:
        if self._record(name) is None:
            return False
        self.sky.get(self.sky.jobs.cancel(name=name))
        return True

    def job_names(self, prefix: str) -> list[str]:
        return [r.job_name for r in self._queue() if r.job_name.startswith(prefix) and r.status.name in ACTIVE_STATUSES]

    def logs(self, name: str, tail: int = 50) -> list[str]:
        record = self._record(name)
        if record is None:
            return []
        if record.status.name in NOT_STARTED_STATUSES:   # `tail_logs` would wait for the job to start: minutes, and the caller polls this
            return [f"SkyPilot: the job is {record.status.name} (its VM is being set up); there are no logs yet"]
        import io

        buffer = io.StringIO()
        self.sky.jobs.tail_logs(name=name, follow=False, tail=tail, output_stream=buffer)
        return buffer.getvalue().splitlines()

    def node_address(self, name: str, rank: int) -> str | None:
        """UNVERIFIED: the record's `internal_external_ips` is read as `[(internal, external), …]` in node order."""
        record = self._record(name)
        ips = getattr(record, "internal_external_ips", None) or []
        if record is None or rank >= len(ips):
            return None
        pair = ips[rank]
        return (pair[1] if isinstance(pair, (list, tuple)) and len(pair) > 1 else pair) or None

    def _queue(self) -> list:
        """SkyPilot's managed jobs; none when its controller was never started (before the first rented run) or is gone,
        where `queue` raises `ClusterNotUpError: No in-progress managed jobs` (UNVERIFIED against a real controller)."""
        try:
            records = self.sky.get(self.sky.jobs.queue(refresh=False))
        except Exception as exc:
            if type(exc).__name__ == "ClusterNotUpError" and "No in-progress managed jobs" in str(exc):
                return []
            raise
        return records[0] if isinstance(records, tuple) else records   # queue(version=1) vs a (records, total, …) tuple

    def _record(self, name: str):
        return next((r for r in self._queue() if r.job_name == name), None)
