"""Phase-2 budget labels, holiday calendar, and truthful scan status (#413)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.models.quote import CandleRecord
from app.services.http_client import HttpFetchError
from app.services.market_clock import (
    _clear_tw_market_holiday_cache,
    _holiday_dates_from_schedule_rows,
    _load_tw_market_holidays,
    _TableRowParser,
    refresh_tw_market_holidays,
)
from app.services.tw_research.constants import (
    CALCULATION_VERSION_MONTHLY_FIRST,
    HISTORY_BUDGET_EXHAUSTED_REASON,
    default_month_fetch_budget,
)
from app.services.tw_research.first_pass_drain import drain_authorized_first_pass
from app.services.tw_research.research_run import research_run_store
from app.services.daily_price_history_service import HistoryFetchStats
from app.services.tw_research import scan as scan_module
from app.services.tw_research.scan import TwResearchScanService
from app.services.tw_research.universe import UniverseSelector
from tests.support import stock_record

TZ = ZoneInfo("Asia/Taipei")

# 2023 TWSE schedule excerpt: National Day closure is two separate rows.
_SCHEDULE_2023_ROWS = [
    ["2023-01-03", "國曆新年開始交易日", "國曆新年開始交易。"],
    ["2023-01-17", "農曆春節前最後交易日", "農曆春節前最後交易。"],
    ["2023-01-22", "農曆春節", "依規定於1月22日至1月24日放假3日。"],
    ["2023-09-29", "中秋節", "依規定放假1日。"],
    ["2023-10-09", "國慶日", "10月9日（星期一）調整放假，於9月23日（星期六）補行上班，但不交易亦不交割。依規定放假1日。"],
    ["2023-10-10", "國慶日", "10月9日（星期一）調整放假，於9月23日（星期六）補行上班，但不交易亦不交割。依規定放假1日。"],
]


def _month_candles(months: int, *, end: date = date(2026, 11, 27)) -> list[CandleRecord]:
    """Weekday bars covering the last ``months`` calendar months through ``end``."""
    start_month = date(end.year, end.month, 1)
    for _ in range(months - 1):
        start_month = (start_month - timedelta(days=1)).replace(day=1)
    out: list[CandleRecord] = []
    day = start_month
    price = 50.0
    while day <= end:
        if day.weekday() < 5:
            price += 0.1
            stamp = datetime(day.year, day.month, day.day, 13, 30, tzinfo=TZ)
            out.append(
                CandleRecord(
                    time=stamp.isoformat(),
                    open=price,
                    high=price + 1,
                    low=price - 1,
                    close=price,
                    volume=1000,
                )
            )
        day += timedelta(days=1)
    return out


def _catalog(*stock_ids: str) -> dict[str, object]:
    return {
        stock_id: stock_record(
            stock_id,
            market="TW",
            symbol=stock_id.split(":")[1],
            name=stock_id,
            name_zh_tw=stock_id,
            exchange="TWSE",
            currency="TWD",
            timezone="Asia/Taipei",
        )
        for stock_id in stock_ids
    }


def _service(loader, catalog) -> TwResearchScanService:
    return TwResearchScanService(
        history_loader=loader,
        stock_loader=catalog.get,
        persist=False,
    )


def test_default_budget_covers_two_cold_symbols() -> None:
    # 41 month fetches per cold symbol; two candidates need 82, above the old default of 40.
    assert default_month_fetch_budget(2) == 82
    assert default_month_fetch_budget(1) == 41
    service = _service(lambda *a, **k: ([], 0), _catalog("TW:1815", "TW:5274"))
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=("TW:1815", "TW:5274")),
        calculation_version=CALCULATION_VERSION_MONTHLY_FIRST,
    )
    assert state.max_upstream_month_fetches == 82


def test_two_cold_stocks_budget_40_labels_second_budget_exhausted(monkeypatch) -> None:
    """Acceptance: budget 40, second cold stock gets a partial history."""
    monkeypatch.setattr(
        "app.services.tw_research.coverage.monthly_series_verified",
        lambda *a, **k: type(
            "R",
            (),
            {"ok": True, "reason": None, "bar_count": 38, "missing_trading_days": ()},
        )(),
    )
    monkeypatch.setattr(
        "app.services.tw_research.scan.validate_ohlcv_series",
        lambda *a, **k: type(
            "R",
            (),
            {
                "ok": True,
                "reason": None,
                "bar_count": 120,
                "missing_trading_days": (),
                "duplicate_dates": (),
                "invalid_bars": 0,
                "price_basis": "unadjusted_close",
            },
        )(),
    )
    # Each cold symbol needs 38 months. Budget 40 lets the first finish and
    # leaves the second with 2 months.
    need = {"TW:1815": 38, "TW:5274": 38}

    def loader(stock, limit, *, max_month_fetches):
        del limit
        take = min(need[stock.id], max(0, max_month_fetches))
        need[stock.id] -= take
        scan_module._LAST_HISTORY_FETCH_STATS.set(
            HistoryFetchStats(
                months_attempted=take,
                stopped_budget_exhausted=need[stock.id] > 0,
            )
        )
        return _month_candles(take) if take else [], take

    catalog = _catalog("TW:1815", "TW:5274")
    service = _service(loader, catalog)
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=("TW:1815", "TW:5274")),
        calculation_version=CALCULATION_VERSION_MONTHLY_FIRST,
        max_upstream_month_fetches=40,
    )
    service.run_batch(state.scan_id, batch_size=2, timeout_seconds=120)
    done = service.get_scan(state.scan_id)
    assert done is not None
    first = done.records["TW:1815"]
    second = done.records["TW:5274"]
    assert first.rejection_reason != HISTORY_BUDGET_EXHAUSTED_REASON
    assert first.monthly is not None
    assert first.monthly.get("quality") == "ok"
    assert second.rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON
    assert second.monthly is None or second.monthly.get("quality") != "insufficient_history"
    monthly_coverage = (second.coverage or {}).get("monthly") or {}
    assert monthly_coverage.get("reason") == HISTORY_BUDGET_EXHAUSTED_REASON
    assert done.status == "budget_exhausted"
    assert done.status != "verified_ready"
    assert done.quality_status != "verified_ready"
    # Budget truncation stays retryable: resume clears the partial row.
    resumed = service.resume_budget_window(done.scan_id)
    assert "TW:1815" in resumed.records
    assert "TW:5274" not in resumed.records
    assert resumed.status in {"partial", "running"}


def test_short_listing_with_budget_left_is_insufficient_history(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.tw_research.scan.validate_ohlcv_series",
        lambda *a, **k: type(
            "R",
            (),
            {
                "ok": True,
                "reason": None,
                "bar_count": 40,
                "missing_trading_days": (),
                "duplicate_dates": (),
                "invalid_bars": 0,
                "price_basis": "unadjusted_close",
            },
        )(),
    )

    def loader(stock, limit, *, max_month_fetches):
        del stock, limit
        # Genuinely short listing: 4 months exist, and the fetch did not hit the budget.
        assert max_month_fetches >= 4
        return _month_candles(4), 4

    service = _service(loader, _catalog("TW:9999"))
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=("TW:9999",)),
        calculation_version=CALCULATION_VERSION_MONTHLY_FIRST,
        max_upstream_month_fetches=40,
    )
    service.run_batch(state.scan_id, batch_size=1, timeout_seconds=120)
    done = service.get_scan(state.scan_id)
    assert done is not None
    record = done.records["TW:9999"]
    assert record.rejection_reason != HISTORY_BUDGET_EXHAUSTED_REASON
    assert record.monthly is not None
    assert record.monthly.get("quality") == "insufficient_history"
    assert done.status == "completed_no_results"
    assert done.quality_status == "completed_no_results"
    assert done.status != "verified_ready"


def test_zero_analyzed_scan_is_not_verified_ready(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.tw_research.scan.validate_ohlcv_series",
        lambda *a, **k: type(
            "R",
            (),
            {
                "ok": False,
                "reason": "insufficient_history",
                "bar_count": 10,
                "missing_trading_days": (),
                "duplicate_dates": (),
                "invalid_bars": 0,
                "price_basis": "unadjusted_close",
            },
        )(),
    )

    def loader(stock, limit, *, max_month_fetches):
        del stock, limit, max_month_fetches
        return _month_candles(3), 3

    service = _service(loader, _catalog("TW:1815", "TW:5274"))
    state = service.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=("TW:1815", "TW:5274")),
        calculation_version=CALCULATION_VERSION_MONTHLY_FIRST,
        max_upstream_month_fetches=82,
    )
    service.run_batch(state.scan_id, batch_size=2, timeout_seconds=120)
    done = service.get_scan(state.scan_id)
    assert done is not None
    assert done.status == "completed_no_results"
    assert done.quality_status != "verified_ready"
    assert done.active_snapshot_id is None


def test_multi_day_holiday_rows_include_both_national_day_closures() -> None:
    holidays = _holiday_dates_from_schedule_rows(_SCHEDULE_2023_ROWS, 2023)
    assert date(2023, 10, 9) in holidays
    assert date(2023, 10, 10) in holidays
    # Trading-start and last-trading-day rows are sessions, not holidays.
    assert date(2023, 1, 3) not in holidays
    assert date(2023, 1, 17) not in holidays
    # A collapsed range in the description still expands to every closed day.
    assert date(2023, 1, 23) in holidays
    assert date(2023, 1, 24) in holidays
    # Makeup work day mentioned in the description is not itself a holiday.
    assert date(2023, 9, 23) not in holidays


def test_holiday_fetch_uses_date_and_rejects_the_wrong_year(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake_fetch(url, *, params, headers, timeout_seconds, retries):
        del url, headers, timeout_seconds, retries
        seen["params"] = dict(params)
        # TWSE ignores queryYear and would return 2027. The date param must select 2023.
        if params.get("date") != "20230101":
            return (
                "<table><tr><td>2027-01-01</td><td>中華民國開國紀念日</td>"
                "<td>依規定放假1日。</td></tr></table>"
            )
        rows = "".join(
            f"<tr><td>{row[0]}</td><td>{row[1]}</td><td>{row[2]}</td></tr>"
            for row in _SCHEDULE_2023_ROWS
        )
        return f"<table>{rows}</table>"

    monkeypatch.setattr("app.services.market_clock.fetch_text", fake_fetch)
    holidays = _load_tw_market_holidays(2023)
    assert seen["params"] == {"response": "html", "date": "20230101"}
    assert date(2023, 10, 9) in holidays
    assert date(2023, 10, 10) in holidays

    def wrong_year(url, *, params, headers, timeout_seconds, retries):
        del url, params, headers, timeout_seconds, retries
        return (
            "<table><tr><td>2027-10-10</td><td>國慶日</td>"
            "<td>依規定放假1日。</td></tr></table>"
        )

    monkeypatch.setattr("app.services.market_clock.fetch_text", wrong_year)
    with pytest.raises(HttpFetchError):
        _load_tw_market_holidays(2023)


def test_refresh_keeps_previous_calendar_when_year_mismatches(monkeypatch) -> None:
    saved: dict[int, frozenset[date]] = {}

    monkeypatch.setattr(
        "app.services.market_clock._load_persisted_holidays",
        lambda year: (
            (saved[year], datetime(2026, 1, 1, tzinfo=ZoneInfo("UTC")))
            if year in saved
            else None
        ),
    )
    monkeypatch.setattr(
        "app.services.market_clock._save_persisted_holidays",
        lambda year, holidays: saved.__setitem__(year, holidays),
    )

    def good(url, *, params, headers, timeout_seconds, retries):
        del url, params, headers, timeout_seconds, retries
        rows = "".join(
            f"<tr><td>{row[0]}</td><td>{row[1]}</td><td>{row[2]}</td></tr>"
            for row in _SCHEDULE_2023_ROWS
        )
        return f"<table>{rows}</table>"

    monkeypatch.setattr("app.services.market_clock.fetch_text", good)
    _clear_tw_market_holiday_cache()
    try:
        first = refresh_tw_market_holidays(2023)
        assert date(2023, 10, 9) in first
        _clear_tw_market_holiday_cache()

        def bad(url, *, params, headers, timeout_seconds, retries):
            del url, params, headers, timeout_seconds, retries
            return (
                "<table><tr><td>2027-01-01</td><td>中華民國開國紀念日</td>"
                "<td>依規定放假1日。</td></tr></table>"
            )

        monkeypatch.setattr("app.services.market_clock.fetch_text", bad)
        kept = refresh_tw_market_holidays(2023)
        assert date(2023, 10, 9) in kept
        assert date(2023, 10, 10) in kept
        assert saved[2023] == first
    finally:
        _clear_tw_market_holiday_cache()


def _enable_drain(monkeypatch) -> None:
    for mod in (
        "app.services.tw_research.research_run.settings",
        "app.services.tw_research.first_pass_drain.settings",
    ):
        monkeypatch.setattr(f"{mod}.tw_research_first_pass_drain_enabled", True)
        monkeypatch.setattr(f"{mod}.tw_research_first_pass_drain_user_id", "owner")
        monkeypatch.setattr(
            f"{mod}.tw_research_first_pass_drain_token", "unit-test-drain-token"
        )


def test_drain_distinguishes_ran_and_completed_from_already_complete(monkeypatch) -> None:
    _enable_drain(monkeypatch)
    research_run_store.clear_for_tests()
    research_run_store.set_first_pass_job_lookup_for_tests(
        lambda job_id, user_id="owner": {
            "job_id": job_id,
            "user_id": user_id,
            "status": "completed",
            "deletion_state": None,
            "archived_at": None,
        }
    )
    research_run_store.begin_phase1("owner", trading_day="2024-06-27")
    research_run_store.attach_first_pass_job("owner", first_pass_job_id="fpj_1")
    with research_run_store._lock:  # noqa: SLF001
        locked = research_run_store._require_locked("owner")
        locked.phase = "phase2_technical"
        locked.status = "running"
        locked.gates["candidateSelection"] = "approved"
        locked.technical_scan_id = "scan_413"
        research_run_store._persist_locked(locked)

    class _Scan:
        def __init__(self, status: str, cursor: int) -> None:
            self.scan_id = "scan_413"
            self.user_id = "owner"
            self.status = status
            self.cursor = cursor
            self.stock_ids = ("TW:1815", "TW:5274")
            self.records = {
                stock_id: type("R", (), {"rejection_reason": None, "readiness": "processed"})()
                for stock_id in self.stock_ids[:cursor]
            }
            self.reserve_expires_at = None
            self.quality_status = "processed"

        def snapshot(self):
            return {"cursor": self.cursor, "status": self.status}

    before = _Scan("running", 0)
    after = _Scan("completed_processing", 2)

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.get_scan",
        lambda scan_id: before if before.cursor == 0 else after,
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.run_batch",
        lambda scan_id, **kwargs: after,
    )
    monkeypatch.setattr(
        research_run_store,
        "reconcile",
        lambda user_id: research_run_store.get(user_id),
    )
    try:
        finished = drain_authorized_first_pass(
            user_id="owner", enabled=True, dry_run=False, max_batches=1, batch_size=2
        )
        assert finished.batches_run == 1
        assert finished.outcome == "phase2_ran_and_completed"
        assert finished.outcome != "phase2_already_complete"

        before.cursor = 2
        before.status = "completed_processing"
        before.records = after.records
        again = drain_authorized_first_pass(
            user_id="owner", enabled=True, dry_run=False, max_batches=1, batch_size=2
        )
        assert again.outcome == "phase2_already_complete"
        assert again.already_complete is True
        assert again.batches_run == 0
    finally:
        research_run_store.disable_test_memory()


def test_parser_reads_schedule_html_rows() -> None:
    html = (
        "<table><tr><td>日期</td><td>名稱</td><td>說明</td></tr>"
        "<tr><td>2023-10-09</td><td>國慶日</td><td>依規定放假1日。</td></tr>"
        "<tr><td>2023-10-10</td><td>國慶日</td><td>依規定放假1日。</td></tr>"
        "</table>"
    )
    parser = _TableRowParser()
    parser.feed(html)
    holidays = _holiday_dates_from_schedule_rows(parser.rows, 2023)
    assert holidays == frozenset({date(2023, 10, 9), date(2023, 10, 10)})
