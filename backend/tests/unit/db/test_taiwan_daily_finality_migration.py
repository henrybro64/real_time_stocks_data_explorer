"""Migration 0030: daily finality provenance + revision tables (#396)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_PROVENANCE_COLUMNS = {
    "source_fetched_at",
    "first_seen_at",
    "last_seen_at",
    "value_hash",
    "revision_count",
}


def _alembic_config(database_url: str) -> Config:
    config = Config(str(_BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    config.set_main_option("prepend_sys_path", str(_BACKEND_ROOT))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _latest_weekday(day: date) -> date:
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def _insert_institutional(conn, *, symbol: str, trade_date: date, created: str, updated: str) -> None:
    conn.execute(
        text(
            "INSERT INTO taiwan_institutional_daily ("
            "market, symbol, date, name, source, foreign_net_shares, "
            "investment_trust_net_shares, dealer_net_shares, total_net_shares, "
            "created_at, updated_at) VALUES ("
            "'TWSE', :symbol, :trade_date, 'n', 'twse', 1, 2, 3, 6, :created, :updated)"
        ),
        {"symbol": symbol, "trade_date": trade_date, "created": created, "updated": updated},
    )


def test_finality_migration_backfills_legacy_rule_and_downgrades(tmp_path, monkeypatch) -> None:
    database_url = f"sqlite+pysqlite:///{tmp_path / 'daily_finality.db'}"
    monkeypatch.setattr("app.core.config.settings.database_url", database_url)
    monkeypatch.setattr("app.core.config.settings.taiwan_market_data_refresh_recent_days", 7)
    config = _alembic_config(database_url)
    command.upgrade(config, "20261127_0029")

    engine = create_engine(database_url)
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    recent_day = _latest_weekday(today)
    old_day = today - timedelta(days=60)
    with engine.begin() as conn:
        _insert_institutional(
            conn,
            symbol="2330",
            trade_date=recent_day,
            created="2026-07-09 13:00:00",
            updated="2026-07-10 10:00:00",
        )
        _insert_institutional(
            conn,
            symbol="2317",
            trade_date=old_day,
            created="2026-05-01 10:00:00",
            updated="2026-05-02 10:00:00",
        )

    command.upgrade(config, "20261221_0030")

    inspector = inspect(engine)
    for table in ("taiwan_institutional_daily", "taiwan_margin_short_daily"):
        columns = {column["name"]: column for column in inspector.get_columns(table)}
        assert _PROVENANCE_COLUMNS <= set(columns)
        for name in ("source_fetched_at", "first_seen_at", "last_seen_at", "value_hash"):
            assert columns[name]["nullable"] is True
    tables = set(inspector.get_table_names())
    assert "taiwan_institutional_daily_revisions" in tables
    assert "taiwan_margin_short_daily_revisions" in tables
    revision_indexes = {
        index["name"] for index in inspector.get_indexes("taiwan_institutional_daily_revisions")
    }
    assert {
        "ix_taiwan_institutional_daily_revisions_row_changed",
        "ix_taiwan_institutional_daily_revisions_market_date",
    } <= revision_indexes
    foreign_keys = inspector.get_foreign_keys("taiwan_margin_short_daily_revisions")
    assert foreign_keys[0]["referred_table"] == "taiwan_margin_short_daily"

    with engine.connect() as conn:
        rows = {
            row.symbol: row
            for row in conn.execute(
                text(
                    "SELECT symbol, source_fetched_at, first_seen_at, last_seen_at, "
                    "value_hash, revision_count FROM taiwan_institutional_daily"
                )
            )
        }
    # Inside the rolling window: non-final lower bound = created_at.
    assert str(rows["2330"].source_fetched_at).startswith("2026-07-09 13:00:00")
    # Older than the window: legacy-final (NULL fetch time).
    assert rows["2317"].source_fetched_at is None
    assert str(rows["2317"].first_seen_at).startswith("2026-05-01 10:00:00")
    assert str(rows["2317"].last_seen_at).startswith("2026-05-02 10:00:00")
    assert rows["2330"].value_hash is None
    assert rows["2330"].revision_count == 0

    command.downgrade(config, "20261127_0029")

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert "taiwan_institutional_daily_revisions" not in tables
    assert "taiwan_margin_short_daily_revisions" not in tables
    for table in ("taiwan_institutional_daily", "taiwan_margin_short_daily"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert not (_PROVENANCE_COLUMNS & columns)
    with engine.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM taiwan_institutional_daily")).scalar_one()
    assert count == 2
