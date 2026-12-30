"""Taiwan trading sessions from TWSE's daily market summary (FMTQIK) (#421).

Each FMTQIK row is one session the exchange actually held, so the monthly list
is authoritative for settled dates. A weekday outside the holiday schedule with
no FMTQIK row is recorded as an ``unscheduled_closure`` fact.

Detection is after the fact: a date counts as settled only once its T+1
finality cutoff has passed at fetch time. Later and future dates keep using the
holiday schedule. Closures are never inferred from our own price bars.
"""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo

from app.services import reference_data_store
from app.services.http_client import HttpFetchError, fetch_json

logger = logging.getLogger(__name__)

SOURCE = "TWSE FMTQIK"
_FMTQIK_URL = "https://www.twse.com.tw/exchangeReport/FMTQIK"
_TAIPEI = ZoneInfo("Asia/Taipei")
_ROC_OFFSET = 1911
_RETRY_SECONDS = 10 * 60
_STORE_RECHECK_SECONDS = 60.0
RECENT_LOOKBACK_DAYS = 21
# Covers the 800-bar research history window (about 40 months) with slack.
HISTORY_MONTHS = 44


@dataclass(frozen=True)
class MonthSessions:
    month: date
    sessions: frozenset[date]
    fetched_at: datetime
    closures: tuple[date, ...] = ()
    classified: bool = False

    @property
    def settled_through(self) -> date:
        return min(settled_day(self.fetched_at), month_end(self.month))


_lock = Lock()
_fetch_lock = Lock()
_months: dict[date, MonthSessions] = {}
_store_checked: dict[date, float] = {}
_retry_after: dict[date, float] = {}


def clear_cache() -> None:
    with _lock:
        _months.clear()
        _store_checked.clear()
        _retry_after.clear()


def _now() -> datetime:
    return datetime.now(UTC)


def month_start(day: date) -> date:
    return day.replace(day=1)


def month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def month_days(month: date) -> list[date]:
    start = month_start(month)
    return [start + timedelta(days=offset) for offset in range(month_end(start).day)]


def months_between(start: date, end: date) -> list[date]:
    months: list[date] = []
    current = month_start(start)
    while current <= end:
        months.append(current)
        current = month_end(current) + timedelta(days=1)
    return months


