"""Enrichment batch route returns 409 when Stop cancels the scan mid-batch (#430)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base
from app.main import app
from app.repositories.tw_research_repository import TwResearchRepository
from app.services.tw_research.persistence import persist_scan, persist_symbol
from app.services.tw_research.scan import SymbolScanRecord, TwResearchScanService
from app.services.tw_research.universe import UniverseSelector
from tests.support import stock_record

client = TestClient(app)
_STOCKS = ("TW:2330", "TW:2454")


def _tw(stock_id: str):
    symbol = stock_id.split(":", 1)[1]
    return stock_record(
        stock_id,
        market="TW",
        symbol=symbol,
        name=symbol,
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )


def test_enrichment_batch_route_returns_409_when_scan_cancelled_mid_batch(
    monkeypatch,
) -> None:
    # StaticPool so TestClient's worker thread shares the same :memory: SQLite DB.
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr("app.repositories.session.SessionLocal", factory)
    repo = TwResearchRepository()
    repo.set_session_factory_override(factory)
    monkeypatch.setattr(
        "app.repositories.tw_research_repository.tw_research_repository",
        repo,
    )
    monkeypatch.setattr(
        "app.services.tw_research.persistence.tw_research_repository",
        repo,
    )
    service = TwResearchScanService(
        history_loader=lambda stock, limit, *, max_month_fetches: ([], 0),
        stock_loader=lambda stock_id: _tw(stock_id),
        persist=True,
    )
    monkeypatch.setattr(
        "app.api.routes.tw_research.tw_research_scan_service",
        service,
    )
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=_STOCKS),
        trading_day="2024-06-28",
        user_id="default-user",
    )
    for stock_id in _STOCKS:
        record = SymbolScanRecord(
            stock_id=stock_id,
            stage="B",
            readiness="verified_ready",
            daily={"passStatus": "pass"},
            monthly={"passStatus": "pass"},
        )
        state.records[stock_id] = record
        persist_symbol(state, record, repository=repo)
    state.qualified_ids = list(_STOCKS)
    persist_scan(state, repository=repo, user_id="default-user")
    before = {
        item["stock_id"]: item for item in repo.list_symbol_results(state.scan_id)
    }["TW:2454"]
    calls: list[str] = []

    def enricher(stock_id: str, **kwargs):
        del kwargs
        calls.append(stock_id)
        if len(calls) == 2:
            repo.cancel_scan(state.scan_id, user_id="default-user")
        return {"qualified": True, "stockId": stock_id, "fields": {}}

    monkeypatch.setattr(
        "app.services.tw_research.scan.enrich_qualified_symbol",
        enricher,
    )

    response = client.post(
        "/api/tw-research/scans/enrichment-batches",
        json={"scanId": state.scan_id, "batchSize": 2},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "technical_scan_cancelled"
    after = {
        item["stock_id"]: item for item in repo.list_symbol_results(state.scan_id)
    }["TW:2454"]
    assert after["payload_json"] == before["payload_json"]
    assert after["updated_at"] == before["updated_at"]
    assert calls == ["TW:2330", "TW:2454"]
