"""Resolve and validate trading days for Taiwan research (#416)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app.services import tw_calendar_preload, tw_exchange_sessions
from app.services.market_clock import MARKET_TIMEZONES, is_trading_day
from app.services.taiwan_daily_finality import latest_final_trading_day

TAIPEI = MARKET_TIMEZONES["TW"]


class TradingCalendarUnavailable(RuntimeError):
    """The TW holiday calendar could not be loaded, so trading days cannot be verified."""


def _require_tw_calendars(years: set[int]) -> None:
    if not tw_calendar_preload.ensure_tw_calendars_bounded(sorted(years)):
        raise TradingCalendarUnavailable(
            "trading_calendar_unavailable: the Taiwan market holiday calendar for "
            f"{', '.join(str(year) for year in sorted(years))} could not be loaded; retry later."
        )


def _require_tw_sessions(loaded: bool) -> None:
    if not loaded:
        raise TradingCalendarUnavailable(
            "trading_calendar_unavailable: the TWSE daily market summary (FMTQIK) "
            "could not be loaded; retry later."
        )


def _local_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(TAIPEI)
    if now.tzinfo is None:
        return now.replace(tzinfo=TAIPEI)
    return now.astimezone(TAIPEI)


def _parse_day(trading_day: str) -> date:
    try:
        parsed = date.fromisoformat(trading_day)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"invalid_trading_day: {trading_day!r} must be a date in YYYY-MM-DD format."
        ) from exc
    if parsed.isoformat() != trading_day:
        raise ValueError(
            f"invalid_trading_day: {trading_day!r} must be a date in YYYY-MM-DD format."
        )
    return parsed


def validate_explicit_trading_day(trading_day: str) -> str:
    """Reject an explicit weekend or TW market holiday."""
    parsed = _parse_day(trading_day)
    _require_tw_calendars({parsed.year})
    _require_tw_sessions(tw_exchange_sessions.sessions_ready(parsed, parsed, allow_network=True))
    probe = datetime.combine(parsed, time(12, 0), tzinfo=TAIPEI)
    if not is_trading_day("TW", probe):
        raise ValueError(
            f"non_trading_day: {trading_day} is not a Taiwan market trading day. "
            "Supply a trading day or omit tradingDay to use the latest final session."
        )
    return trading_day


def resolve_research_trading_day(
    trading_day: str | None = None,
    *,
    now: datetime | None = None,
) -> str:
    """Use an explicit trading day, or the latest final TW session (#396)."""
    if trading_day:
        return validate_explicit_trading_day(trading_day)
    current = _local_now(now)
    _require_tw_calendars({current.year, (current - timedelta(days=42)).year})
    _require_tw_sessions(tw_exchange_sessions.ensure_recent(current))
    return latest_final_trading_day(current).isoformat()
