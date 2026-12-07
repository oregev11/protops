"""Ports over a test session, for tests that roll back instead of committing.

`port_on` gives a `RunnerService` whose "sessions" are the test's own session, never closed, so the
service's commits join the test's transaction and are rolled back with it. `runner_on` registers
the runner a port's calls are made by, and can make it the owner of a shard (what a claim does).
"""

import uuid

from sqlalchemy import update

from protops_db.models import RunShard
from protops_service.runner_service import RunnerService
from protops_wire.dto import PrepareReq, RegisterReq


class _Joined:
    """A session factory that hands out one existing session and leaves it open."""

    def __init__(self, session):
        self.session = session

    def __call__(self):
        return self

    def __enter__(self):
        return self.session

    def __exit__(self, *exc):
        return False


def port_on(session, storage, run_id: uuid.UUID) -> RunnerService:
    return RunnerService(_Joined(session), run_id, storage)


def runner_on(port: RunnerService, shard_id: uuid.UUID | None = None, host: str = "test-host") -> uuid.UUID:
    """Register a CPU runner on `port`'s run and, with `shard_id`, make it that shard's owner."""
    host_id = port.prepare(PrepareReq(shard_index=None, host_name=host, devices=[], gpu_type=None,
                                      launcher="test", launch_ref=None)).host_id
    runner = port.register_runner(RegisterReq(runner_id=uuid.uuid4(), host_id=host_id, parent_id=None,
                                              started_by="test", git_sha=None, launcher="test", launch_ref=None))
    if shard_id is not None:
        with port.session_factory() as session:
            session.execute(update(RunShard).where(RunShard.id == shard_id).values(runner_id=runner.runner_id))
            session.commit()
    return runner.runner_id
