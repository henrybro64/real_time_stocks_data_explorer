from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from html.parser import HTMLParser
import logging
import re
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo

from app.services import tw_exchange_sessions
from app.services.http_client import HttpFetchError, fetch_text


logger = logging.getLogger(__name__)

MARKET_TIMEZONES = {
    "US": ZoneInfo("America/New_York"),
    "TW": ZoneInfo("Asia/Taipei"),
}

MARKET_WINDOWS = {
    "US": (time(9, 30), time(16, 0)),
    "TW": (time(9, 0), time(13, 30)),
}

# NYSE/Nasdaq early close is 13:00 ET on these recurring session types.
_US_EARLY_CLOSE = time(13, 0)

_TWSE_HOLIDAY_URL = "https://www.twse.com.tw/holidaySchedule/holidaySchedule"
_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


class _TableRowParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._current_row: list[str] | None = None
        self._cell_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._current_row = []
        elif tag in {"td", "th"} and self._current_row is not None:
            self._cell_parts = []

    def handle_data(self, data: str) -> None:
        if self._cell_parts is not None:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._current_row is not None and self._cell_parts is not None:
            cell = "".join(self._cell_parts).strip()
            self._current_row.append(" ".join(cell.split()))
            self._cell_parts = None
        elif tag == "tr" and self._current_row is not None:
            if self._current_row:
                self.rows.append(self._current_row)
            self._current_row = None
            self._cell_parts = None


def market_now(market: str) -> datetime:
    return datetime.now(MARKET_TIMEZONES[market])


def market_local_time(market: str, now: datetime | None = None) -> datetime:
    current = now or market_now(market)
    return current.astimezone(MARKET_TIMEZONES[market])


def is_trading_day(
    market: str,
    now: datetime | None = None,
    *,
    allow_holiday_fetch: bool = True,
) -> bool:
    """Scheduled trading day that the exchange record has not shown closed (#421)."""
    current = market_local_time(market, now)
    if not _is_scheduled_trading_day(market, current, allow_holiday_fetch=allow_holiday_fetch):
        return False
    return market != "TW" or not tw_exchange_sessions.is_unscheduled_closure(
        current.date(), read_store=allow_holiday_fetch
    )


def _is_scheduled_trading_day(
    market: str,
    now: datetime | None = None,
    *,
    allow_holiday_fetch: bool = True,
) -> bool:
    current = market_local_time(market, now)
    current_date = current.date()
    if current.weekday() >= 5:
        return False
    if market == "US":
        return current_date not in _us_market_holidays(current_date.year)
    if market == "TW":
        if not allow_holiday_fetch:
            holidays = _tw_holiday_success.get(current_date.year)
            # A missing calendar must not start a TWSE request on this path.
            if holidays is None or not _valid_tw_holiday_calendar(
                current_date.year, holidays
            ):
                return True
            return current_date not in holidays
        year = current_date.year
        holidays = _tw_market_holidays(year)
        if not holidays and _holiday_needs_repair(year):
            # A persisted legacy calendar held foreign-year dates or was empty.
            # Repair it through the year-specific TWSE request (#413).
            holidays = refresh_tw_market_holidays(year)
        return current_date not in holidays
    raise KeyError(market)


def market_session_close(market: str, on_date: date) -> time:
    """Return the regular or early session close for ``market`` on ``on_date``."""
    _start, default_close = MARKET_WINDOWS[market]
    if market == "US" and on_date in _us_early_close_days(on_date.year):
        return _US_EARLY_CLOSE
    return default_close


def market_session_window(market: str, on_date: date) -> tuple[time, time]:
    start, _default_close = MARKET_WINDOWS[market]
    return start, market_session_close(market, on_date)


def last_completed_session_date(
    market: str,
    now: datetime | None = None,
    *,
    allow_holiday_fetch: bool = True,
) -> date | None:
    """Most recent session whose regular close is already in the past."""
    current = market_local_time(market, now)
    day = current.date()
    for _ in range(12):
        probe = datetime.combine(day, time.min, tzinfo=current.tzinfo)
        if is_trading_day(market, probe, allow_holiday_fetch=allow_holiday_fetch):
            _start, session_end = market_session_window(market, day)
            current_clock = current.time().replace(second=0, microsecond=0)
            if day < current.date() or current_clock >= session_end:
                return day
        day -= timedelta(days=1)
    return None


