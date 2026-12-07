"""one runner per run: drop pools; shard_index, n_shards; runners belong to a run

Revision ID: b7d2e5f1c3a8
Revises: e1b6c4a9d7f2
Create Date: 2026-10-11 13:30:00.000000

This migration replaced pools with **one runner per run**. Runs no longer name a pool and a
runner serves one run (`runners.run_id`), optionally as a child of a parent runner
(`parent_id`, `--n-parallel`). A run's shards are numbered (`shard_index`, `n_shards`) so
`--shard i` can name one. A shard may hold several GPUs, so leases point at their shard and
`run_shards.lease_id` goes. Hosts list GPUs only: CPU runs need no lease.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b7d2e5f1c3a8'
down_revision: Union[str, Sequence[str], None] = 'e1b6c4a9d7f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Literal, as of this revision: protops_db.workloads keeps the same SQL, and a test checks they agree.
CLAIMABLE_SHARDS = """
    SELECT s.id, s.hid, s.run_id, s.shard_index, r.submitted_by, s.status, s.created_at
      FROM run_shards s
      JOIN runs r ON r.id = s.run_id
      LEFT JOIN runners rn ON rn.id = s.runner_id
     WHERE s.status IN ('queued', 'running', 'cancelling')
       AND r.status IN ('queued', 'running', 'cancelling')   -- a run cancelled before any runner took it
       AND (s.runner_id IS NULL
            OR rn.status = 'stopped'
            OR rn.heartbeat_at < now() - interval '30 seconds')
"""

# As e1b6c4a9d7f2 created it, for the downgrade.
OLD_CLAIMABLE_SHARDS = """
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

EXIT_REASONS = "('done', 'stopped', 'sigterm', 'max_lifetime', 'crashed', 'lost_claim')"
OLD_EXIT_REASONS = "('idle', 'budget_done', 'stopped', 'sigterm', 'max_lifetime', 'crashed')"

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("DROP VIEW claimable_shards")

    # runs: no pool; hold-on-failure is a runner flag now; the shard count is fixed at submit.
    op.drop_constraint("runs_pool_fkey", "runs", type_="foreignkey")
    op.drop_column("runs", "pool")
    op.drop_column("runs", "hold_on_failure_s")
    op.add_column("runs", sa.Column("n_shards", sa.Integer(), nullable=False, server_default="1"))
    op.execute("""
        UPDATE runs r SET n_shards = s.n
          FROM (SELECT run_id, count(*) AS n FROM run_shards GROUP BY run_id) s
         WHERE s.run_id = r.id
    """)

    # run_shards: numbered within the run; leases point at the shard instead of the other way.
    op.add_column("run_shards", sa.Column("shard_index", sa.Integer(), nullable=True))
    op.execute("""
        UPDATE run_shards s SET shard_index = n.i
          FROM (SELECT id, row_number() OVER (PARTITION BY run_id ORDER BY handle) - 1 AS i
                  FROM run_shards) n
         WHERE n.id = s.id
    """)
    op.alter_column("run_shards", "shard_index", nullable=False)
    op.create_unique_constraint("uq_run_shards_run_id_shard_index", "run_shards", ["run_id", "shard_index"])
    op.drop_constraint("run_shards_lease_id_fkey", "run_shards", type_="foreignkey")
    op.drop_column("run_shards", "lease_id")

    # compute_hosts: no pool; GPUs only (a CPU run leases nothing) and their type.
    op.drop_constraint("compute_hosts_pool_fkey", "compute_hosts", type_="foreignkey")
    op.drop_column("compute_hosts", "pool")
    op.add_column("compute_hosts", sa.Column("gpu_type", sa.String(), nullable=True))
    op.execute("UPDATE compute_hosts SET devices = array_remove(devices, 'cpu')")

    # runners: serve one run, maybe as a child of a parent runner (--n-parallel).
    op.drop_column("runners", "pools")
    op.drop_column("runners", "budget")
    op.add_column("runners", sa.Column("run_id", UUID, sa.ForeignKey("runs.id"), nullable=True))
    op.add_column("runners", sa.Column("parent_id", UUID, sa.ForeignKey("runners.id"), nullable=True))
    op.create_index("ix_runners_run_id", "runners", ["run_id"])
    op.drop_constraint("ck_runners_exit_reason", "runners", type_="check")
    op.execute("UPDATE runners SET exit_reason = 'done' WHERE exit_reason IN ('idle', 'budget_done')")
    op.create_check_constraint("ck_runners_exit_reason", "runners",
                               f"exit_reason IS NULL OR exit_reason IN {EXIT_REASONS}")

    op.drop_table("pools")
    op.execute(f"CREATE VIEW claimable_shards AS {CLAIMABLE_SHARDS}")


def downgrade() -> None:
    """Downgrade schema: pools come back empty; runs, hosts and runners get no pool."""
    op.execute("DROP VIEW claimable_shards")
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
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.drop_constraint("ck_runners_exit_reason", "runners", type_="check")
    op.execute("UPDATE runners SET exit_reason = 'idle' WHERE exit_reason = 'done'")
    op.execute("UPDATE runners SET exit_reason = 'crashed' WHERE exit_reason = 'lost_claim'")
    op.create_check_constraint("ck_runners_exit_reason", "runners",
                               f"exit_reason IS NULL OR exit_reason IN {OLD_EXIT_REASONS}")
    op.drop_index("ix_runners_run_id", "runners")
    op.drop_column("runners", "parent_id")
    op.drop_column("runners", "run_id")
    op.add_column("runners", sa.Column("budget", sa.Integer(), nullable=True))
    op.add_column("runners", sa.Column("pools", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"))

    op.drop_column("compute_hosts", "gpu_type")
    op.add_column("compute_hosts", sa.Column("pool", sa.String(), sa.ForeignKey("pools.name"), nullable=True))

    op.add_column("run_shards", sa.Column("lease_id", UUID, nullable=True))
    op.create_foreign_key("run_shards_lease_id_fkey", "run_shards", "compute_leases", ["lease_id"], ["id"])
    op.drop_constraint("uq_run_shards_run_id_shard_index", "run_shards", type_="unique")
    op.drop_column("run_shards", "shard_index")

    op.drop_column("runs", "n_shards")
    op.add_column("runs", sa.Column("hold_on_failure_s", sa.Integer(), nullable=True))
    op.add_column("runs", sa.Column("pool", sa.String(), sa.ForeignKey("pools.name"), nullable=True))

    op.execute(f"CREATE VIEW claimable_shards AS {OLD_CLAIMABLE_SHARDS}")
