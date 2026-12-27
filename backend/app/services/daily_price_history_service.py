"""Persisted daily bars + rate-limited backfill for Taiwan/US history (#269)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import datetime as stdlib_datetime
import logging
import math
import threading
import time
from typing import Literal
from zoneinfo import ZoneInfo

from app.models.quote import CandleRecord, QuoteRecord
from app.models.stock import StockRecord
from app.repositories.daily_price_bar_repository import (
    bars_to_candles,
    daily_price_bar_repository,
)
from app.services.market_clock import is_market_open, is_trading_day, market_session_window
from app.services.quote_redis_cache import get_cached_quote
from app.services.providers.tw_provider import _month_anchor

logger = logging.getLogger(__name__)

# Verified upstream labels written by ``_persist`` — never the flight-key family.
_KNOWN_UPSTREAM_SOURCES = frozenset({"twse", "tpex", "yahoo"})
_POSTGRES_CACHE_LOCATION = "postgresql_daily_price_bars"
HistoryOrigin = Literal[
    "postgresql_cache",
    "upstream_fetch",
    "mixed",
    "unknown",
]


@dataclass(frozen=True)
class HistoryProvenance:
    """Honest attribution for OHLCV used by technical indicators (#361).

    ``source_provider`` is the upstream feed when known (twse/tpex/yahoo).
    ``history_cache_location`` is where bars were read from when known.
    ``history_origin`` summarizes cache vs upstream without inventing a feed name.
    """

    source_provider: str | None
    history_cache_location: str | None
    history_origin: HistoryOrigin


@dataclass(frozen=True)
class HistoryFetchStats:
    """Outcome of one history load — attempts vs usable upstream bars (#361).

    ``months_attempted`` counts budget spend (including failed requests).
    ``upstream_bars_obtained`` counts bars successfully returned this turn.
    """

    months_attempted: int = 0
    upstream_bars_obtained: int = 0
    had_readable_postgres: bool = False
    persisted_upstream: bool = False
    # True only when missing months were left unfetched because of the budget.
    stopped_budget_exhausted: bool = False


def exchange_upstream_source(stock: StockRecord) -> str:
    """Map exchange to the upstream label used when persisting bars."""
    if stock.exchange == "TWSE":
        return "twse"
    if stock.exchange == "TPEx":
        return "tpex"
    return "yahoo"

_DAILY_RANGES = frozenset({"1W", "1M", "3M", "6M", "1Y", "MAX"})
_RANGE_LIMITS = {
    "1W": 10,
    "1M": 90,
    "3M": 125,
    "6M": 190,
    "1Y": 320,
    "MAX": 800,
}
# Per-host spacing so cold backfills cannot stampede TWSE/TPEx/Yahoo.
_HOST_MIN_INTERVAL_SECONDS = {
    "twse": 1.25,
    "tpex": 1.25,
    "yahoo": 0.75,
}
_host_lock = threading.Lock()
_next_host_slot: dict[str, float] = dict.fromkeys(_HOST_MIN_INTERVAL_SECONDS, 0.0)
_MONTH_FAILURE_COOLDOWN_SECONDS = 15 * 60


class DailyPriceHistoryService:
    def __init__(self, repository=daily_price_bar_repository) -> None:
        self._repo = repository
        self._month_marks: set[tuple[str, str, str]] = set()
        self._month_retry_after: dict[tuple[str, str, str], float] = {}

    def supports_range(self, range_name: str) -> bool:
        return range_name in _DAILY_RANGES

    def get_daily_history(
        self,
        stock: StockRecord,
        range_name: str,
        *,
        limit: int | None = None,
        provider,
    ) -> list[CandleRecord]:
        """Return daily candles from Postgres, backfilling months never stored."""
        candles, _months, _stats = self.get_daily_history_within_budget(
            stock,
            range_name,
            limit=limit,
            provider=provider,
            max_month_fetches=None,
        )
        return candles

    def get_daily_history_within_budget(
        self,
        stock: StockRecord,
        range_name: str,
        *,
        limit: int | None = None,
        provider,
        max_month_fetches: int | None,
    ) -> tuple[list[CandleRecord], int, HistoryFetchStats]:
        """Like ``get_daily_history``, but caps upstream month fetches.

        Returns ``(candles, months_attempted, stats)``. ``months_attempted`` is
        the budget counter (includes failed requests). Provenance must use
        ``stats.upstream_bars_obtained``, not attempt count. When
        ``max_month_fetches`` is 0, only stored bars are returned. When
        ``None``, behavior matches the uncapped backfill path.
        """
        candle_limit = limit if limit is not None else _RANGE_LIMITS.get(range_name, 90)
        stored, readable = self._load_stored(stock, max(candle_limit + 5, 40))
        had_readable_postgres = bool(readable)

        if not readable:
            if max_month_fetches is not None and max_month_fetches <= 0:
                empty_stats = HistoryFetchStats(
                    months_attempted=0,
                    upstream_bars_obtained=0,
                    had_readable_postgres=False,
                    persisted_upstream=False,
                    stopped_budget_exhausted=True,
                )
                return [], 0, empty_stats
            # Legacy full-range pull counts as one upstream attempt for budgeting.
            # Persistence for this path is unchanged (in-memory only when store
            # was unreadable); provenance still records obtained bars.
            stored = self._fetch_legacy(stock, range_name, candle_limit, provider)
            months_attempted = 1
            upstream_bars_obtained = len(stored)
            persisted_upstream = False
            stopped_budget_exhausted = False
        else:
            all_missing = self._missing_months(stock, stored, candle_limit)
            selected = _apply_month_budget(all_missing, max_month_fetches)
            stopped_budget_exhausted = len(selected) < len(all_missing)
            (
                stored,
                months_attempted,
                upstream_bars_obtained,
                persisted_upstream,
            ) = self._backfill_selected_months(
                stock,
                stored,
                selected,
                range_name=range_name,
                candle_limit=candle_limit,
                provider=provider,
            )

        stats = HistoryFetchStats(
            months_attempted=months_attempted,
            upstream_bars_obtained=upstream_bars_obtained,
            had_readable_postgres=had_readable_postgres,
            persisted_upstream=persisted_upstream,
            stopped_budget_exhausted=stopped_budget_exhausted,
        )
        merged = self._merge_forming_candle_from_cache(stock, stored)
        if candle_limit > 0 and len(merged) > candle_limit:
            return merged[-candle_limit:], months_attempted, stats
        return merged, months_attempted, stats

    def _backfill_selected_months(
        self,
        stock: StockRecord,
        stored: list[CandleRecord],
        missing: list[date],
        *,
        range_name: str,
        candle_limit: int,
        provider,
    ) -> tuple[list[CandleRecord], int, int, bool]:
        if not missing:
            return stored, 0, 0, False
        fetched, failed = self._fetch_missing_months(
            stock,
            missing,
            range_name=range_name,
            limit=candle_limit,
            provider=provider,
        )
        if failed and not stored and not fetched:
            raise RuntimeError("Daily history temporarily unavailable")
        if not fetched:
            return stored, len(missing), 0, False
        if not self._persist(stock, fetched):
            return _overlay(stored, fetched), len(missing), len(fetched), False
        reloaded, still_readable = self._load_stored(stock, max(candle_limit + 5, 40))
        merged = reloaded if still_readable and reloaded else _overlay(stored, fetched)
        return merged, len(missing), len(fetched), True

    def peek_daily_history(
        self,
        stock: StockRecord,
        range_name: str,
        *,
        limit: int | None = None,
    ) -> tuple[list[CandleRecord], bool]:
        """Stored bars plus the forming candle, and whether upstream months are still missing."""
        candle_limit = limit if limit is not None else _RANGE_LIMITS.get(range_name, 90)
        stored, readable = self._load_stored(stock, max(candle_limit + 5, 40))
        if not readable:
            return [], True
        missing = self._missing_months(stock, stored, candle_limit)
        merged = self._merge_forming_candle_from_cache(stock, stored)
        if candle_limit > 0 and len(merged) > candle_limit:
            merged = merged[-candle_limit:]
        return merged, bool(missing)

    def resolve_history_provenance(
        self,
        stock: StockRecord,
        *,
        months_fetched: int = 0,
        upstream_bars_obtained: int | None = None,
        had_readable_postgres: bool | None = None,
        first_bar_as_of: str | None = None,
        last_bar_as_of: str | None = None,
        limit: int = 800,
        fetch_stats: HistoryFetchStats | None = None,
    ) -> HistoryProvenance:
        """Attribute OHLCV actually used for calculation (#361).

        Failed upstream attempts do **not** count as ``upstream_fetch`` /
        ``mixed``. Prefer ``DailyPriceBar.source`` values inside the candle
        window when provided. When this turn obtained usable upstream bars and
        the store has no known source in-range, use the exchange→feed mapping
        ``_persist`` would write. Never invent a provider from attempt count
        alone; never report the flight-key family ``tw_default``.

        ``months_fetched`` is retained for call-site compatibility but is not
        treated as evidence of successful collection.
        """
        del months_fetched  # attempt budget ≠ provenance evidence
        if fetch_stats is not None:
            obtained = int(fetch_stats.upstream_bars_obtained)
            had_pg: bool | None = bool(fetch_stats.had_readable_postgres)
        else:
            obtained = (
                int(upstream_bars_obtained)
                if upstream_bars_obtained is not None
                else 0
            )
            had_pg = had_readable_postgres

        stored_sources = self._read_stored_sources(
            stock,
            first_bar_as_of=first_bar_as_of,
            last_bar_as_of=last_bar_as_of,
            limit=limit,
        )
        known = {source for source in stored_sources if source in _KNOWN_UPSTREAM_SOURCES}

        # Storage location is independent of upstream provider identity.
        if had_pg is True or (had_pg is None and bool(stored_sources)):
            cache_location: str | None = _POSTGRES_CACHE_LOCATION
        else:
            cache_location = None

        return HistoryProvenance(
            source_provider=_resolve_source_provider(stock, known, obtained),
            history_cache_location=cache_location,
            history_origin=_resolve_history_origin(obtained, cache_location),
        )

    def _read_stored_sources(
        self,
        stock: StockRecord,
        *,
        first_bar_as_of: str | None,
        last_bar_as_of: str | None,
        limit: int,
    ) -> set[str]:
        try:
            if not self._repo.is_available():
                return set()
            start = _parse_bar_date(first_bar_as_of)
            end = _parse_bar_date(last_bar_as_of)
            in_range = getattr(self._repo, "distinct_sources_in_range", None)
            if start is not None and end is not None and callable(in_range):
                return {
                    source.lower()
                    for source in in_range(
                        market=stock.market,
                        symbol=stock.symbol,
                        start_date=start,
                        end_date=end,
                    )
                }
            return {
                source.lower()
                for source in self._repo.distinct_sources(
                    market=stock.market,
                    symbol=stock.symbol,
                    limit=max(limit, 40),
                )
            }
        except Exception as exc:  # noqa: BLE001 - provenance must not break scans
            logger.debug(
                "Daily price bar source read failed; provenance stays unknown",
                extra={
                    "event": "daily_price_history.provenance.read_failed",
                    "stock_id": stock.id,
                    "error_type": type(exc).__name__,
                },
            )
            return set()

    def refresh_closed_current_month(self, stock: StockRecord, provider) -> bool:
        """After the close, fill the last completed session's month for one symbol."""
        now = datetime.now(ZoneInfo(stock.timezone))
        if is_market_open(stock.market, now):
            return False
        last_session = _last_completed_session_date(stock, now)
        if last_session is None:
            return False
        stored, readable = self._load_stored(stock, 40)
        if not readable:
            return False
        latest = _latest_bar_date(stored)
        if latest is not None and latest >= last_session:
            return False
        month = date(last_session.year, last_session.month, 1)
        if self._month_is_cooling(stock, month):
            return False
        _wait_for_host_slot(_host_for_stock(stock))
        try:
            fetched = self._fetch_one_month(stock, month, provider, range_name="1M", limit=40)
        except Exception as exc:  # noqa: BLE001 - keep the sampler moving
            logger.debug(
                "Closed-market month refresh failed",
                extra={
                    "event": "daily_price_history.month_refresh.failed",
                    "stock_id": stock.id,
                    "month": month.isoformat(),
                    "error_type": type(exc).__name__,
                },
            )
            self._cool_month(stock, month)
            return False
        if fetched:
            self._persist(stock, fetched)
        self._settle_month_fetch(stock, month, fetched)
        return True

    def _load_stored(
        self, stock: StockRecord, limit: int
    ) -> tuple[list[CandleRecord], bool]:
        if not self._repo.is_available():
            return [], False
        try:
            rows = self._repo.list_bars(
                market=stock.market,
                symbol=stock.symbol,
                limit=limit,
            )
            return bars_to_candles(rows), True
        except Exception as exc:  # noqa: BLE001 - unit tests / broken DATABASE_URL
            logger.debug(
                "Daily price bar read failed; using provider path",
                extra={
                    "event": "daily_price_history.store.read_failed",
                    "stock_id": stock.id,
                    "error_type": type(exc).__name__,
                },
            )
            return [], False

    def _persist(self, stock: StockRecord, candles: list[CandleRecord]) -> bool:
        if not self._repo.is_available():
            return False
        source = (
            "twse"
            if stock.exchange == "TWSE"
            else ("tpex" if stock.exchange == "TPEx" else "yahoo")
        )
        try:
            self._repo.upsert_candles(
                market=stock.market,
                symbol=stock.symbol,
                candles=candles,
                source=source,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "Daily price bar write failed; continuing without store",
                extra={
                    "event": "daily_price_history.store.write_failed",
                    "stock_id": stock.id,
                    "error_type": type(exc).__name__,
                },
            )
            return False

    def _missing_months(
        self, stock: StockRecord, stored: list[CandleRecord], limit: int
    ) -> list[date]:
        now = datetime.now(ZoneInfo(stock.timezone))
        today = now.date()
        current_month = date(today.year, today.month, 1)
        covered = {candle.time[:7] for candle in stored if len(candle.time) >= 7}
        marked = self._known_month_keys(stock)
        missing: list[date] = []
        for offset in range(months_needed_for_limit(limit)):
            month = _month_anchor(today, offset)
            if self._month_is_cooling(stock, month):
                continue
            if month == current_month:
                if self._current_month_is_behind(stock, stored, month, now, marked):
                    missing.append(month)
                continue
            token = month.strftime("%Y-%m")
            if token in covered or token in marked:
                continue
            missing.append(month)
        return missing

    def _current_month_is_behind(
        self,
        stock: StockRecord,
        stored: list[CandleRecord],
        month: date,
        now: datetime,
        marked: set[str],
    ) -> bool:
        """The open month stays eligible until its latest bar reaches the last close."""
        token = month.strftime("%Y-%m")
        latest = _latest_bar_date(
            [candle for candle in stored if candle.time.startswith(token)]
        )
        last_completed = _last_completed_session_date(stock, now)
        if last_completed is None or last_completed < month:
            return latest is None and token not in marked
        return latest is None or latest < last_completed

    def _fetch_legacy(
        self,
        stock: StockRecord,
        range_name: str,
        limit: int,
        provider,
    ) -> list[CandleRecord]:
        _wait_for_host_slot(_host_for_stock(stock))
        return self._call_uncached(stock, range_name, limit, provider)

    def _fetch_missing_months(
        self,
        stock: StockRecord,
        missing: list[date],
        *,
        range_name: str,
        limit: int,
        provider,
    ) -> tuple[list[CandleRecord], bool]:
        fetch_month = getattr(provider, "fetch_daily_month", None)
        if callable(fetch_month):
            return self._fetch_months_individually(stock, missing, fetch_month)

        _wait_for_host_slot(_host_for_stock(stock))
        try:
            bars = self._call_uncached(stock, range_name, limit, provider)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Daily history backfill failed",
                extra={
                    "event": "daily_price_history.backfill.failed",
                    "stock_id": stock.id,
                    "range_name": range_name,
                    "error_type": type(exc).__name__,
                },
            )
            self._cool_months(stock, missing)
            return [], True
        # An empty range call is how Yahoo reports a temporary failure. Do not
        # record those months as fetched.
        if not bars:
            self._cool_months(stock, missing)
            return [], True
        self._settle_range_months(stock, missing, bars)
        return bars, False

    def _fetch_months_individually(
        self,
        stock: StockRecord,
        missing: list[date],
        fetch_month,
    ) -> tuple[list[CandleRecord], bool]:
        collected: list[CandleRecord] = []
        failed = False
        for month in missing:
            _wait_for_host_slot(_host_for_stock(stock))
            try:
                bars = fetch_month(stock, month) or []
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Daily month fetch failed",
                    extra={
                        "event": "daily_price_history.month.failed",
                        "stock_id": stock.id,
                        "month": month.isoformat(),
                        "error_type": type(exc).__name__,
                    },
                )
                self._cool_month(stock, month)
                failed = True
                continue
            collected.extend(bars)
            self._settle_month_fetch(stock, month, bars)
        return collected, failed

    def _settle_range_months(
        self,
        stock: StockRecord,
        missing: list[date],
        bars: list[CandleRecord],
    ) -> None:
        now = datetime.now(ZoneInfo(stock.timezone))
        current_month = date(now.year, now.month, 1)
        for month in missing:
            token = month.strftime("%Y-%m")
            month_bars = [candle for candle in bars if candle.time.startswith(token)]
            if month_bars:
                self._settle_month_fetch(stock, month, month_bars)
            elif month < current_month:
                self._mark_month(stock, month, 0)
            else:
                self._cool_month(stock, month)

    def _cool_months(self, stock: StockRecord, months: list[date]) -> None:
        for month in months:
            self._cool_month(stock, month)

    def _fetch_one_month(
        self,
        stock: StockRecord,
        month: date,
        provider,
        *,
        range_name: str,
        limit: int,
    ) -> list[CandleRecord]:
        fetch_month = getattr(provider, "fetch_daily_month", None)
        if callable(fetch_month):
            return list(fetch_month(stock, month) or [])
        return self._call_uncached(stock, range_name, limit, provider)

    def _call_uncached(
        self,
        stock: StockRecord,
        range_name: str,
        limit: int,
        provider,
    ) -> list[CandleRecord]:
        fetch_daily = getattr(provider, "fetch_daily_history_uncached", None)
        if callable(fetch_daily):
            return list(fetch_daily(stock, limit=limit, range_name=range_name) or [])
        get_history = getattr(provider, "get_history", None)
        if not callable(get_history):
            return []
        return list(get_history(stock.id, range_name, limit=limit) or [])

    def _known_month_keys(self, stock: StockRecord) -> set[str]:
        keys = {
            month
            for market, symbol, month in self._month_marks
            if market == stock.market and symbol == stock.symbol
        }
        list_fetched = getattr(self._repo, "list_fetched_months", None)
        if not callable(list_fetched):
            return keys
        try:
            keys |= set(list_fetched(market=stock.market, symbol=stock.symbol))
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "Fetched-month read failed",
                extra={
                    "event": "daily_price_history.month_mark.read_failed",
                    "stock_id": stock.id,
                    "error_type": type(exc).__name__,
                },
            )
        return keys

    def _settle_month_fetch(
        self, stock: StockRecord, month: date, bars: list[CandleRecord]
    ) -> None:
        self._mark_month(stock, month, len(bars))
        now = datetime.now(ZoneInfo(stock.timezone))
        current_month = date(now.year, now.month, 1)
        if month != current_month:
            return
        last_completed = _last_completed_session_date(stock, now)
        latest = _latest_bar_date(bars)
        if (
            last_completed is not None
            and last_completed >= month
            and (latest is None or latest < last_completed)
        ):
            self._cool_month(stock, month)

    def _mark_month(self, stock: StockRecord, month: date, bar_count: int) -> None:
        token = month.strftime("%Y-%m")
        self._month_marks.add((stock.market, stock.symbol, token))
        mark = getattr(self._repo, "mark_month_fetched", None)
        if not callable(mark):
            return
        try:
            mark(
                market=stock.market,
                symbol=stock.symbol,
                month_start=date(month.year, month.month, 1),
                bar_count=bar_count,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "Fetched-month write failed",
                extra={
                    "event": "daily_price_history.month_mark.write_failed",
                    "stock_id": stock.id,
                    "error_type": type(exc).__name__,
                },
            )

    def _month_key(self, stock: StockRecord, month: date) -> tuple[str, str, str]:
        return (stock.market, stock.symbol, month.strftime("%Y-%m"))

    def _month_is_cooling(self, stock: StockRecord, month: date) -> bool:
        until = self._month_retry_after.get(self._month_key(stock, month), 0.0)
        return time.monotonic() < until

    def _cool_month(self, stock: StockRecord, month: date) -> None:
        self._month_retry_after[self._month_key(stock, month)] = (
            time.monotonic() + _MONTH_FAILURE_COOLDOWN_SECONDS
        )

    def _merge_forming_candle_from_cache(
        self,
        stock: StockRecord,
        candles: list[CandleRecord],
    ) -> list[CandleRecord]:
        """Build today's bar from the quote cache — never a fresh MIS call (#269)."""
        now = datetime.now(ZoneInfo(stock.timezone))
        if not is_trading_day(stock.market, now):
            return candles
        session_start, _session_end = market_session_window(stock.market, now.date())
        if now.time().replace(second=0, microsecond=0) < session_start:
            return candles
        quote = get_cached_quote(stock.id)
        session = _session_candle_from_quote(stock, quote, now)
        if session is None:
            return candles
        return _upsert_by_date(
            candles,
            session,
            replace_existing=is_market_open(stock.market, now),
        )


