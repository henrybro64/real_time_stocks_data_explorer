"""Frozen-clock tests for the Taiwan daily finality rule (#396)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.taiwan_daily_finality import (
    FinalityFilter,
    final_rows_only,
    finality_alert_at,
    finality_cutoff,
    is_final,
    latest_alertable_trading_day,
    latest_final_trading_day,
    next_trading_day,
)

TAIPEI = ZoneInfo("Asia/Taipei")
THURSDAY = date(2026, 7, 9)
FRIDAY = date(2026, 7, 10)
SATURDAY = date(2026, 7, 11)
SUNDAY = date(2026, 7, 12)
MONDAY = date(2026, 7, 13)
TUESDAY = date(2026, 7, 14)


def _taipei(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TAIPEI)


@pytest.fixture
def no_holidays(monkeypatch):
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: frozenset(),
    )


@pytest.fixture
def monday_holiday(monkeypatch):
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: frozenset({MONDAY}) if year == 2026 else frozenset(),
    )


def test_day_is_not_final_before_next_calendar_day_cutoff(no_holidays) -> None:
    assert finality_cutoff(THURSDAY) == _taipei(FRIDAY, 8).astimezone(UTC)
    assert is_final(THURSDAY, _taipei(THURSDAY, 21, 30)) is False
    assert is_final(THURSDAY, _taipei(FRIDAY, 7, 59)) is False
    assert is_final(THURSDAY, _taipei(FRIDAY, 8, 0)) is True
    assert is_final("2026-07-09", _taipei(FRIDAY, 9, 0)) is True


def test_latest_final_day_is_previous_trading_day_before_cutoff(no_holidays) -> None:
    assert latest_final_trading_day(_taipei(FRIDAY, 7, 59)) == date(2026, 7, 8)
    assert latest_final_trading_day(_taipei(FRIDAY, 8, 0)) == THURSDAY
    # Day T itself is never final on T, even late in the evening.
    assert latest_final_trading_day(_taipei(FRIDAY, 23, 0)) == THURSDAY


def test_friday_is_final_from_saturday_cutoff(no_holidays) -> None:
    assert finality_cutoff(FRIDAY) == _taipei(SATURDAY, 8).astimezone(UTC)
    assert is_final(FRIDAY, _taipei(FRIDAY, 22, 0)) is False
    assert is_final(FRIDAY, _taipei(SATURDAY, 7, 59)) is False
    assert is_final(FRIDAY, _taipei(SATURDAY, 8, 0)) is True

    assert latest_final_trading_day(_taipei(SATURDAY, 7, 59)) == THURSDAY
    assert latest_final_trading_day(_taipei(SATURDAY, 8, 0)) == FRIDAY
    assert latest_final_trading_day(_taipei(SUNDAY, 12, 0)) == FRIDAY
    assert latest_final_trading_day(_taipei(MONDAY, 7, 59)) == FRIDAY
    assert latest_final_trading_day(_taipei(MONDAY, 8, 0)) == FRIDAY
    assert latest_final_trading_day(_taipei(TUESDAY, 8, 0)) == MONDAY


def test_pre_holiday_day_is_final_the_next_calendar_morning(monday_holiday) -> None:
    # Monday is a holiday; Friday's cutoff is still Saturday 08:00, and finality
    # does not wait for the next session (Tuesday).
    assert next_trading_day(FRIDAY) == TUESDAY
    assert finality_cutoff(FRIDAY) == _taipei(SATURDAY, 8).astimezone(UTC)
    assert is_final(FRIDAY, _taipei(SATURDAY, 8, 0)) is True
    assert latest_final_trading_day(_taipei(MONDAY, 20, 0)) == FRIDAY
    assert latest_final_trading_day(_taipei(TUESDAY, 23, 0)) == FRIDAY
    assert latest_final_trading_day(_taipei(date(2026, 7, 15), 8, 0)) == TUESDAY


def test_fetch_at_next_day_0759_is_not_final(no_holidays) -> None:
    assert is_final(TUESDAY, _taipei(date(2026, 7, 15), 7, 59)) is False
    assert is_final(TUESDAY, _taipei(date(2026, 7, 15), 8, 0)) is True


def test_finality_does_not_depend_on_holiday_calendar(no_holidays, monkeypatch) -> None:
    unknown = finality_cutoff(FRIDAY)
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: frozenset({MONDAY}),
    )
    assert finality_cutoff(FRIDAY) == unknown


def test_fetched_on_a_later_day_is_final(no_holidays) -> None:
    # Monday 2026-07-06 fetched on Friday after midnight is long past its cutoff.
    assert is_final(date(2026, 7, 6), _taipei(FRIDAY, 3, 0)) is True
    assert is_final(THURSDAY, _taipei(MONDAY, 0, 5)) is True


def test_legacy_rows_without_fetch_time_are_final(no_holidays) -> None:
    assert is_final(FRIDAY, None) is True


def test_naive_fetch_time_is_treated_as_utc(no_holidays) -> None:
    assert is_final(THURSDAY, datetime(2026, 7, 9, 23, 59)) is False  # Fri 07:59 Taipei
    assert is_final(THURSDAY, datetime(2026, 7, 10, 0, 0)) is True  # Fri 08:00 Taipei


def test_cutoff_and_alert_times_are_configurable(no_holidays, monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "taiwan_daily_final_after_next_day_local", "09:30")
    monkeypatch.setattr(
        settings, "taiwan_daily_finality_alert_after_next_trading_day_local", "10:15"
    )

    assert is_final(THURSDAY, _taipei(FRIDAY, 9, 0)) is False
    assert is_final(THURSDAY, _taipei(FRIDAY, 9, 30)) is True
    assert finality_alert_at(THURSDAY) == _taipei(FRIDAY, 10, 15).astimezone(UTC)


def test_cutoff_setting_rejects_invalid_local_time() -> None:
    with pytest.raises(ValidationError):
        Settings(taiwan_daily_final_after_next_day_local="8:00")
    with pytest.raises(ValidationError):
        Settings(taiwan_daily_finality_alert_after_next_trading_day_local="24:00")


def test_alertable_day_lags_cutoff_by_alert_window(no_holidays) -> None:
    assert finality_alert_at(MONDAY) == _taipei(TUESDAY, 9, 0).astimezone(UTC)
    assert latest_alertable_trading_day(_taipei(TUESDAY, 8, 59)) == FRIDAY
    assert latest_alertable_trading_day(_taipei(TUESDAY, 9, 0)) == MONDAY


def test_alert_stays_anchored_to_next_trading_day(monday_holiday) -> None:
    # Friday is final from Saturday 08:00, but the alert waits for Tuesday 09:00.
    assert finality_alert_at(FRIDAY) == _taipei(TUESDAY, 9, 0).astimezone(UTC)
    assert latest_alertable_trading_day(_taipei(MONDAY, 12, 0)) == THURSDAY
    assert latest_alertable_trading_day(_taipei(TUESDAY, 9, 0)) == FRIDAY


def test_final_rows_only_drops_non_final_rows_and_keeps_order(no_holidays) -> None:
    from types import SimpleNamespace

    rows = [
        SimpleNamespace(date=FRIDAY, source_fetched_at=_taipei(FRIDAY, 21, 0)),
        SimpleNamespace(date=THURSDAY, source_fetched_at=_taipei(FRIDAY, 8, 30)),
        SimpleNamespace(date=date(2026, 7, 8), source_fetched_at=None),
        SimpleNamespace(date=date(2026, 7, 7)),
    ]

    kept = final_rows_only(rows)

    assert [row.date for row in kept] == [THURSDAY, date(2026, 7, 8), date(2026, 7, 7)]


def test_finality_filter_matches_is_final(no_holidays) -> None:
    check = FinalityFilter()
    for fetched in (_taipei(FRIDAY, 7, 59), _taipei(FRIDAY, 8, 0), None):
        assert check(THURSDAY, fetched) == is_final(THURSDAY, fetched)
