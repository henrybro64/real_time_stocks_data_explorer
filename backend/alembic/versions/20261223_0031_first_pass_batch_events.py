"""First-Pass drain tick history (#379).

Creates the append-only ``tw_research_first_pass_batch_events`` table. One row
per drain tick; the drain keeps the newest 500 rows per job. Rows cascade with
their First-Pass job. No existing table or row is changed, so downgrade only
drops the new table.

Revision ID: 20261223_0031
Revises: 20261221_0030
Create Date: 2026-12-23
"""

from alembic import op
import sqlalchemy as sa


revision = "20261223_0031"
down_revision = "20261221_0030"
branch_labels = None
depends_on = None

_TABLE = "tw_research_first_pass_batch_events"
_INDEX = "ix_tw_research_first_pass_batch_events_job_id"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("research_run_id", sa.String(length=64), nullable=True),
        sa.Column("lease_generation", sa.Integer(), nullable=True),
        sa.Column("trigger", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(length=64), nullable=False),
        sa.Column("batch_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("batch_ids", sa.JSON(), nullable=False),
        sa.Column("ok_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("partial_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("budget_stopped", sa.Boolean(), nullable=False),
        sa.Column("released_unstarted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duration_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cursor_after", sa.Integer(), nullable=True),
        sa.Column("reserve_cursor_after", sa.Integer(), nullable=True),
        sa.Column("provider_diagnostics", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["tw_research_first_pass_jobs.job_id"],
            name="fk_tw_research_first_pass_batch_events_job",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(_INDEX, _TABLE, ["job_id", "id"], unique=False)


def downgrade() -> None:
    op.drop_index(_INDEX, table_name=_TABLE)
    op.drop_table(_TABLE)
