"""Job pacing and auto-pause helpers for UI-only drain (#430).

Keeps the existing lease, curl, and deadline ceilings. New drain loops call
these helpers instead of growing the pre-existing gate functions.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from app.services.tw_research.research_run import (
    ResearchRunStoreUnavailable,
    research_run_store,
)

logger = logging.getLogger(__name__)

# Stay under curl --max-time 90 and activeDeadlineSeconds 120.
# elapsed + batch budget must finish before curl; curl + 30s <= Job deadline.
JOB_WALL_CLOCK_SECONDS = 80.0
SYSTEMIC_FAILURE_PAUSE_AFTER = 3
AUTO_PAUSE_OUTCOME = "auto_paused_repeated_failures"

_SYSTEMIC_OUTCOMES = frozenset(
    {
        "failed_batch",
        "failed_phase2_batch",
        "failed_store_unavailable",
        "failed_job_not_found",
        "failed_phase2_scan_not_found",
        "job_failed",
    }
)
_IDLE_PREFIXES = ("skipped_", "dry_run_")
_IDLE_OUTCOMES = frozenset(
    {
        "idle_no_work",
        "phase2_already_complete",
        "phase2_budget_cap_reached",
        "skipped_no_research_run",
    }
)
_PHASE2_CONTINUE = frozenset({"phase2_batch_ran"})


def monotonic_now() -> float:
    """Injectable clock for job wall-clock tests."""
    return time.monotonic()


def should_start_followup_batch(
    *,
    batches_started: int,
    elapsed_seconds: float,
    batch_budget_seconds: float,
) -> bool:
    """Start another batch only when it can still finish under the job ceiling."""
    if batches_started <= 0:
        return True
    budget = min(max(float(batch_budget_seconds), 1.0), 60.0)
    return float(elapsed_seconds) + budget <= JOB_WALL_CLOCK_SECONDS


def job_elapsed_seconds(started_mono: float, *, now: float | None = None) -> float:
    current = monotonic_now() if now is None else float(now)
    return max(0.0, current - float(started_mono))


def is_idle_drain_outcome(outcome: str) -> bool:
    text = str(outcome or "")
    if text in _IDLE_OUTCOMES or text.startswith(_IDLE_PREFIXES):
        return True
    return False


def is_systemic_drain_failure(outcome: str) -> bool:
    text = str(outcome or "")
    return text in _SYSTEMIC_OUTCOMES or text.startswith("error:")


def next_systemic_failure_count(
    previous: int,
    *,
    outcome: str,
    progressed: bool,
) -> int:
    """Reset the streak on progress; count consecutive systemic failures."""
    if progressed or not is_systemic_drain_failure(outcome):
        return 0
    return max(0, int(previous)) + 1


def phase2_batch_should_continue(outcome: str, *, already_complete: bool, lease_held: bool) -> bool:
    if already_complete or lease_held:
        return False
    return str(outcome or "") in _PHASE2_CONTINUE


def log_idle_drain_tick(*, user_id: str, outcome: str) -> None:
    """Idle ticks read the run row only. They must not call upstream providers."""
    if not is_idle_drain_outcome(outcome):
        return
    logger.info(
        "First-pass drain tick idle",
        extra={
            "event": "tw_research.first_pass.drain_idle",
            "user_id": user_id,
            "outcome": outcome,
            "upstream": "none",
        },
    )


def _drain_meta(run: Any) -> dict[str, Any]:
    raw = (getattr(run, "dimensions", None) or {}).get("firstPassDrain")
    return dict(raw) if isinstance(raw, dict) else {}


def _store_failure_streak(user_id: str, *, count: int, outcome: str) -> None:
    research_run_store.update_first_pass_drain_meta(
        user_id,
        {
            "consecutiveSystemicFailures": int(count),
            "lastSystemicOutcome": outcome if count else None,
        },
    )


def _mark_auto_paused(user_id: str, *, outcome: str, count: int) -> None:
    research_run_store.set_first_pass_drain_enabled(
        user_id,
        enabled=False,
        notes=[
            "auto_paused_repeated_failures",
            f"consecutiveSystemicFailures={count}",
            f"lastOutcome={outcome}",
        ],
    )
    research_run_store.update_first_pass_drain_meta(
        user_id,
        {
            "autoPaused": True,
            "autoPauseReason": AUTO_PAUSE_OUTCOME,
            "consecutiveSystemicFailures": int(count),
        },
    )
    logger.error(
        "First-pass drain auto-paused after repeated systemic failures",
        extra={
            "event": "tw_research.drain.auto_paused",
            "user_id": user_id,
            "outcome": outcome,
            "consecutiveSystemicFailures": count,
            "alertHook": "422_not_implemented",
        },
    )


def clear_auto_pause_flags(run: Any) -> None:
    """Clear auto-pause telemetry when an operator or Start re-arms drain."""
    meta = _drain_meta(run)
    if not meta:
        return
    meta["autoPaused"] = False
    meta["autoPauseReason"] = None
    meta["consecutiveSystemicFailures"] = 0
    run.dimensions["firstPassDrain"] = meta


def apply_drain_auto_pause(result: Any) -> Any:
    """Pause drain after repeated systemic failures. Idle and progress reset the streak."""
    log_idle_drain_tick(user_id=str(getattr(result, "user_id", "") or ""), outcome=str(result.outcome))
    if bool(getattr(result, "dry_run", False)) or is_idle_drain_outcome(str(result.outcome)):
        return result
    user_id = str(getattr(result, "user_id", "") or "").strip()
    if not user_id or not getattr(result, "research_run_id", None):
        return result
    try:
        run = research_run_store.get(user_id)
    except ResearchRunStoreUnavailable:
        return result
    if run is None:
        return result
    previous = 0
    try:
        previous = int(_drain_meta(run).get("consecutiveSystemicFailures") or 0)
    except (TypeError, ValueError):
        previous = 0
    progressed = int(getattr(result, "batches_run", 0) or 0) > 0 or int(
        getattr(result, "symbols_processed", 0) or 0
    ) > 0
    count = next_systemic_failure_count(
        previous, outcome=str(result.outcome), progressed=progressed
    )
    try:
        _store_failure_streak(user_id, count=count, outcome=str(result.outcome))
    except Exception:  # noqa: BLE001 — telemetry must not fail the tick
        logger.warning("drain failure streak persist failed", exc_info=True)
        return result
    if count < SYSTEMIC_FAILURE_PAUSE_AFTER:
        return result
    try:
        _mark_auto_paused(user_id, outcome=str(result.outcome), count=count)
    except Exception:  # noqa: BLE001
        logger.warning("drain auto-pause failed", exc_info=True)
        return result
    notes = list(getattr(result, "notes", []) or [])
    notes.append(AUTO_PAUSE_OUTCOME)
    result.notes = notes
    result.schedule_enabled = False
    return result
