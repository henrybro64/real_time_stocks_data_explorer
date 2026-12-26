"""Finality rule for Taiwan daily institutional and margin-short rows (#396).

TWSE/TPEx publish day-T chip data the evening of T and may still revise it
overnight. A stored day-T row is *final* only when it was fetched at/after
``taiwan_daily_final_after_next_day_local`` (default 08:00 Asia/Taipei) on
calendar day T+1, which is never later than the next session's 09:00 open.
Finality does not depend on the holiday calendar. Readers must never serve
non-final rows; before the cutoff the latest servable day is T-1.

Legacy rule: rows with no ``source_fetched_at`` were written before #396 and
outside the rolling refresh window at migration time (see migration
``20261221_0030``). They are treated as final.

Which days are trading days (for ``latest_final_trading_day`` and the
missed-finality alert, which is anchored to the next *trading* day) comes from
``market_clock.is_trading_day("TW", ...)`` (cached or persisted holiday
calendar). An invalid persisted calendar is refetched once, with retry backoff,
through the year-specific TWSE request. With no known calendar every weekday
counts as a trading day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
import logging
from typing import Callable

from app.core.config import settings
from app.services.market_clock import MARKET_TIMEZONES, is_trading_day


logger = logging.getLogger(__name__)

TAIPEI = MARKET_TIMEZONES["TW"]
_TRADING_DAY_LOOKBACK = 21


def _parse_local_time(raw: str) -> time:
    hour, minute = (int(part) for part in str(raw).strip().split(":"))
    return time(hour, minute)


def final_after_local_time() -> time:
    return _parse_local_time(settings.taiwan_daily_final_after_next_day_local)


def alert_after_local_time() -> time:
    return _parse_local_time(settings.taiwan_daily_finality_alert_after_next_trading_day_local)


def _is_tw_trading_day(day: date) -> bool:
    return is_trading_day("TW", datetime.combine(day, time(12, 0), tzinfo=TAIPEI))


def next_trading_day(trade_date: date) -> date:
    """First TW trading day strictly after ``trade_date``."""
    candidate = trade_date + timedelta(days=1)
    for _ in range(_TRADING_DAY_LOOKBACK):
        if _is_tw_trading_day(candidate):
            return candidate
        candidate += timedelta(days=1)
    return candidate


def latest_trading_day_on_or_before(day: date) -> date:
    candidate = day
    for _ in range(_TRADING_DAY_LOOKBACK):
        if _is_tw_trading_day(candidate):
            return candidate
        candidate -= timedelta(days=1)
    return candidate


def finality_cutoff(trade_date: date) -> datetime:
    """Instant (UTC) from which a fetch of ``trade_date`` counts as final (calendar T+1)."""
    local = datetime.combine(trade_date + timedelta(days=1), final_after_local_time(), tzinfo=TAIPEI)
    return local.astimezone(UTC)


def finality_alert_at(trade_date: date) -> datetime:
    """Instant (UTC) after which a still non-final ``trade_date`` is a missed finality.

    Anchored to the next *trading* day, when missing data actually matters.
    """
    local = datetime.combine(next_trading_day(trade_date), alert_after_local_time(), tzinfo=TAIPEI)
    return local.astimezone(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _as_date(value: date | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def is_final(trade_date: date | str, fetched_at: datetime | None) -> bool:
    """True when a row for ``trade_date`` fetched at ``fetched_at`` is final.

    ``fetched_at`` None is a legacy row (pre-#396, outside the migration window).
    """
    if fetched_at is None:
        return True
    return _as_utc(fetched_at) >= finality_cutoff(_as_date(trade_date))


def latest_final_trading_day(now: datetime) -> date:
    """Newest TW trading day whose finality cutoff is at or before ``now``."""
    current = _as_utc(now)
    candidate = latest_trading_day_on_or_before(current.astimezone(TAIPEI).date())
    for _ in range(_TRADING_DAY_LOOKBACK):
        if finality_cutoff(candidate) <= current:
            return candidate
        candidate = latest_trading_day_on_or_before(candidate - timedelta(days=1))
    return candidate


def latest_alertable_trading_day(now: datetime) -> date:
    """Newest TW trading day whose missed-finality alert time is at or before ``now``."""
    current = _as_utc(now)
    candidate = latest_trading_day_on_or_before(current.astimezone(TAIPEI).date())
    for _ in range(_TRADING_DAY_LOOKBACK):
        if finality_alert_at(candidate) <= current:
            return candidate
        candidate = latest_trading_day_on_or_before(candidate - timedelta(days=1))
    return candidate


class FinalityFilter:
    """Memoized ``is_final`` for filtering many rows in one read."""

    def __init__(self) -> None:
        self._cutoffs: dict[date, datetime] = {}

    def __call__(self, trade_date: date | str, fetched_at: datetime | None) -> bool:
        if fetched_at is None:
            return True
        day = _as_date(trade_date)
        cutoff = self._cutoffs.get(day)
        if cutoff is None:
            cutoff = finality_cutoff(day)
            self._cutoffs[day] = cutoff
        return _as_utc(fetched_at) >= cutoff


def non_final_headroom_days() -> int:
    """Extra stored rows to read so dropping non-final days still fills a window.

    Only days inside the rolling refresh window can be non-final.
    """
    return max(settings.taiwan_market_data_refresh_recent_days, 1) + 3


def final_rows_only(rows: list) -> list:
    """Drop stored rows that are not final; rows keep their order.

    Rows without a ``source_fetched_at`` attribute or with NULL are legacy-final.
    """
    check = FinalityFilter()
    return [row for row in rows if check(row.date, getattr(row, "source_fetched_at", None))]


@dataclass(frozen=True)
class FinalityStatus:
    dataset: str
    market: str
    trade_date: str
    final: bool
    alert_at: str
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "dataset": self.dataset,
            "market": self.market,
            "trade_date": self.trade_date,
            "final": self.final,
            "alert_at": self.alert_at,
            "error": self.error,
        }


def check_missed_finality(
    now: datetime,
    *,
    has_final_rows: Callable[[str, str, date], bool],
    feeds: tuple[tuple[str, str], ...],
) -> list[FinalityStatus]:
    """Check that the latest alertable trading day is final for every feed.

    ``has_final_rows(dataset, market, trade_date)`` reports whether any stored
    row for that day is final. A missing feed logs
    ``taiwan_market_data.finality.missed`` at WARNING; nothing passes silently.
    """
    trade_date = latest_alertable_trading_day(now)
    alert_at = finality_alert_at(trade_date).isoformat()
    statuses: list[FinalityStatus] = []
    for dataset, market in feeds:
        error: str | None = None
        try:
            final = bool(has_final_rows(dataset, market, trade_date))
        except Exception as exc:  # noqa: BLE001 - a failed check is itself a missed finality
            final = False
            error = type(exc).__name__
        status = FinalityStatus(
            dataset=dataset,
            market=market,
            trade_date=trade_date.isoformat(),
            final=final,
            alert_at=alert_at,
            error=error,
        )
        statuses.append(status)
        if not final:
            logger.warning(
                "Taiwan daily data not final by alert time",
                extra={"event": "taiwan_market_data.finality.missed", **status.as_dict()},
            )
    return statuses
