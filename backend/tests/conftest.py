from __future__ import annotations

import sys
from pathlib import Path

import pytest


BACKEND_ROOT = Path(__file__).resolve().parents[1]

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


@pytest.fixture(autouse=True)
def _offline_tw_exchange_sessions(request, monkeypatch):
    """Mirror the test's own calendar as exchange sessions; never call FMTQIK (#421)."""
    from datetime import UTC, datetime, time

    if "smoke" in request.path.parts:
        yield
        return
    from app.services import tw_exchange_sessions as sessions

    sessions.clear_cache()
    if request.node.get_closest_marker("exchange_sessions") is None:
        from app.services.tw_research import coverage

        def mirrored(month):
            month = sessions.month_start(month)
            days = frozenset(
                day
                for day in sessions.month_days(month)
                if coverage.is_trading_day(
                    "TW",
                    datetime.combine(day, time(12, 0), tzinfo=sessions._TAIPEI),
                    allow_holiday_fetch=False,
                )
            )
            fetched = datetime(9999, 1, 1, tzinfo=UTC)
            return sessions.MonthSessions(month, days, fetched, (), True)

        monkeypatch.setattr(sessions, "load_month", mirrored)
        monkeypatch.setattr(sessions, "ensure_months", lambda *a, **k: [])
    yield
    sessions.clear_cache()
