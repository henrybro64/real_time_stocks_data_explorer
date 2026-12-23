"""Migration 0031: First-Pass drain tick history table (#379)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_TABLE = "tw_research_first_pass_batch_events"


def _alembic_config(database_url: str) -> Config:
    config = Config(str(_BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    config.set_main_option("prepend_sys_path", str(_BACKEND_ROOT))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def test_batch_events_migration_upgrades_and_downgrades(tmp_path, monkeypatch) -> None:
    database_url = f"sqlite+pysqlite:///{tmp_path / 'batch_events.db'}"
    monkeypatch.setattr("app.core.config.settings.database_url", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "20261221_0030")

    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tw_research_first_pass_jobs ("
                "job_id, user_id, universe_version, universe_digest, first_pass_version, "
                "stock_ids_json, selector_json, status, quality_status, notes_json) VALUES ("
                "'fpj_1', 'u1', 'v1', 'd1', 'fp1', '[]', '{}', 'running', 'incomplete', '[]')"
            )
        )

    command.upgrade(config, "20261223_0031")

    inspector = inspect(engine)
    assert _TABLE in set(inspector.get_table_names())
    columns = {column["name"]: column for column in inspector.get_columns(_TABLE)}
    assert {
        "id",
        "job_id",
        "research_run_id",
        "lease_generation",
        "trigger",
        "started_at",
        "finished_at",
        "outcome",
        "batch_count",
        "batch_ids",
        "ok_count",
        "partial_count",
        "failed_count",
        "budget_stopped",
        "released_unstarted",
        "duration_ms",
        "cursor_after",
        "reserve_cursor_after",
        "provider_diagnostics",
    } == set(columns)
    for nullable in (
        "research_run_id",
        "lease_generation",
        "cursor_after",
        "reserve_cursor_after",
        "provider_diagnostics",
    ):
        assert columns[nullable]["nullable"] is True
    for required in ("job_id", "trigger", "started_at", "finished_at", "outcome", "batch_ids"):
        assert columns[required]["nullable"] is False
    indexes = {index["name"] for index in inspector.get_indexes(_TABLE)}
    assert "ix_tw_research_first_pass_batch_events_job_id" in indexes
    foreign_keys = inspector.get_foreign_keys(_TABLE)
    assert foreign_keys[0]["referred_table"] == "tw_research_first_pass_jobs"
    assert foreign_keys[0]["options"].get("ondelete") == "CASCADE"

    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {_TABLE} (job_id, trigger, started_at, finished_at, outcome, "
                "batch_ids, budget_stopped) VALUES ('fpj_1', 'cronjob_token', "
                "'2026-12-22 01:00:00', '2026-12-22 01:00:05', 'max_batches_reached', "
                "'[\"TW:2330\"]', 0)"
            )
        )
        row = conn.execute(
            text(f"SELECT ok_count, duration_ms, batch_count FROM {_TABLE}")
        ).one()
    assert tuple(row) == (0, 0, 0)

    command.downgrade(config, "20261221_0030")

    inspector = inspect(engine)
    assert _TABLE not in set(inspector.get_table_names())
    with engine.connect() as conn:
        jobs = conn.execute(text("SELECT COUNT(*) FROM tw_research_first_pass_jobs")).scalar_one()
    assert jobs == 1
