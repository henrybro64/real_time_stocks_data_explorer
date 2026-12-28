"""Trading-day resolution and legacy zero-result scans (#416)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.api.routes import tw_research as routes
from app.db.init_ids import DEFAULT_USER_ID
from app.db.models import TwResearchExportSnapshot, TwResearchScan
from app.db.session import SessionLocal
from app.repositories.tw_research_repository import tw_research_repository
from app.services import market_clock, reference_data_store
from app.services.tw_research import trading_day
from app.services.tw_research.constants import DAILY_NOT_RUN_BY_DESIGN
from app.services.tw_research.first_pass_drain import drain_authorized_first_pass
from app.services.tw_research.first_pass_durable import create_technical_scan_from_candidate_set
from app.services.tw_research.persistence import (
    finalize_verified_snapshot,
    load_scan_progress,
    persist_symbol,
)
from app.services.tw_research.report_evidence import build_report_evidence
from app.services.tw_research.research_run import research_run_store
from app.services.tw_research.scan import (
    SymbolScanRecord,
    TwResearchScanService,
    _scan_analyzed_count,
)
from app.services.tw_research.universe import UniverseSelector
from tests.integration.services.test_tw_research_candidate_provenance_336 import (
    _seed_snapshot_and_candidates,
    _tw,
)
from tests.integration.services.test_tw_research_phase2_drain_361 import _arm_drain

pytestmark = pytest.mark.integration
TZ = ZoneInfo("Asia/Taipei")
LEGACY_SCAN_ID = "a7ab04a0-2ed5-4517-a097-57e24cec3b55"


@pytest.fixture
def clock(monkeypatch):
    store = {
        "holiday:TW:2026": (
            {"dates": ["2026-01-01", "2026-12-25"]},
            datetime.now(ZoneInfo("UTC")),
        )
    }
    monkeypatch.setattr(reference_data_store, "_read_record", store.get)
    market_clock._clear_tw_market_holiday_cache()
    current = {"now": datetime(2026, 12, 25, 10, 0, tzinfo=TZ)}

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            value = current["now"]
            return value.astimezone(tz) if tz else value.replace(tzinfo=None)

    monkeypatch.setattr(trading_day, "datetime", FixedDateTime)
    yield current
    market_clock._clear_tw_market_holiday_cache()


def _service() -> TwResearchScanService:
    return TwResearchScanService(
        history_loader=lambda stock, limit, *, max_month_fetches: ([], 0),
        stock_loader=lambda stock_id: _tw(stock_id),
        persist=True,
    )


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2026, 12, 25, 10, 0, tzinfo=TZ), "2026-12-24"),
        (datetime(2026, 12, 26, 10, 0, tzinfo=TZ), "2026-12-24"),
        (datetime(2026, 12, 23, 15, 0, tzinfo=TZ), "2026-12-22"),
    ],
)
def test_candidate_scan_defaults_to_latest_final_session(clock, moment, expected) -> None:
    clock["now"] = moment
    _seed_snapshot_and_candidates(
        user_id=DEFAULT_USER_ID,
        stock_ids=("TW:1815", "TW:5274"),
        candidate_ids=("TW:1815", "TW:5274"),
    )
    service = _service()
    with pytest.raises(ValueError, match="non_trading_day"):
        create_technical_scan_from_candidate_set(
            user_id=DEFAULT_USER_ID,
            trading_day="2026-12-25",
            scan_service=service,
        )
    assert service.list_scans(DEFAULT_USER_ID) == []

    result = create_technical_scan_from_candidate_set(
        user_id=DEFAULT_USER_ID, scan_service=service
    )
    assert result["scan"].trading_day == expected
    assert result["scan"].candidate_provenance["tradingDay"] == expected


VERIFIED_MONTHLY = {"quality": "ok", "passStatus": "fail"}
INSUFFICIENT_MONTHLY = {"quality": "insufficient_history", "passStatus": "unknown"}
ANALYZED_ROWS = {
    "TW:1815": {"readiness": "processed", "monthly": VERIFIED_MONTHLY},
    "TW:5274": {"readiness": "processed", "monthly": VERIFIED_MONTHLY},
}
INSUFFICIENT_ROWS = {
    "TW:1815": {"readiness": "source_incomplete", "monthly": INSUFFICIENT_MONTHLY},
    "TW:5274": {"readiness": "source_incomplete", "monthly": INSUFFICIENT_MONTHLY},
}
PRODUCTION_ROWS = {
    "TW:1815": {
        "readiness": "source_incomplete",
        "monthly": {"quality": "ok", "passStatus": "pass", "barCount": 38},
        "daily": {
            "passStatus": None,
            "quality": "unavailable",
            "executionStatus": DAILY_NOT_RUN_BY_DESIGN,
        },
        "coverage": {"monthly": {"ok": False, "reason": "incomplete_closed_month"}},
    },
    "TW:5274": {
        "readiness": "source_incomplete",
        "monthly": {**INSUFFICIENT_MONTHLY, "barCount": 5},
    },
}


def _stored_scan(rows: dict[str, dict], *, legacy_id: bool = False):
    service = _service()
    symbols = tuple(rows)
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=symbols),
        trading_day="2026-12-24",
        user_id=DEFAULT_USER_ID,
    )
    if legacy_id:
        with SessionLocal() as session:
            row = session.get(TwResearchScan, state.scan_id)
            row.scan_id = LEGACY_SCAN_ID
            session.commit()
        state.scan_id = LEGACY_SCAN_ID

    for symbol, fields in rows.items():
        record = SymbolScanRecord(stock_id=symbol, stage="A", **fields)
        state.records[symbol] = record
        persist_symbol(state, record)
    state.cursor = len(symbols)
    state.status = "completed_processing"
    state.quality_status = "source_incomplete"

    # Current code refuses to publish unverified ledgers, so publish from a
    # verified stand-in and then store the rows the snapshot froze before #414.
    stored = state.records[symbols[0]]
    state.records[symbols[0]] = SymbolScanRecord(
        stock_id=symbols[0], stage="A", readiness="processed", monthly=VERIFIED_MONTHLY
    )
    snapshot = finalize_verified_snapshot(state, user_id=DEFAULT_USER_ID)
    state.records[symbols[0]] = stored
    assert snapshot is not None
    with SessionLocal() as session:
        row = session.get(TwResearchScan, state.scan_id)
        row.status = "verified_ready"
        row.quality_status = "verified_ready"
        row.cursor = len(symbols)
        if legacy_id:
            row.trading_day = "2026-12-25"
        frozen = session.query(TwResearchExportSnapshot).filter_by(
            scan_id=state.scan_id
        ).one()
        frozen.ledger_json = [
            {**item, **rows[item["stockId"]]} for item in frozen.ledger_json
        ]
        session.commit()
    return service, state.scan_id


def _attach_legacy_run(scan_id: str) -> None:
    store = research_run_store
    store.begin_phase1(DEFAULT_USER_ID, trading_day="2026-12-25")
    with store._lock:
        run = store._require_locked(DEFAULT_USER_ID)
        run.phase = "awaiting_analyst_report_decision"
        run.status = "evidence_ready"
        run.schedule_enabled = False
        run.technical_scan_id = scan_id
        run.gates["candidateSelection"] = "approved"
        run.gates["reportDecision"] = "awaiting_analyst"
        run.dimensions["phase2Drain"] = {"enabled": True}
        store._persist_locked(run)


@pytest.mark.parametrize(
    ("rows", "monthly_unverified"),
    [(INSUFFICIENT_ROWS, 0), (PRODUCTION_ROWS, 1)],
    ids=["insufficient_only", "production_1815_5274"],
)
def test_legacy_verified_scan_with_zero_analyzed_stocks_is_not_evidence_ready(
    clock, monkeypatch, rows, monthly_unverified
) -> None:
    service, scan_id = _stored_scan(rows, legacy_id=True)
    assert scan_id == LEGACY_SCAN_ID
    _attach_legacy_run(scan_id)
    _arm_drain(monkeypatch, DEFAULT_USER_ID)
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service", service
    )
    monkeypatch.setattr(routes, "tw_research_scan_service", service)

    state = service.get_scan(scan_id)
    assert state.status == "completed_no_results"
    assert state.quality_status == "completed_no_results"
    progress = load_scan_progress(scan_id, user_id=DEFAULT_USER_ID)
    assert progress["status"] == "completed_no_results"
    assert progress["qualityStatus"] == "completed_no_results"
    listed = service.list_scans(DEFAULT_USER_ID)
    assert [(item["status"], item["qualityStatus"]) for item in listed] == [
        ("completed_no_results", "completed_no_results")
    ]
    assert (
        tw_research_repository.latest_verified_snapshot(user_id=DEFAULT_USER_ID) is None
    )
    manifest = routes.get_export_manifest(scan_id, user_id=DEFAULT_USER_ID)
    assert manifest.manifest["qualityStatus"] == "completed_no_results"
    evidence = build_report_evidence(technical_scan=state.snapshot()).as_dict()
    assert evidence["summary"]["publishability"] != "evidence_ready_for_analyst_decision"
    ledger = [routes._record_export(state.records[symbol]) for symbol in rows]
    stale = build_report_evidence(
        technical_scan={**state.snapshot(), "status": "verified_ready"},
        ledger_rows=ledger,
        mode="full_two_pass",
    ).as_dict()
    assert "technical_no_verified_analyzed_symbols" in stale["summary"]["qualityWarnings"]
    assert stale["summary"]["verifiedAnalyzedCount"] == 0
    assert stale["summary"]["monthlyComputedUnverifiedCount"] == monthly_unverified
    assert [row["verifiedAnalysis"] for row in stale["symbols"]] == [False, False]

    dry = drain_authorized_first_pass(
        user_id=DEFAULT_USER_ID, enabled=True, dry_run=True, max_batches=1, batch_size=2
    )
    coverage = dry.preflight["phase2Step"]["coverage"]
    assert dry.preflight["phase2Step"]["action"] == "skip"
    assert coverage["analyzed"] == _scan_analyzed_count(state) == 0
    assert coverage["insufficientHistory"] == 2
    assert coverage["monthlyComputedUnverified"] == monthly_unverified
    assert dry.outcome == "dry_run_phase2_no_results"
    assert dry.status == "gated"
    assert dry.phase == "phase2_technical"

    for _ in range(2):
        run = research_run_store.reconcile(DEFAULT_USER_ID)
        assert run.status == "gated"
        assert run.phase == "phase2_technical"
        assert run.gates["reportDecision"] == "blocked_no_analyzed_results"

    # Reading reclassifies the scan without rewriting the stored historical row.
    stored = tw_research_repository.get_scan(scan_id)
    assert stored["status"] == "verified_ready"
    assert stored["trading_day"] == "2026-12-25"


def test_analyzed_scan_remains_verified_and_dry_run_reports_complete(
    clock, monkeypatch
) -> None:
    service, scan_id = _stored_scan(ANALYZED_ROWS)
    _attach_legacy_run(scan_id)
    _arm_drain(monkeypatch, DEFAULT_USER_ID)
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service", service
    )

    assert service.get_scan(scan_id).status == "verified_ready"
    assert service.list_scans(DEFAULT_USER_ID)[0]["status"] == "verified_ready"
    assert load_scan_progress(scan_id)["status"] == "verified_ready"
    assert tw_research_repository.latest_verified_snapshot(user_id=DEFAULT_USER_ID)

    run = research_run_store.reconcile(DEFAULT_USER_ID)
    assert run.status == "evidence_ready"
    assert run.phase == "awaiting_analyst_report_decision"
    assert run.gates["reportDecision"] == "awaiting_analyst"

    dry = drain_authorized_first_pass(
        user_id=DEFAULT_USER_ID, enabled=True, dry_run=True, max_batches=1, batch_size=2
    )
    assert dry.preflight["phase2Step"]["action"] == "skip"
    assert dry.outcome == "dry_run_phase2_complete"
