"""Review regressions for PR #414: stale calendars and explicit budget signals."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.services import daily_price_history_service as history_module
from app.services import market_clock, reference_data_store
from app.services.daily_price_history_service import DailyPriceHistoryService
from app.services.quote_service import quote_service
from app.services.tw_research.constants import (
    CALCULATION_VERSION_MONTHLY_FIRST,
    HISTORY_BUDGET_EXHAUSTED_REASON,
)
from app.services.tw_research.scan import TwResearchScanService
from app.services.tw_research.universe import UniverseSelector
from tests.unit.services.tw_research.test_phase2_budget_calendar_status_413 import (
    _catalog,
    _month_candles,
)

TZ = ZoneInfo("Asia/Taipei")
NOW = datetime(2026, 11, 28, 16, 0, tzinfo=TZ)


class _Repo:
    def __init__(self) -> None:
        self.bars: dict[str, dict[str, object]] = {}
        self.fetched: dict[str, dict[str, int]] = {}

    def is_available(self) -> bool:
        return True

    def list_bars(self, *, market, symbol, limit):
        rows = sorted(self.bars.get(symbol, {}).values(), key=lambda c: c.time)
        return [
            SimpleNamespace(
                date=datetime.fromisoformat(c.time).date(),
                open=c.open,
                high=c.high,
                low=c.low,
                close=c.close,
                volume=c.volume,
            )
            for c in rows[-limit:]
        ]

    def upsert_candles(self, *, market, symbol, candles, source):
        stored = self.bars.setdefault(symbol, {})
        for candle in candles:
            stored[candle.time[:10]] = candle

    def list_fetched_months(self, *, market, symbol):
        return set(self.fetched.get(symbol, {}))

    def mark_month_fetched(self, *, market, symbol, month_start, bar_count):
        self.fetched.setdefault(symbol, {})[month_start.strftime("%Y-%m")] = bar_count


class _Provider:
    def __init__(self, listed_months: dict[str, int]) -> None:
        self.data = {
            symbol: _month_candles(months) for symbol, months in listed_months.items()
        }
        self.calls: list[tuple[str, str]] = []

    def fetch_daily_month(self, stock, month):
        token = month.strftime("%Y-%m")
        self.calls.append((stock.symbol, token))
        return [c for c in self.data[stock.symbol] if c.time.startswith(token)]


@pytest.fixture
def history(monkeypatch):
    monkeypatch.setattr(
        history_module,
        "datetime",
        type("FixedDateTime", (), {"now": staticmethod(lambda tz=None: NOW)}),
    )
    monkeypatch.setattr(history_module, "_wait_for_host_slot", lambda _host: None)
    monkeypatch.setattr(history_module, "is_trading_day", lambda *_a, **_k: False)
    monkeypatch.setattr(
        "app.services.tw_research.scan.preflight_tw_trading_calendars",
        lambda **_kwargs: {"ok": True, "missing": []},
    )
    monkeypatch.setattr(
        "app.services.tw_research.coverage.monthly_series_verified",
        lambda *a, **k: SimpleNamespace(
            ok=True, reason=None, bar_count=38, missing_trading_days=()
        ),
    )
    monkeypatch.setattr(
        "app.services.tw_research.scan.validate_ohlcv_series",
        lambda *a, **k: SimpleNamespace(
            ok=True,
            reason=None,
            bar_count=120,
            missing_trading_days=(),
            duplicate_dates=(),
            invalid_bars=0,
            price_basis="unadjusted_close",
        ),
    )
    repo = _Repo()
    service = DailyPriceHistoryService(repository=repo)
    monkeypatch.setattr(
        "app.services.tw_research.scan.daily_price_history_service", service
    )

    def build(listed_months: dict[str, int]):
        provider = _Provider(listed_months)
        monkeypatch.setitem(quote_service.providers, "TW", provider)
        catalog = _catalog(*(f"TW:{symbol}" for symbol in listed_months))
        scan_service = TwResearchScanService(
            stock_loader=catalog.get,
            persist=False,
        )
        return repo, provider, scan_service

    return build


def _start(scan_service, symbols, budget):
    state = scan_service.create_scan(
        UniverseSelector(
            mode="stock_ids", stock_ids=tuple(f"TW:{symbol}" for symbol in symbols)
        ),
        trading_day="2026-11-27",
        now=NOW,
        calculation_version=CALCULATION_VERSION_MONTHLY_FIRST,
        max_upstream_month_fetches=budget,
    )
    return scan_service.run_batch(
        state.scan_id, batch_size=len(symbols), now=NOW, timeout_seconds=120
    )


def test_third_symbol_with_partial_warm_history_and_zero_budget(history) -> None:
    repo, provider, scans = history({"1815": 41, "5274": 41, "2330": 41})
    warm = _month_candles(5)
    repo.upsert_candles(market="TW", symbol="2330", candles=warm, source="twse")

    state = _start(scans, ["1815", "5274", "2330"], 43)

    assert state.records["TW:1815"].monthly["quality"] == "ok"
    assert state.records["TW:5274"].rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON
    third = state.records["TW:2330"]
    assert not [call for call in provider.calls if call[0] == "2330"]
    assert third.rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON
    assert third.coverage["monthly"]["reason"] == HISTORY_BUDGET_EXHAUSTED_REASON
    assert 0 < third.coverage["monthly"]["barCount"] < 35
    assert state.status == "budget_exhausted"

    resumed = scans.resume_budget_window(state.scan_id)
    assert "TW:1815" in resumed.records
    assert "TW:2330" not in resumed.records


def test_short_listing_using_exact_budget_is_insufficient_history(history) -> None:
    _, provider, scans = history({"9999": 12})

    state = _start(scans, ["9999"], 41)

    assert len(provider.calls) == 41
    record = state.records["TW:9999"]
    assert record.rejection_reason != HISTORY_BUDGET_EXHAUSTED_REASON
    assert record.monthly["quality"] == "insufficient_history"
    assert state.status == "completed_no_results"


def test_short_listing_converges_within_bounded_resume_windows(history) -> None:
    repo, provider, scans = history({"9999": 12})
    state = _start(scans, ["9999"], 40)
    assert state.records["TW:9999"].rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON

    resumes = 0
    while (
        state.records["TW:9999"].rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON
        and resumes < 2
    ):
        scans.resume_budget_window(state.scan_id)
        resumes += 1
        state = scans.run_batch(
            state.scan_id, batch_size=1, now=NOW, timeout_seconds=120
        )

    record = state.records["TW:9999"]
    assert resumes == 1
    assert record.rejection_reason != HISTORY_BUDGET_EXHAUSTED_REASON
    assert record.monthly["quality"] == "insufficient_history"
    assert state.status == "completed_no_results"
    months = [month for _, month in provider.calls]
    assert len(months) == len(set(months)) == 41
    # Successfully checked pre-listing months are remembered as empty.
    assert sum(1 for count in repo.fetched["9999"].values() if count == 0) == 29


@pytest.fixture
def holiday_store(monkeypatch):
    store: dict[str, tuple[dict, datetime]] = {}

    def read(key):
        return store.get(key)

    def write(key, payload):
        store[key] = (payload, datetime.now(ZoneInfo("UTC")))

    monkeypatch.setattr(reference_data_store, "_read_record", read)
    monkeypatch.setattr(reference_data_store, "_write_record", write)
    market_clock._clear_tw_market_holiday_cache()
    yield store
    market_clock._clear_tw_market_holiday_cache()


@pytest.mark.parametrize(
    "stored_dates",
    [
        ["2027-01-01", "2027-10-10"],
        ["2023-01-02", "2027-10-10"],
        [],
    ],
)
def test_invalid_persisted_calendar_is_unknown_and_refetched(
    holiday_store, monkeypatch, stored_dates
) -> None:
    holiday_store["holiday:TW:2023"] = (
        {"dates": stored_dates},
        datetime.now(ZoneInfo("UTC")),
    )
    requests: list[dict] = []

    def fetch(url, *, params, **kwargs):
        requests.append(dict(params))
        return (
            "<table>"
            "<tr><td>2023-10-09</td><td>國慶日</td><td>調整放假。</td></tr>"
            "<tr><td>2023-10-10</td><td>國慶日</td><td>依規定放假1日。</td></tr>"
            "</table>"
        )

    monkeypatch.setattr(market_clock, "fetch_text", fetch)

    assert reference_data_store.load_holiday_snapshot(2023) is None
    assert market_clock.tw_holiday_calendar_known(2023) is False
    assert market_clock.ensure_tw_holiday_calendars_loaded([2023]) is False

    result = market_clock.preload_tw_holiday_calendars([2023], max_fetches=1)

    assert result["ok"] is True
    assert result["fetched"] == 1
    assert requests == [{"response": "html", "date": "20230101"}]
    loaded = reference_data_store.load_holiday_snapshot(2023)
    assert loaded is not None
    assert loaded[0] == frozenset({date(2023, 10, 9), date(2023, 10, 10)})
    assert market_clock.tw_holiday_calendar_known(2023) is True

    market_clock.preload_tw_holiday_calendars([2023], max_fetches=1)
    assert len(requests) == 1


def test_valid_persisted_calendar_is_known(holiday_store) -> None:
    holiday_store["holiday:TW:2023"] = (
        {"dates": ["2023-10-09", "2023-10-10"]},
        datetime.now(ZoneInfo("UTC")),
    )
    assert market_clock.tw_holiday_calendar_known(2023) is True
    assert market_clock._tw_market_holidays(2023) == frozenset(
        {date(2023, 10, 9), date(2023, 10, 10)}
    )


def test_parser_does_not_treat_makeup_work_ranges_as_holidays() -> None:
    rows = [
        [
            "2023-10-09",
            "國慶日",
            "依規定於10月9日至10月10日放假，於9月23日至9月24日補行上班。",
        ],
        [
            "2023-10-10",
            "國慶日",
            "補行上班為9月30日至10月1日。依規定放假1日。",
        ],
    ]
    holidays = market_clock._holiday_dates_from_schedule_rows(rows, 2023)
    assert holidays == frozenset({date(2023, 10, 9), date(2023, 10, 10)})


def test_wrong_year_row_does_not_expand_its_description_range() -> None:
    rows = [["2027-02-06", "農曆春節", "依規定於2月6日至2月8日放假3日。"]]
    assert market_clock._holiday_dates_from_schedule_rows(rows, 2023) == frozenset()


@pytest.mark.parametrize("daily_status", ["fail", "pass"])
def test_daily_first_preserves_definitive_daily_failure(
    history, monkeypatch, daily_status
) -> None:
    from dataclasses import replace

    from app.services.tw_research import scan as scan_module
    from app.services.tw_research.constants import CALCULATION_VERSION

    _, provider, scans = history({"9999": 41})
    original = scan_module.daily_macd_kd_snapshot

    def daily_snapshot(*args, **kwargs):
        return replace(original(*args, **kwargs), pass_status=daily_status)

    monkeypatch.setattr(scan_module, "daily_macd_kd_snapshot", daily_snapshot)
    state = scans.create_scan(
        UniverseSelector(mode="stock_ids", stock_ids=("TW:9999",)),
        trading_day="2026-11-27",
        now=NOW,
        calculation_version=CALCULATION_VERSION,
        max_upstream_month_fetches=10,
    )
    state = scans.run_batch(
        state.scan_id, batch_size=1, now=NOW, timeout_seconds=120
    )

    assert len(provider.calls) == 10
    record = state.records["TW:9999"]
    assert record.daily["passStatus"] == daily_status
    if daily_status == "fail":
        assert record.rejection_reason != HISTORY_BUDGET_EXHAUSTED_REASON
        assert record.readiness == "processed"
        assert state.status != "budget_exhausted"
    else:
        assert record.rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON
        assert state.status == "budget_exhausted"
