"""PostgreSQL ON CONFLICT path for Taiwan daily provenance + revisions (#396)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.db.models import (
    TaiwanInstitutionalDaily,
    TaiwanInstitutionalDailyRevision,
    TaiwanMarginShortDaily,
    TaiwanMarginShortDailyRevision,
)
from app.db.session import SessionLocal
from app.repositories.taiwan_market_daily_repository import (
    TaiwanInstitutionalDailyRepository,
    TaiwanMarginShortDailyRepository,
)
from app.services.tw_institutional_service import TaiwanInstitutionalInvestorRecord
from app.services.tw_margin_short_service import TaiwanMarginShortRecord

pytestmark = pytest.mark.integration

PRELIMINARY_FETCH = datetime(2026, 7, 9, 13, 0, tzinfo=UTC)  # Thu 21:00 Taipei
FINAL_FETCH = datetime(2026, 7, 10, 0, 30, tzinfo=UTC)  # Fri 08:30 Taipei
THURSDAY = date(2026, 7, 9)


@pytest.fixture(autouse=True)
def _no_holidays(monkeypatch):
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: frozenset(),
    )


def _inst(foreign: int) -> TaiwanInstitutionalInvestorRecord:
    return TaiwanInstitutionalInvestorRecord(
        date=THURSDAY.isoformat(),
        symbol="2330",
        name="台積電",
        foreign_net_shares=foreign,
        investment_trust_net_shares=50,
        dealer_self_net_shares=None,
        dealer_hedge_net_shares=None,
        dealer_net_shares=30,
        total_net_shares=foreign + 80,
    )


def test_postgres_institutional_upsert_tracks_provenance_and_revisions() -> None:
    repo = TaiwanInstitutionalDailyRepository()
    repo.upsert_records(market="TWSE", source="twse", records=[_inst(100)], fetched_at=PRELIMINARY_FETCH)
    assert repo.has_final_rows(market="TWSE", trade_date=THURSDAY) is False

    unchanged = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(100)], fetched_at=PRELIMINARY_FETCH
    )
    assert unchanged.revised == 0

    changed = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(150)], fetched_at=FINAL_FETCH
    )
    assert changed.updated == 1 and changed.revised == 1
    assert repo.has_final_rows(market="TWSE", trade_date=THURSDAY) is True

    skipped = repo.upsert_records(
        market="TWSE", source="twse", records=[_inst(999)], fetched_at=PRELIMINARY_FETCH
    )
    assert skipped.skipped_final == 1

    assert SessionLocal is not None
    with SessionLocal() as session:
        row = session.execute(select(TaiwanInstitutionalDaily)).scalar_one()
        revisions = session.execute(select(TaiwanInstitutionalDailyRevision)).scalars().all()
    assert row.foreign_net_shares == 150
    assert row.first_seen_at == PRELIMINARY_FETCH
    assert row.last_seen_at == FINAL_FETCH
    assert row.source_fetched_at == FINAL_FETCH
    assert row.updated_at >= FINAL_FETCH
    assert row.revision_count == 1
    assert len(revisions) == 1
    assert revisions[0].old_values_json["foreign_net_shares"] == 100
    assert revisions[0].new_values_json["foreign_net_shares"] == 150
    assert revisions[0].new_values_json["dealer_self_net_shares"] is None
    assert revisions[0].previous_source_fetched_at == PRELIMINARY_FETCH
    assert revisions[0].new_source_fetched_at == FINAL_FETCH
    assert revisions[0].was_final_before_change is False


def test_postgres_margin_partial_upsert_preserves_values_without_revision() -> None:
    repo = TaiwanMarginShortDailyRepository()

    def record(margin_lots: float | None, borrowed: float | None) -> TaiwanMarginShortRecord:
        return TaiwanMarginShortRecord(
            date=THURSDAY.isoformat(),
            symbol="2330",
            name="台積電",
            close_price=950.0,
            margin_balance_lots=margin_lots,
            short_margin_balance_lots=3.0,
            borrowed_short_balance_lots=borrowed,
            borrowed_short_balance_change_lots=0.5,
            borrowed_short_balance_change_amount_10k=2,
        )

    repo.upsert_records(
        market="TWSE", source="twse", records=[record(12.0, 4.0)], fetched_at=PRELIMINARY_FETCH
    )
    partial = repo.upsert_records(
        market="TWSE", source="twse", records=[record(12.0, None)], fetched_at=FINAL_FETCH
    )
    assert partial.revised == 0

    assert SessionLocal is not None
    with SessionLocal() as session:
        row = session.execute(select(TaiwanMarginShortDaily)).scalar_one()
        revisions = session.execute(select(TaiwanMarginShortDailyRevision)).scalars().all()
    assert row.borrowed_short_balance_lots == pytest.approx(4.0)
    # Retained preliminary field keeps source_fetched_at preliminary (#396).
    assert row.source_fetched_at == PRELIMINARY_FETCH
    assert row.last_seen_at == FINAL_FETCH
    assert revisions == []
