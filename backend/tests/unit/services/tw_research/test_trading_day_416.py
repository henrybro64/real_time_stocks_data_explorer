"""Default and explicit trading days for Taiwan research (#416)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_effective_user_id
from app.api.routes import tw_research as routes
from app.services import market_clock, reference_data_store
from app.services.tw_research import trading_day
from app.services.tw_research.report_evidence import build_report_evidence
from app.services.tw_research.research_run import research_run_store
from app.services.tw_research.scan import TwResearchScanService
from app.services.tw_research.universe import UniverseSelector
from tests.unit.services.tw_research.test_phase2_budget_calendar_status_413 import _catalog

TZ = ZoneInfo("Asia/Taipei")
SELECTOR = UniverseSelector(mode="stock_ids", stock_ids=("TW:2330",))


@pytest.fixture
def clock(monkeypatch):
    store: dict[str, tuple[dict, datetime]] = {
        "holiday:TW:2026": (
            {"dates": ["2026-01-01", "2026-12-25"]},
            datetime.now(ZoneInfo("UTC")),
        ),
        "holiday:TW:2027": (
            {"dates": ["2027-01-01"]},
            datetime.now(ZoneInfo("UTC")),
        ),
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


@pytest.fixture
def service():
    catalog = _catalog("TW:2330")
    return TwResearchScanService(
        history_loader=lambda *a, **k: ([], 0),
        stock_loader=catalog.get,
        persist=False,
    )


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        ("2026-12-25T10:00:00+08:00", "2026-12-24"),  # Friday holiday
        ("2026-12-26T12:00:00+08:00", "2026-12-24"),  # Saturday
        ("2026-12-23T14:30:00+08:00", "2026-12-22"),  # weekday afternoon
        ("2026-12-24T07:59:00+08:00", "2026-12-22"),
        ("2026-12-24T08:00:00+08:00", "2026-12-23"),
        ("2026-12-28T07:59:00+08:00", "2026-12-24"),  # Monday before finality
        ("2026-12-28T08:00:00+08:00", "2026-12-24"),
        ("2026-12-23T23:30:00+00:00", "2026-12-22"),  # 07:30 on Dec 24 in Taipei
    ],
)
def test_default_scan_uses_latest_final_session(clock, service, moment, expected) -> None:
    clock["now"] = datetime.fromisoformat(moment)
    state = service.create_scan(SELECTOR, now=clock["now"])
    assert state.trading_day == expected


def test_explicit_trading_day_is_preserved(clock, service) -> None:
    assert service.create_scan(SELECTOR, trading_day="2026-12-23").trading_day == "2026-12-23"


@pytest.mark.parametrize("day", ["2026-12-25", "2026-12-26", "2026-12-27"])
def test_explicit_nontrading_day_is_rejected(clock, service, day) -> None:
    with pytest.raises(ValueError, match="non_trading_day"):
        service.create_scan(SELECTOR, trading_day=day)
    assert service.list_scans("owner") == []


@pytest.fixture
def client(clock, service, monkeypatch):
    monkeypatch.setattr(routes, "tw_research_scan_service", service)
    research_run_store.clear_for_tests()
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_effective_user_id] = lambda: "owner"
    try:
        yield TestClient(app)
    finally:
        research_run_store.disable_test_memory()


def test_scan_api_defaults_and_rejects_explicit_holiday(client) -> None:
    universe = {"mode": "stock_ids", "stockIds": ["TW:2330"]}
    created = client.post("/tw-research/scans", json={"universe": universe})
    assert created.status_code == 200, created.text
    assert created.json()["scan"]["tradingDay"] == "2026-12-24"

    rejected = client.post(
        "/tw-research/scans",
        json={"universe": universe, "tradingDay": "2026-12-25"},
    )
    assert rejected.status_code == 400
    assert "non_trading_day" in rejected.json()["detail"]


@pytest.mark.parametrize(
    "path",
    [
        "/tw-research/candidate-sets/technical-scan",
        "/tw-research/research-runs/start",
        "/tw-research/report-evidence",
    ],
)
def test_other_research_apis_reject_explicit_nontrading_day(client, path) -> None:
    response = client.post(path, json={"tradingDay": "2026-12-25"})
    assert response.status_code == 400, response.text
    assert "non_trading_day" in response.json()["detail"]
    assert research_run_store.get("owner") is None


def test_start_research_run_without_day_uses_latest_final_session(client, monkeypatch) -> None:
    monkeypatch.setattr(
        routes.first_pass_job_service,
        "create_job",
        lambda **kwargs: {"job_id": kwargs["job_id"]},
    )
    response = client.post(
        "/tw-research/research-runs/start", json={"phase": "phase1_first_pass"}
    )
    assert response.status_code == 200, response.text
    assert research_run_store.get("owner").trading_day == "2026-12-24"


def test_report_evidence_prefers_stored_day_then_latest_final_session(clock) -> None:
    stored = build_report_evidence(
        technical_scan={"tradingDay": "2026-12-23", "stockIds": []},
    ).as_dict()
    assert stored["tradingDay"] == "2026-12-23"
    assert build_report_evidence().as_dict()["tradingDay"] == "2026-12-24"


def test_invalid_explicit_date_is_rejected(clock) -> None:
    with pytest.raises(ValueError, match="invalid_trading_day"):
        trading_day.resolve_research_trading_day("not-a-date")
