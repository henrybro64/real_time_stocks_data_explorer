from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Generic, TypeVar

from sqlalchemy import or_, select

from app.db.models import (
    TaiwanInstitutionalDaily,
    TaiwanInstitutionalDailyRevision,
    TaiwanMarginShortDaily,
    TaiwanMarginShortDailyRevision,
)
from app.services.taiwan_daily_finality import FinalityFilter, finality_cutoff, is_final
from app.services.tw_institutional_service import TaiwanInstitutionalInvestorRecord
from app.services.tw_margin_short_service import TaiwanMarginShortRecord

from .session import (
    DailyProvenance,
    DailyUpsertStats,
    SessionBoundRepository,
    list_market_symbol_history,
    upsert_market_symbol_date_rows,
)

ModelT = TypeVar("ModelT")
RecordT = TypeVar("RecordT")
InstitutionalDailyUpsertStats = DailyUpsertStats
MarginShortDailyUpsertStats = DailyUpsertStats

__all__ = [
    "DailyUpsertStats",
    "InstitutionalDailyUpsertStats",
    "MarginShortDailyUpsertStats",
    "TaiwanInstitutionalDailyRepository",
    "TaiwanMarginShortDailyRepository",
    "taiwan_institutional_daily_repository",
    "taiwan_margin_short_daily_repository",
]


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _copy_record_fields(
    existing: Any,
    record: Any,
    *,
    source: str,
    fields: tuple[str, ...],
    nullable_name: bool = True,
    preserve_existing_when_null: frozenset[str] | None = None,
) -> None:
    preserve = preserve_existing_when_null or frozenset()
    for field in fields:
        value = getattr(record, field)
        if field == "name" and nullable_name:
            value = value or None
        if field in preserve and value is None:
            # Keep previously stored values when a partial refresh omits a source.
            continue
        setattr(existing, field, value)
    existing.source = source


class _TaiwanDailyRepository(SessionBoundRepository, Generic[ModelT, RecordT]):
    model: type[ModelT]
    revision_model: type
    _FIELDS: tuple[str, ...]

    def list_history(
        self,
        *,
        market: str,
        symbol: str,
        limit: int,
    ) -> list[ModelT]:
        return list_market_symbol_history(
            self._session_factory(),
            model=self.model,
            market=market,
            symbol=symbol,
            limit=limit,
        )

    def has_final_rows(self, *, market: str, trade_date: date) -> bool:
        """True when any stored row for ``trade_date`` is final (#396)."""
        model = self.model
        cutoff = finality_cutoff(trade_date)
        with self._session_factory()() as session:
            row = session.execute(
                select(model.id)
                .where(
                    model.market == market,
                    model.date == trade_date,
                    or_(
                        model.source_fetched_at.is_(None),
                        model.source_fetched_at >= cutoff,
                    ),
                )
                .limit(1)
            ).first()
        return row is not None

    def _value_fields(self) -> tuple[str, ...]:
        return tuple(field for field in self._FIELDS if field != "name")

    def _upsert(
        self,
        *,
        market: str,
        source: str,
        records: list[RecordT],
        build_row,
        fetched_at: datetime | None,
        preserve_existing_when_null: frozenset[str] | None = None,
    ) -> DailyUpsertStats:
        fields = self._FIELDS

        def apply_update(existing: ModelT, record: RecordT, row_source: str) -> None:
            _copy_record_fields(
                existing,
                record,
                source=row_source,
                fields=fields,
                preserve_existing_when_null=preserve_existing_when_null,
            )

        fetched = _utc(fetched_at)
        return upsert_market_symbol_date_rows(
            self._session_factory(),
            model=self.model,
            market=market,
            source=source,
            records=records,
            build_row=build_row,
            apply_update=apply_update,
            preserve_existing_when_null=preserve_existing_when_null,
            provenance=DailyProvenance(
                value_fields=self._value_fields(),
                revision_model=self.revision_model,
                fetched_at=fetched,
                written_at=datetime.now(UTC),
                is_final=FinalityFilter(),
            ),
        )


