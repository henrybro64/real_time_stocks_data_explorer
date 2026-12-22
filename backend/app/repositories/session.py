from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json
from typing import Any, Callable, TypeVar

from sqlalchemy import func, insert as sa_insert, select, text, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import SessionLocal

_UNSET = object()
ModelT = TypeVar("ModelT")


@dataclass(frozen=True)
class DailyUpsertStats:
    inserted: int
    updated: int
    revised: int = 0
    skipped_final: int = 0


@dataclass(frozen=True)
class DailyProvenance:
    """Provenance + revision tracking for a market/symbol/date upsert (#396).

    ``fetched_at`` is when the source payload was fetched; ``written_at`` is the
    row write time. ``is_final(trade_date, fetched_at)`` is the finality rule.
    """

    value_fields: tuple[str, ...]
    revision_model: type
    fetched_at: datetime
    written_at: datetime
    is_final: Callable[[date, datetime | None], bool]


def _normalize_hash_value(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        if number.is_integer():
            return int(number)
        return number
    return str(value)


def daily_values_snapshot(source: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    getter = source.get if isinstance(source, dict) else lambda key: getattr(source, key)
    return {field: _normalize_hash_value(getter(field)) for field in fields}


def daily_value_hash(values: dict[str, Any]) -> str:
    canonical = json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class _ProvenancePlan:
    payloads: list[dict[str, Any]]
    revisions: list[dict[str, Any]]
    existing_keys: set[tuple[str, date]]
    skipped_final: int


def _acquire_provenance_lock(session: Session, *, model: Any, market: str) -> None:
    """Serialize read/plan/write per (table, market) on Postgres (#396).

    Prevents concurrent writers (e.g. capture vs scheduler or live fallback)
    from planning revisions against the same stale row or racing on inserts.
    """
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    lock_key = f"taiwan_daily_provenance:{model.__tablename__}:{market}"
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": lock_key},
    )


def _plan_provenance(
    session: Session,
    *,
    model: Any,
    market: str,
    source: str,
    payloads: list[dict[str, Any]],
    preserve: frozenset[str],
    provenance: DailyProvenance,
) -> _ProvenancePlan:
    """One SELECT per chunk; hashes are compared in Python, not per-row SQL."""
    fields = provenance.value_fields
    pairs = [(payload["symbol"], payload["date"]) for payload in payloads]
    rows = session.execute(
        select(
            model.id,
            model.symbol,
            model.date,
            model.value_hash,
            model.source_fetched_at,
            model.revision_count,
            *[getattr(model, field) for field in fields],
        ).where(
            model.market == market,
            tuple_(model.symbol, model.date).in_(pairs),
        )
    ).all()
    existing = {(row.symbol, row.date): row for row in rows}
    incoming_final_cache: dict[date, bool] = {}
    planned: list[dict[str, Any]] = []
    revisions: list[dict[str, Any]] = []
    skipped_final = 0
    fetched_at = provenance.fetched_at
    for payload in payloads:
        key = (payload["symbol"], payload["date"])
        previous = existing.get(key)
        new_values = daily_values_snapshot(payload, fields)
        revision_count = 0
        if previous is not None:
            was_final = provenance.is_final(previous.date, previous.source_fetched_at)
            trade_date = payload["date"]
            if trade_date not in incoming_final_cache:
                incoming_final_cache[trade_date] = provenance.is_final(trade_date, fetched_at)
            if was_final and not incoming_final_cache[trade_date]:
                # A preliminary fetch never replaces a final row.
                skipped_final += 1
                continue
            old_values = daily_values_snapshot(previous, fields)
            retained_preliminary = False
            for field in fields:
                if field in preserve and new_values[field] is None:
                    new_values[field] = old_values[field]
                    if not was_final and old_values[field] is not None:
                        retained_preliminary = True
            # Never promote a row to final when a partial refresh retains
            # preliminary values from a missing feed (#396).
            row_fetched_at = previous.source_fetched_at if retained_preliminary else fetched_at
            old_hash = previous.value_hash or daily_value_hash(old_values)
            new_hash = daily_value_hash(new_values)
            revision_count = int(previous.revision_count or 0)
            if new_hash != old_hash:
                revision_count += 1
                revisions.append(
                    {
                        "daily_row_id": previous.id,
                        "market": market,
                        "symbol": payload["symbol"],
                        "date": payload["date"],
                        "source": source,
                        "changed_at": provenance.written_at,
                        "old_value_hash": old_hash,
                        "new_value_hash": new_hash,
                        "old_values_json": old_values,
                        "new_values_json": new_values,
                        "previous_source_fetched_at": previous.source_fetched_at,
                        "new_source_fetched_at": row_fetched_at,
                        "was_final_before_change": was_final,
                    }
                )
        else:
            row_fetched_at = fetched_at
            new_hash = daily_value_hash(new_values)
        planned.append(
            {
                **payload,
                "value_hash": new_hash,
                "source_fetched_at": row_fetched_at,
                "first_seen_at": fetched_at,
                "last_seen_at": fetched_at,
                "revision_count": revision_count,
                "updated_at": provenance.written_at,
            }
        )
    return _ProvenancePlan(
        payloads=planned,
        revisions=revisions,
        existing_keys=set(existing),
        skipped_final=skipped_final,
    )


def database_is_configured() -> bool:
    return SessionLocal is not None


def require_session_factory() -> sessionmaker[Session]:
    if SessionLocal is None:
        raise RuntimeError("DATABASE_URL is not configured")
    return SessionLocal


def persist_new(session: Session, entity: ModelT) -> ModelT:
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def apply_field_updates(session: Session, entity: ModelT, updates: dict[str, object]) -> ModelT:
    for field, value in updates.items():
        setattr(entity, field, value)
    session.commit()
    session.refresh(entity)
    return entity


class SessionBoundRepository:
    """Shared session-factory override helpers used by persisted repositories."""

    def __init__(self) -> None:
        self._session_factory_override = _UNSET

    def set_session_factory_override(self, session_factory) -> None:
        self._session_factory_override = session_factory

    def clear_session_factory_override(self) -> None:
        """Restore the default SessionLocal / DATABASE_URL binding."""
        self._session_factory_override = _UNSET

    def is_available(self) -> bool:
        if self._session_factory_override is not _UNSET:
            return self._session_factory_override is not None
        return database_is_configured()

    def _session_factory(self):
        if self._session_factory_override is not _UNSET:
            if self._session_factory_override is None:
                raise RuntimeError("DATABASE_URL is not configured")
            return self._session_factory_override
        return require_session_factory()


_UPSERT_CHUNK = 400


def _dialect_insert(session: Session):
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert

        return insert
    if dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert

        return insert
    return None


def _row_payload(row: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for column in row.__table__.columns:
        if column.primary_key:
            continue
        value = getattr(row, column.key)
        if value is None and column.server_default is not None:
            continue
        payload[column.key] = value
    return payload


def _dedupe_chunk_payloads(
    chunk: list[Any],
    build_row: Callable[[Any, date], Any],
) -> list[dict[str, Any]]:
    deduped: dict[tuple[str, date], dict[str, Any]] = {}
    for record in chunk:
        trade_date = date.fromisoformat(record.date)
        payload = _row_payload(build_row(record, trade_date))
        deduped[(str(payload["symbol"]), trade_date)] = payload
    return list(deduped.values())


def _existing_keys(
    session: Session,
    *,
    model: Any,
    market: str,
    payloads: list[dict[str, Any]],
) -> set[tuple[str, date]]:
    pairs = [(payload["symbol"], payload["date"]) for payload in payloads]
    return set(
        session.execute(
            select(model.symbol, model.date).where(
                model.market == market,
                tuple_(model.symbol, model.date).in_(pairs),
            )
        ).all()
    )


def upsert_market_symbol_date_rows(
    session_factory: sessionmaker[Session],
    *,
    model: type[ModelT],
    market: str,
    source: str,
    records: list[Any],
    build_row: Callable[[Any, date], ModelT],
    apply_update: Callable[[ModelT, Any, str], None],
    preserve_existing_when_null: frozenset[str] | None = None,
    provenance: DailyProvenance | None = None,
) -> DailyUpsertStats:
    """Insert-or-update rows keyed by UNIQUE(market, symbol, date).

    One ``INSERT … ON CONFLICT`` per chunk, not one statement per row (#274).
    With ``provenance`` (#396) the chunk also gets one SELECT of existing rows
    and at most one bulk INSERT of revision rows; ``updated_at`` and provenance
    columns are set explicitly because ``onupdate`` does not fire on ON CONFLICT.
    """
    if not records:
        return DailyUpsertStats(inserted=0, updated=0)

    preserve = preserve_existing_when_null or frozenset()
    inserted = 0
    updated = 0
    revised = 0
    skipped_final = 0
    with session_factory() as session:
        if provenance is not None:
            _acquire_provenance_lock(session, model=model, market=market)
        insert = _dialect_insert(session)
        if insert is None:
            return _upsert_market_symbol_date_rows_individually(
                session,
                model=model,
                market=market,
                source=source,
                records=records,
                build_row=build_row,
                apply_update=apply_update,
                preserve=preserve,
                provenance=provenance,
            )
        table = model.__table__
        for start in range(0, len(records), _UPSERT_CHUNK):
            payloads = _dedupe_chunk_payloads(records[start : start + _UPSERT_CHUNK], build_row)
            revisions: list[dict[str, Any]] = []
            if provenance is not None:
                plan = _plan_provenance(
                    session,
                    model=model,
                    market=market,
                    source=source,
                    payloads=payloads,
                    preserve=preserve,
                    provenance=provenance,
                )
                payloads = plan.payloads
                revisions = plan.revisions
                existing = plan.existing_keys
                skipped_final += plan.skipped_final
                if not payloads:
                    continue
            else:
                existing = _existing_keys(session, model=model, market=market, payloads=payloads)
            stmt = insert(model).values(payloads)
            assignments = {}
            for key in payloads[0]:
                if key in {"market", "symbol", "date", "created_at"}:
                    continue
                if key == "first_seen_at":
                    assignments[key] = func.coalesce(table.c[key], stmt.excluded[key])
                elif key in preserve:
                    assignments[key] = func.coalesce(stmt.excluded[key], table.c[key])
                else:
                    assignments[key] = stmt.excluded[key]
            if "updated_at" not in assignments:
                assignments["updated_at"] = func.now()
            session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["market", "symbol", "date"],
                    set_=assignments,
                )
            )
            if revisions:
                session.execute(sa_insert(provenance.revision_model), revisions)
                revised += len(revisions)
            for payload in payloads:
                if (payload["symbol"], payload["date"]) in existing:
                    updated += 1
                else:
                    inserted += 1
        session.commit()
    return DailyUpsertStats(
        inserted=inserted,
        updated=updated,
        revised=revised,
        skipped_final=skipped_final,
    )


