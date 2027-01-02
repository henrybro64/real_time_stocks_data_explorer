"""Cancelled scans reject fenced symbol writes (#430)."""

from __future__ import annotations

from app.repositories.tw_research_repository import TwResearchRepository
from app.services.tw_research.persistence import persist_scan, persist_symbol
from app.services.tw_research.scan import SymbolScanRecord, TwResearchScanService
from app.services.tw_research.universe import UniverseSelector
from tests.support import install_in_memory_sessionlocal, stock_record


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


def _repo(monkeypatch) -> TwResearchRepository:
    factory = install_in_memory_sessionlocal(monkeypatch)
    repo = TwResearchRepository()
    repo.set_session_factory_override(factory)
    return repo


def _scan_with_symbol(repo: TwResearchRepository):
    service = TwResearchScanService(
        history_loader=lambda stock, limit, *, max_month_fetches: ([], 0),
        stock_loader=lambda stock_id: _tw(stock_id),
        persist=True,
    )
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=("TW:2330",)),
        trading_day="2024-06-28",
        user_id="user-1",
    )
    record = SymbolScanRecord(
        stock_id="TW:2330",
        stage="B",
        readiness="verified_ready",
        daily={"passStatus": "pass"},
        monthly={"passStatus": "pass"},
    )
    state.records["TW:2330"] = record
    state.qualified_ids = ["TW:2330"]
    persist_scan(state, repository=repo, user_id="user-1")
    persist_symbol(state, record, repository=repo)
    return state


def _stored_symbol(repo: TwResearchRepository, scan_id: str) -> dict:
    rows = repo.list_symbol_results(scan_id)
    assert len(rows) == 1
    return rows[0]


def test_cancelled_scan_rejects_enrichment_write_and_leaves_row_unchanged(
    monkeypatch,
) -> None:
    repo = _repo(monkeypatch)
    state = _scan_with_symbol(repo)
    claimed = repo.claim_enrichment_batch(state.scan_id, batch_size=1, lease_seconds=60)
    assert claimed is not None
    old_generation = int(claimed["lease_generation"])
    before = _stored_symbol(repo, state.scan_id)

    cancelled = repo.cancel_scan(state.scan_id, user_id="user-1")
    assert cancelled is not None
    assert cancelled["status"] == "cancelled"

    result = repo.upsert_symbol_result(
        {
            "scan_id": state.scan_id,
            "stock_id": "TW:2330",
            "trading_day": state.trading_day,
            "universe_version": state.universe_version,
            "calculation_version": state.calculation_version,
            "stage": "B",
            "readiness": "verified_ready",
            "payload_json": {
                "stock_id": "TW:2330",
                "stage": "B",
                "readiness": "verified_ready",
                "enrichment": {"qualified": True, "source": "late-worker"},
            },
        },
        enrich_lease_generation=old_generation,
    )
    assert result == {
        "applied": False,
        "enrichment_rejected": False,
        "technical_rejected": True,
    }
    after = _stored_symbol(repo, state.scan_id)
    assert after["payload_json"] == before["payload_json"]
    assert after["updated_at"] == before["updated_at"]


def test_cancelled_scan_still_rejects_technical_write(monkeypatch) -> None:
    repo = _repo(monkeypatch)
    state = _scan_with_symbol(repo)
    claimed = repo.claim_scan_batch(
        state.scan_id,
        batch_size=1,
        terminal_statuses={"completed_processing", "verified_ready", "budget_exhausted"},
    )
    assert claimed is not None
    old_generation = int(claimed["lease_generation"])
    before = _stored_symbol(repo, state.scan_id)

    cancelled = repo.cancel_scan(state.scan_id, user_id="user-1")
    assert cancelled is not None

    result = repo.upsert_symbol_result(
        {
            "scan_id": state.scan_id,
            "stock_id": "TW:2330",
            "trading_day": state.trading_day,
            "universe_version": state.universe_version,
            "calculation_version": state.calculation_version,
            "stage": "A",
            "readiness": "processed",
            "payload_json": {
                "stock_id": "TW:2330",
                "stage": "A",
                "readiness": "processed",
            },
        },
        scan_lease_generation=old_generation,
    )
    assert result["applied"] is False
    assert result["technical_rejected"] is True
    after = _stored_symbol(repo, state.scan_id)
    assert after["payload_json"] == before["payload_json"]
    assert after["updated_at"] == before["updated_at"]


def test_unfenced_write_to_cancelled_scan_still_applies(monkeypatch) -> None:
    repo = _repo(monkeypatch)
    state = _scan_with_symbol(repo)
    cancelled = repo.cancel_scan(state.scan_id, user_id="user-1")
    assert cancelled is not None

    result = repo.upsert_symbol_result(
        {
            "scan_id": state.scan_id,
            "stock_id": "TW:2330",
            "trading_day": state.trading_day,
            "universe_version": state.universe_version,
            "calculation_version": state.calculation_version,
            "stage": "B",
            "readiness": "processed",
            "payload_json": {
                "stock_id": "TW:2330",
                "stage": "B",
                "readiness": "processed",
                "note": "seed-or-fixture",
            },
        }
    )
    assert result["applied"] is True
    assert result["technical_rejected"] is False
    stored = _stored_symbol(repo, state.scan_id)
    assert stored["readiness"] == "processed"
    assert stored["payload_json"]["note"] == "seed-or-fixture"
