"""workloads: pools, run_shards, compute_hosts, compute_leases, runners, runner_claims

Revision ID: e1b6c4a9d7f2
Revises: a3d9f1c7b2e4
Create Date: 2026-10-08 12:00:00.000000

The workload tables. A run now names a **pool** (where it goes) and what GPU it needs; what a runner
claims is a **shard** of a run (one per run until stage 4). Runners register the **compute
host** they run on, **lease** one of its devices per slot, and keep a claim history.
`claimable_shards` is the one definition of "a shard a runner may take": unfinished, and
unowned or owned by a stopped or silent runner.

Every existing run gets one shard carrying its status, endpoint, cursor and counts, so "a run
has at least one shard" holds on old databases too. `runs.model_image` / `request` come from
the archived earlier schema: the run row is the whole job.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'e1b6c4a9d7f2'
down_revision: Union[str, Sequence[str], None] = 'a3d9f1c7b2e4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Literal, as of this revision (a migration describes its own revision): protops_db.workloads
# keeps the same SQL next to RUNNER_ALIVE_S, and a test checks the two agree.
CLAIMABLE_SHARDS = """
    SELECT s.id, s.hid, s.run_id, r.pool, r.submitted_by, s.status, s.created_at
      FROM run_shards s
      JOIN runs r ON r.id = s.run_id
      LEFT JOIN runners rn ON rn.id = s.runner_id
     WHERE s.status IN ('queued', 'running', 'cancelling')
       AND r.status IN ('queued', 'running', 'cancelling')   -- a run cancelled before any runner took it
       AND (s.runner_id IS NULL
            OR rn.status = 'stopped'
            OR rn.heartbeat_at < now() - interval '30 seconds')