def _upsert_market_symbol_date_rows_individually(
    session: Session,
    *,
    model: type[ModelT],
    market: str,
    source: str,
    records: list[Any],
    build_row: Callable[[Any, date], ModelT],
    apply_update: Callable[[ModelT, Any, str], None],
    preserve: frozenset[str],
    provenance: DailyProvenance | None,
) -> DailyUpsertStats:
    if provenance is not None:
        return _upsert_with_provenance_individually(
            session,
            model=model,
            market=market,
            source=source,
            records=records,
            build_row=build_row,
            preserve=preserve,
            provenance=provenance,
        )
    inserted = 0
    updated = 0
    for record in records:
        trade_date = date.fromisoformat(record.date)
        row = build_row(record, trade_date)
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
            inserted += 1
        except IntegrityError:
            existing = session.execute(
                select(model).where(
                    model.market == market,
                    model.symbol == record.symbol,
                    model.date == trade_date,
                )
            ).scalar_one()
            apply_update(existing, record, source)
            updated += 1
    session.commit()
    return DailyUpsertStats(inserted=inserted, updated=updated)


def _upsert_with_provenance_individually(
    session: Session,
    *,
    model: Any,
    market: str,
    source: str,
    records: list[Any],
    build_row: Callable[[Any, date], Any],
    preserve: frozenset[str],
    provenance: DailyProvenance,
) -> DailyUpsertStats:
    """Fallback for dialects without ON CONFLICT; same plan, ORM writes."""
    inserted = 0
    updated = 0
    revised = 0
    skipped_final = 0
    for start in range(0, len(records), _UPSERT_CHUNK):
        payloads = _dedupe_chunk_payloads(records[start : start + _UPSERT_CHUNK], build_row)
        plan = _plan_provenance(
            session,
            model=model,
            market=market,
            source=source,
            payloads=payloads,
            preserve=preserve,
            provenance=provenance,
        )
        skipped_final += plan.skipped_final
        for payload in plan.payloads:
            key = (payload["symbol"], payload["date"])
            if key not in plan.existing_keys:
                session.add(model(**payload))
                inserted += 1
                continue
            existing = session.execute(
                select(model).where(
                    model.market == market,
                    model.symbol == payload["symbol"],
                    model.date == payload["date"],
                )
            ).scalar_one()
            for field, value in payload.items():
                if field in {"market", "symbol", "date", "created_at"}:
                    continue
                if field == "first_seen_at" and existing.first_seen_at is not None:
                    continue
                if field in preserve and value is None:
                    continue
                setattr(existing, field, value)
            updated += 1
        if plan.revisions:
            session.execute(sa_insert(provenance.revision_model), plan.revisions)
            revised += len(plan.revisions)
        session.flush()
    session.commit()
    return DailyUpsertStats(
        inserted=inserted,
        updated=updated,
        revised=revised,
        skipped_final=skipped_final,
    )


def list_market_symbol_history(
    session_factory: sessionmaker[Session],
    *,
    model: type[ModelT],
    market: str,
    symbol: str,
    limit: int,
) -> list[ModelT]:
    with session_factory() as session:
        return list(
            session.execute(
                select(model)
                .where(
                    model.market == market,
                    model.symbol == symbol,
                )
                .order_by(model.date.desc())
                .limit(max(limit, 1))
            ).scalars()
        )
