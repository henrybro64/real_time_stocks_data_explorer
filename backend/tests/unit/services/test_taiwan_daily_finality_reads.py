"""Stock-page reads serve FINAL days only (#396).

Real SQLite repositories behind the institutional and margin-short services;
frozen clocks around the next-trading-day 08:00 Asia/Taipei cutoff.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, TaiwanInstitutionalDaily
from app.repositories.taiwan_market_daily_repository import (
    TaiwanInstitutionalDailyRepository,
    TaiwanMarginShortDailyRepository,
)
from app.services.tw_institutional_service import (
    TaiwanInstitutionalInvestorRecord,
    TaiwanInstitutionalInvestorsService,
)
from app.services.tw_margin_short_service import (
    TaiwanMarginShortRecord,
    TaiwanMarginShortService,
)
from tests.support import stock_record

THURSDAY = date(2026, 7, 9)
FRIDAY = date(2026, 7, 10)
# History days before Thursday; each was refetched after its own cutoff.
FINAL_DAYS = (date(2026, 7, 2), date(2026, 7, 3), date(2026, 7, 6), date(2026, 7, 7), date(2026, 7, 8))
THURSDAY_PRELIMINARY_FETCH = datetime(2026, 7, 9, 13, 0, tzinfo=UTC)  # Thu 21:00 Taipei
THURSDAY_FINAL_FETCH = datetime(2026, 7, 10, 0, 30, tzinfo=UTC)  # Fri 08:30 Taipei
BEFORE_CUTOFF = datetime(2026, 7, 9, 23, 30, tzinfo=UTC)  # Fri 07:30 Taipei
AFTER_CUTOFF = datetime(2026, 7, 10, 1, 0, tzinfo=UTC)  # Fri 09:00 Taipei

_TWSE_FIELDS = [
    "證券代號",
    "證券名稱",
    "外陸資買賣超股數(不含外資自營商)",
    "投信買賣超股數",
    "自營商買賣超股數",
    "自營商買賣超股數(自行買賣)",
    "自營商買賣超股數(避險)",
]
_NO_DATA = {"stat": "很抱歉，沒有符合條件的資料!"}


@pytest.fixture(autouse=True)
def _no_holidays(monkeypatch):
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: frozenset(),
    )


class FakeQuoteSource:
    def __init__(self, stock):
        self._stock = stock

    def get_stock(self, stock_id: str):
        return self._stock if self._stock.id == stock_id else None

    def list_stocks(self):
        return [self._stock]


def tsmc():
    return stock_record(
        "TW:2330",
        market="TW",
        symbol="2330",
        name="台積電",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
        name_zh_tw="台積電",
    )


def _session_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _fk(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def _final_fetch_for(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=UTC) + timedelta(
        hours=1
    )


def institutional_record(day: date, foreign: int) -> TaiwanInstitutionalInvestorRecord:
    return TaiwanInstitutionalInvestorRecord(
        date=day.isoformat(),
        symbol="2330",
        name="台積電",
        foreign_net_shares=foreign,
        investment_trust_net_shares=0,
        dealer_self_net_shares=0,
        dealer_hedge_net_shares=0,
        dealer_net_shares=0,
        total_net_shares=foreign,
    )


def margin_record(day: date, margin_lots: float) -> TaiwanMarginShortRecord:
    return TaiwanMarginShortRecord(
        date=day.isoformat(),
        symbol="2330",
        name="台積電",
        close_price=1000.0,
        margin_balance_lots=margin_lots,
        short_margin_balance_lots=10.0,
        borrowed_short_balance_lots=20.0,
        borrowed_short_balance_change_lots=1.0,
        borrowed_short_balance_change_amount_10k=5,
    )


def seeded_institutional_repo() -> TaiwanInstitutionalDailyRepository:
    """Final history through Wednesday plus a PRELIMINARY Thursday row (foreign=111)."""
    repo = TaiwanInstitutionalDailyRepository()
    repo.set_session_factory_override(_session_factory())
    for index, day in enumerate(FINAL_DAYS):
        repo.upsert_records(
            market="TWSE",
            source="TWSE T86 daily institutional data",
            records=[institutional_record(day, 1_000 * (index + 1))],
            fetched_at=_final_fetch_for(day),
        )
    repo.upsert_records(
        market="TWSE",
        source="TWSE T86 daily institutional data",
        records=[institutional_record(THURSDAY, 111_000)],
        fetched_at=THURSDAY_PRELIMINARY_FETCH,
    )
    return repo


def seeded_margin_repo() -> TaiwanMarginShortDailyRepository:
    """Final history through Wednesday plus a PRELIMINARY Thursday row (111 lots)."""
    repo = TaiwanMarginShortDailyRepository()
    repo.set_session_factory_override(_session_factory())
    for index, day in enumerate(FINAL_DAYS):
        repo.upsert_records(
            market="TWSE",
            source="TWSE official margin data",
            records=[margin_record(day, 100.0 + index)],
            fetched_at=_final_fetch_for(day),
        )
    repo.upsert_records(
        market="TWSE",
        source="TWSE official margin data",
        records=[margin_record(THURSDAY, 111.0)],
        fetched_at=THURSDAY_PRELIMINARY_FETCH,
    )
    return repo


def _twse_payload(day: date, foreign: int) -> dict:
    return {
        "date": day.strftime("%Y%m%d"),
        "fields": _TWSE_FIELDS,
        "data": [["2330", "台積電", f"{foreign:,}", "0", "0", "0", "0"]],
    }


def institutional_service(repo, now: datetime, fetcher=None) -> TaiwanInstitutionalInvestorsService:
    return TaiwanInstitutionalInvestorsService(
        quote_source=FakeQuoteSource(tsmc()),
        twse_fetcher=fetcher or (lambda _day: _NO_DATA),
        now_provider=lambda: now,
        store=repo,
    )


def margin_service(repo, now: datetime, calls: list | None = None) -> TaiwanMarginShortService:
    def no_data(day: date):
        if calls is not None:
            calls.append(day)
        return _NO_DATA

    return TaiwanMarginShortService(
        quote_source=FakeQuoteSource(tsmc()),
        twse_margin_fetcher=no_data,
        twse_borrowed_short_fetcher=no_data,
        twse_close_fetcher=no_data,
        now_provider=lambda: now,
        store=repo,
    )


def test_institutional_page_serves_previous_day_before_cutoff_and_day_t_after() -> None:
    repo = seeded_institutional_repo()
    live_calls: list[date] = []

    def fetcher(day: date):
        live_calls.append(day)
        return _NO_DATA

    before = institutional_service(repo, BEFORE_CUTOFF, fetcher).get_institutional_investors(
        "TW:2330", days=30
    )
    assert before.latest_date == "2026-07-08"
    assert "2026-07-09" not in [point.date for point in before.history]
    assert all(point.foreign_net_shares != 111_000 for point in before.history)
    assert live_calls == []

    # Thursday is still preliminary after the cutoff until a post-cutoff fetch.
    stale = institutional_service(repo, AFTER_CUTOFF, fetcher).get_institutional_investors(
        "TW:2330", days=30
    )
    assert stale.latest_date == "2026-07-08"

    repo.upsert_records(
        market="TWSE",
        source="TWSE T86 daily institutional data",
        records=[institutional_record(THURSDAY, 222_000)],
        fetched_at=THURSDAY_FINAL_FETCH,
    )
    after = institutional_service(repo, AFTER_CUTOFF, fetcher).get_institutional_investors(
        "TW:2330", days=30
    )
    assert after.latest_date == "2026-07-09"
    assert after.summary is not None
    assert after.summary.foreign_net_shares == 222_000
    assert live_calls == []


def test_margin_page_serves_previous_day_before_cutoff_and_day_t_after() -> None:
    repo = seeded_margin_repo()
    calls: list[date] = []

    before = margin_service(repo, BEFORE_CUTOFF, calls).get_margin_short("TW:2330", days=30)
    assert before.latest_date == "2026-07-08"
    assert before.summary is not None
    assert before.summary.margin_balance_lots != pytest.approx(111.0)
    assert calls == []

    repo.upsert_records(
        market="TWSE",
        source="TWSE official margin data",
        records=[margin_record(THURSDAY, 222.0)],
        fetched_at=THURSDAY_FINAL_FETCH,
    )
    after = margin_service(repo, AFTER_CUTOFF, calls).get_margin_short("TW:2330", days=30)
    assert after.latest_date == "2026-07-09"
    assert after.summary is not None
    assert after.summary.margin_balance_lots == pytest.approx(222.0)
    assert calls == []


def test_friday_evening_rows_stay_hidden_until_saturday_cutoff_refetch() -> None:
    repo = seeded_margin_repo()
    repo.upsert_records(
        market="TWSE",
        source="TWSE official margin data",
        records=[margin_record(THURSDAY, 150.0)],
        fetched_at=THURSDAY_FINAL_FETCH,
    )
    friday_evening = datetime(2026, 7, 10, 13, 30, tzinfo=UTC)  # Fri 21:30 Taipei
    repo.upsert_records(
        market="TWSE",
        source="TWSE official margin data",
        records=[margin_record(FRIDAY, 333.0)],
        fetched_at=friday_evening,
    )

    saturday_early = datetime(2026, 7, 10, 23, 59, tzinfo=UTC)  # Sat 07:59 Taipei
    early = margin_service(repo, saturday_early).get_margin_short("TW:2330", days=30)
    assert early.latest_date == "2026-07-09"

    # After the cutoff the Friday-evening fetch is still preliminary.
    sunday = datetime(2026, 7, 12, 4, 0, tzinfo=UTC)
    weekend = margin_service(repo, sunday).get_margin_short("TW:2330", days=30)
    assert weekend.latest_date == "2026-07-09"

    saturday_refetch = datetime(2026, 7, 11, 0, 15, tzinfo=UTC)  # Sat 08:15 Taipei
    repo.upsert_records(
        market="TWSE",
        source="TWSE official margin data",
        records=[margin_record(FRIDAY, 334.0)],
        fetched_at=saturday_refetch,
    )
    after = margin_service(repo, sunday).get_margin_short("TW:2330", days=30)
    assert after.latest_date == "2026-07-10"
    assert after.summary is not None
    assert after.summary.margin_balance_lots == pytest.approx(334.0)


def test_page_live_fallback_cannot_make_day_t_final_early() -> None:
    """Empty store before the cutoff: live probes never ask for day T and never store it."""
    repo = TaiwanInstitutionalDailyRepository()
    repo.set_session_factory_override(_session_factory())
    requested: list[date] = []

    def fetcher(day: date):
        requested.append(day)
        # Official endpoint would happily return preliminary Thursday data.
        return _twse_payload(day, 5_000 if day == THURSDAY else 1_000)

    result = institutional_service(repo, BEFORE_CUTOFF, fetcher).get_institutional_investors(
        "TW:2330", days=5
    )

    assert THURSDAY not in requested
    assert result.latest_date == "2026-07-08"
    assert repo.has_final_rows(market="TWSE", trade_date=THURSDAY) is False
    with repo._session_factory()() as session:
        rows = session.execute(select(TaiwanInstitutionalDaily)).scalars().all()
    assert rows
    assert all(row.date < THURSDAY for row in rows)
    assert {
        row.source_fetched_at.replace(tzinfo=UTC) if row.source_fetched_at.tzinfo is None
        else row.source_fetched_at
        for row in rows
    } == {BEFORE_CUTOFF}


def test_live_payload_labelled_day_t_is_dropped_before_cutoff() -> None:
    """A probe for Wednesday that returns Thursday's (preliminary) file is not served or stored."""
    repo = TaiwanInstitutionalDailyRepository()
    repo.set_session_factory_override(_session_factory())

    result = institutional_service(
        repo,
        BEFORE_CUTOFF,
        lambda _day: _twse_payload(THURSDAY, 9_999),
    ).get_institutional_investors("TW:2330", days=5)

    assert result.latest_date is None
    assert result.history == ()
    with repo._session_factory()() as session:
        assert session.execute(select(TaiwanInstitutionalDaily)).first() is None


def test_margin_live_only_path_never_returns_day_t_before_cutoff() -> None:
    """No store: the live-only scan starts at the latest final day."""
    requested: list[date] = []

    def margin_fetcher(day: date):
        requested.append(day)
        return _NO_DATA

    service = TaiwanMarginShortService(
        quote_source=FakeQuoteSource(tsmc()),
        twse_margin_fetcher=margin_fetcher,
        twse_borrowed_short_fetcher=lambda _day: _NO_DATA,
        twse_close_fetcher=lambda _day: _NO_DATA,
        now_provider=lambda: BEFORE_CUTOFF,
        use_default_store=False,
    )
    service.get_margin_short("TW:2330", days=3)

    assert requested
    assert max(requested) <= date(2026, 7, 8)
