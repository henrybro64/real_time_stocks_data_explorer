"""Provenance + revision tracking on Taiwan daily upserts (#396)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.db.models import (
    Base,
    TaiwanInstitutionalDaily,
    TaiwanInstitutionalDailyRevision,
    TaiwanMarginShortDaily,
    TaiwanMarginShortDailyRevision,
)
from app.repositories.taiwan_market_daily_repository import (
    TaiwanInstitutionalDailyRepository,
    TaiwanMarginShortDailyRepository,
)
from app.services.tw_institutional_service import TaiwanInstitutionalInvestorRecord
from app.services.tw_margin_short_service import TaiwanMarginShortRecord

THURSDAY = "2026-07-09"
# Thursday 21:00 Taipei (preliminary) and Friday 08:30 Taipei (final).
PRELIMINARY_FETCH = datetime(2026, 7, 9, 13, 0, tzinfo=UTC)
FINAL_FETCH = datetime(2026, 7, 10, 0, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _no_holidays(monkeypatch):
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: frozenset(),
    )


def _engine_and_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _inst(symbol: str = "2330", *, foreign: int = 100, trade_date: str = THURSDAY):
    return TaiwanInstitutionalInvestorRecord(
        date=trade_date,
        symbol=symbol,
        name="台積電",
        foreign_net_shares=foreign,
        investment_trust_net_shares=50,
        dealer_self_net_shares=10,
        dealer_hedge_net_shares=20,
        dealer_net_shares=30,
        total_net_shares=foreign + 80,
    )


def _margin(*, margin_lots: float | None = 12.0, borrowed: float | None = 4.0):
    return TaiwanMarginShortRecord(
        date=THURSDAY,
        symbol="2330",
        name="台積電",
        close_price=950.0,
        margin_balance_lots=margin_lots,
        short_margin_balance_lots=3.0,
        borrowed_short_balance_lots=borrowed,
        borrowed_short_balance_change_lots=0.5,
        borrowed_short_balance_change_amount_10k=2,
    )


def _institutional_repo():
    engine, factory = _engine_and_factory()
    repo = TaiwanInstitutionalDailyRepository()
    repo.set_session_factory_override(factory)
    return engine, factory, repo


def test_overwrite_updates_provenance_and_records_revision() -> None:
    _engine, factory, repo = _institutional_repo()

    first = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(foreign=100)], fetched_at=PRELIMINARY_FETCH
    )
    with factory() as session:
        before = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
        first_seen = _utc(before.first_seen_at)
        updated_before = _utc(before.updated_at)
        hash_before = before.value_hash
    assert first.inserted == 1 and first.revised == 0
    assert first_seen == PRELIMINARY_FETCH
    assert _utc(before.source_fetched_at) == PRELIMINARY_FETCH
    assert _utc(before.last_seen_at) == PRELIMINARY_FETCH
    assert before.revision_count == 0
    assert hash_before

    second = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(foreign=150)], fetched_at=FINAL_FETCH
    )

    assert second.updated == 1 and second.revised == 1
    with factory() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
        revisions = session.execute(select(TaiwanInstitutionalDailyRevision)).scalars().all()
    assert row.foreign_net_shares == 150
    assert _utc(row.source_fetched_at) == FINAL_FETCH
    assert _utc(row.last_seen_at) == FINAL_FETCH
    assert _utc(row.first_seen_at) == first_seen
    assert _utc(row.updated_at) >= updated_before
    assert row.revision_count == 1
    assert row.value_hash != hash_before

    assert len(revisions) == 1
    revision = revisions[0]
    assert revision.daily_row_id == row.id
    assert (revision.market, revision.symbol, revision.date) == ("TWSE", "2330", date(2026, 7, 9))
    assert revision.old_values_json["foreign_net_shares"] == 100
    assert revision.old_values_json["total_net_shares"] == 180
    assert revision.new_values_json["foreign_net_shares"] == 150
    assert revision.new_values_json["total_net_shares"] == 230
    assert "name" not in revision.new_values_json
    assert revision.old_value_hash == hash_before
    assert revision.new_value_hash == row.value_hash
    assert _utc(revision.previous_source_fetched_at) == PRELIMINARY_FETCH
    assert _utc(revision.new_source_fetched_at) == FINAL_FETCH
    assert revision.was_final_before_change is False


def test_updated_at_is_set_explicitly_on_conflict_update() -> None:
    _engine, factory, repo = _institutional_repo()
    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst()], fetched_at=PRELIMINARY_FETCH
    )
    stale = datetime(2020, 1, 1, tzinfo=UTC)
    with factory() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
        row.updated_at = stale
        session.commit()

    repo.upsert_records(market="TWSE", source="twse", records=[_inst()], fetched_at=FINAL_FETCH)

    with factory() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
    assert _utc(row.updated_at) > stale + timedelta(days=365)


def test_unchanged_upsert_refreshes_seen_times_without_revision() -> None:
    _engine, factory, repo = _institutional_repo()
    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst()], fetched_at=PRELIMINARY_FETCH
    )

    stats = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst()], fetched_at=FINAL_FETCH
    )

    assert stats.updated == 1 and stats.revised == 0
    with factory() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
        revisions = session.execute(select(TaiwanInstitutionalDailyRevision)).scalars().all()
    assert revisions == []
    assert row.revision_count == 0
    assert _utc(row.first_seen_at) == PRELIMINARY_FETCH
    assert _utc(row.last_seen_at) == FINAL_FETCH
    assert _utc(row.source_fetched_at) == FINAL_FETCH


def test_legacy_row_without_hash_compares_by_values() -> None:
    _engine, factory, repo = _institutional_repo()
    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst()], fetched_at=PRELIMINARY_FETCH
    )
    with factory() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
        row.value_hash = None
        row.source_fetched_at = None
        session.commit()

    unchanged = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst()], fetched_at=FINAL_FETCH
    )
    assert unchanged.revised == 0

    changed = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(foreign=1)], fetched_at=FINAL_FETCH
    )
    assert changed.revised == 1


def test_preliminary_fetch_never_overwrites_a_final_row() -> None:
    _engine, factory, repo = _institutional_repo()
    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(foreign=150)], fetched_at=FINAL_FETCH
    )

    stats = repo.upsert_records(
        market="TWSE",
        source="twse",
        records=[_inst(foreign=999)],
        fetched_at=PRELIMINARY_FETCH,
    )

    assert stats.skipped_final == 1
    assert stats.updated == 0 and stats.revised == 0
    with factory() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
    assert row.foreign_net_shares == 150
    assert _utc(row.source_fetched_at) == FINAL_FETCH


def test_final_refetch_of_final_row_records_was_final_revision() -> None:
    _engine, factory, repo = _institutional_repo()
    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(foreign=150)], fetched_at=FINAL_FETCH
    )
    later = FINAL_FETCH + timedelta(days=1)

    repo.upsert_records(market="TWSE", source="twse", records=[_inst(foreign=151)], fetched_at=later)

    with factory() as session:
        revision = session.execute(select(TaiwanInstitutionalDailyRevision)).scalar_one()
    assert revision.was_final_before_change is True


def test_bulk_upsert_uses_one_select_one_insert_and_one_revision_insert_per_chunk() -> None:
    engine, factory, repo = _institutional_repo()
    records = [_inst(f"{index:04d}", foreign=index) for index in range(50)]
    repo.upsert_records(market="TWSE", source="twse", records=records, fetched_at=PRELIMINARY_FETCH)

    statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    changed = [_inst(f"{index:04d}", foreign=index + (1 if index % 2 else 0)) for index in range(50)]
    stats = repo.upsert_records(
        market="TWSE", source="twse", records=changed, fetched_at=FINAL_FETCH
    )

    assert stats.updated == 50
    assert stats.revised == 25
    assert statements.count("SELECT") == 1
    assert statements.count("INSERT") == 2
    with factory() as session:
        assert len(session.execute(select(TaiwanInstitutionalDailyRevision)).all()) == 25


def test_margin_partial_refresh_keeps_existing_values_and_is_not_a_revision() -> None:
    _engine, factory = _engine_and_factory()
    repo = TaiwanMarginShortDailyRepository()
    repo.set_session_factory_override(factory)
    repo.upsert_records(
        market="TWSE", source="twse", records=[_margin()], fetched_at=PRELIMINARY_FETCH
    )

    partial = repo.upsert_records(
        market="TWSE",
        source="twse",
        records=[_margin(borrowed=None)],
        fetched_at=FINAL_FETCH,
    )
    assert partial.revised == 0
    # Retaining a preliminary field must not promote the row to final (#396).
    assert repo.has_final_rows(market="TWSE", trade_date=date(2026, 7, 9)) is False

    revised = repo.upsert_records(
        market="TWSE",
        source="twse",
        records=[_margin(margin_lots=20.0, borrowed=None)],
        fetched_at=FINAL_FETCH,
    )
    assert revised.revised == 1
    with factory() as session:
        row = session.execute(select(TaiwanMarginShortDaily)).scalar_one()
        revision = session.execute(select(TaiwanMarginShortDailyRevision)).scalar_one()
    assert row.borrowed_short_balance_lots == pytest.approx(4.0)
    assert row.margin_balance_lots == pytest.approx(20.0)
    assert _utc(row.source_fetched_at) == PRELIMINARY_FETCH
    assert repo.has_final_rows(market="TWSE", trade_date=date(2026, 7, 9)) is False
    assert revision.old_values_json["margin_balance_lots"] == 12
    assert revision.new_values_json["margin_balance_lots"] == 20
    assert revision.new_values_json["borrowed_short_balance_lots"] == 4
    assert revision.was_final_before_change is False

    # A full post-cutoff refresh supplies all fields and promotes the row to final.
    repo.upsert_records(
        market="TWSE",
        source="twse",
        records=[_margin(margin_lots=20.0, borrowed=4.0)],
        fetched_at=FINAL_FETCH,
    )
    assert repo.has_final_rows(market="TWSE", trade_date=date(2026, 7, 9)) is True


def test_has_final_rows_reflects_fetch_time() -> None:
    _engine, _factory, repo = _institutional_repo()
    trade_day = date(2026, 7, 9)
    assert repo.has_final_rows(market="TWSE", trade_date=trade_day) is False

    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst()], fetched_at=PRELIMINARY_FETCH
    )
    assert repo.has_final_rows(market="TWSE", trade_date=trade_day) is False

    repo.upsert_records(market="TWSE", source="twse", records=[_inst()], fetched_at=FINAL_FETCH)
    assert repo.has_final_rows(market="TWSE", trade_date=trade_day) is True
    assert repo.has_final_rows(market="TPEx", trade_date=trade_day) is False


def test_get_day_returns_none_for_non_final_row_and_row_once_final() -> None:
    _engine, factory, repo = _institutional_repo()
    trade_day = date(2026, 7, 9)
    assert repo.get_day(market="TWSE", symbol="2330", trade_date=trade_day) is None

    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(foreign=100)], fetched_at=PRELIMINARY_FETCH
    )
    assert repo.get_day(market="TWSE", symbol="2330", trade_date=trade_day) is None

    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(foreign=150)], fetched_at=FINAL_FETCH
    )
    row = repo.get_day(market="TWSE", symbol="2330", trade_date=trade_day)
    assert row is not None and row.foreign_net_shares == 150


def test_get_day_treats_legacy_row_without_fetch_time_as_final() -> None:
    _engine, factory, repo = _institutional_repo()
    repo.upsert_records(
        market="TWSE", source="twse", records=[_inst()], fetched_at=PRELIMINARY_FETCH
    )
    with factory() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
        row.source_fetched_at = None
        session.commit()

    assert repo.get_day(market="TWSE", symbol="2330", trade_date=date(2026, 7, 9)) is not None
