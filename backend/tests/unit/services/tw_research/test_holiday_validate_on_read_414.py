"""Production-shaped legacy TW holiday calendars are invalid and refetched (#413)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.services import market_clock, reference_data_store, taiwan_daily_finality

TZ = ZoneInfo("Asia/Taipei")

# Every persisted holiday:TW:YYYY row for 2022–2026 held these 26 dates.
PRODUCTION_2027_DATES = [
    "2027-01-01",
    "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05", "2027-02-06",
    "2027-02-07", "2027-02-08", "2027-02-09", "2027-02-10",
    "2027-02-28", "2027-03-01",
    "2027-04-04", "2027-04-05", "2027-04-06",
    "2027-04-30", "2027-05-01",
    "2027-06-09",
    "2027-09-15", "2027-09-28",
    "2027-10-10", "2027-10-11", "2027-10-25",
    "2027-12-24", "2027-12-25", "2027-12-31",
]

CORRECT = {
    2022: ["2022-01-01", "2022-02-28", "2022-10-10"],
    2023: ["2023-01-02", "2023-10-09", "2023-10-10"],
    2024: ["2024-01-01", "2024-02-28", "2024-10-10"],
    2025: ["2025-01-01", "2025-02-28", "2025-10-10"],
    2026: ["2026-01-01", "2026-10-09", "2026-10-10", "2026-12-25"],
    2027: PRODUCTION_2027_DATES,
}


class _FakeRepo:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[dict, datetime]] = {}

    def is_available(self) -> bool:
        return True

    def get_record(self, key):
        return self.rows.get(key)

    def put_payload(self, key, payload):
        self.rows[key] = (dict(payload), datetime.now(timezone.utc))

    def list_keys(self, prefix):
        return sorted(key for key in self.rows if key.startswith(prefix))

    def seed(self, year, dates):
        self.rows[f"holiday:TW:{year}"] = (
            {"dates": list(dates)},
            datetime.now(timezone.utc),
        )

    def dates(self, year):
        return self.rows[f"holiday:TW:{year}"][0]["dates"]


@pytest.fixture
def store(monkeypatch):
    repo = _FakeRepo()
    monkeypatch.setattr(reference_data_store, "reference_snapshot_repository", repo)
    market_clock._clear_tw_market_holiday_cache()
    yield repo
    market_clock._clear_tw_market_holiday_cache()


@pytest.fixture
def twse(monkeypatch):
    requests: list[dict] = []

    def fetch(url, *, params, **kwargs):
        requests.append(dict(params))
        year = int(params["date"][:4])
        rows = "".join(
            f"<tr><td>{day}</td><td>休市</td><td>依規定放假1日。</td></tr>"
            for day in CORRECT[year]
        )
        return f"<table>{rows}</table>"

    monkeypatch.setattr(market_clock, "fetch_text", fetch)
    return requests


def _at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(hour=12, tzinfo=TZ)


@pytest.mark.parametrize("mode", ["read", "preload"])
def test_production_2023_calendar_with_26_dates_in_2027_is_refetched(
    store, twse, mode
) -> None:
    assert len(PRODUCTION_2027_DATES) == 26
    assert len(set(PRODUCTION_2027_DATES)) == 26
    assert all(day.startswith("2027-") for day in PRODUCTION_2027_DATES)
    store.seed(2023, PRODUCTION_2027_DATES)

    assert reference_data_store.load_holiday_snapshot(2023) is None
    assert market_clock.tw_holiday_calendar_known(2023) is False
    assert market_clock.ensure_tw_holiday_calendars_loaded([2023]) is False
    assert market_clock.preload_tw_holiday_calendars(
        [2023], allow_network=False
    )["missing"] == [2023]
    assert twse == []

    if mode == "read":
        assert market_clock.is_trading_day("TW", _at("2023-10-09")) is False
    else:
        result = market_clock.preload_tw_holiday_calendars([2023], max_fetches=1)
        assert result == {
            "ok": True,
            "loaded": [2023],
            "missing": [],
            "fetched": 1,
        }

    assert twse == [{"response": "html", "date": "20230101"}]
    assert store.dates(2023) == CORRECT[2023]
    assert market_clock.tw_holiday_calendar_known(2023) is True

    market_clock._clear_tw_market_holiday_cache()
    assert market_clock.is_trading_day("TW", _at("2023-10-10")) is False
    assert market_clock.is_trading_day("TW", _at("2023-10-11")) is True
    assert len(twse) == 1


def test_failed_or_wrong_year_refetch_leaves_calendar_unknown(store, monkeypatch):
    store.seed(2023, PRODUCTION_2027_DATES)
    requests = []

    def fetch(url, *, params, **kwargs):
        requests.append(dict(params))
        return "<table>" + "".join(
            f"<tr><td>{day}</td><td>休市</td></tr>" for day in PRODUCTION_2027_DATES
        ) + "</table>"

    monkeypatch.setattr(market_clock, "fetch_text", fetch)
    market_clock.is_trading_day("TW", _at("2023-10-09"))
    market_clock.is_trading_day("TW", _at("2023-10-10"))

    assert requests == [{"response": "html", "date": "20230101"}]
    assert market_clock.tw_holiday_calendar_known(2023) is False
    assert store.dates(2023) == PRODUCTION_2027_DATES


def test_2026_constitution_day_is_closed_after_read_repair(store, twse) -> None:
    store.seed(2026, PRODUCTION_2027_DATES)
    saturday = datetime(2026, 12, 26, 20, 0, tzinfo=TZ)

    assert taiwan_daily_finality.latest_final_trading_day(saturday) == date(2026, 12, 24)
    assert taiwan_daily_finality.next_trading_day(date(2026, 12, 24)) == date(
        2026, 12, 28
    )
    assert market_clock.last_completed_session_date("TW", saturday) == date(
        2026, 12, 24
    )
    assert twse == [{"response": "html", "date": "20260101"}]
    assert "2026-12-25" in store.dates(2026)


def test_background_refresh_repairs_every_invalid_persisted_year(
    store, twse, monkeypatch
) -> None:
    from app.services.providers.tw_provider import TWProvider
    from app.services.providers.us_provider import USProvider
    from app.services.reference_refresh_service import ReferenceRefreshService

    for year in range(2022, 2028):
        store.seed(year, PRODUCTION_2027_DATES)
    store.rows["catalog:TW"] = ({"stocks": []}, datetime.now(timezone.utc))

    monkeypatch.setattr(TWProvider, "refresh_catalog", lambda self: None)
    monkeypatch.setattr(USProvider, "refresh_catalog", lambda self: None)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 26, 20, 0, tzinfo=TZ).astimezone(tz)

    monkeypatch.setattr(
        "app.services.reference_refresh_service.datetime", FixedDatetime
    )

    ReferenceRefreshService().refresh_reference_data()

    for year in range(2022, 2028):
        assert store.dates(year) == CORRECT[year]
    assert sorted(request["date"] for request in twse) == [
        "20220101",
        "20230101",
        "20240101",
        "20250101",
        "20260101",
        "20270101",
    ]

    # A later tick keeps the repaired calendars and issues no further requests.
    ReferenceRefreshService().refresh_reference_data()
    assert len(twse) == 6


def test_absent_calendar_read_does_not_start_network_request(store, twse) -> None:
    assert market_clock.is_trading_day("TW", _at("2023-10-09")) is True
    assert twse == []


def test_invalid_memory_calendar_is_ignored_without_network(store, twse) -> None:
    market_clock._tw_holiday_success[2026] = frozenset(
        date.fromisoformat(day) for day in PRODUCTION_2027_DATES
    )
    store.seed(2026, PRODUCTION_2027_DATES)
    market_clock.is_trading_day(
        "TW", _at("2026-12-25"), allow_holiday_fetch=False
    )
    assert twse == []
    assert market_clock.tw_holiday_calendar_known(2026) is False
    assert market_clock.is_trading_day("TW", _at("2026-12-25")) is False
    assert twse == [{"response": "html", "date": "20260101"}]