def timestamp_is_completed_session_close(
    market: str,
    timestamp: str,
    now: datetime | None = None,
    *,
    allow_holiday_fetch: bool = True,
) -> bool:
    """True when ``timestamp`` is the closing print of the last completed session."""
    if market not in MARKET_TIMEZONES:
        return False
    raw = timestamp.strip()
    if not raw:
        return False
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        return False
    current = market_local_time(market, now)
    local_quote = parsed.astimezone(current.tzinfo)
    session_day = last_completed_session_date(
        market,
        current,
        allow_holiday_fetch=allow_holiday_fetch,
    )
    if session_day is None or local_quote.date() != session_day:
        return False
    close_at = market_session_close(market, session_day)
    close_stamp = local_quote.replace(
        hour=close_at.hour,
        minute=close_at.minute,
        second=0,
        microsecond=0,
    )
    return local_quote >= close_stamp


def is_market_open(
    market: str,
    now: datetime | None = None,
    *,
    allow_holiday_fetch: bool = True,
) -> bool:
    current = market_local_time(market, now)
    if not is_trading_day(market, current, allow_holiday_fetch=allow_holiday_fetch):
        return False
    start, end = market_session_window(market, current.date())
    current_time = current.time().replace(second=0, microsecond=0)
    return start <= current_time <= end


def quote_session_is_live(
    market: str,
    quote_time: datetime,
    now: datetime | None = None,
    *,
    allow_holiday_fetch: bool = True,
) -> bool:
    """True only while the market is open now and the quote is from today's session.

    Judging the quote's own timestamp alone would keep a closing print
    (for example U.S. 16:00:01 ET) marked open all evening (#262). Taiwan
    already used this rule (#258); U.S. quotes and cached reads share it.

    Cached quote reads pass ``allow_holiday_fetch=False`` so a TWSE holiday
    lookup cannot run while the quote-cache lock is held. Callers preload
    the calendar before taking that lock.
    """
    current = market_local_time(market, now)
    if not is_market_open(market, current, allow_holiday_fetch=allow_holiday_fetch):
        return False
    return quote_time.astimezone(current.tzinfo).date() == current.date()


def is_within_hour_before_market_open(
    market: str, now: datetime | None = None
) -> bool:
    """Trading day, venue closed, local time in [session_start - 1h, session_start)."""
    if is_market_open(market, now):
        return False
    current = market_local_time(market, now)
    if not is_trading_day(market, current):
        return False
    start, _end = MARKET_WINDOWS[market]
    session_start = current.replace(
        hour=start.hour,
        minute=start.minute,
        second=0,
        microsecond=0,
    )
    window_start = session_start - timedelta(hours=1)
    current_minute = current.replace(second=0, microsecond=0)
    return window_start <= current_minute < session_start


def current_snapshot_bucket(market: str, now: datetime | None = None) -> datetime | None:
    current = market_local_time(market, now)
    if not is_market_open(market, current):
        return None

    start, end = market_session_window(market, current.date())
    effective_current = current
    if current.time().replace(second=0, microsecond=0) == end:
        effective_current = current - timedelta(minutes=1)

    bucket_start = effective_current.replace(minute=0, second=0, microsecond=0)
    bucket_end = bucket_start + timedelta(hours=1)
    session_start = effective_current.replace(
        hour=start.hour,
        minute=start.minute,
        second=0,
        microsecond=0,
    )
    session_end = effective_current.replace(
        hour=end.hour,
        minute=end.minute,
        second=0,
        microsecond=0,
    )
    if bucket_end <= session_start or bucket_start > session_end:
        return None
    return bucket_start.astimezone(timezone.utc)


def current_rankings_snapshot_bucket(market: str, now: datetime | None = None) -> datetime | None:
    return _current_intraday_bucket(market, now, bucket_minutes=30)


# End-of-day TW institutional files (T86 / TPEx dailyTrade) become the applicable
# rankings cache key at 18:00 Asia/Taipei. Keep this as the single cutoff used by
# snapshot lookup, persist, and item timestamps. Separate from the detail-page
# store finality cutoff in app.services.taiwan_daily_finality (#396).
TW_DAILY_PUBLISH_TIME = time(18, 0)
# Lunar New Year closures can exceed the generic 10-day trading-day lookback.
TW_INSTITUTIONAL_DAILY_LOOKBACK_DAYS = 21