def _quote_is_for_session_date(stock: StockRecord, quote: QuoteRecord, session_day: date) -> bool:
    raw = (quote.timestamp or "").strip()
    if not raw:
        return False
    try:
        parsed = stdlib_datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(stock.timezone))
    return parsed.astimezone(ZoneInfo(stock.timezone)).date() == session_day


def _host_for_stock(stock: StockRecord) -> str:
    if stock.market == "TW":
        return "tpex" if stock.exchange == "TPEx" else "twse"
    return "yahoo"


def _wait_for_host_slot(host: str) -> None:
    interval = _HOST_MIN_INTERVAL_SECONDS.get(host, 1.0)
    with _host_lock:
        now = time.monotonic()
        slot = max(now, _next_host_slot.get(host, 0.0))
        _next_host_slot[host] = slot + interval
        delay = max(0.0, slot - now)
    if delay > 0:
        time.sleep(delay)


def _session_candle_from_quote(
    stock: StockRecord,
    quote: QuoteRecord | None,
    now: datetime,
) -> CandleRecord | None:
    if quote is None:
        return None
    if not _quote_is_for_session_date(stock, quote, now.date()):
        return None
    open_price = quote.open
    high_price = quote.high
    low_price = quote.low
    last_price = quote.last_price
    if open_price is None or high_price is None or low_price is None:
        return None
    if not all(
        isinstance(value, (int, float)) and value > 0
        for value in (open_price, high_price, low_price, last_price)
    ):
        return None
    volume = int(quote.volume or 0)
    return CandleRecord(
        time=now.date().isoformat(),
        open=float(open_price),
        high=float(high_price),
        low=float(low_price),
        close=float(last_price),
        volume=volume,
    )


