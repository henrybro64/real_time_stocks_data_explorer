"""Read-time classification of technical scans with no analyzed stocks (#416)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.services.tw_research.constants import HISTORY_BUDGET_EXHAUSTED_REASON

_PUBLISHED_STATUSES = frozenset({"completed_processing", "verified_ready"})


def _frame_computed(frame: Any) -> bool:
    if not isinstance(frame, Mapping):
        return False
    return frame.get("quality") == "ok" or frame.get("passStatus") in {"pass", "fail"}


def is_verified_analyzed_evidence(
    *, readiness: Any, rejection_reason: Any, monthly: Any, daily: Any
) -> bool:
    """Whether a symbol result counts as verified analyzed evidence (#416).

    A computed monthly or daily frame is not evidence when the symbol's source
    coverage is incomplete or its history budget ran out.
    """
    if readiness == "source_incomplete" or rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON:
        return False
    return _frame_computed(monthly) or _frame_computed(daily)


def symbol_was_analyzed(record: Any) -> bool:
    """Apply the shared definition to a scan record."""
    return is_verified_analyzed_evidence(
        readiness=getattr(record, "readiness", None),
        rejection_reason=getattr(record, "rejection_reason", None),
        monthly=getattr(record, "monthly", None),
        daily=getattr(record, "daily", None),
    )


def ledger_row_was_analyzed(row: Mapping[str, Any]) -> bool:
    """Apply the shared definition to an exported ledger row."""
    return is_verified_analyzed_evidence(
        readiness=row.get("readiness"),
        rejection_reason=row.get("rejectionReason"),
        monthly=row.get("monthly"),
        daily=row.get("daily"),
    )


def monthly_computed_unverified(monthly: Any, *, analyzed: bool) -> bool:
    """A monthly frame was computed, but the symbol is not verified evidence."""
    return _frame_computed(monthly) and not analyzed


def coverage_bucket(record: Any) -> str:
    """Mutually exclusive Phase-2 coverage bucket for one scanned symbol."""
    if symbol_was_analyzed(record):
        return "analyzed"
    readiness = getattr(record, "readiness", None)
    reason = str(getattr(record, "rejection_reason", "") or "")
    unresolved = reason == HISTORY_BUDGET_EXHAUSTED_REASON or readiness == "source_incomplete"
    if not unresolved and (readiness == "rejected" or reason):
        return "failed"
    return "insufficientHistory"


def records_have_analysis(records: Iterable[Any]) -> bool:
    return any(symbol_was_analyzed(record) for record in records)


def is_published_scan(status: Any, quality_status: Any = None) -> bool:
    return status in _PUBLISHED_STATUSES or quality_status == "verified_ready"


def reconcile_loaded_scan(state: Any) -> Any:
    """Correct an in-memory view of a stored scan; leave durable rows unchanged."""
    if is_published_scan(state.status, state.quality_status):
        state.status, state.quality_status = effective_scan_status(
            state.status,
            state.quality_status,
            records_have_analysis(state.records.values()),
        )
    return state


def effective_scan_status(
    status: str,
    quality_status: str,
    has_analysis: bool,
) -> tuple[str, str]:
    if has_analysis or not is_published_scan(status, quality_status):
        return status, quality_status
    effective_status = "completed_no_results" if status in _PUBLISHED_STATUSES else status
    effective_quality = quality_status
    if quality_status == "verified_ready" or effective_status == "completed_no_results":
        effective_quality = "completed_no_results"
    return effective_status, effective_quality


def reconcile_scan_rows(rows: list[dict[str, Any]], repository: Any) -> list[dict[str, Any]]:
    """Return copies of scan rows with legacy empty results reclassified."""
    ids = [
        str(row["scan_id"])
        for row in rows
        if is_published_scan(row.get("status"), row.get("quality_status"))
    ]
    if not ids:
        return rows
    analyzed = repository.scan_ids_with_analyzed_symbols(ids)
    result = []
    for row in rows:
        if str(row["scan_id"]) in ids and str(row["scan_id"]) not in analyzed:
            status, quality = effective_scan_status(
                str(row.get("status") or ""),
                str(row.get("quality_status") or "processed"),
                False,
            )
            row = {**row, "status": status, "quality_status": quality}
        result.append(row)
    return result
