"""Cancelled scans stop an in-flight enrichment batch with a conflict (#430)."""

from __future__ import annotations

import pytest

from app.repositories.tw_research_repository import TwResearchRepository
from app.services.tw_research.persistence import persist_scan, persist_symbol
from app.services.tw_research.scan import (
    SymbolScanRecord,
    TwResearchConflictError,
    TwResearchScanService,
)
from app.services.tw_research.universe import UniverseSelector
from tests.support import install_in_memory_sessionlocal, stock_record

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


def _durable_repo(monkeypatch) -> TwResearchRepository:
    factory = install_in_memory_sessionlocal(monkeypatch)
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
    return repo


def _qualified_scan(repo: TwResearchRepository, *, user_id: str):
    service = TwResearchScanService(
        history_loader=lambda stock, limit, *, max_month_fetches: ([], 0),
        stock_loader=lambda stock_id: _tw(stock_id),
        persist=True,
    )
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=_STOCKS),
        trading_day="2024-06-28",
        user_id=user_id,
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
    persist_scan(state, repository=repo, user_id=user_id)
    return service, state


def _row(repo: TwResearchRepository, scan_id: str, stock_id: str) -> dict:
    rows = {item["stock_id"]: item for item in repo.list_symbol_results(scan_id)}
    return rows[stock_id]


def test_enrichment_batch_cancelled_after_first_symbol_raises_conflict(
    monkeypatch,
) -> None:
    repo = _durable_repo(monkeypatch)
    service, state = _qualified_scan(repo, user_id="user-1")
    before = _row(repo, state.scan_id, "TW:2454")
    calls: list[str] = []

    def enricher(stock_id: str, **kwargs):
        del kwargs
        calls.append(stock_id)
        if len(calls) == 2:
            cancelled = repo.cancel_scan(state.scan_id, user_id="user-1")
            assert cancelled is not None
            assert cancelled["status"] == "cancelled"
        return {"qualified": True, "stockId": stock_id, "fields": {}}

    with pytest.raises(TwResearchConflictError) as caught:
        service.run_enrichment_batch(
            state.scan_id,
            batch_size=2,
            enricher=enricher,
        )
    assert caught.value.code == "technical_scan_cancelled"
    assert calls == ["TW:2330", "TW:2454"]
    after = _row(repo, state.scan_id, "TW:2454")
    assert after["payload_json"] == before["payload_json"]
    assert after["updated_at"] == before["updated_at"]