def _upsert_by_date(
    candles: list[CandleRecord],
    session: CandleRecord,
    *,
    replace_existing: bool,
) -> list[CandleRecord]:
    session_day = session.time[:10]
    result: list[CandleRecord] = []
    found = False
    for candle in candles:
        if candle.time[:10] == session_day:
            found = True
            if not replace_existing:
                result.append(candle)
            continue
        result.append(candle)
    if replace_existing or not found:
        result.append(session)
    return sorted(result, key=lambda item: item.time)


def _apply_month_budget(missing: list[date], max_month_fetches: int | None) -> list[date]:
    if max_month_fetches is None:
        return missing
    if max_month_fetches <= 0:
        return []
    return missing[:max_month_fetches]


def _resolve_source_provider(
    stock: StockRecord, known: set[str], obtained: int
) -> str | None:
    if len(known) == 1:
        return next(iter(known))
    if not known and obtained > 0:
        return exchange_upstream_source(stock)
    return None


def _resolve_history_origin(obtained: int, cache_location: str | None) -> HistoryOrigin:
    if obtained > 0:
        return "mixed" if cache_location else "upstream_fetch"
    if cache_location:
        return "postgresql_cache"
    return "unknown"


def _parse_bar_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def months_needed_for_limit(limit: int) -> int:
    return max(2, math.ceil(limit / 20) + 1)


def _latest_bar_date(candles: list[CandleRecord]) -> date | None:
    latest: date | None = None
    for candle in candles:
        try:
            bar_date = date.fromisoformat(candle.time[:10])
        except ValueError:
            continue
        if latest is None or bar_date > latest:
            latest = bar_date
    return latest


def _overlay(stored: list[CandleRecord], fetched: list[CandleRecord]) -> list[CandleRecord]:
    by_day = {candle.time[:10]: candle for candle in stored}
    for candle in fetched:
        by_day[candle.time[:10]] = candle
    return sorted(by_day.values(), key=lambda item: item.time)


def _last_completed_session_date(stock: StockRecord, now: datetime) -> date | None:
    day = now.date()
    for _ in range(12):
        probe = now.replace(
            year=day.year,
            month=day.month,
            day=day.day,
            hour=12,
            minute=0,
            second=0,
            microsecond=0,
        )
        if is_trading_day(stock.market, probe):
            _session_start, session_end = market_session_window(stock.market, day)
            if day < now.date() or now.time() >= session_end:
                return day
        day -= timedelta(days=1)
    return None


daily_price_history_service = DailyPriceHistoryService()
