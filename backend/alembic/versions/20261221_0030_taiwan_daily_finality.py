"""Taiwan daily institutional / margin finality provenance + revisions (#396).

Adds nullable provenance columns to ``taiwan_institutional_daily`` and
``taiwan_margin_short_daily`` and creates one revision table per dataset.

Legacy rule (documented assumption): rows older than the rolling refresh window
at migration time keep ``source_fetched_at`` NULL and are treated as final by
``app.services.taiwan_daily_finality.is_final``. The pre-#396 worker rewrote the
last ``taiwan_market_data_refresh_recent_days`` weekdays every evening, so older
rows were overwritten after their next trading day 08:00 cutoff, but this cannot
be proven per row because ``updated_at`` was not maintained on ON CONFLICT.

Rows inside the window get ``source_fetched_at = created_at``: their current
values were fetched no earlier than ``created_at``, so this lower bound keeps
them non-final unless they were already first stored after their cutoff. The
worker rewrites them after the next cutoff. The window is two weekdays shorter
than the worker window so a delayed first post-deploy run still covers it.

``first_seen_at`` / ``last_seen_at`` are backfilled from ``created_at`` /
``updated_at``. ``value_hash`` stays NULL and is computed on the next upsert.

Revision ID: 20261221_0030
Revises: 20261127_0029
Create Date: 2026-12-21
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa


revision = "20261221_0030"
down_revision = "20261127_0029"
branch_labels = None
depends_on = None

_DAILY_TABLES = ("taiwan_institutional_daily", "taiwan_margin_short_daily")
_WINDOW_MARGIN_WEEKDAYS = 2


def _window_start(today: date, weekdays: int) -> date:
    current = today
    counted = 0
    while True:
        if current.weekday() < 5:
            counted += 1
            if counted >= weekdays:
                return current
        current -= timedelta(days=1)


def _non_final_window_start() -> date:
    from app.core.config import settings

    weekdays = max(1, settings.taiwan_market_data_refresh_recent_days - _WINDOW_MARGIN_WEEKDAYS)
    today = datetime.now(ZoneInfo(settings.taiwan_market_data_timezone)).date()
    return _window_start(today, weekdays)


def _create_revision_table(table: str, daily_table: str, fk_name: str) -> None:
    op.create_table(
        table,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("daily_row_id", sa.Integer(), nullable=False),
        sa.Column("market", sa.String(length=8), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("old_value_hash", sa.String(length=64), nullable=False),
        sa.Column("new_value_hash", sa.String(length=64), nullable=False),
        sa.Column("old_values_json", sa.JSON(), nullable=False),
        sa.Column("new_values_json", sa.JSON(), nullable=False),
        sa.Column("previous_source_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("new_source_fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("was_final_before_change", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["daily_row_id"],
            [f"{daily_table}.id"],
            name=fk_name,
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        f"ix_{table}_row_changed",
        table,
        ["daily_row_id", "changed_at"],
        unique=False,
    )
    op.create_index(
        f"ix_{table}_market_date",
        table,
        ["market", "date"],
        unique=False,
    )


def upgrade() -> None:
    for table in _DAILY_TABLES:
        op.add_column(table, sa.Column("source_fetched_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("value_hash", sa.String(length=64), nullable=True))
        op.add_column(
            table,
            sa.Column("revision_count", sa.Integer(), server_default="0", nullable=False),
        )

    window_start = _non_final_window_start()
    for table in _DAILY_TABLES:
        op.execute(
            sa.text(
                f"UPDATE {table} SET first_seen_at = created_at, last_seen_at = updated_at"
            )
        )
        op.execute(
            sa.text(
                f"UPDATE {table} SET source_fetched_at = created_at WHERE date >= :window_start"
            ).bindparams(window_start=window_start)
        )

    _create_revision_table(
        "taiwan_institutional_daily_revisions",
        "taiwan_institutional_daily",
        "fk_taiwan_institutional_daily_rev_row",
    )
    _create_revision_table(
        "taiwan_margin_short_daily_revisions",
        "taiwan_margin_short_daily",
        "fk_taiwan_margin_short_daily_rev_row",
    )


def downgrade() -> None:
    for table in ("taiwan_margin_short_daily_revisions", "taiwan_institutional_daily_revisions"):
        op.drop_index(f"ix_{table}_market_date", table_name=table)
        op.drop_index(f"ix_{table}_row_changed", table_name=table)
        op.drop_table(table)
    for table in _DAILY_TABLES:
        op.drop_column(table, "revision_count")
        op.drop_column(table, "value_hash")
        op.drop_column(table, "last_seen_at")
        op.drop_column(table, "first_seen_at")
        op.drop_column(table, "source_fetched_at")
