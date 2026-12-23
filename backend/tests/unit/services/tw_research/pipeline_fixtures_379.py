"""Shared SQLite fixtures for the #379 pipeline / artifact / tick-history tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db.models import (
    Base,
    TwResearchFirstPassJob,
    TwResearchFirstPassSnapshot,
    TwResearchFirstPassSymbolResult,
)
from app.repositories.tw_research_pipeline_repository import TwResearchPipelineRepository
from app.repositories.tw_research_repository import TwResearchRepository


def sqlite_session_factory(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'pipeline_379.db'}")

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def install_repos(monkeypatch, tmp_path) -> tuple[Any, TwResearchRepository, TwResearchPipelineRepository]:
    """Real repositories on one SQLite file, patched into every import site used."""
    factory = sqlite_session_factory(tmp_path)
    repo = TwResearchRepository()
    repo.set_session_factory_override(factory)
    pipeline_repo = TwResearchPipelineRepository()
    pipeline_repo.set_session_factory_override(factory)
    monkeypatch.setattr("app.repositories.tw_research_repository.tw_research_repository", repo)
    monkeypatch.setattr("app.api.routes.tw_research.tw_research_repository", repo)
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_job.first_pass_job_service._repo", repo
    )
    monkeypatch.setattr(
        "app.repositories.tw_research_pipeline_repository.tw_research_pipeline_repository",
        pipeline_repo,
    )
    return factory, repo, pipeline_repo


def add_job(
    factory,
    *,
    job_id: str,
    user_id: str = "default-user",
    stock_ids: list[str],
    status: str = "running",
    quality_status: str = "incomplete",
    reserve_expires_at: datetime | None = None,
    active_snapshot_id: str | None = None,
    lease_generation: int = 1,
) -> None:
    with factory() as session:
        session.add(
            TwResearchFirstPassJob(
                job_id=job_id,
                user_id=user_id,
                universe_version="tw-universe-v1",
                universe_digest="digest-" + job_id,
                membership_version=1,
                first_pass_version="first-pass-v1",
                stock_ids_json=list(stock_ids),
                selector_json={},
                status=status,
                quality_status=quality_status,
                cursor=0,
                reserve_cursor=0,
                reserve_expires_at=reserve_expires_at,
                lease_generation=lease_generation,
                active_snapshot_id=active_snapshot_id,
                notes_json=[],
                created_at=datetime(2026, 12, 20, 1, 0, tzinfo=UTC),
            )
        )
        session.commit()


def field(
    name: str,
    *,
    status: str = "ok",
    value: Any = 1.0,
    source: str = "twse_official",
    source_as_of: str | None = "2026-12-19",
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        "field": name,
        "status": status,
        "source": source,
        "source_as_of": source_as_of,
        "captured_at": "2026-12-20T01:00:00+00:00",
        "freshness_class": "quote_or_eod_day",
        "reason": reason,
        "value": value,
    }


def symbol_payload(
    stock_id: str,
    *,
    fields: dict[str, Any],
    name: str | None = "台積電",
    exchange: str = "TWSE",
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "stockId": stock_id,
        "stockName": name,
        "nameStatus": "ok" if name else "unavailable",
        "nameSource": "catalog",
        "exchange": exchange,
        "market": "TW",
        "sectorThemeKeys": [],
        "firstPassVersion": "first-pass-v1",
        "error": error,
        "fields": fields,
        "relativePriceBasis": None,
        "completeness": {"fieldsAttempted": len(fields)},
        "attemptCount": 1,
        "collectionAttempts": 1,
        "failureClass": None,
        "retryExhausted": False,
        "nextRetryAt": None,
        "providerDiagnostics": {
            "providers": {"twse": {"requests": 3, "timeouts": 1, "rate_limited": 0}},
            "capturedAt": "2026-12-20T01:00:01+00:00",
        },
    }
    payload.update(extra or {})
    return payload


def add_symbol(
    factory, *, job_id: str, stock_id: str, status: str, payload: dict[str, Any]
) -> None:
    with factory() as session:
        session.add(
            TwResearchFirstPassSymbolResult(
                job_id=job_id,
                stock_id=stock_id,
                status=status,
                payload_json=payload,
                lease_generation=1,
                updated_at=datetime(2026, 12, 20, 2, 0, tzinfo=UTC),
            )
        )
        session.commit()


def add_snapshot(
    factory,
    *,
    snapshot_id: str,
    user_id: str = "default-user",
    job_id: str,
    records: list[dict[str, Any]],
) -> None:
    with factory() as session:
        session.add(
            TwResearchFirstPassSnapshot(
                snapshot_id=snapshot_id,
                user_id=user_id,
                universe_version="tw-universe-v1",
                first_pass_version="first-pass-v1",
                content_digest="content-" + snapshot_id,
                payload_json={
                    "records": records,
                    "universeDigest": "digest-" + job_id,
                    "jobId": job_id,
                },
                stock_ids_json=[record["stockId"] for record in records],
                created_at=datetime(2026, 12, 21, 3, 0, tzinfo=UTC),
            )
        )
        session.commit()
