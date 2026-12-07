"""run_items by kind, item_id on outputs, no refs arrays, no sequences.parent_id

Revision ID: c2f70b9e14a8
Revises: b7e2f5a9c3d1
Create Date: 2026-10-05 14:00:00.000000

The run's manifest stops being "one row per item with two nullable FKs" and becomes one row
per `(item, kind)`, so a new input kind (MSA, embeddings) needs no migration here. Every
output gains `item_id`, which is what a generated sequence came from — including a backbone,
which `parent_id` could never point at. `input_refs`/`output_refs` go: nothing read them, and
`output_refs` was rewritten in full on every results page.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c2f70b9e14a8'
down_revision: Union[str, Sequence[str], None] = 'b7e2f5a9c3d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Kind names as of this revision. Literal, not imported from protops_db.kinds: a migration
# describes its own revision, and the registry is open-ended by design.
SEQUENCE, STRUCTURE = "sequence", "structure"

OUTPUT_TABLES = ("sequences", "structures", "scores")


def upgrade() -> None:
    """Upgrade schema."""
    # ---- run_items: one row per (item, kind) -------------------------------------------
    # Rebuilt rather than altered in place: an item holding both a sequence and a structure
    # becomes two rows, which no sequence of ALTERs expresses.
    op.create_table(
        "run_items_new",
        # Constraints are born on the scratch table, and Postgres keeps a constraint's birth
        # name through a table rename, so they are named here and renamed after the swap.
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("runs.id", name="fk_run_items_run_id_new"), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_run_items_new"),
    )
    op.execute(
        f"""
        INSERT INTO run_items_new (id, run_id, item_id, kind, ref_id)
            SELECT gen_random_uuid(), run_id, item_id, '{SEQUENCE}', sequence_id
              FROM run_items WHERE sequence_id IS NOT NULL
        UNION ALL
            SELECT gen_random_uuid(), run_id, item_id, '{STRUCTURE}', structure_id
              FROM run_items WHERE structure_id IS NOT NULL
        """
    )
    op.drop_table("run_items")
    op.rename_table("run_items_new", "run_items")
    op.execute("ALTER INDEX pk_run_items_new RENAME TO pk_run_items")
    op.execute("ALTER TABLE run_items RENAME CONSTRAINT fk_run_items_run_id_new TO fk_run_items_run_id")
    op.create_index("ix_run_items_run_id_item_id", "run_items", ["run_id", "item_id"])

    # ---- item_id on every output -------------------------------------------------------
    for table in OUTPUT_TABLES:
        op.add_column(table, sa.Column("item_id", sa.String(), nullable=True))

    # Runs from before the manifest existed have `parent_id` but no RUN_ITEM rows,
    # so there is nothing for the backfill below to resolve against. Give each such run a
    # manifest built from the parents its outputs name, rather than dropping their lineage.
    op.execute(
        f"""
        INSERT INTO run_items (id, run_id, item_id, kind, ref_id)
        SELECT gen_random_uuid(), x.run_id,
               (row_number() OVER (PARTITION BY x.run_id ORDER BY x.parent_id))::text,
               '{SEQUENCE}', x.parent_id
          FROM (SELECT DISTINCT s.run_id, s.parent_id
                  FROM sequences s
                 WHERE s.run_id IS NOT NULL AND s.parent_id IS NOT NULL
                   AND NOT EXISTS (SELECT 1 FROM run_items ri WHERE ri.run_id = s.run_id)) x
        """
    )

    # A generated sequence's item is the one whose sequence ref was its parent.
    op.execute(
        f"""
        UPDATE sequences s SET item_id = (
            SELECT ri.item_id FROM run_items ri
             WHERE ri.run_id = s.run_id AND ri.kind = '{SEQUENCE}' AND ri.ref_id = s.parent_id
             ORDER BY length(ri.item_id), ri.item_id LIMIT 1)
         WHERE s.parent_id IS NOT NULL AND s.run_id IS NOT NULL
        """
    )
    # A generated structure belongs to the item of the sequence it was generated for.
    op.execute(
        """
        UPDATE structures st SET item_id = s.item_id
          FROM sequences s
         WHERE s.id = st.sequence_id AND st.run_id IS NOT NULL
        """
    )
    # A score's item is the one holding what it scored.
    op.execute(
        f"""
        UPDATE scores sc SET item_id = (
            SELECT ri.item_id FROM run_items ri
             WHERE ri.run_id = sc.run_id
               AND ((ri.kind = '{SEQUENCE}'  AND ri.ref_id = sc.sequence_id)
                 OR (ri.kind = '{STRUCTURE}' AND ri.ref_id = sc.structure_id))
             ORDER BY length(ri.item_id), ri.item_id LIMIT 1)
        """
    )

    # ---- lineage is the run item now, not a parent column -------------------------------
    op.drop_column("sequences", "parent_id")

    # ---- the refs arrays, and the room a later change will need --------------------------------
    op.drop_column("runs", "input_refs")
    op.drop_column("runs", "output_refs")
    op.add_column("runs", sa.Column("input_cursor", sa.Integer(), nullable=True))

    # Without the arrays, "everything RUN-7 produced" is these lookups.
    for table in OUTPUT_TABLES:
        op.create_index(f"ix_{table}_run_id", table, ["run_id"])


def downgrade() -> None:
    """Downgrade schema."""
    for table in OUTPUT_TABLES:
        op.drop_index(f"ix_{table}_run_id", table_name=table)

    op.drop_column("runs", "input_cursor")
    op.add_column("runs", sa.Column("input_refs", postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
                                    nullable=False, server_default="{}"))
    op.add_column("runs", sa.Column("output_refs", postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
                                    nullable=False, server_default="{}"))
    # Rebuilt from the rows themselves, which is where these facts actually live.
    op.execute("UPDATE runs r SET input_refs = COALESCE((SELECT array_agg(DISTINCT ri.ref_id) "
               "FROM run_items ri WHERE ri.run_id = r.id), '{}')")
    op.execute("""
        UPDATE runs r SET output_refs = COALESCE((
            SELECT array_agg(id) FROM (
                SELECT id FROM sequences  WHERE run_id = r.id
                UNION ALL SELECT id FROM structures WHERE run_id = r.id
                UNION ALL SELECT id FROM scores     WHERE run_id = r.id) o), '{}')
    """)

    # parent_id can only hold a sequence, so a design made from a backbone alone loses its
    # lineage here — the limitation this revision existed to remove.
    op.add_column("sequences", sa.Column("parent_id", postgresql.UUID(as_uuid=True),
                                         sa.ForeignKey("sequences.id"), nullable=True))
    op.execute(
        f"""
        UPDATE sequences s SET parent_id = (
            SELECT ri.ref_id FROM run_items ri
             WHERE ri.run_id = s.run_id AND ri.item_id = s.item_id AND ri.kind = '{SEQUENCE}'
             ORDER BY ri.id LIMIT 1)
         WHERE s.item_id IS NOT NULL
        """
    )

    for table in OUTPUT_TABLES:
        op.drop_column(table, "item_id")

    # ---- run_items back to two nullable FK columns --------------------------------------
    op.create_table(
        "run_items_old",
        sa.Column("run_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("runs.id", name="fk_run_items_run_id_old"), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("sequence_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("sequences.id", name="fk_run_items_sequence_id_old"), nullable=True),
        sa.Column("structure_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("structures.id", name="fk_run_items_structure_id_old"), nullable=True),
        sa.CheckConstraint("sequence_id IS NOT NULL OR structure_id IS NOT NULL",
                           name="ck_run_items_sequence_or_structure_old"),
        sa.PrimaryKeyConstraint("run_id", "item_id", name="pk_run_items_old"),
    )
    # One row per item again, so any kind that isn't a sequence or a structure is dropped.
    op.execute(
        f"""
        INSERT INTO run_items_old (run_id, item_id, sequence_id, structure_id)
        SELECT run_id, item_id,
               (array_agg(ref_id) FILTER (WHERE kind = '{SEQUENCE}'))[1],
               (array_agg(ref_id) FILTER (WHERE kind = '{STRUCTURE}'))[1]
          FROM run_items
         WHERE kind IN ('{SEQUENCE}', '{STRUCTURE}')
         GROUP BY run_id, item_id
        """
    )
    op.drop_index("ix_run_items_run_id_item_id", table_name="run_items")
    op.drop_table("run_items")
    op.rename_table("run_items_old", "run_items")
    op.execute("ALTER INDEX pk_run_items_old RENAME TO run_items_pkey")
    for old, new in (("fk_run_items_run_id_old", "run_items_run_id_fkey"),
                     ("fk_run_items_sequence_id_old", "run_items_sequence_id_fkey"),
                     ("fk_run_items_structure_id_old", "run_items_structure_id_fkey"),
                     ("ck_run_items_sequence_or_structure_old", "ck_run_items_sequence_or_structure")):
        op.execute(f"ALTER TABLE run_items RENAME CONSTRAINT {old} TO {new}")