def recent_months(through: date, count: int) -> list[date]:
    """``count`` months ending with ``through``'s month, newest first."""
    index = through.year * 12 + through.month - 1
    return [date(i // 12, i % 12 + 1, 1) for i in range(index, index - count, -1)]


def settled_day(moment: datetime) -> date:
    """Newest date whose FMTQIK row should exist at ``moment`` (T+1 finality)."""
    from app.services.taiwan_daily_finality import final_after_local_time

    local = moment.astimezone(_TAIPEI)
    lag = 1 if local.time() >= final_after_local_time() else 2
    return local.date() - timedelta(days=lag)


def _scheduled_holidays(year: int) -> frozenset[date] | None:
    from app.services import market_clock

    holidays = market_clock._tw_market_holidays(year)
    return holidays if market_clock._valid_tw_holiday_calendar(year, holidays) else None


def _scheduled_weekdays(month: date, through: date, holidays: frozenset[date]) -> list[date]:
    return [
        day
        for day in month_days(month)
        if day <= through and day.weekday() < 5 and day not in holidays
    ]


def _required_through(month: date) -> date | None:
    """Newest settled scheduled weekday in ``month``, or None when none exists yet."""
    holidays = _scheduled_holidays(month.year) or frozenset()
    days = _scheduled_weekdays(month, min(settled_day(_now()), month_end(month)), holidays)
    return days[-1] if days else None


def _is_fresh(record: MonthSessions | None, required: date) -> bool:
    return record is not None and record.settled_through >= required


def _roc_date(raw: object) -> date:
    year, month, day = (int(part) for part in str(raw).strip().split("/"))
    return date(year + _ROC_OFFSET, month, day)


def _validate_header(payload: dict, month: date) -> None:
    if str(payload.get("stat") or "").upper() != "OK":
        raise ValueError(f"fmtqik_stat:{payload.get('stat')}")
    stamp = datetime.strptime(str(payload.get("date") or ""), "%Y%m%d").date()
    title = f"{month.year - _ROC_OFFSET}年{month.month:02d}月"
    if month_start(stamp) != month or not str(payload.get("title") or "").startswith(title):
        raise ValueError(f"fmtqik_month_mismatch:{month:%Y-%m}")


def _checked_sessions(days: list[date], month: date) -> frozenset[date]:
    sessions = frozenset(days)
    if not sessions or len(sessions) != len(days):
        raise ValueError(f"fmtqik_rows_invalid:{month:%Y-%m}")
    if any(month_start(day) != month for day in sessions):
        raise ValueError(f"fmtqik_month_mismatch:{month:%Y-%m}")
    return sessions


def parse_fmtqik(payload: object, month: date) -> frozenset[date]:
    """Return the sessions in one FMTQIK response; reject any other month."""
    if not isinstance(payload, dict):
        raise ValueError("fmtqik_payload_invalid")
    month = month_start(month)
    _validate_header(payload, month)
    rows = payload.get("data")
    if not isinstance(rows, list) or not all(isinstance(row, list) and row for row in rows):
        raise ValueError(f"fmtqik_rows_invalid:{month:%Y-%m}")
    return _checked_sessions([_roc_date(row[0]) for row in rows], month)


def _with_closures(record: MonthSessions) -> MonthSessions:
    holidays = _scheduled_holidays(record.month.year)
    if holidays is None:
        return record
    scheduled = _scheduled_weekdays(record.month, record.settled_through, holidays)
    closures = tuple(day for day in scheduled if day not in record.sessions)
    return MonthSessions(record.month, record.sessions, record.fetched_at, closures, True)


def _iso(days) -> list[str]:
    return [day.isoformat() for day in sorted(days)]


def closure_fact(record: MonthSessions) -> dict[str, object]:
    return {
        "kind": "unscheduled_closure",
        "month": f"{record.month:%Y-%m}",
        "dates": _iso(record.closures),
        "source": SOURCE,
        "fetched_at": record.fetched_at.isoformat(),
    }


def _key(prefix: str, month: date) -> str:
    return f"{prefix}:TW:{month:%Y-%m}"


def _persist(record: MonthSessions) -> None:
    reference_data_store._write_record(
        _key("sessions", record.month),
        {
            "month": f"{record.month:%Y-%m}",
            "sessions": _iso(record.sessions),
            "source": SOURCE,
            "fetched_at": record.fetched_at.isoformat(),
        },
    )
    closure_key = _key("unscheduled_closure", record.month)
    if record.closures or reference_data_store._read_record(closure_key) is not None:
        reference_data_store._write_record(closure_key, closure_fact(record))
    if record.closures:
        logger.info(
            "Unscheduled TW market closure recorded",
            extra={"event": "tw_calendar.unscheduled_closure", **closure_fact(record)},
        )


def _decode(payload: dict, month: date) -> MonthSessions | None:
    try:
        if payload.get("month") != f"{month:%Y-%m}":
            return None
        days = [date.fromisoformat(str(raw)) for raw in payload["sessions"]]
        fetched_at = datetime.fromisoformat(str(payload["fetched_at"]))
        sessions = _checked_sessions(days, month)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if fetched_at.tzinfo is None:
        return None
    record = _with_closures(MonthSessions(month, sessions, fetched_at))
    closure_key = _key("unscheduled_closure", month)
    if record.closures and reference_data_store._read_record(closure_key) is None:
        _persist(record)
    return record


def _remember(record: MonthSessions) -> MonthSessions:
    with _lock:
        current = _months.get(record.month)
        if current is None or current.fetched_at <= record.fetched_at:
            _months[record.month] = record
        return _months[record.month]


def load_month(month: date) -> MonthSessions | None:
    """Cached or persisted sessions for ``month``. Never calls TWSE."""
    month = month_start(month)
    cached = _months.get(month)
    if cached is not None and not cached.classified:
        cached = _remember(_with_closures(cached))
        if cached.closures:
            _persist(cached)
    if cached is not None and cached.settled_through >= month_end(month):
        return cached
    now = monotonic()
    with _lock:
        if now < _store_checked.get(month, 0.0):
            return cached
        _store_checked[month] = now + _STORE_RECHECK_SECONDS
    stored = reference_data_store._read_record(_key("sessions", month))
    decoded = _decode(stored[0], month) if stored is not None else None
    return _remember(decoded) if decoded is not None else cached


def _fetch_month(month: date) -> frozenset[date]:
    from app.services.daily_price_history_service import _wait_for_host_slot

    _wait_for_host_slot("twse")
    payload = fetch_json(
        _FMTQIK_URL,
        params={"response": "json", "date": f"{month:%Y%m%d}"},
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
        timeout_seconds=8.0,
        retries=1,
        allow_insecure_fallback_hosts={"www.twse.com.tw"},
        retry_rate_limits=False,
    )
    return parse_fmtqik(payload, month)


def _refresh_month(month: date, required: date) -> bool:
    with _fetch_lock:
        if _is_fresh(_months.get(month), required):
            return True
        if monotonic() < _retry_after.get(month, 0.0):
            return False
        fetched_at = _now()
        try:
            sessions = _fetch_month(month)
        except (HttpFetchError, ValueError) as exc:
            _retry_after[month] = monotonic() + _RETRY_SECONDS
            logger.warning("TWSE FMTQIK unavailable for %s: %s", f"{month:%Y-%m}", exc)
            return False
        _retry_after.pop(month, None)
        record = _remember(_with_closures(MonthSessions(month, sessions, fetched_at)))
    _persist(record)
    return True


def ensure_months(
    months: list[date], *, allow_network: bool = True, max_fetches: int | None = None
) -> list[date]:
    """Load ``months``; return those still unavailable. Stops fetching after a failure."""
    budget = len(months) if max_fetches is None else max(0, max_fetches)
    missing: list[date] = []
    for month in (month_start(item) for item in months):
        required = _required_through(month)
        if required is None or _is_fresh(load_month(month), required):
            continue
        if allow_network and budget > 0:
            budget -= 1
            if _refresh_month(month, required):
                continue
            budget = 0
        missing.append(month)
    return missing


def warm_history(through: date) -> None:
    """Background warm-up of the research history window."""
    ensure_months(recent_months(through, HISTORY_MONTHS))


def ensure_recent(now: datetime | None = None) -> bool:
    """Refresh the months behind the latest final session."""
    moment = now or _now()
    today = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(_TAIPEI).date()
    start = today - timedelta(days=RECENT_LOOKBACK_DAYS)
    return not ensure_months(months_between(start, today))


def sessions_ready(start: date, end: date, *, allow_network: bool = False) -> bool:
    return not ensure_months(months_between(start, end)[::-1], allow_network=allow_network)


def is_unscheduled_closure(day: date, *, read_store: bool) -> bool:
    month = month_start(day)
    record = load_month(month) if read_store else _months.get(month)
    return record is not None and day in record.closures


def expected_sessions(start: date, end: date, scheduled) -> list[date]:
    """Exchange sessions for settled dates; ``scheduled(day)`` decides later dates."""
    expected: list[date] = []
    for month in months_between(start, end):
        record = load_month(month)
        for day in month_days(month):
            if start <= day <= end and _is_session(record, day, scheduled):
                expected.append(day)
    return expected


def _is_session(record: MonthSessions | None, day: date, scheduled) -> bool:
    if record is not None and day <= record.settled_through:
        return day in record.sessions
    return bool(scheduled(day))


def unscheduled_closures(start: date, end: date) -> list[dict[str, object]]:
    """Auditable closure facts for months overlapping ``start``..``end``."""
    facts: list[dict[str, object]] = []
    for month in months_between(start, end):
        record = _months.get(month)
        if record is not None and record.closures:
            facts.append(closure_fact(record))
    return facts