def latest_trading_day_bucket(
    market: str,
    now: datetime | None = None,
    *,
    available_after: time | None = None,
    lookback_days: int = 10,
    include_exchange_holidays: bool = True,
) -> datetime | None:
    current = market_local_time(market, now)
    candidate_date = current.date()
    current_time = current.time().replace(second=0, microsecond=0)
    if available_after is not None and current_time < available_after:
        candidate_date -= timedelta(days=1)

    for day_offset in range(lookback_days):
        current_date = candidate_date - timedelta(days=day_offset)
        trading_probe = datetime.combine(
            current_date,
            time(12, 0),
            tzinfo=MARKET_TIMEZONES[market],
        )
        if include_exchange_holidays:
            if not is_trading_day(market, trading_probe):
                continue
        elif trading_probe.weekday() >= 5:
            continue
        return datetime.combine(
            current_date,
            time(0, 0),
            tzinfo=MARKET_TIMEZONES[market],
        ).astimezone(timezone.utc)
    return None


def tw_institutional_daily_bucket_for_date(ranking_date: date) -> datetime:
    """Return the UTC cache key for a TW institutional ranking date (18:00 Taipei)."""
    return datetime.combine(
        ranking_date,
        TW_DAILY_PUBLISH_TIME,
        tzinfo=MARKET_TIMEZONES["TW"],
    ).astimezone(timezone.utc)


def tw_institutional_daily_bucket_from_timestamp(raw: str) -> datetime | None:
    """Normalize a live item timestamp onto the shared 18:00 Taipei daily key."""
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    ranking_date = parsed.astimezone(MARKET_TIMEZONES["TW"]).date()
    return tw_institutional_daily_bucket_for_date(ranking_date)


def tw_institutional_daily_snapshot_bucket(
    now: datetime | None = None,
    *,
    include_exchange_holidays: bool = True,
) -> datetime | None:
    """Return the 18:00 Asia/Taipei bucket for the latest published TW daily file.

    Institutional rankings are end-of-day. Before 18:00 Taipei the previous
    trading day's snapshot is still the applicable cache key; at/after 18:00
    today's trading day becomes the expected key.

    Set ``include_exchange_holidays=False`` to skip the TWSE holiday HTTP lookup
    and treat weekdays as trading days. Snapshot cache reads use that first so a
    normal weekday/weekend hit does not block on the holiday calendar.
    """
    trading_day_start = latest_trading_day_bucket(
        "TW",
        now,
        available_after=TW_DAILY_PUBLISH_TIME,
        lookback_days=TW_INSTITUTIONAL_DAILY_LOOKBACK_DAYS,
        include_exchange_holidays=include_exchange_holidays,
    )
    if trading_day_start is None:
        return None
    ranking_date = trading_day_start.astimezone(MARKET_TIMEZONES["TW"]).date()
    return tw_institutional_daily_bucket_for_date(ranking_date)


