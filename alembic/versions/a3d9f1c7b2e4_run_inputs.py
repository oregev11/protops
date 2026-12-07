"""run_items -> run_inputs (one row per item, IPT-n) + run_input_parts; outputs input_item_id

Revision ID: a3d9f1c7b2e4
Revises: d8b3c40f5e21
Create Date: 2026-10-06 13:00:00.000000

`run_items` held one row per `(item, kind)`, so an item had no row of its own, no readable id,
and outputs could only point at it as `(run_id, item_id)`. Now an item is a `run_inputs` row
with a readable id (`IPT-n`), what it was given is its `run_input_parts`, and every output
points at its item through a real foreign key, `input_item_id`, which the catalog shows as
`input_item_hid`. Column names say what they hold: `item_id` -> `item`, `kind` ->
`input_type`. Existing manifests and lineage are carried over both ways.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a3d9f1c7b2e4'
down_revision: Union[str, Sequence[str], None] = 'd8b3c40f5e21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OUTPUT_TABLES = ("sequences", "structures", "scores")


def upgrade() -> None:
    """Upgrade schema."""
    # ---- run_inputs: one row per item, numbered IPT-1.. in run order, then item order ------
    op.create_table(
        "run_inputs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("handle", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("hid", sa.String(), sa.Computed("'IPT-' || handle", persisted=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("item", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("handle"),
        sa.UniqueConstraint("run_id", "item", name="uq_run_inputs_run_id_item"),
    )
    op.execute(
        """
        INSERT INTO run_inputs (id, run_id, item)
        SELECT gen_random_uuid(), x.run_id, x.item_id
          FROM (SELECT DISTINCT ri.run_id, ri.item_id, r.handle AS run_handle
                  FROM run_items ri JOIN runs r ON r.id = ri.run_id) x
         ORDER BY x.run_handle, length(x.item_id), x.item_id
        """
    )

    # ---- run_input_parts: what each item was given -------------------------------------
    op.create_table(
        "run_input_parts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("input_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("run_inputs.id"), nullable=False),
        sa.Column("input_type", sa.String(), nullable=False),
        sa.Column("ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("input_id", "input_type", name="uq_run_input_parts_input_id_input_type"),
    )
    # The row ids carry over, so a downgrade restores the very same run_items rows.
    op.execute(
        """
        INSERT INTO run_input_parts (id, input_id, input_type, ref_id)
        SELECT ri.id, i.id, ri.kind, ri.ref_id
          FROM run_items ri JOIN run_inputs i ON i.run_id = ri.run_id AND i.item = ri.item_id
        """
    )

    # ---- outputs point at their item -----------------------------------------------------
    for table in OUTPUT_TABLES:
        op.add_column(table, sa.Column("input_item_id", postgresql.UUID(as_uuid=True),
                                       sa.ForeignKey("run_inputs.id"), nullable=True))
        op.execute(
            f"""
            UPDATE {table} o SET input_item_id = i.id
              FROM run_inputs i
             WHERE i.run_id = o.run_id AND i.item = o.item_id
            """
        )
        op.drop_column(table, "item_id")

    op.drop_index("ix_run_items_run_id_item_id", table_name="run_items")
    op.drop_table("run_items")


def downgrade() -> None:
    """Downgrade schema."""
    op.create_table(
        "run_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("runs.id", name="fk_run_items_run_id"), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_run_items"),
    )
    op.create_index("ix_run_items_run_id_item_id", "run_items", ["run_id", "item_id"])
    op.execute(
        """
        INSERT INTO run_items (id, run_id, item_id, kind, ref_id)
        SELECT p.id, i.run_id, i.item, p.input_type, p.ref_id
          FROM run_input_parts p JOIN run_inputs i ON i.id = p.input_id
        """
    )

    for table in OUTPUT_TABLES:
        op.add_column(table, sa.Column("item_id", sa.String(), nullable=True))
        op.execute(
            f"""
            UPDATE {table} o SET item_id = i.item
              FROM run_inputs i
             WHERE i.id = o.input_item_id
            """
        )
        op.drop_column(table, "input_item_id")

    op.drop_table("run_input_parts")
    op.drop_table("run_inputs")
