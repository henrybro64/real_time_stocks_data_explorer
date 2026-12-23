"""Read-mostly persistence for the First-Pass pipeline view (#379).

Owns the append-only drain tick history and the read-only queries the pipeline
endpoint derives from existing tables. Never touches job leases, generations,
or fences.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, select

from app.db.models import (
    TaiwanInstitutionalDaily,
    TaiwanInstitutionalDailyRevision,
    TaiwanMarginShortDaily,
    TaiwanMarginShortDailyRevision,
    TwMonthlyRevenueObservation,
    TwMonthlyRevenueRevision,
    TwResearchFirstPassBatchEvent,
    TwResearchFirstPassSymbolResult,
)
from app.services.taiwan_daily_finality import is_final

from .session import SessionBoundRepository

BATCH_EVENT_RETENTION_PER_JOB = 500
# Distinct stored days scanned (newest first) when looking for the latest final day.
_DAILY_FINAL_LOOKBACK_DAYS = 20

_DAILY_MODELS: dict[str, tuple[type, type]] = {
    "institutional": (TaiwanInstitutionalDaily, TaiwanInstitutionalDailyRevision),
    "margin_short": (TaiwanMarginShortDaily, TaiwanMarginShortDailyRevision),
}

_BATCH_EVENT_COLUMNS = (
    "job_id",
    "research_run_id",
    "lease_generation",
    "trigger",
    "started_at",
    "finished_at",
    "outcome",
    "batch_count",
    "batch_ids",
    "ok_count",
    "partial_count",
    "failed_count",
    "budget_stopped",
    "released_unstarted",
    "duration_ms",
    "cursor_after",
    "reserve_cursor_after",
    "provider_diagnostics",
)


def _iso(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def _batch_event_to_dict(row: TwResearchFirstPassBatchEvent) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "jobId": row.job_id,
        "researchRunId": row.research_run_id,
        "leaseGeneration": row.lease_generation,
        "trigger": row.trigger,
        "startedAt": _iso(row.started_at),
        "finishedAt": _iso(row.finished_at),
        "outcome": row.outcome,
        "batchCount": int(row.batch_count or 0),
        "batchIds": list(row.batch_ids or []),
        "counts": {
            "ok": int(row.ok_count or 0),
            "partial": int(row.partial_count or 0),
            "failed": int(row.failed_count or 0),
        },
        "budgetStopped": bool(row.budget_stopped),
        "releasedUnstarted": int(row.released_unstarted or 0),
        "durationMs": int(row.duration_ms or 0),
        "cursorAfter": row.cursor_after,
        "reserveCursorAfter": row.reserve_cursor_after,
        "providerDiagnostics": (
            dict(row.provider_diagnostics) if row.provider_diagnostics is not None else None
        ),
    }


class TwResearchPipelineRepository(SessionBoundRepository):
    def record_batch_event(
        self,
        event: dict[str, Any],
        *,
        keep: int = BATCH_EVENT_RETENTION_PER_JOB,
    ) -> int:
        """Insert one tick row and prune the job's history to ``keep`` rows (one txn)."""
        session_factory = self._session_factory()
        with session_factory() as session:
            row = TwResearchFirstPassBatchEvent(
                **{key: event.get(key) for key in _BATCH_EVENT_COLUMNS}
            )
            session.add(row)
            session.flush()
            job_id = row.job_id
            boundary = session.execute(
                select(TwResearchFirstPassBatchEvent.id)
                .where(TwResearchFirstPassBatchEvent.job_id == job_id)
                .order_by(TwResearchFirstPassBatchEvent.id.desc())
                .offset(max(1, int(keep)))
                .limit(1)
            ).scalar_one_or_none()
            if boundary is not None:
                session.execute(
                    delete(TwResearchFirstPassBatchEvent).where(
                        TwResearchFirstPassBatchEvent.job_id == job_id,
                        TwResearchFirstPassBatchEvent.id <= boundary,
                    )
                )
            session.commit()
            return int(row.id)

    def list_batch_events(self, job_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Newest first."""
        session_factory = self._session_factory()
        with session_factory() as session:
            rows = session.execute(
                select(TwResearchFirstPassBatchEvent)
                .where(TwResearchFirstPassBatchEvent.job_id == job_id)
                .order_by(TwResearchFirstPassBatchEvent.id.desc())
                .limit(max(1, int(limit)))
            ).scalars().all()
            return [_batch_event_to_dict(row) for row in rows]

    def list_symbol_rows(self, job_id: str) -> list[dict[str, Any]]:
        session_factory = self._session_factory()
        with session_factory() as session:
            rows = session.execute(
                select(TwResearchFirstPassSymbolResult)
                .where(TwResearchFirstPassSymbolResult.job_id == job_id)
                .order_by(TwResearchFirstPassSymbolResult.stock_id)
            ).scalars().all()
            return [
                {
                    "stock_id": row.stock_id,
                    "status": row.status,
                    "payload": dict(row.payload_json or {}),
                }
                for row in rows
            ]

    def daily_dataset_summary(self, *, dataset: str, market: str) -> dict[str, Any]:
        """Latest FINAL stored day for one daily dataset/market (#396 rule).

        Non-final (preliminary) days are skipped; ``finalRowCount`` counts only
        rows of that day that are final.
        """
        model, revision_model = _DAILY_MODELS[dataset]
        session_factory = self._session_factory()
        with session_factory() as session:
            days = session.execute(
                select(model.date)
                .where(model.market == market)
                .group_by(model.date)
                .order_by(model.date.desc())
                .limit(_DAILY_FINAL_LOOKBACK_DAYS)
            ).scalars().all()
            for day in days:
                fetched = session.execute(
                    select(model.source_fetched_at).where(
                        model.market == market,
                        model.date == day,
                    )
                ).scalars().all()
                final_rows = sum(1 for fetched_at in fetched if is_final(day, fetched_at))
                if not final_rows:
                    continue
                revisions = session.execute(
                    select(func.count(revision_model.id)).where(
                        revision_model.market == market,
                        revision_model.date == day,
                    )
                ).scalar_one()
                return {
                    "latestFinalDay": _iso(day),
                    "finalRowCount": final_rows,
                    "revisionCount": int(revisions or 0),
                }
        return {"latestFinalDay": None, "finalRowCount": 0, "revisionCount": 0}

    def monthly_revenue_summary(self, *, board: str) -> dict[str, Any]:
        session_factory = self._session_factory()
        with session_factory() as session:
            latest = session.execute(
                select(func.max(TwMonthlyRevenueObservation.period_yyyymm)).where(
                    TwMonthlyRevenueObservation.board == board
                )
            ).scalar_one_or_none()
            if latest is None:
                return {"latestPeriod": None, "rowCount": 0, "revisionCount": 0}
            rows = session.execute(
                select(func.count(TwMonthlyRevenueObservation.id)).where(
                    TwMonthlyRevenueObservation.board == board,
                    TwMonthlyRevenueObservation.period_yyyymm == latest,
                )
            ).scalar_one()
            revisions = session.execute(
                select(func.count(TwMonthlyRevenueRevision.id))
                .join(
                    TwMonthlyRevenueObservation,
                    TwMonthlyRevenueRevision.observation_id == TwMonthlyRevenueObservation.id,
                )
                .where(
                    TwMonthlyRevenueObservation.board == board,
                    TwMonthlyRevenueObservation.period_yyyymm == latest,
                )
            ).scalar_one()
            return {
                "latestPeriod": str(latest),
                "rowCount": int(rows or 0),
                "revisionCount": int(revisions or 0),
            }


tw_research_pipeline_repository = TwResearchPipelineRepository()