def _current_intraday_bucket(
    market: str,
    now: datetime | None,
    *,
    bucket_minutes: int,
) -> datetime | None:
    current = market_local_time(market, now)
    if not is_market_open(market, current):
        return None

    start, end = market_session_window(market, current.date())
    effective_current = current
    if current.time().replace(second=0, microsecond=0) == end:
        effective_current = current - timedelta(minutes=1)

    session_start = effective_current.replace(
        hour=start.hour,
        minute=start.minute,
        second=0,
        microsecond=0,
    )
    session_end = effective_current.replace(
        hour=end.hour,
        minute=end.minute,
        second=0,
        microsecond=0,
    )
    minutes_since_start = int(
        (effective_current - session_start).total_seconds() // 60
    )
    bucket_offset_minutes = (minutes_since_start // bucket_minutes) * bucket_minutes
    bucket_start = session_start + timedelta(minutes=bucket_offset_minutes)
    bucket_end = bucket_start + timedelta(minutes=bucket_minutes)
    if bucket_end <= session_start or bucket_start > session_end:
        return None
    return bucket_start.astimezone(timezone.utc)


def iter_open_snapshot_windows(now: datetime | None = None) -> list[tuple[str, datetime]]:
    current = now or datetime.now(timezone.utc)
    windows: list[tuple[str, datetime]] = []
    for market in MARKET_TIMEZONES:
        bucket = current_snapshot_bucket(market, current)
        if bucket is not None:
            windows.append((market, bucket))
    return windows


def market_label(market: str) -> str:
    return {
        "US": "U.S. Market",
        "TW": "台灣市場",
    }[market]


def _observed_fixed_holiday(year: int, month: int, day: int) -> date:
    current = date(year, month, day)
    if current.weekday() == 5:
        return current - timedelta(days=1)
    if current.weekday() == 6:
        return current + timedelta(days=1)
    return current


def _observed_new_years_day(year: int) -> date | None:
    """NYSE New Year's Day observance, or ``None`` when the exchange stays open.

    Saturday 1 January is not observed on the preceding Friday (#275). Sunday
    1 January moves to Monday.
    """
    current = date(year, 1, 1)
    if current.weekday() == 5:
        return None
    if current.weekday() == 6:
        return current + timedelta(days=1)
    return current


def _nth_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    current = date(year, month, 1)
    while current.weekday() != weekday:
        current += timedelta(days=1)
    return current + timedelta(weeks=occurrence - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        current = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        current = date(year, month + 1, 1) - timedelta(days=1)
    while current.weekday() != weekday:
        current -= timedelta(days=1)
    return current


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


@lru_cache(maxsize=16)
def _us_market_holidays(year: int) -> frozenset[date]:
    holidays: set[date] = {
        _nth_weekday(year, 1, 0, 3),  # MLK Day
        _nth_weekday(year, 2, 0, 3),  # Presidents Day
        _easter_sunday(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day
        _observed_fixed_holiday(year, 6, 19),  # Juneteenth
        _observed_fixed_holiday(year, 7, 4),  # Independence Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        _observed_fixed_holiday(year, 12, 25),  # Christmas
    }
    new_years = _observed_new_years_day(year)
    if new_years is not None:
        holidays.add(new_years)
    # Only pull next year's Monday observance into this year (never Sat→Fri) (#275).
    next_new_years = _observed_new_years_day(year + 1)
    if next_new_years is not None and next_new_years.year == year:
        holidays.add(next_new_years)
    return frozenset(holidays)


@lru_cache(maxsize=16)
def _us_early_close_days(year: int) -> frozenset[date]:
    """U.S. equity sessions that close at 13:00 ET instead of 16:00."""
    holidays = _us_market_holidays(year)
    early_closes: set[date] = set()

    thanksgiving = _nth_weekday(year, 11, 3, 4)
    day_after_thanksgiving = thanksgiving + timedelta(days=1)
    if day_after_thanksgiving not in holidays and day_after_thanksgiving.weekday() < 5:
        early_closes.add(day_after_thanksgiving)

    christmas_eve = date(year, 12, 24)
    if christmas_eve not in holidays and christmas_eve.weekday() < 5:
        early_closes.add(christmas_eve)

    july_third = date(year, 7, 3)
    if july_third not in holidays and july_third.weekday() < 5:
        early_closes.add(july_third)

    return frozenset(early_closes)


# A failed TWSE holiday fetch must not stick for the process lifetime. While
# the empty result is cached, weekday holidays look like trading days and the
# daily refresh never accepts the preceding session (#266 / #264).
_TW_HOLIDAY_FAILURE_RETRY_SECONDS = 15 * 60
# Successful calendars expire so same-day typhoon closures can be picked up (#264).
_TW_HOLIDAY_SUCCESS_TTL_SECONDS = 4 * 60 * 60
_tw_holiday_lock = Lock()
_tw_holiday_success: dict[int, frozenset[date]] = {}
_tw_holiday_success_at: dict[int, float] = {}
_tw_holiday_retry_after: dict[int, float] = {}
_tw_holiday_refreshing: set[int] = set()


def _clear_tw_market_holiday_cache() -> None:
    with _tw_holiday_lock:
        from app.services.reference_data_store import _invalid_holiday_years

        _invalid_holiday_years.clear()
        _tw_holiday_success.clear()
        _tw_holiday_success_at.clear()
        _tw_holiday_retry_after.clear()
        _tw_holiday_refreshing.clear()


def _valid_tw_holiday_calendar(year: int, holidays: frozenset[date]) -> bool:
    return bool(holidays) and all(day.year == year for day in holidays)


def tw_holiday_calendar_known(year: int) -> bool:
    """True when a valid TW holiday calendar for ``year`` is in memory or on disk."""
    cached = _tw_holiday_success.get(year)
    if cached is not None and _valid_tw_holiday_calendar(year, cached):
        return True
    loaded = _load_persisted_holidays(year)
    return loaded is not None and _valid_tw_holiday_calendar(year, loaded[0])


def ensure_tw_holiday_calendars_loaded(years: list[int] | tuple[int, ...] | set[int]) -> bool:
    """Load persisted TW calendars into memory without network I/O.

    Returns True only when every requested year is known. Callers that must not
    invent weekday trading sessions should fail closed when this returns False
    (see tw_research coverage #320).
    """
    ok = True
    for year in sorted({int(value) for value in years}):
        # Populate in-memory cache from disk when present.
        _tw_market_holidays(year)
        if not tw_holiday_calendar_known(year):
            ok = False
    return ok


def preload_tw_holiday_calendars(
    years: list[int] | tuple[int, ...] | set[int],
    *,
    allow_network: bool = True,
    max_fetches: int = 4,
) -> dict[str, object]:
    """Bounded preflight for TW holiday calendars used by research coverage (#320).

    1. Load any persisted calendars into memory.
    2. Optionally fetch a bounded number of still-missing years from TWSE.
    3. Return which years are ready vs still missing so callers can fail closed
       transparently (``trading_calendar_unavailable``) without inventing sessions.
    """
    unique_years = sorted({int(value) for value in years})
    loaded: list[int] = []
    missing: list[int] = []
    fetched = 0
    for year in unique_years:
        _tw_market_holidays(year)
        if tw_holiday_calendar_known(year):
            loaded.append(year)
            continue
        if allow_network and fetched < max(0, int(max_fetches)):
            refresh_tw_market_holidays(year)
            fetched += 1
            if tw_holiday_calendar_known(year):
                loaded.append(year)
                continue
        missing.append(year)
    return {
        "ok": not missing,
        "loaded": loaded,
        "missing": missing,
        "fetched": fetched,
    }


def _tw_market_holidays(year: int) -> frozenset[date]:
    """Return the cached or persisted calendar. This path does not call TWSE."""
    cached = _tw_holiday_success.get(year)
    if cached is not None and _valid_tw_holiday_calendar(year, cached):
        return cached
    with _tw_holiday_lock:
        cached = _tw_holiday_success.get(year)
        if cached is not None and _valid_tw_holiday_calendar(year, cached):
            return cached
        loaded = _load_persisted_holidays(year)
        if loaded is None or not _valid_tw_holiday_calendar(year, loaded[0]):
            return frozenset()
        holidays, updated_at = loaded
        _tw_holiday_success[year] = holidays
        age_seconds = max(0.0, (datetime.now(timezone.utc) - updated_at).total_seconds())
        _tw_holiday_success_at[year] = monotonic() - age_seconds
        return holidays


def _holiday_refresh_fallback(year: int) -> frozenset[date]:
    """Record a failed fetch and retain the last valid calendar."""
    with _tw_holiday_lock:
        _tw_holiday_refreshing.discard(year)
        _tw_holiday_retry_after[year] = monotonic() + _TW_HOLIDAY_FAILURE_RETRY_SECONDS
        cached = _tw_holiday_success.get(year)
        if cached is not None and _valid_tw_holiday_calendar(year, cached):
            return cached
    # Memory was empty (restart). Keep the last persisted calendar (#413).
    loaded = _load_persisted_holidays(year)
    if loaded is None or not _valid_tw_holiday_calendar(year, loaded[0]):
        return frozenset()
    holidays, updated_at = loaded
    with _tw_holiday_lock:
        _tw_holiday_success[year] = holidays
        age_seconds = max(
            0.0, (datetime.now(timezone.utc) - updated_at).total_seconds()
        )
        _tw_holiday_success_at[year] = monotonic() - age_seconds
    return holidays


def refresh_tw_market_holidays(year: int) -> frozenset[date]:
    """Fetch the TWSE holiday page, keep the previous calendar on failure, and persist it."""
    now_mono = monotonic()
    with _tw_holiday_lock:
        cached = _tw_holiday_success.get(year)
        if cached is not None and not _valid_tw_holiday_calendar(year, cached):
            cached = None
        cached_at = _tw_holiday_success_at.get(year)
        if (
            cached is not None
            and cached_at is not None
            and now_mono - cached_at < _TW_HOLIDAY_SUCCESS_TTL_SECONDS
        ):
            return cached
        if now_mono < _tw_holiday_retry_after.get(year, 0.0):
            return cached if cached is not None else frozenset()
        if year in _tw_holiday_refreshing:
            return cached if cached is not None else frozenset()
        _tw_holiday_refreshing.add(year)
    try:
        holidays = _load_tw_market_holidays(year)
    except HttpFetchError:
        logger.warning("Failed to fetch TWSE holiday schedule for %s", year)
        return _holiday_refresh_fallback(year)
    with _tw_holiday_lock:
        _tw_holiday_refreshing.discard(year)
        _tw_holiday_retry_after.pop(year, None)
        _tw_holiday_success[year] = holidays
        _tw_holiday_success_at[year] = monotonic()
    _save_persisted_holidays(year, holidays)
    return holidays


def _load_persisted_holidays(year: int) -> tuple[frozenset[date], datetime] | None:
    from app.services.reference_data_store import load_holiday_snapshot

    return load_holiday_snapshot(year)


def _holiday_needs_repair(year: int) -> bool:
    from app.services.reference_data_store import holiday_snapshot_needs_repair

    return year in _tw_holiday_success or holiday_snapshot_needs_repair(year)


def _save_persisted_holidays(year: int, holidays: frozenset[date]) -> None:
    from app.services.reference_data_store import save_holiday_snapshot

    save_holiday_snapshot(year, holidays)


_HOLIDAY_RANGE_RE = re.compile(
    r"(?:於)?\s*(\d{1,2})月(\d{1,2})日至(?:(\d{1,2})月)?(\d{1,2})日"
)


def _is_makeup_work_range(label: str, start: int, end: int) -> bool:
    """True when a description range refers to makeup work days (補行上班)."""
    clause_start = max(label.rfind(sep, 0, start) for sep in "，,。；;") + 1
    ends = [pos for sep in "，,。；;" if (pos := label.find(sep, end)) != -1]
    clause_end = min(ends) if ends else len(label)
    clause = label[clause_start:clause_end]
    return "補行上班" in clause or "補班" in clause


def _description_range_dates(label: str, match: re.Match[str], year: int) -> list[date]:
    """Expand one closure range from a holiday description."""
    if _is_makeup_work_range(label, match.start(), match.end()):
        return []
    start_month = int(match.group(1))
    end_month = int(match.group(3) or start_month)
    try:
        start = date(year, start_month, int(match.group(2)))
        end = date(year, end_month, int(match.group(4)))
    except ValueError:
        return []
    span = (end - start).days
    if span < 0 or span > 20:
        return []
    return [start + timedelta(days=offset) for offset in range(span + 1)]


def _parse_schedule_row_date(row: list[str], year: int) -> date | None:
    """Return the holiday date of one schedule row, if it belongs to ``year``."""
    if len(row) < 2:
        return None
    try:
        current_date = date.fromisoformat(row[0])
    except ValueError:
        return None
    label = " ".join(row[1:])
    if "開始交易" in label or "最後交易日" in label:
        return None
    if current_date.year != year:
        return None
    return current_date


def _expand_description_ranges(label: str, year: int) -> list[date]:
    """Expand every closure range in a holiday description."""
    dates: list[date] = []
    for match in _HOLIDAY_RANGE_RE.finditer(label):
        dates.extend(_description_range_dates(label, match, year))
    return dates


def _holiday_dates_from_schedule_rows(rows: list[list[str]], year: int) -> frozenset[date]:
    """Parse TWSE holidaySchedule rows for one Gregorian year.

    Each closed session is its own row, including every day of a multi-day
    holiday (2023-10-09 and 2023-10-10 are separate 國慶日 rows). Trading-start
    and last-trading-day rows are not holidays. A description range such as
    ``於1月22日至1月24日放假`` is expanded so a collapsed multi-day entry still
    yields every closed date. Dates outside ``year`` are dropped.
    """
    holidays: set[date] = set()
    for row in rows:
        current_date = _parse_schedule_row_date(row, year)
        if current_date is None:
            continue
        holidays.add(current_date)
        holidays.update(_expand_description_ranges(" ".join(row[1:]), year))
    return frozenset(holidays)


def _load_tw_market_holidays(year: int) -> frozenset[date]:
    # TWSE ignores ``queryYear`` and returns the latest published year. ``date``
    # (YYYYMMDD) selects the requested year. A response for the wrong year must
    # not be persisted under this year's key (#413).
    html = fetch_text(
        _TWSE_HOLIDAY_URL,
        params={"response": "html", "date": f"{year}0101"},
        headers={"User-Agent": _BROWSER_USER_AGENT},
        timeout_seconds=8.0,
        retries=1,
    )
    parser = _TableRowParser()
    parser.feed(html)
    holidays = _holiday_dates_from_schedule_rows(parser.rows, year)
    if not holidays:
        raise HttpFetchError(
            f"TWSE holiday schedule for {year} contained no dates in that year"
        )
    return holidays
