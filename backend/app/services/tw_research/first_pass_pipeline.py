"""Run-level First-Pass pipeline view derived from existing tables (#379).

Five stages: preflight, source_datasets, stock_collection, quality_gate,
analyst_gate. Every state is derived from persisted rows; nothing here writes.
Execution status (from ``execution_status``) and data quality stay separate:
an execution that completed can still have a partial quality gate.
``startedAt`` / ``finishedAt`` are only set from durably recorded timestamps.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

from app.services.taiwan_daily_finality import latest_final_trading_day
from app.services.tw_research.first_pass_artifact import redact_secrets

logger = logging.getLogger(__name__)

PIPELINE_SCHEMA_VERSION = "tw-first-pass-pipeline-v1"
STAGE_STATES = ("success", "running", "waiting", "partial", "failed", "blocked", "unknown")
_STATE_SEVERITY = {
    "failed": 6,
    "blocked": 5,
    "waiting": 4,
    "running": 3,
    "unknown": 2,
    "partial": 1,
    "success": 0,
}
_BOARDS = ("TWSE", "TPEx")
_EXCHANGE_TO_BOARD = {"TWSE": "TWSE", "TPEX": "TPEx", "OTC": "TPEx", "GTSM": "TPEx"}
_TOP_REASONS = 5
_TOP_SOURCE_AS_OF = 10
_REASON_MAX_CHARS = 160

_PREFLIGHT_BY_EXECUTION: dict[str, tuple[str, str | None]] = {
    "executor_unavailable": ("blocked", None),
    "executor_not_ticking": ("waiting", None),
    "stalled": ("waiting", None),
}
_COLLECTION_BY_EXECUTION: dict[str, tuple[str, str | None]] = {
    "queued": ("waiting", "waiting_for_job"),
    "job_created": ("blocked", None),
    "executor_unavailable": ("blocked", None),
    "execution_authorized": ("waiting", "waiting_for_drain_tick"),
    "executor_not_ticking": ("waiting", None),
    "stalled": ("waiting", None),
    "actively_collecting": ("running", None),
    "waiting_for_retry": ("waiting", "waiting_for_retry_window"),
    "completed": ("success", None),
    "partially_complete": ("success", "finished_with_partial_evidence"),
    "awaiting_analyst_candidate_selection": ("success", None),
    "failed": ("failed", None),
    "cancelled": ("blocked", "cancelled"),
}
_COLLECTION_BY_JOB_STATUS: dict[str, tuple[str, str | None]] = {
    "pending": ("waiting", "job_pending"),
    "running": ("running", None),
    "deferred": ("waiting", "waiting_for_retry_window"),
    "completed": ("success", None),
    "partial": ("success", "finished_with_partial_evidence"),
    "failed": ("failed", "job_failed"),
    "budget_exhausted": ("failed", "job_budget_exhausted"),
    "cancelled": ("blocked", "cancelled"),
}
_TERMINAL_JOB_STATUSES = frozenset({"completed", "partial", "failed", "budget_exhausted", "cancelled"})


def _stage(
    key: str,
    state: str,
    *,
    reason: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if state not in STAGE_STATES:
        raise ValueError(f"invalid stage state: {state}")
    return {
        "key": key,
        "state": state,
        "reason": reason,
        "startedAt": started_at,
        "finishedAt": finished_at,
        "evidence": evidence or {},
    }


def worst_state(states: list[str]) -> str:
    if not states:
        return "unknown"
    return max(states, key=lambda item: _STATE_SEVERITY.get(item, 2))


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _universe_size(job: Mapping[str, Any]) -> int:
    size = _int_or_none(job.get("universe_size"))
    if size is not None:
        return size
    return len(job.get("stock_ids") or [])


def build_preflight_stage(
    job: Mapping[str, Any],
    *,
    run_id: str | None,
    execution: Mapping[str, Any] | None,
) -> dict[str, Any]:
    universe_size = _universe_size(job)
    evidence = {
        "researchRunId": run_id,
        "jobId": job.get("job_id"),
        "universeDigest": job.get("universe_digest"),
        "universeVersion": job.get("universe_version"),
        "universeSize": universe_size,
        "membershipVersion": job.get("membership_version"),
        "firstPassVersion": job.get("first_pass_version"),
        "isCurrentResearchRun": execution is not None,
        "executionState": (execution or {}).get("state"),
        "drainBlocker": (execution or {}).get("drainBlocker"),
        "drainLastTickAt": (execution or {}).get("drainLastTickAt"),
        "drainFresh": (execution or {}).get("drainFresh"),
        "schedulingReadiness": "unknown",
    }
    finished_at = job.get("created_at")
    if not job.get("universe_digest") or universe_size <= 0:
        return _stage(
            "preflight", "unknown", reason="universe_not_frozen", evidence=evidence
        )
    if execution is None:
        return _stage(
            "preflight",
            "success",
            reason="executor_readiness_not_tracked_for_historical_job",
            finished_at=finished_at,
            evidence=evidence,
        )
    exec_state = str(execution.get("state") or "")
    if exec_state == "job_created" and not execution.get("scheduleEnabled"):
        return _stage(
            "preflight",
            "blocked",
            reason=str(execution.get("blocker") or "schedule_not_authorized"),
            finished_at=finished_at,
            evidence=evidence,
        )
    mapped = _PREFLIGHT_BY_EXECUTION.get(exec_state)
    if mapped is not None:
        return _stage(
            "preflight",
            mapped[0],
            reason=str(execution.get("blocker") or exec_state),
            finished_at=finished_at,
            evidence=evidence,
        )
    return _stage("preflight", "success", finished_at=finished_at, evidence=evidence)


def applicable_boards(rows: list[Mapping[str, Any]]) -> tuple[list[str], str]:
    """Boards present in persisted symbol rows; all boards until rows exist."""
    seen: set[str] = set()
    for row in rows:
        payload = row.get("payload") if isinstance(row.get("payload"), Mapping) else {}
        board = _EXCHANGE_TO_BOARD.get(str(payload.get("exchange") or "").upper())
        if board:
            seen.add(board)
    if not seen:
        return list(_BOARDS), "all_boards_until_symbol_exchange_known"
    return [board for board in _BOARDS if board in seen], "symbol_exchanges"


def _daily_dataset_entry(
    summary: Mapping[str, Any], *, dataset: str, market: str, expected: date
) -> dict[str, Any]:
    latest = summary.get("latestFinalDay")
    entry = {
        "dataset": dataset,
        "market": market,
        "latestFinalDay": latest,
        "expectedLatestFinalDay": expected.isoformat(),
        "finalRowCount": int(summary.get("finalRowCount") or 0),
        "revisionCount": int(summary.get("revisionCount") or 0),
    }
    if latest is None:
        entry.update(state="unknown", reason="no_final_rows")
    elif str(latest) >= expected.isoformat():
        entry.update(state="success", reason=None)
    else:
        entry.update(state="waiting", reason="latest_final_day_behind_expected")
    return entry


def _monthly_revenue_entry(summary: Mapping[str, Any], *, market: str) -> dict[str, Any]:
    latest = summary.get("latestPeriod")
    return {
        "dataset": "official_monthly_revenue",
        "market": market,
        "latestPeriod": latest,
        "rowCount": int(summary.get("rowCount") or 0),
        "revisionCount": int(summary.get("revisionCount") or 0),
        "state": "success" if latest else "unknown",
        "reason": None if latest else "no_observations",
    }


def _read_dataset(dataset: str, market: str, read) -> dict[str, Any]:
    """Summary dict, or an ``unknown`` entry when the read fails (one dataset never fails the view)."""
    try:
        return dict(read())
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "pipeline dataset read failed dataset=%s market=%s error=%s",
            dataset,
            market,
            type(exc).__name__,
        )
        return {"dataset": dataset, "market": market, "state": "unknown", "reason": "read_failed"}


def build_source_datasets_stage(
    pipeline_repo: Any,
    *,
    boards: list[str],
    boards_source: str,
    now: datetime,
) -> dict[str, Any]:
    expected = latest_final_trading_day(now)
    datasets: list[dict[str, Any]] = []
    for dataset in ("institutional", "margin_short"):
        for market in boards:
            summary = _read_dataset(
                dataset,
                market,
                lambda dataset=dataset, market=market: pipeline_repo.daily_dataset_summary(
                    dataset=dataset, market=market
                ),
            )
            datasets.append(
                summary
                if "state" in summary
                else _daily_dataset_entry(summary, dataset=dataset, market=market, expected=expected)
            )
    for market in boards:
        summary = _read_dataset(
            "official_monthly_revenue",
            market,
            lambda market=market: pipeline_repo.monthly_revenue_summary(board=market),
        )
        datasets.append(
            summary if "state" in summary else _monthly_revenue_entry(summary, market=market)
        )
    datasets.extend(
        {
            "dataset": "official_pe_day_files",
            "market": market,
            "state": "unknown",
            "reason": "not_persisted",
            "persisted": False,
        }
        for market in boards
    )
    persisted_states = [
        str(item["state"]) for item in datasets if item.get("persisted", True) is not False
    ]
    return _stage(
        "source_datasets",
        worst_state(persisted_states),
        reason="aggregate_of_persisted_datasets",
        evidence={
            "boards": boards,
            "boardsSource": boards_source,
            "datasets": datasets,
            "notPersisted": sorted(
                {str(item["dataset"]) for item in datasets if item.get("persisted") is False}
            ),
        },
    )


def _completed_counts(counts: Mapping[str, Any] | None) -> tuple[int, int, int]:
    if not isinstance(counts, Mapping):
        return 0, 0, 0
    return (
        int(counts.get("ok") or 0),
        int(counts.get("partial") or 0),
        int(counts.get("failed") or 0),
    )


def build_stock_collection_stage(
    job: Mapping[str, Any],
    *,
    counts: Mapping[str, Any] | None,
    last_progress_at: str | None,
    execution: Mapping[str, Any] | None,
    snapshot_created_at: str | None,
) -> dict[str, Any]:
    universe_size = _universe_size(job)
    job_status = str(job.get("status") or "")
    ok, partial, failed = _completed_counts(counts)
    processed = ok + partial + failed if counts is not None else None
    evidence = {
        "jobStatus": job_status or None,
        "executionState": (execution or {}).get("state"),
        "universeSize": universe_size,
        "counts": dict(counts) if isinstance(counts, Mapping) else None,
        "countsAvailable": counts is not None,
        "processedCount": processed,
        "pendingCount": max(0, universe_size - processed) if processed is not None else None,
        "lastProgressAt": last_progress_at,
        "cursor": _int_or_none(job.get("cursor")),
        "leaseGeneration": _int_or_none(job.get("lease_generation")),
        "activeSnapshotId": job.get("active_snapshot_id"),
    }
    if execution is not None:
        exec_state = str(execution.get("state") or "")
        state, reason = _COLLECTION_BY_EXECUTION.get(exec_state, ("unknown", "unrecognized_state"))
        reason = reason or str(execution.get("blocker") or exec_state)
    else:
        state, reason = _COLLECTION_BY_JOB_STATUS.get(job_status, ("unknown", "unrecognized_status"))
        reason = reason or job_status
    finished_at = snapshot_created_at if job_status in {"completed", "partial"} else None
    return _stage(
        "stock_collection",
        state,
        reason=reason,
        finished_at=finished_at,
        evidence=evidence,
    )


def _short_reason(value: Any) -> str:
    return str(redact_secrets(str(value)))[:_REASON_MAX_CHARS]


def _row_reasons(payload: Mapping[str, Any]) -> list[str]:
    reasons: list[str] = []
    if payload.get("error"):
        reasons.append(_short_reason(payload["error"]))
    fields = payload.get("fields") if isinstance(payload.get("fields"), Mapping) else {}
    for key in sorted(fields):
        field = fields[key]
        if not isinstance(field, Mapping) or field.get("status") == "ok":
            continue
        reason = field.get("reason") or f"status_{field.get('status') or 'unknown'}"
        reasons.append(f"{key}:{_short_reason(reason)}")
    return reasons


def _top(counter: Counter[str], limit: int) -> list[tuple[str, int]]:
    """Most frequent first; ties broken by key so output is deterministic."""
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


def _payload_fields(row: Mapping[str, Any]) -> tuple[Mapping[str, Any], list[Mapping[str, Any]]]:
    payload = row.get("payload") if isinstance(row.get("payload"), Mapping) else {}
    fields = payload.get("fields") if isinstance(payload.get("fields"), Mapping) else {}
    return payload, [item for item in fields.values() if isinstance(item, Mapping)]


def _quality_evidence(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    reasons_by_status: dict[str, Counter[str]] = {"partial": Counter(), "failed": Counter()}
    as_of: Counter[str] = Counter()
    for row in rows:
        payload, fields = _payload_fields(row)
        status = str(row.get("status") or "")
        if status in reasons_by_status:
            reasons_by_status[status].update(set(_row_reasons(payload)))
        as_of.update(str(item.get("source_as_of") or "") for item in fields)
    missing_as_of = as_of.pop("", 0)
    return {
        "topReasons": {
            status: [
                {"reason": reason, "symbolCount": count}
                for reason, count in _top(counter, _TOP_REASONS)
            ]
            for status, counter in reasons_by_status.items()
        },
        "sourceAsOfDistribution": [
            {"sourceAsOf": value, "fieldCount": count}
            for value, count in _top(as_of, _TOP_SOURCE_AS_OF)
        ],
        "fieldsMissingSourceAsOf": missing_as_of,
    }


def build_quality_gate_stage(
    job: Mapping[str, Any],
    *,
    counts: Mapping[str, Any] | None,
    rows: list[Mapping[str, Any]],
    snapshot_created_at: str | None,
) -> dict[str, Any]:
    universe_size = _universe_size(job)
    job_status = str(job.get("status") or "")
    ok, partial, failed = _completed_counts(counts)
    processed = ok + partial + failed
    evidence: dict[str, Any] = {
        "qualityStatus": job.get("quality_status"),
        "coverage": {
            "universeSize": universe_size,
            "attempted": processed,
            "ok": ok,
            "partial": partial,
            "failed": failed,
            "pending": max(0, universe_size - processed),
            "okRatio": round(ok / universe_size, 4) if universe_size else None,
            "attemptedRatio": round(processed / universe_size, 4) if universe_size else None,
        },
        **_quality_evidence(rows),
    }
    if counts is None:
        state, reason = "unknown", "symbol_counts_unavailable"
    elif job_status == "cancelled":
        state, reason = "blocked", "cancelled"
    elif processed == 0:
        state, reason = "waiting", "no_symbols_attempted"
    elif job_status not in _TERMINAL_JOB_STATUSES:
        state, reason = "running", "collection_in_progress"
    elif processed < universe_size:
        state, reason = "partial", "collection_stopped_before_full_coverage"
    elif failed == universe_size:
        state, reason = "failed", "all_symbols_failed"
    elif partial or failed:
        state, reason = "partial", "partial_or_failed_evidence"
    else:
        state, reason = "success", None
    return _stage(
        "quality_gate",
        state,
        reason=reason,
        finished_at=snapshot_created_at if state in {"success", "partial", "failed"} else None,
        evidence=evidence,
    )


def build_analyst_gate_stage(
    run: Any | None,
    *,
    candidate_set_created_at: str | None = None,
) -> dict[str, Any]:
    if run is None:
        return _stage("analyst_gate", "unknown", reason="not_current_research_run")
    gates = dict(run.gates or {})
    selection = str(gates.get("candidateSelection") or "")
    evidence = {
        "gates": gates,
        "phase": run.phase,
        "runStatus": run.status,
        "firstPassSnapshotId": run.first_pass_snapshot_id,
        "candidateSetId": run.candidate_set_id,
        "candidateSetVersion": run.candidate_set_version,
        "phase2AutoStart": False,
    }
    if selection == "approved":
        return _stage(
            "analyst_gate",
            "success",
            finished_at=candidate_set_created_at,
            evidence=evidence,
        )
    if str(run.status or "") == "cancelled":
        return _stage("analyst_gate", "blocked", reason="run_cancelled", evidence=evidence)
    if selection == "awaiting_analyst" or run.phase == "awaiting_analyst_candidate_selection":
        return _stage(
            "analyst_gate",
            "waiting",
            reason="awaiting_analyst_candidate_selection",
            evidence=evidence,
        )
    return _stage("analyst_gate", "blocked", reason="first_pass_not_finalized", evidence=evidence)


def _safe_read(label: str, job_id: str, read, default=None):
    try:
        return read(), True
    except Exception as exc:  # noqa: BLE001 — isolate each read
        logger.warning(
            "pipeline read failed read=%s job_id=%s error=%s",
            label,
            job_id,
            type(exc).__name__,
        )
        return default, False


def _snapshot_created_at(job: Mapping[str, Any], *, repo: Any) -> str | None:
    snapshot_id = job.get("active_snapshot_id")
    if not snapshot_id:
        return None
    snapshot, _ = _safe_read(
        "get_first_pass_snapshot",
        str(job.get("job_id") or ""),
        lambda: repo.get_first_pass_snapshot(snapshot_id, user_id=str(job.get("user_id") or "")),
    )
    return snapshot.get("created_at") if isinstance(snapshot, Mapping) else None


def _candidate_set_created_at(job: Mapping[str, Any], *, run: Any | None, repo: Any) -> str | None:
    if run is None or not run.candidate_set_id:
        return None
    candidate, _ = _safe_read(
        "get_candidate_set",
        str(job.get("job_id") or ""),
        lambda: repo.get_candidate_set(
            str(job.get("user_id") or ""),
            candidate_set_id=run.candidate_set_id,
            version=run.candidate_set_version,
        ),
    )
    return candidate.get("created_at") if isinstance(candidate, Mapping) else None


def build_first_pass_pipeline(
    job: Mapping[str, Any],
    *,
    run: Any | None,
    repo: Any,
    pipeline_repo: Any,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Assemble the pipeline for an owner-scoped job dict (caller checks ownership)."""
    from app.services.tw_research.execution_status import classify_first_pass_execution

    current = now or datetime.now(UTC)
    job_id = str(job.get("job_id") or "")
    counts, counts_ok = _safe_read(
        "count_first_pass_symbols", job_id, lambda: repo.count_first_pass_symbols(job_id)
    )
    last_progress, _ = _safe_read(
        "latest_first_pass_symbol_data_progress_at",
        job_id,
        lambda: repo.latest_first_pass_symbol_data_progress_at(job_id),
    )
    rows, _ = _safe_read(
        "list_symbol_rows", job_id, lambda: pipeline_repo.list_symbol_rows(job_id), []
    )
    snapshot_created_at = _snapshot_created_at(job, repo=repo)
    execution = None
    if run is not None:
        execution = classify_first_pass_execution(
            run,
            job=dict(job),
            symbol_counts=counts if counts_ok else None,
            symbol_counts_available=counts_ok,
            last_data_progress_at=last_progress,
        )
    candidate_set_created_at = _candidate_set_created_at(job, run=run, repo=repo)
    boards, boards_source = applicable_boards(rows or [])
    quality = build_quality_gate_stage(
        job,
        counts=counts if counts_ok else None,
        rows=rows or [],
        snapshot_created_at=snapshot_created_at,
    )
    stages = [
        build_preflight_stage(
            job, run_id=run.research_run_id if run is not None else None, execution=execution
        ),
        build_source_datasets_stage(
            pipeline_repo, boards=boards, boards_source=boards_source, now=current
        ),
        build_stock_collection_stage(
            job,
            counts=counts if counts_ok else None,
            last_progress_at=last_progress,
            execution=execution,
            snapshot_created_at=snapshot_created_at,
        ),
        quality,
        build_analyst_gate_stage(run, candidate_set_created_at=candidate_set_created_at),
    ]
    return {
        "schemaVersion": PIPELINE_SCHEMA_VERSION,
        "jobId": job_id,
        "researchRunId": run.research_run_id if run is not None else None,
        "isCurrentResearchRun": run is not None,
        "generatedAt": current.isoformat(),
        "executionStatus": execution,
        "dataQuality": {
            "state": quality["state"],
            "qualityStatus": job.get("quality_status"),
        },
        "stages": stages,
        "notes": [
            "Execution status and data quality are separate indicators.",
            "Execution completed does not imply all evidence is complete.",
            "startedAt/finishedAt are null unless durably recorded.",
            "Scheduler readiness is not observable by the backend (unknown).",
        ],
    }