"""

UUID = postgresql.UUID(as_uuid=True)


def _id() -> sa.Column:
    return sa.Column("id", UUID, primary_key=True)


def _handle(prefix: str) -> list[sa.Column]:
    return [
        sa.Column("handle", sa.Integer(), sa.Identity(), nullable=False, unique=True),
        sa.Column("hid", sa.String(), sa.Computed(f"'{prefix}-' || handle", persisted=True), nullable=False),
    ]


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "pools",
        sa.Column("name", sa.String(), primary_key=True),
        sa.Column("launcher", sa.String(), nullable=False),
        sa.Column("launcher_config", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("owner", sa.String(), nullable=True),
        sa.Column("default_gpu", sa.String(), nullable=True),
        sa.Column("usd_per_hour", sa.Float(), nullable=True),
        sa.Column("max_hosts", sa.Integer(), nullable=True),
        sa.Column("monthly_budget_usd", sa.Float(), nullable=True),
        sa.Column("idle_timeout_s", sa.Integer(), nullable=True),
        sa.Column("max_lifetime_s", sa.Integer(), nullable=True),
        sa.Column("hold_on_failure_s", sa.Integer(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )

    op.add_column("runs", sa.Column("pool", sa.String(), sa.ForeignKey("pools.name"), nullable=True))
    op.add_column("runs", sa.Column("gpu", sa.String(), nullable=True))
    op.add_column("runs", sa.Column("submitted_by", sa.String(), nullable=True))
    op.add_column("runs", sa.Column("hold_on_failure_s", sa.Integer(), nullable=True))
    op.add_column("runs", sa.Column("model_image", sa.String(), nullable=True))
    op.add_column("runs", sa.Column("request", postgresql.JSONB(), nullable=True))

    op.create_table(
        "compute_hosts",
        _id(),
        *_handle("HST"),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("pool", sa.String(), sa.ForeignKey("pools.name"), nullable=True),
        sa.Column("launcher", sa.String(), nullable=False),
        sa.Column("launch_ref", sa.String(), nullable=True),
        sa.Column("instance_type", sa.String(), nullable=True),
        sa.Column("spot", sa.Boolean(), nullable=False),
        sa.Column("devices", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("usd_per_hour", sa.Float(), nullable=True),
        _ts("started_at"),
        _ts("last_seen_at"),
        _ts("terminated_at", nullable=True),
        sa.CheckConstraint("status IN ('provisioning', 'healthy', 'lost', 'terminated')",
                           name="ck_compute_hosts_status"),
    )
    op.create_index("uq_compute_hosts_live_name", "compute_hosts", ["name"], unique=True,
                    postgresql_where=sa.text("status <> 'terminated'"))

    op.create_table(
        "runners",
        _id(),
        *_handle("RNR"),
        sa.Column("host_id", UUID, sa.ForeignKey("compute_hosts.id"), nullable=False),
        sa.Column("pools", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("started_by", sa.String(), nullable=True),
        sa.Column("git_sha", sa.String(), nullable=True),
        sa.Column("launcher", sa.String(), nullable=False),
        sa.Column("launch_ref", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("budget", sa.Integer(), nullable=True),
        sa.Column("shards_claimed", sa.Integer(), nullable=False),
        sa.Column("shards_finished", sa.Integer(), nullable=False),
        sa.Column("active_shards", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("exit_reason", sa.String(), nullable=True),
        _ts("started_at"),
        _ts("heartbeat_at"),
        _ts("stopped_at", nullable=True),
        sa.CheckConstraint("status IN ('running', 'draining', 'stopped')", name="ck_runners_status"),
        sa.CheckConstraint(
            "exit_reason IS NULL OR exit_reason IN "
            "('idle', 'budget_done', 'stopped', 'sigterm', 'max_lifetime', 'crashed')",
            name="ck_runners_exit_reason"),
    )

    op.create_table(
        "run_shards",
        _id(),
        *_handle("SHD"),
        sa.Column("run_id", UUID, sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("item_from", sa.Integer(), nullable=True),
        sa.Column("item_to", sa.Integer(), nullable=True),
        sa.Column("count", sa.Integer(), nullable=True),
        sa.Column("seed", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("runner_id", UUID, sa.ForeignKey("runners.id"), nullable=True),
        sa.Column("lease_id", UUID, nullable=True),  # FK added below: leases point back at shards
        sa.Column("model_endpoint", sa.String(), nullable=True),
        sa.Column("result_cursor", sa.String(), nullable=True),
        sa.Column("processed_count", sa.Integer(), nullable=False),
        sa.Column("produced_count", sa.Integer(), nullable=False),
        sa.Column("total_expected", sa.Integer(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.String(), nullable=True),
        _ts("created_at"),
        _ts("started_at", nullable=True),
        _ts("finished_at", nullable=True),
        _ts("updated_at"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'cancelling', 'succeeded', 'failed', 'cancelled')",
            name="ck_run_shards_status"),
    )
    op.create_index("ix_run_shards_run_id", "run_shards", ["run_id"])

    op.create_table(
        "compute_leases",
        _id(),
        sa.Column("host_id", UUID, sa.ForeignKey("compute_hosts.id"), nullable=False),
        sa.Column("device", sa.String(), nullable=False),
        sa.Column("runner_id", UUID, sa.ForeignKey("runners.id"), nullable=False),
        sa.Column("shard_id", UUID, sa.ForeignKey("run_shards.id"), nullable=True),
        _ts("leased_at"),
        _ts("heartbeat_at"),
        _ts("released_at", nullable=True),
    )
    op.create_index("uq_compute_leases_open_device", "compute_leases", ["host_id", "device"], unique=True,
                    postgresql_where=sa.text("released_at IS NULL"))
    op.create_index("ix_compute_leases_runner_id", "compute_leases", ["runner_id"])
    op.create_foreign_key("run_shards_lease_id_fkey", "run_shards", "compute_leases", ["lease_id"], ["id"])

    op.create_table(
        "runner_claims",
        _id(),
        sa.Column("runner_id", UUID, sa.ForeignKey("runners.id"), nullable=False),
        sa.Column("shard_id", UUID, sa.ForeignKey("run_shards.id"), nullable=False),
        _ts("claimed_at"),
        _ts("released_at", nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.CheckConstraint("outcome IS NULL OR outcome IN ('finished', 'released', 'taken_over')",
                           name="ck_runner_claims_outcome"),
    )
    op.create_index("ix_runner_claims_shard_id", "runner_claims", ["shard_id"])
    op.create_index("ix_runner_claims_runner_id", "runner_claims", ["runner_id"])

    # One shard per existing run, in run order, carrying the run's progress.
    op.execute("""
        INSERT INTO run_shards (id, run_id, status, model_endpoint, result_cursor, processed_count,
                                produced_count, total_expected, attempt, error_summary,
                                created_at, started_at, finished_at, updated_at)
        SELECT gen_random_uuid(), id, status, model_endpoint, result_cursor, processed_count,
               produced_count, total_expected, 0, error_summary,
               created_at, started_at, finished_at, updated_at
          FROM runs ORDER BY handle
    """)

    op.execute(f"CREATE VIEW claimable_shards AS {CLAIMABLE_SHARDS}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP VIEW claimable_shards")
    op.drop_table("runner_claims")
    op.drop_constraint("run_shards_lease_id_fkey", "run_shards", type_="foreignkey")
    op.drop_table("compute_leases")
    op.drop_table("run_shards")
    op.drop_table("runners")
    op.drop_table("compute_hosts")
    for column in ("request", "model_image", "hold_on_failure_s", "submitted_by", "gpu", "pool"):
        op.drop_column("runs", column)
    op.drop_table("pools")
