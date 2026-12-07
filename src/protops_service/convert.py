"""ORM rows to the wire models of `protops_wire.dto`.

The only place that knows both: the runner side sees the models, never a row.
"""

from sqlalchemy.orm import Session

from protops_db.models import Run, RunShard
from protops_db.workloads import shard_leases
from protops_wire.dto import ClaimedShard, RunInfo, ShardBrief, ShardState


def run_info(run: Run) -> RunInfo:
    """The run as a runner needs to read it. Call it while the session is open (it reads `run.shards`).

    Example:
        >>> run_info(run).hid, [s.hid for s in run_info(run).shards]
        ('RUN-7', ['SHD-0', 'SHD-1'])
    """
    return RunInfo(
        id=run.id, hid=run.hid, status=run.status, task=run.task, params=run.params or {}, gpu=run.gpu,
        n_shards=run.n_shards, model_image=run.model_image, model_endpoint=run.model_endpoint,
        model_name=run.model_name, model_version=run.model_version, model_pin=run.model_pin, prep=run.prep,
        produced_count=run.produced_count,
        shards=[ShardBrief(id=s.id, hid=s.hid, shard_index=s.shard_index, status=s.status)
                for s in sorted(run.shards, key=lambda shard: shard.shard_index)],
    )


def claimed_shard(session: Session, shard: RunShard) -> ClaimedShard:
    """A shard a runner owns, with the GPUs leased for it (in device order) and its run.

    Example:
        >>> claimed_shard(session, shard).devices
        ['0']
    """
    run = session.get(Run, shard.run_id)
    return ClaimedShard(
        id=shard.id, hid=shard.hid, shard_index=shard.shard_index, status=shard.status,
        devices=[lease.device for lease in shard_leases(session, shard.id)], result_cursor=shard.result_cursor,
        processed_count=shard.processed_count, model_endpoint=shard.model_endpoint, item_from=shard.item_from,
        item_to=shard.item_to, prep=shard.prep, run=run_info(run),
    )


def shard_state(shard: RunShard, run: Run) -> ShardState:
    """The shard and its run as they are in this session right now."""
    return ShardState(
        shard_id=shard.id, shard_status=shard.status, run_status=run.status, owner_runner_id=shard.runner_id,
        result_cursor=shard.result_cursor, processed_count=shard.processed_count,
        produced_count=shard.produced_count, total_expected=shard.total_expected,
        model_endpoint=shard.model_endpoint, prep=shard.prep, run_produced_count=run.produced_count,
    )