class TaiwanInstitutionalDailyRepository(
    _TaiwanDailyRepository[TaiwanInstitutionalDaily, TaiwanInstitutionalInvestorRecord]
):
    model = TaiwanInstitutionalDaily
    revision_model = TaiwanInstitutionalDailyRevision
    _FIELDS = (
        "name",
        "foreign_net_shares",
        "investment_trust_net_shares",
        "dealer_self_net_shares",
        "dealer_hedge_net_shares",
        "dealer_net_shares",
        "total_net_shares",
    )

    def get_day(
        self,
        *,
        market: str,
        symbol: str,
        trade_date: date,
    ) -> TaiwanInstitutionalDaily | None:
        """Read one FINAL store row (shares); None when missing or not yet final (#396).

        Used by First-Pass reconciliation, which must never compare against a
        preliminary day-T row.
        """
        session_factory = self._session_factory()
        with session_factory() as session:
            row = session.execute(
                select(TaiwanInstitutionalDaily).where(
                    TaiwanInstitutionalDaily.market == market,
                    TaiwanInstitutionalDaily.symbol == symbol,
                    TaiwanInstitutionalDaily.date == trade_date,
                )
            ).scalars().first()
        if row is None or not is_final(row.date, row.source_fetched_at):
            return None
        return row

    def upsert_records(
        self,
        *,
        market: str,
        source: str,
        records: list[TaiwanInstitutionalInvestorRecord],
        fetched_at: datetime | None = None,
    ) -> DailyUpsertStats:
        """Upsert one fetch. ``fetched_at`` is when ``records`` were fetched (default now)."""

        def build_row(record: TaiwanInstitutionalInvestorRecord, trade_date: date):
            return TaiwanInstitutionalDaily(
                market=market,
                symbol=record.symbol,
                date=trade_date,
                name=record.name or None,
                foreign_net_shares=record.foreign_net_shares,
                investment_trust_net_shares=record.investment_trust_net_shares,
                dealer_self_net_shares=record.dealer_self_net_shares,
                dealer_hedge_net_shares=record.dealer_hedge_net_shares,
                dealer_net_shares=record.dealer_net_shares,
                total_net_shares=record.total_net_shares,
                source=source,
            )

        return self._upsert(
            market=market,
            source=source,
            records=records,
            build_row=build_row,
            fetched_at=fetched_at,
        )


class TaiwanMarginShortDailyRepository(
    _TaiwanDailyRepository[TaiwanMarginShortDaily, TaiwanMarginShortRecord]
):
    model = TaiwanMarginShortDaily
    revision_model = TaiwanMarginShortDailyRevision
    _FIELDS = (
        "name",
        "close_price",
        "margin_balance_lots",
        "short_margin_balance_lots",
        "borrowed_short_balance_lots",
        "borrowed_short_balance_change_lots",
        "borrowed_short_balance_change_amount_10k",
    )
    # Partial day merges emit nulls for the missing core source; never overwrite
    # previously populated balances/close with those absent-source nulls.
    _PRESERVE_WHEN_NULL = frozenset(_FIELDS)

    def upsert_records(
        self,
        *,
        market: str,
        source: str,
        records: list[TaiwanMarginShortRecord],
        fetched_at: datetime | None = None,
    ) -> DailyUpsertStats:
        """Upsert one fetch. ``fetched_at`` is when ``records`` were fetched (default now)."""

        def build_row(record: TaiwanMarginShortRecord, trade_date: date):
            return TaiwanMarginShortDaily(
                market=market,
                symbol=record.symbol,
                date=trade_date,
                name=record.name or None,
                close_price=record.close_price,
                margin_balance_lots=record.margin_balance_lots,
                short_margin_balance_lots=record.short_margin_balance_lots,
                borrowed_short_balance_lots=record.borrowed_short_balance_lots,
                borrowed_short_balance_change_lots=record.borrowed_short_balance_change_lots,
                borrowed_short_balance_change_amount_10k=(
                    record.borrowed_short_balance_change_amount_10k
                ),
                source=source,
            )

        return self._upsert(
            market=market,
            source=source,
            records=records,
            build_row=build_row,
            fetched_at=fetched_at,
            preserve_existing_when_null=self._PRESERVE_WHEN_NULL,
        )


taiwan_institutional_daily_repository = TaiwanInstitutionalDailyRepository()
taiwan_margin_short_daily_repository = TaiwanMarginShortDailyRepository()
