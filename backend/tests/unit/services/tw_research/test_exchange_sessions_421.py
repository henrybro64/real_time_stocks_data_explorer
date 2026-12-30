"""Exchange-recorded TW sessions and unscheduled closures (#421).

Fixtures are recorded TWSE FMTQIK and holidaySchedule responses.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.models.quote import CandleRecord
from app.services import daily_price_history_service, market_clock, reference_data_store
from app.services import tw_exchange_sessions as sessions
from app.services.http_client import HttpFetchError
from app.services.taiwan_daily_finality import latest_final_trading_day
from app.services.tw_research import coverage, trading_day
from tests.unit.services.tw_research.test_holiday_validate_on_read_414 import _FakeRepo

pytestmark = pytest.mark.exchange_sessions

TZ = ZoneInfo("Asia/Taipei")
FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "tw_exchange_sessions"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _fmtqik(month: str) -> dict:
    return _fixture(f"fmtqik_{month}.json")


def _at(day: date, hour: int = 12) -> datetime:
    return datetime.combine(day, time(hour, 0), tzinfo=TZ)


def _candles(days) -> list[CandleRecord]:
    return [
        CandleRecord(time=_at(day, 13).isoformat(), open=10, high=11, low=9, close=10, volume=1)
        for day in sorted(days)
    ]


@pytest.fixture
def exchange(monkeypatch):
    repo = _FakeRepo()
    for year in (2023, 2024):
        rows = _fixture(f"holiday_{year}.json")["data"]
        holidays = market_clock._holiday_dates_from_schedule_rows(rows, year)
        repo.seed(year, sorted(day.isoformat() for day in holidays))
    monkeypatch.setattr(reference_data_store, "reference_snapshot_repository", repo)
    market_clock._clear_tw_market_holiday_cache()
    monkeypatch.setattr(daily_price_history_service, "_wait_for_host_slot", lambda host: None)
    state = {"repo": repo, "calls": [], "override": None, "now": datetime(2026, 12, 30, tzinfo=UTC)}

    def fetch(url, *, params, **kwargs):
        assert url.endswith("/FMTQIK")
        month = f"{params['date'][:4]}-{params['date'][4:6]}"
        state["calls"].append(month)
        if isinstance(state["override"], Exception):
            raise state["override"]
        return state["override"] or _fmtqik(month)

    monkeypatch.setattr(sessions, "fetch_json", fetch)
    monkeypatch.setattr(sessions, "_now", lambda: state["now"])
    yield state
    market_clock._clear_tw_market_holiday_cache()


def _expected(month: date) -> list[date]:
    return coverage._trading_days_in_range(
        month, sessions.month_end(month), market="TW", allow_holiday_fetch=False
    )


@pytest.mark.parametrize(
    ("month", "count", "closed"),
    [
        (date(2024, 7, 1), 21, ["2024-07-24", "2024-07-25"]),
        (date(2023, 8, 1), 22, ["2023-08-03"]),
        (date(2024, 10, 1), 19, ["2024-10-02", "2024-10-03", "2024-10-31"]),
    ],
)
def test_closed_month_uses_recorded_exchange_sessions(exchange, month, count, closed) -> None:
    assert sessions.ensure_months([month]) == []
    expected = _expected(month)
    assert len(expected) == count
    assert not {day.isoformat() for day in expected} & set(closed)

    report = coverage.validate_closed_month_coverage(
        _candles(expected), year=month.year, month=month.month
    )
    assert report.ok, report

    fact = exchange["repo"].rows[f"unscheduled_closure:TW:{month:%Y-%m}"][0]
    assert fact == {
        "kind": "unscheduled_closure",
        "month": f"{month:%Y-%m}",
        "dates": closed,
        "source": "TWSE FMTQIK",
        "fetched_at": exchange["now"].isoformat(),
    }
    assert coverage.ensure_tw_sessions_for_history(_candles(expected), expected[-1]) == [fact]


def test_missing_bar_on_traded_session_is_still_flagged(exchange) -> None:
    month = date(2024, 7, 1)
    sessions.ensure_months([month])
    days = [day for day in _expected(month) if day != date(2024, 7, 23)]
    report = coverage.validate_closed_month_coverage(_candles(days), year=2024, month=7)
    assert report.reason == "incomplete_closed_month"
    assert report.missing_trading_days == ("2024-07-23",)
    daily = coverage.validate_ohlcv_series(_candles(days), require_min_bars=1)
    assert daily.missing_trading_days == ("2024-07-23",)


def test_sessions_are_cached_per_month(exchange) -> None:
    month = date(2024, 7, 1)
    sessions.ensure_months([month])
    sessions.ensure_months([month])
    sessions.clear_cache()
    assert sessions.ensure_months([month], allow_network=False) == []
    assert exchange["calls"] == ["2024-07"]


@pytest.mark.parametrize("other", ["2024-10", "2023-08"])
def test_response_for_another_month_is_rejected(exchange, other) -> None:
    exchange["override"] = _fmtqik(other)
    assert sessions.ensure_months([date(2024, 7, 1)]) == [date(2024, 7, 1)]
    assert "sessions:TW:2024-07" not in exchange["repo"].rows


def test_response_for_another_year_is_rejected() -> None:
    payload = _fmtqik("2024-07")
    with pytest.raises(ValueError, match="fmtqik_month_mismatch"):
        sessions.parse_fmtqik(payload, date(2023, 7, 1))
    payload["date"] = "20230701"
    with pytest.raises(ValueError, match="fmtqik_month_mismatch"):
        sessions.parse_fmtqik(payload, date(2023, 7, 1))
    payload["title"] = "112年07月市場成交資訊"
    with pytest.raises(ValueError, match="fmtqik_month_mismatch"):
        sessions.parse_fmtqik(payload, date(2023, 7, 1))


def test_unavailable_exchange_record_fails_closed(exchange) -> None:
    exchange["override"] = HttpFetchError("down")
    candles = _candles([date(2024, 7, 1), date(2024, 7, 2)])
    report = coverage.validate_closed_month_coverage(
        candles, year=2024, month=7, allow_holiday_fetch=True
    )
    assert report.reason == "trading_calendar_unavailable"
    daily = coverage.validate_ohlcv_series(candles, require_min_bars=1)
    assert daily.reason == "trading_calendar_unavailable"
    with pytest.raises(trading_day.TradingCalendarUnavailable):
        trading_day.resolve_research_trading_day(now=_at(date(2024, 7, 26), 9))
    assert exchange["calls"] == ["2024-07"]


def test_preflight_reports_missing_session_months(exchange, monkeypatch) -> None:
    monkeypatch.setattr(
        coverage, "preload_tw_holiday_calendars", lambda *a, **k: {"ok": True, "missing": []}
    )
    result = coverage.preflight_tw_trading_calendars(trading_day="2024-07-31", allow_network=False)
    assert result["ok"] is False
    assert "2024-07" in result["missing"]


def _publish_through(day: date) -> dict:
    payload = _fmtqik("2024-07")
    payload["data"] = [row for row in payload["data"] if sessions._roc_date(row[0]) <= day]
    return payload


def test_market_clock_and_finality_skip_recent_closure(exchange) -> None:
    now = _at(date(2024, 7, 26), 8)
    exchange["now"] = now
    exchange["override"] = _publish_through(date(2024, 7, 25))
    assert trading_day.resolve_research_trading_day(now=now) == "2024-07-23"
    assert latest_final_trading_day(now) == date(2024, 7, 23)
    assert market_clock.is_trading_day("TW", _at(date(2024, 7, 24)), allow_holiday_fetch=False) is False
    with pytest.raises(ValueError, match="non_trading_day"):
        trading_day.validate_explicit_trading_day("2024-07-25")
    # Today and later dates are not settled, so the holiday schedule decides.
    assert market_clock.is_trading_day("TW", _at(date(2024, 7, 26))) is True
    assert _expected(date(2024, 7, 1))[-4:] == [
        date(2024, 7, 26), date(2024, 7, 29), date(2024, 7, 30), date(2024, 7, 31)
    ]


def test_unpublished_session_is_not_a_closure(exchange) -> None:
    exchange["now"] = _at(date(2024, 7, 24), 7)
    exchange["override"] = _publish_through(date(2024, 7, 22))
    sessions.ensure_months([date(2024, 7, 1)])
    record = sessions.load_month(date(2024, 7, 1))
    assert record.settled_through == date(2024, 7, 22)
    assert record.closures == ()
    exchange["now"] += timedelta(hours=1)
    exchange["override"] = _publish_through(date(2024, 7, 23))
    assert sessions.ensure_months([date(2024, 7, 1)]) == []
    assert exchange["calls"] == ["2024-07", "2024-07"]


def test_closure_fact_is_recorded_once_holidays_are_known(exchange) -> None:
    rows = exchange["repo"].rows
    holidays = rows.pop("holiday:TW:2024")
    month = date(2024, 7, 1)
    sessions.ensure_months([month])
    assert "unscheduled_closure:TW:2024-07" not in rows
    rows["holiday:TW:2024"] = holidays
    sessions.clear_cache()
    assert sessions.load_month(month).closures == (date(2024, 7, 24), date(2024, 7, 25))
    assert rows["unscheduled_closure:TW:2024-07"][0]["dates"] == ["2024-07-24", "2024-07-25"]


def test_corrupt_stored_month_is_ignored(exchange) -> None:
    exchange["repo"].put_payload(
        "sessions:TW:2024-07",
        {"month": "2024-07", "sessions": ["2024-08-01"], "fetched_at": "2026-01-01T00:00:00+00:00"},
    )
    assert sessions.load_month(date(2024, 7, 1)) is None
