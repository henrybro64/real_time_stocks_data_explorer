"""Manual full-research orchestration with explicit analyst gates (#341).

Sequence:
1. User starts Phase-1 first-pass → stop at ``awaiting_analyst_candidate_selection``
2. After candidate set is saved, user starts Phase-2 monthly-first technical
   → stop at ``awaiting_analyst_report_decision``
3. External Agent may publish only after ChatGPT approves a report (out of repo)

PostgreSQL is the authoritative ledger (fail closed when unavailable).
Never auto-publishes Notion. Never enables CronJob. Recoverable pauses map to
``waiting_for_next_window``; hard-cap exhaustion stays ``budget_exhausted``.

Phase/status transitions are **server-derived** via ``reconcile()`` from durable
first-pass job and technical-scan rows — clients cannot assert status.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
import logging
from threading import Lock
from typing import Any, Literal, Protocol
from uuid import uuid4

from app.core.config import settings
from app.services.tw_research.constants import (
    RESEARCH_RUN_JOB_CLAIM_LEASE_SECONDS,
    RESEARCH_RUN_PHASE2_CLAIM_LEASE_SECONDS,
    RESEARCH_RUN_VERSION,
    WAITING_FOR_NEXT_WINDOW,
)
from app.services.tw_research.evaluation import map_recoverable_status
from app.services.tw_research.scan_results import (
    is_published_scan,
    is_verified_analyzed_evidence,
)

logger = logging.getLogger(__name__)

# Same eligibility set as standalone adoption (#359 / repository).
_REARM_ELIGIBLE_JOB_STATUS = frozenset({"pending", "running", "deferred", "partial"})
_ISO_Z_UTC_SUFFIX = "+00:00"
_FIRST_PASS_DRAIN_AUTHORIZED_NOTE = (
    "First-pass drain authorized for this research-run job only."
)
_SYSTEMIC_PROGRAMMING_ERROR_PREFIX = "systemic_programming_error:"


def _parse_iso_utc(value: str) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", _ISO_Z_UTC_SUFFIX))


def _claim_token_is_active(token: object, expires_at: object) -> bool:
    """True when a claim token is present and its lease has not expired."""
    if not isinstance(token, str) or not token.strip():
        return False
    if not isinstance(expires_at, str) or not expires_at.strip():
        return True
    try:
        expires = _parse_iso_utc(expires_at)
    except ValueError:
        return True
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return expires > datetime.now(UTC)


def _ineligible_rearm_job_status_reason(status: str) -> str | None:
    if status in _REARM_ELIGIBLE_JOB_STATUS:
        return None
    if status == "completed":
        return "first_pass_job_nothing_pending"
    if status in {"cancelled", "failed", "budget_exhausted"}:
        return f"first_pass_drain_resume_blocked_job_status:{status}"
    return "first_pass_job_not_eligible_status"


def first_pass_drain_availability(user_id: str) -> tuple[bool, str | None]:
    """Whether durable first-pass drain may be armed for this user.

    Returns ``(available, reason)``. Reason is set when unavailable.
    Requires the feature flag, matching owner user id, and a configured
    drain token (token value is never logged or returned).
    """
    if not bool(settings.tw_research_first_pass_drain_enabled):
        return False, "first_pass_drain_globally_disabled"
    owner = str(settings.tw_research_first_pass_drain_user_id or "").strip()
    if not owner or str(user_id or "").strip() != owner:
        return False, "first_pass_drain_unavailable_for_user"
    token = str(settings.tw_research_first_pass_drain_token or "").strip()
    if not token:
        return False, "first_pass_drain_token_unconfigured"
    return True, None

ResearchRunPhase = Literal[
    "phase1_first_pass",
    "awaiting_analyst_candidate_selection",
    "phase2_technical",
    "awaiting_analyst_report_decision",
    "complete_evidence_ready",
]
ResearchRunStatus = Literal[
    "queued",
    "running",
    "waiting_for_next_window",
    "budget_exhausted",
    "failed",
    "gated",
    "evidence_ready",
]

_NOTES_CAP = 50
_ACTIVE_PHASES = frozenset({"phase1_first_pass", "phase2_technical"})
_TERMINAL_OR_GATED_PHASES = frozenset(
    {
        "awaiting_analyst_candidate_selection",
        "awaiting_analyst_report_decision",
        "complete_evidence_ready",
    }
)
_JOB_TERMINAL = frozenset(
    {"completed", "partial", "failed", "budget_exhausted", "cancelled"}
)
_SCAN_TERMINAL = frozenset(
    {
        "completed_processing",
        "completed_no_results",
        "verified_ready",
        "failed",
        "budget_exhausted",
        "cancelled",
    }
)


class ResearchRunStoreUnavailable(Exception):
    """Raised when the durable research-run store is unavailable (fail closed)."""


class ResearchRunGateError(Exception):
    """Raised when a manual gate is not satisfied."""


class ResearchRunConflict(Exception):
    """Raised when an optimistic concurrency write loses (HTTP 409)."""

    def __init__(
        self,
        message: str = "research_run_revision_conflict",
        *,
        reason: str | None = None,
    ) -> None:
        super().__init__(message)
        # Prefer an explicit machine-readable reason; fall back to message text
        # for drain-control conflicts that are not revision races (#349).
        self.reason = reason or (
            "revision_conflict"
            if message == "research_run_revision_conflict"
            else str(message)
        )


def _orphan_job_id_if_not_pending(
    job_id: str,
    *,
    pending_job_id: str | None,
    attached_job_id: str | None,
) -> str | None:
    """Return a job id safe to mark orphaned; never the pending recovery key."""
    if attached_job_id and str(job_id) == str(attached_job_id):
        return None
    if pending_job_id and str(job_id) == str(pending_job_id):
        return None
    return job_id


def _raise_if_job_lease_active(lease_expires: object) -> None:
    try:
        parsed = _parse_iso_utc(str(lease_expires))
    except ValueError:
        return
    if parsed > datetime.now(UTC):
        raise ResearchRunConflict(
            "first_pass_job_lease_active",
            reason="first_pass_job_lease_active",
        )


def _check_standalone_job_adoptable(job: Mapping[str, Any], *, digest: str) -> None:
    if job.get("deletion_state") or job.get("deletionState"):
        raise ResearchRunConflict(
            "first_pass_job_deletion_in_progress",
            reason="first_pass_job_deletion_in_progress",
        )
    if job.get("archived_at") or job.get("archivedAt"):
        raise ResearchRunConflict(
            "first_pass_job_archived",
            reason="first_pass_job_archived",
        )
    status = str(job.get("status") or "")
    if status not in {"pending", "running", "deferred", "partial"}:
        raise ResearchRunConflict(
            "first_pass_job_not_eligible_status",
            reason="first_pass_job_not_eligible_status",
        )
    lease_expires = job.get("reserve_expires_at") or job.get("reserveExpiresAt")
    if lease_expires:
        _raise_if_job_lease_active(lease_expires)
    job_digest = str(job.get("universe_digest") or job.get("universeDigest") or "")
    if job_digest != digest:
        raise ResearchRunConflict(
            "first_pass_job_universe_digest_mismatch",
            reason="first_pass_job_universe_digest_mismatch",
        )
    _raise_if_job_nothing_pending(job)


def _raise_if_job_nothing_pending(job: Mapping[str, Any]) -> None:
    universe_size = int(
        job.get("universe_size")
        or job.get("universeSize")
        or len(job.get("stock_ids") or job.get("stockIds") or [])
        or 0
    )
    done = int(job.get("done_count") or job.get("doneCount") or job.get("cursor") or 0)
    if universe_size > 0 and done >= universe_size:
        raise ResearchRunConflict(
            "first_pass_job_nothing_pending",
            reason="first_pass_job_nothing_pending",
        )


def _check_existing_run_replaceable(existing: ResearchRun, *, job_id: str) -> None:
    if str(existing.pending_first_pass_job_id or "") == str(job_id):
        raise ResearchRunConflict(
            "first_pass_job_already_attached",
            reason="first_pass_job_already_attached",
        )
    phase = str(existing.phase or "")
    run_status = str(existing.status or "")
    has_pointers = bool(existing.candidate_set_id or existing.technical_scan_id)
    gated_phase = phase in {
        "awaiting_analyst_candidate_selection",
        "awaiting_analyst_report_decision",
        "complete_evidence_ready",
    }
    replaceable = (
        run_status in {"failed", "cancelled", "budget_exhausted"}
        and not has_pointers
        and not gated_phase
    )
    if not replaceable:
        raise ResearchRunConflict(
            "research_run_retained",
            reason="research_run_retained",
        )


class _ResearchRunRepository(Protocol):
    def is_available(self) -> bool: ...

    def get_research_run(self, user_id: str) -> dict[str, Any] | None: ...

    def upsert_research_run(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def delete_research_run(self, user_id: str) -> None: ...


@dataclass
class ResearchRun:
    research_run_id: str
    user_id: str
    version: str = RESEARCH_RUN_VERSION
    phase: ResearchRunPhase = "phase1_first_pass"
    status: str = "queued"
    trading_day: str | None = None
    first_pass_job_id: str | None = None
    first_pass_snapshot_id: str | None = None
    candidate_set_id: str | None = None
    candidate_set_version: int | None = None
    technical_scan_id: str | None = None
    gates: dict[str, Any] = field(default_factory=dict)
    dimensions: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    schedule_enabled: bool = False
    revision: int = 0
    job_claim_token: str | None = None
    job_claim_expires_at: str | None = None
    pending_first_pass_job_id: str | None = None
    phase2_claim_token: str | None = None
    phase2_claim_expires_at: str | None = None
    pending_technical_scan_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["researchRunId"] = payload.pop("research_run_id")
        payload["userId"] = payload.pop("user_id")
        payload["firstPassJobId"] = payload.pop("first_pass_job_id")
        payload["firstPassSnapshotId"] = payload.pop("first_pass_snapshot_id")
        payload["candidateSetId"] = payload.pop("candidate_set_id")
        payload["candidateSetVersion"] = payload.pop("candidate_set_version")
        payload["technicalScanId"] = payload.pop("technical_scan_id")
        payload["tradingDay"] = payload.pop("trading_day")
        payload["createdAt"] = payload.pop("created_at")
        payload["updatedAt"] = payload.pop("updated_at")
        # scheduleEnabled = first-pass-drain armed (not the #330 technical schedule).
        payload["scheduleEnabled"] = payload.pop("schedule_enabled")
        # Never send claim tokens to the browser — only active/expiry hints.
        job_claim_token = payload.pop("job_claim_token", None)
        phase2_claim_token = payload.pop("phase2_claim_token", None)
        job_claim_expires_at = payload.pop("job_claim_expires_at", None)
        phase2_claim_expires_at = payload.pop("phase2_claim_expires_at", None)
        payload["jobClaimActive"] = _claim_token_is_active(
            job_claim_token, job_claim_expires_at
        )
        payload["jobClaimExpiresAt"] = job_claim_expires_at
        payload["pendingFirstPassJobId"] = payload.pop("pending_first_pass_job_id")
        payload["phase2ClaimActive"] = _claim_token_is_active(
            phase2_claim_token, phase2_claim_expires_at
        )
        payload["phase2ClaimExpiresAt"] = phase2_claim_expires_at
        payload["pendingTechnicalScanId"] = payload.pop("pending_technical_scan_id")
        payload.pop("jobClaimToken", None)
        payload.pop("phase2ClaimToken", None)
        available, reason = first_pass_drain_availability(self.user_id)
        drain_meta = dict(self.dimensions.get("firstPassDrain") or {})
        payload["firstPassDrain"] = {
            "armed": bool(self.schedule_enabled),
            "available": bool(available),
            "reason": None if available else reason,
            "lastTickAt": drain_meta.get("lastTickAt"),
            "lastOutcome": drain_meta.get("lastOutcome"),
            "autoPaused": bool(drain_meta.get("autoPaused")),
            "autoPauseReason": drain_meta.get("autoPauseReason"),
        }
        progress = self.dimensions.get("firstPassProgress")
        if isinstance(progress, dict):
            payload["firstPassProgress"] = dict(progress)
        payload["notNotionPublisher"] = True
        # Unknown without a live Kubernetes observation. Ordinary API handlers
        # must not claim CronJob suspend/active state (#361/#362).
        payload["cronjobRemainsSuspended"] = None
        payload["durable"] = True
        return payload

    def as_persist_payload(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "research_run_id": self.research_run_id,
            "version": self.version,
            "phase": self.phase,
            "status": self.status,
            "trading_day": self.trading_day,
            "first_pass_job_id": self.first_pass_job_id,
            "first_pass_snapshot_id": self.first_pass_snapshot_id,
            "candidate_set_id": self.candidate_set_id,
            "candidate_set_version": self.candidate_set_version,
            "technical_scan_id": self.technical_scan_id,
            "gates": dict(self.gates),
            "dimensions": dict(self.dimensions),
            "notes": list(self.notes)[-_NOTES_CAP:],
            "schedule_enabled": bool(self.schedule_enabled),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "revision": int(self.revision),
            "job_claim_token": self.job_claim_token,
            "job_claim_expires_at": self.job_claim_expires_at,
            "pending_first_pass_job_id": self.pending_first_pass_job_id,
            "phase2_claim_token": self.phase2_claim_token,
            "phase2_claim_expires_at": self.phase2_claim_expires_at,
            "pending_technical_scan_id": self.pending_technical_scan_id,
        }

    @classmethod
    def from_persist_payload(cls, payload: dict[str, Any]) -> ResearchRun:
        return cls(
            research_run_id=str(payload["research_run_id"]),
            user_id=str(payload["user_id"]),
            version=str(payload.get("version") or RESEARCH_RUN_VERSION),
            phase=payload.get("phase") or "phase1_first_pass",  # type: ignore[arg-type]
            status=str(payload.get("status") or "queued"),
            trading_day=payload.get("trading_day"),
            first_pass_job_id=payload.get("first_pass_job_id"),
            first_pass_snapshot_id=payload.get("first_pass_snapshot_id"),
            candidate_set_id=payload.get("candidate_set_id"),
            candidate_set_version=(
                int(payload["candidate_set_version"])
                if payload.get("candidate_set_version") is not None
                else None
            ),
            technical_scan_id=payload.get("technical_scan_id"),
            gates=dict(payload.get("gates") or {}),
            dimensions=dict(payload.get("dimensions") or {}),
            notes=list(payload.get("notes") or [])[-_NOTES_CAP:],
            created_at=str(payload.get("created_at") or ""),
            updated_at=str(payload.get("updated_at") or ""),
            schedule_enabled=bool(payload.get("schedule_enabled")),
            revision=int(payload.get("revision") or 0),
            job_claim_token=payload.get("job_claim_token"),
            job_claim_expires_at=(
                str(payload["job_claim_expires_at"])
                if payload.get("job_claim_expires_at") is not None
                else None
            ),
            pending_first_pass_job_id=payload.get("pending_first_pass_job_id"),
            phase2_claim_token=payload.get("phase2_claim_token"),
            phase2_claim_expires_at=(
                str(payload["phase2_claim_expires_at"])
                if payload.get("phase2_claim_expires_at") is not None
                else None
            ),
            pending_technical_scan_id=payload.get("pending_technical_scan_id"),
        )

    def append_note(self, note: str) -> None:
        self.notes = [*self.notes, note][-_NOTES_CAP:]


class ResearchRunStore:
    """Durable orchestration ledger. PostgreSQL is source of truth.

    Unit tests may call ``clear_for_tests()`` to enable an isolated in-memory
    backend. Production never enables that path.
    """

    def __init__(self, repository: _ResearchRunRepository | None = None) -> None:
        self._repository = repository
        self._lock = Lock()
        self._test_memory: dict[str, ResearchRun] | None = None
        # Injectable job lookup for unit tests (defaults to first_pass_job_service.get_job).
        self._first_pass_job_lookup: (
            Callable[[str], dict[str, Any]] | Callable[..., dict[str, Any]] | None
        ) = None

    def get(self, user_id: str) -> ResearchRun | None:
        with self._lock:
            if self._test_memory is not None:
                return self._test_memory.get(user_id)
            row = self._repo().get_research_run(user_id)
            if row is None:
                return None
            return ResearchRun.from_persist_payload(row)

    def reconcile(self, user_id: str) -> ResearchRun | None:
        """Derive phase/status from durable first-pass job + technical scan rows."""
        # Lazy-complete pending deletions before reconcile (#355).
        try:
            from app.repositories.tw_research_repository import tw_research_repository

            if tw_research_repository.is_available():
                tw_research_repository.try_complete_pending_first_pass_deletions(
                    user_id, limit=3
                )
        except Exception:  # noqa: BLE001 — reconcile must not fail on GC
            pass
        with self._lock:
            run = self._load_locked(user_id)
            if run is None:
                return None
            changed = self._reconcile_locked(run)
            if changed:
                return self._persist_locked(run)
            return run

    def begin_phase1(
        self,
        user_id: str,
        *,
        trading_day: str | None = None,
        notes: list[str] | None = None,
    ) -> ResearchRun:
        """Create or return the active run **before** the first-pass job exists.

        Idempotent: an active phase1/phase2 run is returned unchanged (HTTP 200).
        """
        now = datetime.now(UTC).isoformat()
        with self._lock:
            existing = self._load_locked(user_id)
            # Preserve OCC revision when replacing a finished/gated run so the
            # user-keyed upsert can succeed (revision=0 always conflicts).
            carry_revision = 0
            if existing is not None:
                changed = self._reconcile_locked(existing)
                if changed:
                    existing = self._persist_locked(existing)
                if self._is_active_nonterminal(existing):
                    return existing
                carry_revision = int(existing.revision or 0)
            run = ResearchRun(
                research_run_id=f"rr_{uuid4().hex[:20]}",
                user_id=user_id,
                phase="phase1_first_pass",
                status="queued",
                trading_day=trading_day,
                first_pass_job_id=None,
                gates={
                    "candidateSelection": "pending",
                    "reportDecision": "blocked_until_phase2",
                    "notionPublication": "external_only_never_auto",
                },
                dimensions={
                    "fundamentals": "queued",
                    "monthlyTechnical": "not_started",
                    "dailyTechnical": "not_started",
                    "chipEnrichment": "not_started",
                    "snapshot": "not_started",
                    "externalPublication": "not_started",
                },
                notes=list(notes or [])
                + [
                    "Manual Phase-1 start. Stops for analyst candidate selection.",
                    "Does not bypass gates or publish Notion.",
                    "CronJob remains suspend:true.",
                ],
                created_at=now,
                updated_at=now,
                revision=carry_revision,
            )
            return self._persist_locked(run)

    def attach_first_pass_job(
        self,
        user_id: str,
        *,
        first_pass_job_id: str,
        notes: list[str] | None = None,
    ) -> ResearchRun:
        with self._lock:
            run = self._require_locked(user_id)
            if run.first_pass_job_id and run.first_pass_job_id != first_pass_job_id:
                # Idempotent start already returned an active run with a job.
                return run
            run.first_pass_job_id = first_pass_job_id
            run.status = "running"
            run.phase = "phase1_first_pass"
            available, reason = first_pass_drain_availability(user_id)
            run.schedule_enabled = bool(available)
            run.dimensions["fundamentals"] = "in_progress"
            for note in notes or []:
                run.append_note(note)
            if available:
                run.append_note(
                    _FIRST_PASS_DRAIN_AUTHORIZED_NOTE
                )
            else:
                run.append_note(str(reason))
            run.updated_at = datetime.now(UTC).isoformat()
            return self._persist_locked(run)

    def adopt_standalone_first_pass_job(
        self,
        user_id: str,
        *,
        job_id: str,
        confirm_universe_digest: str,
        job_loader: Any | None = None,
    ) -> ResearchRun:
        """Explicitly adopt an eligible standalone first-pass job (#359).

        Production path: one locked PostgreSQL transaction in the repository.
        Test-memory path: same eligibility rules under the process lock.
        """
        from app.repositories.tw_research_repository import tw_research_repository

        digest = str(confirm_universe_digest or "").strip()
        if not digest:
            raise ResearchRunConflict(
                "first_pass_job_universe_digest_mismatch",
                reason="first_pass_job_universe_digest_mismatch",
            )

        if self._test_memory is None and tw_research_repository.is_available():
            return self._adopt_via_repository(
                tw_research_repository, user_id, job_id=job_id, digest=digest
            )

        # In-memory unit-test path (mirrors repository eligibility).
        loader = job_loader
        if loader is None:
            raise ResearchRunStoreUnavailable("first_pass_job_store_unavailable")
        job = loader(job_id, user_id=user_id)
        if job is None:
            raise KeyError("first_pass_job_not_found")
        with self._lock:
            existing = self._load_locked(user_id)
            if existing is not None and str(existing.first_pass_job_id or "") == str(
                job_id
            ):
                return existing
            _check_standalone_job_adoptable(job, digest=digest)
            if existing is not None:
                _check_existing_run_replaceable(existing, job_id=job_id)
            # Create/replace under the same lock (test memory).
            now = datetime.now(UTC).isoformat()
            carry = int(existing.revision or 0) if existing is not None else 0
            available, reason = first_pass_drain_availability(user_id)
            run = ResearchRun(
                research_run_id=f"rr_{uuid4().hex[:20]}",
                user_id=user_id,
                phase="phase1_first_pass",
                status="running",
                first_pass_job_id=str(job_id),
                schedule_enabled=bool(available),
                gates={
                    "candidateSelection": "pending",
                    "reportDecision": "blocked_until_phase2",
                    "notionPublication": "external_only_never_auto",
                },
                dimensions={
                    "fundamentals": "in_progress",
                    "monthlyTechnical": "not_started",
                    "dailyTechnical": "not_started",
                    "chipEnrichment": "not_started",
                    "snapshot": "not_started",
                    "externalPublication": "not_started",
                },
                notes=[
                    f"Adopted standalone first-pass job {job_id}.",
                    "Preserved existing per-symbol evidence; remaining symbols stay pending.",
                    (
                        _FIRST_PASS_DRAIN_AUTHORIZED_NOTE
                        if available
                        else str(reason)
                    ),
                ],
                created_at=now,
                updated_at=now,
                revision=carry,
            )
            return self._persist_locked(run)

    @staticmethod
    def _adopt_via_repository(
        repository: Any, user_id: str, *, job_id: str, digest: str
    ) -> ResearchRun:
        try:
            from sqlalchemy.exc import OperationalError

            result = repository.adopt_first_pass_job_into_run(
                user_id,
                job_id=str(job_id),
                expected_universe_digest=digest,
            )
        except ResearchRunConflict:
            raise
        except KeyError:
            raise
        except OperationalError:
            # Deadlock / lock_not_available → route maps to 409 retry.
            raise
        except Exception as exc:  # noqa: BLE001
            raise ResearchRunStoreUnavailable(
                "first_pass_job_store_unavailable"
            ) from exc
        return ResearchRun.from_persist_payload(result["run"])

    def set_first_pass_drain_enabled(
        self,
        user_id: str,
        *,
        enabled: bool,
        notes: list[str] | None = None,
    ) -> ResearchRun:
        """Pause/resume durable First-Pass / Phase-2 drain for the active run (#349/#361).

        ``enabled=false`` clears Phase-1 ``schedule_enabled`` and Phase-2
        ``dimensions.phase2Drain.enabled``. ``enabled=true`` re-arms whichever
        phase is current (fail-closed availability / attach checks as #366).
        Never enables the technical-scan CronJob or Notion publishing.
        """
        with self._lock:
            run = self._require_locked(user_id)
            if not enabled:
                self._pause_drain_locked(run)
            else:
                self._enable_drain_locked(run, user_id)
            for note in notes or []:
                run.append_note(note)
            run.updated_at = datetime.now(UTC).isoformat()
            return self._persist_locked(run)

    @staticmethod
    def _pause_drain_locked(run: ResearchRun) -> None:
        run.schedule_enabled = False
        phase2 = dict(run.dimensions.get("phase2Drain") or {})
        phase2["enabled"] = False
        run.dimensions["phase2Drain"] = phase2
        run.append_note("First-pass and Phase-2 drain paused by operator.")

    @staticmethod
    def _phase2_drain_rearmable(run: ResearchRun) -> bool:
        return bool(
            run.phase == "phase2_technical"
            and run.technical_scan_id
            and str((run.gates or {}).get("candidateSelection") or "") == "approved"
            and str(run.status or "") not in {"failed", "budget_exhausted", "cancelled"}
        )

    def _enable_drain_locked(self, run: ResearchRun, user_id: str) -> None:
        available, reason = first_pass_drain_availability(user_id)
        if not available:
            raise ResearchRunConflict(
                str(reason),
                reason=str(reason),
            )
        if run.phase == "phase1_first_pass":
            block = self._rearm_block_reason_locked(run)
            if block is not None:
                raise ResearchRunConflict(block, reason=block)
            run.schedule_enabled = True
            run.append_note("First-pass drain enabled.")
            from app.services.tw_research.drain_pacing import clear_auto_pause_flags

            clear_auto_pause_flags(run)
        elif self._phase2_drain_rearmable(run):
            phase2 = dict(run.dimensions.get("phase2Drain") or {})
            phase2["enabled"] = True
            run.dimensions["phase2Drain"] = phase2
            run.append_note("Phase-2 drain enabled.")
            from app.services.tw_research.drain_pacing import clear_auto_pause_flags

            clear_auto_pause_flags(run)
        else:
            # Fail closed when neither Phase-1 nor Phase-2 can re-arm.
            block = self._rearm_block_reason_locked(run)
            raise ResearchRunConflict(
                block or "drain_resume_requires_active_phase1_or_phase2",
                reason=block or "drain_resume_requires_active_phase1_or_phase2",
            )

    def set_first_pass_job_lookup_for_tests(
        self,
        lookup: Callable[..., dict[str, Any]] | None,
    ) -> None:
        """Inject job lookup for unit tests (must accept job_id, user_id=...)."""
        self._first_pass_job_lookup = lookup

    def maybe_rearm_first_pass_drain_on_start(self, user_id: str) -> ResearchRun:
        """Idempotent Start/Resume re-arm when the executor becomes available (#366).

        For an eligible Phase-1 run that already owns an authoritative First-Pass
        Job with ``schedule_enabled=false``, re-check drain availability and arm
        the same run/job. Never creates duplicate runs/jobs or adopts standalone
        historical jobs. If the executor is still unavailable, leaves scheduling
        disabled and returns the run unchanged (truthful execution status is
        derived by the caller).

        Concurrent Start: on OCC conflict, reload once; if already armed (or no
        longer eligible), return the authoritative row. Retry re-arm once, then
        surface the conflict.
        """
        with self._lock:
            run = self._require_locked(user_id)
            changed = self._reconcile_locked(run)
            if changed:
                run = self._persist_locked(run)
            try:
                return self._maybe_rearm_first_pass_drain_locked(run)
            except ResearchRunConflict:
                run = self._require_locked(user_id)
                if bool(run.schedule_enabled):
                    return run
                available, _reason = first_pass_drain_availability(user_id)
                if not available or self._rearm_block_reason_locked(run) is not None:
                    return run
                try:
                    return self._maybe_rearm_first_pass_drain_locked(run)
                except ResearchRunConflict:
                    run = self._require_locked(user_id)
                    if bool(run.schedule_enabled):
                        return run
                    raise

    def _rearm_block_reason_locked(self, run: ResearchRun) -> str | None:
        if run.phase != "phase1_first_pass":
            return f"first_pass_drain_resume_requires_phase1:{run.phase}"
        if not run.first_pass_job_id:
            return "first_pass_drain_resume_requires_attached_job"
        if str(run.status or "") in {"failed", "budget_exhausted", "cancelled"}:
            return f"first_pass_drain_resume_blocked_status:{run.status}"
        return self._job_rearm_block_reason(
            user_id=run.user_id, job_id=str(run.first_pass_job_id)
        )

    def _lookup_job_for_rearm(self, *, user_id: str, job_id: str) -> dict[str, Any]:
        if self._first_pass_job_lookup is not None:
            return self._first_pass_job_lookup(job_id, user_id=user_id)
        from app.services.tw_research.first_pass_job import first_pass_job_service

        return first_pass_job_service.get_job(job_id, user_id=user_id)

    def _job_rearm_block_reason(self, *, user_id: str, job_id: str) -> str | None:
        """Refuse re-arm for ineligible/missing/foreign/deleting jobs (fail closed)."""
        from app.services.tw_research.first_pass_job import FirstPassJobError

        try:
            job = self._lookup_job_for_rearm(user_id=user_id, job_id=job_id)
        except KeyError:
            return "first_pass_job_not_found_for_rearm"
        except FirstPassJobError:
            logger.warning(
                "first_pass_job_store_unavailable_for_rearm job_id=%s", job_id
            )
            return "first_pass_job_store_unavailable_for_rearm"
        except Exception:  # noqa: BLE001 — fail closed on any lookup failure
            logger.exception(
                "first_pass_job_store_unavailable_for_rearm job_id=%s", job_id
            )
            return "first_pass_job_store_unavailable_for_rearm"

        job_owner = str(job.get("user_id") or job.get("userId") or "")
        if job_owner and job_owner != str(user_id):
            return "first_pass_job_not_found_for_rearm"
        if job.get("archived_at") or job.get("archivedAt"):
            return "first_pass_job_archived"
        deletion_state = str(
            job.get("deletion_state") or job.get("deletionState") or ""
        ).strip()
        if deletion_state:
            return "first_pass_job_deletion_in_progress"
        return _ineligible_rearm_job_status_reason(str(job.get("status") or ""))

    def _maybe_rearm_first_pass_drain_locked(self, run: ResearchRun) -> ResearchRun:
        if bool(run.schedule_enabled):
            return run
        available, _reason = first_pass_drain_availability(run.user_id)
        if not available:
            return run
        block = self._rearm_block_reason_locked(run)
        if block is not None:
            return run
        run.schedule_enabled = True
        run.append_note(
            "First-pass drain re-armed on Start after executor became available."
        )
        from app.services.tw_research.drain_pacing import clear_auto_pause_flags

        clear_auto_pause_flags(run)
        run.updated_at = datetime.now(UTC).isoformat()
        return self._persist_locked(run)

    def stop_active_research(self, user_id: str) -> ResearchRun:
        """Stop the current run. Phase 2 cancels the attached technical scan."""
        run = self.reconcile(user_id)
        if run is None:
            raise KeyError("research_run_not_found")
        if not self._is_active_nonterminal(run):
            raise ResearchRunConflict(
                "research_stop_requires_active_run",
                reason="research_stop_requires_active_run",
            )
        if run.phase == "phase2_technical" and run.technical_scan_id:
            from app.services.tw_research.scan import tw_research_scan_service

            tw_research_scan_service.cancel_scan(
                str(run.technical_scan_id), user_id=user_id
            )
            with self._lock:
                locked = self._require_locked(user_id)
                self._pause_drain_locked(locked)
                locked.phase = "phase2_technical"
                locked.status = "cancelled"
                locked.append_note("research_stopped_by_user")
                locked.updated_at = datetime.now(UTC).isoformat()
                persisted = self._persist_locked(locked)
            stopped = self.reconcile(user_id)
            return stopped or persisted
        if not run.first_pass_job_id:
            raise ResearchRunConflict(
                "research_stop_requires_active_run",
                reason="research_stop_requires_active_run",
            )
        from app.services.tw_research.first_pass_job import first_pass_job_service

        first_pass_job_service.cancel_job(str(run.first_pass_job_id), user_id=user_id)
        stopped = self.reconcile(user_id)
        if stopped is None:
            raise KeyError("research_run_not_found")
        return stopped

    def record_first_pass_drain_tick(
        self,
        user_id: str,
        *,
        last_tick_at: str,
        last_outcome: str,
        provider_batch_summary: dict[str, Any] | None = None,
    ) -> ResearchRun | None:
        """Best-effort tick telemetry on the research run (#349/#362)."""
        with self._lock:
            run = self._load_locked(user_id)
            if run is None:
                return None
            meta = dict(run.dimensions.get("firstPassDrain") or {})
            meta["lastTickAt"] = last_tick_at
            meta["lastOutcome"] = last_outcome
            if isinstance(provider_batch_summary, dict):
                # One bounded batch summary on the run (not duplicated per symbol).
                meta["providerBatchSummary"] = dict(provider_batch_summary)
            run.dimensions["firstPassDrain"] = meta
            run.updated_at = datetime.now(UTC).isoformat()
            return self._persist_locked(run)

    def update_first_pass_drain_meta(
        self,
        user_id: str,
        updates: dict[str, Any],
    ) -> ResearchRun | None:
        """Merge bounded drain telemetry keys onto the research run (#430)."""
        with self._lock:
            run = self._load_locked(user_id)
            if run is None:
                return None
            meta = dict(run.dimensions.get("firstPassDrain") or {})
            meta.update(dict(updates))
            run.dimensions["firstPassDrain"] = meta
            run.updated_at = datetime.now(UTC).isoformat()
            return self._persist_locked(run)

    @staticmethod
    def _prune_phase2_day_map(by_day: dict[str, Any], *, keep: int = 7) -> dict[str, Any]:
        """Keep the most recent ``keep`` ISO-date keys (lexicographic)."""
        if len(by_day) <= keep:
            return dict(by_day)
        keys = sorted(str(k) for k in by_day.keys())
        drop = set(keys[:-keep])
        return {k: v for k, v in by_day.items() if str(k) not in drop}

    def ensure_phase2_window_baseline(
        self,
        user_id: str,
        *,
        calendar_day: str,
        budget_windows_opened: int,
    ) -> ResearchRun | None:
        """Record scan ``budget_windows_opened`` at first resume of an Asia/Taipei day.

        Subsequent same-day resumes reuse the stored baseline so
        ``windows_today = budget_windows_opened − baseline``.
        """
        day = str(calendar_day or "").strip() or "_unknown"
        with self._lock:
            run = self._load_locked(user_id)
            if run is None:
                return None
            meta = dict(run.dimensions.get("phase2Drain") or {})
            baselines = dict(meta.get("windowBaselineByDay") or {})
            if day in baselines:
                return run
            try:
                baselines[day] = int(budget_windows_opened)
            except (TypeError, ValueError):
                baselines[day] = 0
            meta["windowBaselineByDay"] = self._prune_phase2_day_map(baselines)
            run.dimensions["phase2Drain"] = meta
            run.updated_at = datetime.now(UTC).isoformat()
            return self._persist_locked(run)

    def record_phase2_drain_tick(
        self,
        user_id: str,
        *,
        last_tick_at: str,
        last_outcome: str,
        calendar_day: str | None = None,
        trading_day: str | None = None,
        windows_opened_delta: int = 0,
        coverage: dict[str, Any] | None = None,
    ) -> ResearchRun | None:
        """Best-effort Phase-2 drain telemetry (#361).

        ``windowsByTradingDay`` is keyed by the CURRENT Asia/Taipei calendar day
        (``calendar_day``), not the scan/run trading day. Pruned to the last 7
        day keys on write.
        """
        with self._lock:
            run = self._load_locked(user_id)
            if run is None:
                return None
            meta = dict(run.dimensions.get("phase2Drain") or {})
            meta["lastTickAt"] = last_tick_at
            meta["lastOutcome"] = last_outcome
            if windows_opened_delta:
                day = (
                    str(calendar_day or trading_day or "").strip()
                    or "_unknown"
                )
                by_day = dict(meta.get("windowsByTradingDay") or {})
                try:
                    prior = int(by_day.get(day) or 0)
                except (TypeError, ValueError):
                    prior = 0
                by_day[day] = prior + int(windows_opened_delta)
                meta["windowsByTradingDay"] = self._prune_phase2_day_map(by_day)
                try:
                    total = int(meta.get("windowsOpened") or 0)
                except (TypeError, ValueError):
                    total = 0
                meta["windowsOpened"] = total + int(windows_opened_delta)
            if isinstance(coverage, dict):
                meta["coverage"] = dict(coverage)
            run.dimensions["phase2Drain"] = meta
            run.updated_at = datetime.now(UTC).isoformat()
            return self._persist_locked(run)

    def validate_candidate_attach(
        self,
        user_id: str,
        *,
        first_pass_snapshot_id: str | None = None,
    ) -> ResearchRun:
        """Preflight attach gates without mutating the run (fail before persist)."""
        with self._lock:
            run = self._require_locked(user_id)
            self._reconcile_locked(run)
            self._assert_candidate_attach_allowed(
                run, first_pass_snapshot_id=first_pass_snapshot_id
            )
            return run

    def _assert_candidate_attach_allowed(
        self,
        run: ResearchRun,
        *,
        first_pass_snapshot_id: str | None = None,
    ) -> None:
        if run.phase != "awaiting_analyst_candidate_selection":
            raise ResearchRunGateError(
                "candidate_attach_requires_awaiting_analyst_candidate_selection"
            )
        if (
            first_pass_snapshot_id
            and run.first_pass_snapshot_id
            and str(first_pass_snapshot_id) != str(run.first_pass_snapshot_id)
        ):
            raise ResearchRunGateError("candidate_set_first_pass_snapshot_mismatch")

    def attach_candidate_set(
        self,
        user_id: str,
        *,
        candidate_set_id: str,
        candidate_set_version: int,
        first_pass_snapshot_id: str | None = None,
    ) -> ResearchRun:
        with self._lock:
            run = self._require_locked(user_id)
            self._reconcile_locked(run)
            self._assert_candidate_attach_allowed(
                run, first_pass_snapshot_id=first_pass_snapshot_id
            )
            run.candidate_set_id = candidate_set_id
            run.candidate_set_version = candidate_set_version
            run.gates["candidateSelection"] = "approved"
            run.append_note(
                f"Candidate set {candidate_set_id} v{candidate_set_version} approved; "
                "Phase-2 technical may start manually."
            )
            run.updated_at = datetime.now(UTC).isoformat()
            return self._persist_locked(run)

    def claim_first_pass_job_slot(
        self,
        user_id: str,
        *,
        claim_token: str,
        lease_seconds: int = RESEARCH_RUN_JOB_CLAIM_LEASE_SECONDS,
    ) -> dict[str, Any]:
        """DB-backed claim for creating the authoritative first-pass job."""
        if self._test_memory is not None:
            with self._lock:
                return self._claim_job_slot_memory(
                    user_id, claim_token=claim_token, lease_seconds=lease_seconds
                )
        try:
            return self._repo().claim_research_run_job_slot(
                user_id, claim_token=claim_token, lease_seconds=lease_seconds
            )
        except AttributeError as exc:
            raise ResearchRunStoreUnavailable(
                "research_run_job_claim_unsupported"
            ) from exc

    def record_pending_first_pass_job(
        self,
        user_id: str,
        *,
        claim_token: str,
        job_id: str,
    ) -> dict[str, Any]:
        if self._test_memory is not None:
            with self._lock:
                run = self._require_locked(user_id)
                if run.first_pass_job_id:
                    return {
                        "outcome": "already_attached",
                        "run": run.as_persist_payload(),
                        "first_pass_job_id": run.first_pass_job_id,
                        "orphan_job_id": job_id
                        if run.first_pass_job_id != job_id
                        else None,
                    }
                if run.job_claim_token != claim_token:
                    return {
                        "outcome": "claim_lost",
                        "run": run.as_persist_payload(),
                        "orphan_job_id": _orphan_job_id_if_not_pending(
                            job_id,
                            pending_job_id=run.pending_first_pass_job_id,
                            attached_job_id=run.first_pass_job_id,
                        ),
                    }
                run.pending_first_pass_job_id = job_id
                run.updated_at = datetime.now(UTC).isoformat()
                saved = self._persist_locked(run)
                return {
                    "outcome": "recorded",
                    "run": saved.as_persist_payload(),
                    "pending_first_pass_job_id": job_id,
                }
        return self._repo().record_pending_first_pass_job(
            user_id, claim_token=claim_token, job_id=job_id
        )

    def attach_first_pass_job_under_claim(
        self,
        user_id: str,
        *,
        claim_token: str,
        job_id: str,
        notes: list[str] | None = None,
    ) -> dict[str, Any]:
        if self._test_memory is not None:
            with self._lock:
                run = self._require_locked(user_id)
                if run.first_pass_job_id:
                    return {
                        "outcome": "already_attached",
                        "run": run.as_persist_payload(),
                        "first_pass_job_id": run.first_pass_job_id,
                        "orphan_job_id": job_id
                        if run.first_pass_job_id != job_id
                        else None,
                    }
                if run.job_claim_token != claim_token:
                    return {
                        "outcome": "claim_lost",
                        "run": run.as_persist_payload(),
                        "orphan_job_id": _orphan_job_id_if_not_pending(
                            job_id,
                            pending_job_id=run.pending_first_pass_job_id,
                            attached_job_id=run.first_pass_job_id,
                        ),
                    }
                run.first_pass_job_id = job_id
                run.pending_first_pass_job_id = None
                run.job_claim_token = None
                run.job_claim_expires_at = None
                run.status = "running"
                run.phase = "phase1_first_pass"
                # Arm drain only when globally enabled and user is the drain owner.
                available, reason = first_pass_drain_availability(user_id)
                run.schedule_enabled = bool(available)
                run.dimensions["fundamentals"] = "in_progress"
                for note in notes or []:
                    run.append_note(note)
                if available:
                    run.append_note(
                        _FIRST_PASS_DRAIN_AUTHORIZED_NOTE
                    )
                else:
                    run.append_note(str(reason))
                run.updated_at = datetime.now(UTC).isoformat()
                saved = self._persist_locked(run)
                return {
                    "outcome": "attached",
                    "run": saved.as_persist_payload(),
                    "first_pass_job_id": job_id,
                }
        return self._repo().attach_first_pass_job_atomic(
            user_id, claim_token=claim_token, job_id=job_id, notes=notes
        )

    def mark_orphaned_first_pass_job(
        self,
        job_id: str,
        *,
        user_id: str,
        authoritative_job_id: str | None,
        reason: str,
    ) -> None:
        if self._test_memory is not None:
            # Unit-test path: annotate via optional repository hook.
            repo = self._repository
            marker = getattr(repo, "mark_first_pass_job_orphaned", None) if repo else None
            if callable(marker):
                marker(
                    job_id,
                    user_id=user_id,
                    authoritative_job_id=authoritative_job_id,
                    reason=reason,
                )
            return
        self._repo().mark_first_pass_job_orphaned(
            job_id,
            user_id=user_id,
            authoritative_job_id=authoritative_job_id,
            reason=reason,
        )

    def claim_phase2_scan_slot(
        self,
        user_id: str,
        *,
        claim_token: str,
        lease_seconds: int = RESEARCH_RUN_PHASE2_CLAIM_LEASE_SECONDS,
    ) -> dict[str, Any]:
        if self._test_memory is not None:
            with self._lock:
                return self._claim_phase2_slot_memory(
                    user_id, claim_token=claim_token, lease_seconds=lease_seconds
                )
        return self._repo().claim_research_run_phase2_slot(
            user_id, claim_token=claim_token, lease_seconds=lease_seconds
        )

    def record_pending_technical_scan(
        self,
        user_id: str,
        *,
        claim_token: str,
        scan_id: str,
    ) -> dict[str, Any]:
        if self._test_memory is not None:
            with self._lock:
                run = self._require_locked(user_id)
                if run.technical_scan_id:
                    return {
                        "outcome": "already_attached",
                        "run": run.as_persist_payload(),
                        "technical_scan_id": run.technical_scan_id,
                    }
                if run.phase2_claim_token != claim_token:
                    return {"outcome": "claim_lost", "run": run.as_persist_payload()}
                run.pending_technical_scan_id = scan_id
                run.updated_at = datetime.now(UTC).isoformat()
                saved = self._persist_locked(run)
                return {
                    "outcome": "recorded",
                    "run": saved.as_persist_payload(),
                    "pending_technical_scan_id": scan_id,
                }
        return self._repo().record_pending_technical_scan(
            user_id, claim_token=claim_token, scan_id=scan_id
        )

    def attach_technical_scan_under_claim(
        self,
        user_id: str,
        *,
        claim_token: str,
        scan_id: str,
        notes: list[str] | None = None,
    ) -> dict[str, Any]:
        if self._test_memory is not None:
            with self._lock:
                run = self._require_locked(user_id)
                if run.technical_scan_id:
                    return {
                        "outcome": "already_attached",
                        "run": run.as_persist_payload(),
                        "technical_scan_id": run.technical_scan_id,
                    }
                if run.phase2_claim_token != claim_token:
                    return {"outcome": "claim_lost", "run": run.as_persist_payload()}
                if run.gates.get("candidateSelection") != "approved":
                    return {
                        "outcome": "gate_not_approved",
                        "run": run.as_persist_payload(),
                    }
                run.technical_scan_id = scan_id
                run.pending_technical_scan_id = None
                run.phase2_claim_token = None
                run.phase2_claim_expires_at = None
                run.phase = "phase2_technical"
                run.status = "running"
                run.dimensions["monthlyTechnical"] = "in_progress"
                run.dimensions["dailyTechnical"] = "pending_monthly_gate"
                phase2 = dict(run.dimensions.get("phase2Drain") or {})
                phase2["enabled"] = True
                run.dimensions["phase2Drain"] = phase2
                for note in list(notes or []) + [
                    "Phase-2 monthly-first technical started from approved candidates only.",
                    "Stops for analyst report decision; no Notion write.",
                    "Phase-2 drain armed for the First-Pass CronJob path.",
                ]:
                    run.append_note(note)
                run.updated_at = datetime.now(UTC).isoformat()
                saved = self._persist_locked(run)
                return {
                    "outcome": "attached",
                    "run": saved.as_persist_payload(),
                    "technical_scan_id": scan_id,
                }
        return self._repo().attach_technical_scan_atomic(
            user_id, claim_token=claim_token, scan_id=scan_id, notes=notes
        )

    def clear_for_tests(self) -> None:
        """Enable isolated in-memory backend for unit tests (never for production)."""
        with self._lock:
            self._test_memory = {}
            self._first_pass_job_lookup = None

    def disable_test_memory(self) -> None:
        with self._lock:
            self._test_memory = None
            self._first_pass_job_lookup = None

    def uses_durable_backend(self) -> bool:
        """False only when unit tests enable the in-memory ledger."""
        with self._lock:
            return self._test_memory is None

    def _repo(self) -> _ResearchRunRepository:
        if self._repository is not None:
            repo = self._repository
        else:
            from app.repositories.tw_research_repository import tw_research_repository

            repo = tw_research_repository
        if not repo.is_available():
            raise ResearchRunStoreUnavailable("research_run_store_unavailable")
        return repo

    def _load_locked(self, user_id: str) -> ResearchRun | None:
        if self._test_memory is not None:
            return self._test_memory.get(user_id)
        row = self._repo().get_research_run(user_id)
        if row is None:
            return None
        return ResearchRun.from_persist_payload(row)

    def _require_locked(self, user_id: str) -> ResearchRun:
        run = self._load_locked(user_id)
        if run is None:
            raise KeyError("research_run_not_found")
        return run

    def _persist_locked(self, run: ResearchRun) -> ResearchRun:
        run.notes = list(run.notes)[-_NOTES_CAP:]
        if self._test_memory is not None:
            # In-memory OCC: reject stale revision writes from another store view.
            current = self._test_memory.get(run.user_id)
            if current is not None and current.research_run_id == run.research_run_id:
                if int(current.revision) != int(run.revision):
                    raise ResearchRunConflict()
            run.revision = int(run.revision) + 1
            self._test_memory[run.user_id] = run
            return run
        saved = self._repo().upsert_research_run(run.as_persist_payload())
        return ResearchRun.from_persist_payload(saved)

    def _is_active_nonterminal(self, run: ResearchRun) -> bool:
        if run.phase not in _ACTIVE_PHASES:
            return False
        if run.status in {
            "failed",
            "budget_exhausted",
            "cancelled",
            "evidence_ready",
            "gated",
        }:
            # gated with active phase shouldn't happen after reconcile, but treat as terminal-ish
            if run.phase in _TERMINAL_OR_GATED_PHASES:
                return False
            if run.status in {"failed", "budget_exhausted", "cancelled"}:
                return False
        if run.phase == "phase1_first_pass":
            return run.status in {
                "queued",
                "running",
                WAITING_FOR_NEXT_WINDOW,
            } or (run.first_pass_job_id is not None and run.status not in _JOB_TERMINAL)
        if run.phase == "phase2_technical":
            return run.status in {
                "queued",
                "running",
                WAITING_FOR_NEXT_WINDOW,
            } or (
                run.technical_scan_id is not None
                and run.status not in _SCAN_TERMINAL | {"gated", "evidence_ready"}
            )
        return False

    def _reconcile_locked(self, run: ResearchRun) -> bool:
        before = (
            run.phase,
            run.status,
            run.first_pass_snapshot_id,
            run.technical_scan_id,
            tuple(run.notes[-3:]),
            run.candidate_set_id,
            run.candidate_set_version,
        )
        prior_gates = dict(run.gates or {})
        prior_progress = dict(run.dimensions.get("firstPassProgress") or {})
        # Prefer phase2 when a technical scan is attached.
        if run.technical_scan_id:
            self._reconcile_from_scan_locked(run)
        elif run.first_pass_job_id:
            self._reconcile_from_job_locked(run)
        after = (
            run.phase,
            run.status,
            run.first_pass_snapshot_id,
            run.technical_scan_id,
            tuple(run.notes[-3:]),
            run.candidate_set_id,
            run.candidate_set_version,
        )
        after_progress = dict(run.dimensions.get("firstPassProgress") or {})
        # Persist when counts/errors move even if phase/status stay ``running``
        # (#362 Post-D1 stale firstPassProgress).
        progress_changed = prior_progress != after_progress
        # The response must match the stored gate (#411).
        gates_changed = prior_gates != dict(run.gates or {})
        if before != after or progress_changed or gates_changed:
            run.updated_at = datetime.now(UTC).isoformat()
            return True
        return False

    def _reconcile_from_job_locked(self, run: ResearchRun) -> None:
        job = self._load_first_pass_job(run.user_id, run.first_pass_job_id)
        if job is None:
            return
        status = str(job.get("status") or job.get("job_status") or "")
        snapshot_id = (
            job.get("active_snapshot_id")
            or job.get("activeSnapshotId")
            or job.get("first_pass_snapshot_id")
        )
        last_error, last_error_class, next_retry_at = _job_error_fields(job)
        prior_progress = dict(run.dimensions.get("firstPassProgress") or {})
        prior_last_error = prior_progress.get("lastError")
        processed, ok_count, partial_count, failed_count = (
            self._first_pass_progress_counts(run.first_pass_job_id, job)
        )
        run.dimensions["firstPassProgress"] = {
            "status": status,
            "processed": processed,
            "total": int(job.get("universe_size") or job.get("universeSize") or 0),
            "okCount": ok_count,
            "partialCount": partial_count,
            "failedCount": failed_count,
            "nextRetryAt": next_retry_at,
            "lastError": last_error,
            "lastErrorClass": last_error_class,
            "updatedAt": job.get("updated_at") or job.get("updatedAt"),
        }
        self._apply_job_status_locked(
            run,
            status,
            snapshot_id=snapshot_id,
            last_error=last_error,
            prior_last_error=prior_last_error,
        )

    def _apply_job_status_locked(
        self,
        run: ResearchRun,
        status: str,
        *,
        snapshot_id: object,
        last_error: str | None,
        prior_last_error: object,
    ) -> None:
        if status in {"running", "pending", "queued"}:
            run.phase = "phase1_first_pass"
            run.status = "running"
            run.dimensions["fundamentals"] = "in_progress"
            return
        if (
            status == "deferred"
            or map_recoverable_status(status) == WAITING_FOR_NEXT_WINDOW
        ) and status != "budget_exhausted":
            run.phase = "phase1_first_pass"
            run.status = WAITING_FOR_NEXT_WINDOW
            run.dimensions["fundamentals"] = WAITING_FOR_NEXT_WINDOW
            return
        if status == "budget_exhausted":
            run.phase = "phase1_first_pass"
            run.status = "budget_exhausted"
            run.dimensions["fundamentals"] = "budget_exhausted"
            return
        if status == "failed":
            self._apply_failed_job_locked(run, last_error, prior_last_error)
            return
        if status == "cancelled":
            run.phase = "phase1_first_pass"
            run.status = "cancelled"
            run.schedule_enabled = False
            run.dimensions["fundamentals"] = "cancelled"
            if "first_pass_job_cancelled" not in run.notes:
                run.append_note("first_pass_job_cancelled")
            return
        if status in {"completed", "partial"} and snapshot_id:
            self._apply_completed_job_snapshot_locked(run, status, str(snapshot_id))
            return
        if status in {"completed", "partial"}:
            run.phase = "phase1_first_pass"
            run.status = "running"
            run.dimensions["fundamentals"] = "in_progress"

    def _first_pass_progress_counts(
        self, job_id: str | None, job: Mapping[str, Any]
    ) -> tuple[int, int, int, int]:
        counts = self._count_first_pass_symbols(job_id)
        if counts is not None:
            # Real per-symbol counts from the durable table — job rows never
            # carry ok/partial/failed tallies (#349 C3).
            return (
                int(counts.get("total") or 0),
                int(counts.get("ok") or 0),
                int(counts.get("partial") or 0),
                int(counts.get("failed") or 0),
            )
        return (
            int(
                job.get("processed_count")
                or job.get("processedCount")
                or job.get("cursor")
                or 0
            ),
            int(job.get("ok_count") or job.get("okCount") or 0),
            int(job.get("partial_count") or job.get("partialCount") or 0),
            int(job.get("failed_count") or job.get("failedCount") or 0),
        )

    @staticmethod
    def _apply_failed_job_locked(
        run: ResearchRun, last_error: str | None, prior_last_error: object
    ) -> None:
        run.phase = "phase1_first_pass"
        run.status = "failed"
        run.dimensions["fundamentals"] = "failed"
        if last_error and last_error != prior_last_error:
            run.append_note(f"lastError:{last_error}")
        # Systemic programming_error disarms drain.
        if last_error and str(last_error).startswith(
            _SYSTEMIC_PROGRAMMING_ERROR_PREFIX
        ):
            run.schedule_enabled = False
            if "first_pass_drain_disarmed_systemic_programming_error" not in run.notes:
                run.append_note("first_pass_drain_disarmed_systemic_programming_error")

    @staticmethod
    def _apply_completed_job_snapshot_locked(
        run: ResearchRun, status: str, new_snapshot_id: str
    ) -> None:
        run.phase = "awaiting_analyst_candidate_selection"
        run.status = "gated"
        prior_snapshot_id = (
            str(run.first_pass_snapshot_id) if run.first_pass_snapshot_id else None
        )
        superseded = bool(prior_snapshot_id) and prior_snapshot_id != new_snapshot_id
        if superseded:
            note = (
                f"first_pass_snapshot_superseded:{prior_snapshot_id}->{new_snapshot_id}"
            )
            if note not in run.notes:
                run.append_note(note)
        run.first_pass_snapshot_id = new_snapshot_id
        # Stop auto-drain at the analyst candidate gate (#349).
        run.schedule_enabled = False
        run.dimensions["fundamentals"] = (
            "partial" if status == "partial" else "complete_or_partial"
        )
        # Reconcile runs on every read: re-applying the same snapshot must keep an
        # analyst decision; only a different snapshot invalidates it (#411).
        approved = run.gates.get("candidateSelection") == "approved"
        if approved and not superseded:
            return
        if approved and superseded:
            run.append_note(
                "candidate_selection_cleared_snapshot_superseded:"
                f"{run.candidate_set_id} v{run.candidate_set_version} no longer "
                f"matches first-pass snapshot {new_snapshot_id}; re-approve candidates."
            )
            run.candidate_set_id = None
            run.candidate_set_version = None
        run.gates["candidateSelection"] = "awaiting_analyst"

    def _reconcile_from_scan_locked(self, run: ResearchRun) -> None:
        scan = self._load_scan(run.user_id, run.technical_scan_id)
        if scan is None:
            return
        status = str(scan.get("status") or "")
        if status in {"queued", "running"}:
            run.phase = "phase2_technical"
            run.status = "running"
            run.dimensions["monthlyTechnical"] = "in_progress"
            return
        mapped = map_recoverable_status(status)
        # Recoverable partial pauses → waiting; hard budget stays exhausted.
        if (
            status == "deferred" or mapped == WAITING_FOR_NEXT_WINDOW
        ) and status not in {"budget_exhausted", "failed"}:
            run.phase = "phase2_technical"
            run.status = WAITING_FOR_NEXT_WINDOW
            run.dimensions["monthlyTechnical"] = WAITING_FOR_NEXT_WINDOW
            return
        if status == "budget_exhausted":
            run.phase = "phase2_technical"
            run.status = "budget_exhausted"
            run.dimensions["monthlyTechnical"] = "budget_exhausted"
            return
        if status == "failed":
            run.phase = "phase2_technical"
            run.status = "failed"
            run.dimensions["monthlyTechnical"] = "failed"
            return
        if status == "cancelled":
            run.phase = "phase2_technical"
            run.status = "cancelled"
            run.schedule_enabled = False
            run.dimensions["monthlyTechnical"] = "cancelled"
            if "technical_scan_cancelled" not in run.notes:
                run.append_note("technical_scan_cancelled")
            return
        status = self._effective_scan_status(run, scan, status)
        if status == "completed_no_results":
            block_run_without_results(run)
            return
        if status in {"completed_processing", "verified_ready"}:
            run.phase = "awaiting_analyst_report_decision"
            run.status = "evidence_ready" if status == "verified_ready" else "gated"
            run.dimensions["monthlyTechnical"] = "complete_or_partial"
            run.dimensions["dailyTechnical"] = "complete_or_not_run_by_design"
            run.gates["reportDecision"] = "awaiting_analyst"

    def _effective_scan_status(
        self, run: ResearchRun, scan: Mapping[str, Any], status: str
    ) -> str:
        if not is_published_scan(status, scan.get("quality_status")):
            return status
        from app.repositories.tw_research_repository import tw_research_repository

        repo = self._repository if self._test_memory is not None else tw_research_repository
        scan_id = str(run.technical_scan_id or "")
        try:
            analyzed = _repository_scan_has_analysis(repo, scan_id)
        except Exception as exc:
            raise ResearchRunStoreUnavailable(
                f"Failed to load symbol results for scan {scan_id}"
            ) from exc
        if analyzed:
            return status
        return "completed_no_results" if status in {
            "completed_processing",
            "verified_ready",
        } else status

    def _claim_job_slot_memory(
        self,
        user_id: str,
        *,
        claim_token: str,
        lease_seconds: int,
    ) -> dict[str, Any]:
        run = self._require_locked(user_id)
        if run.first_pass_job_id:
            return {
                "outcome": "already_attached",
                "run": run.as_persist_payload(),
                "first_pass_job_id": run.first_pass_job_id,
            }
        now = datetime.now(UTC)
        expires = None
        if run.job_claim_expires_at:
            try:
                expires = _parse_iso_utc(str(run.job_claim_expires_at))
            except ValueError:
                expires = None
        held_by_other = (
            run.job_claim_token
            and run.job_claim_token != claim_token
            and expires is not None
            and expires > now
        )
        if held_by_other:
            return {
                "outcome": "claim_held",
                "run": run.as_persist_payload(),
                "first_pass_job_id": None,
            }
        from datetime import timedelta

        run.job_claim_token = claim_token
        run.job_claim_expires_at = (now + timedelta(seconds=int(lease_seconds))).isoformat()
        if not run.pending_first_pass_job_id:
            run.pending_first_pass_job_id = f"fpj_{run.research_run_id}"
        run.updated_at = now.isoformat()
        saved = self._persist_locked(run)
        return {
            "outcome": "claimed",
            "run": saved.as_persist_payload(),
            "pending_first_pass_job_id": saved.pending_first_pass_job_id,
            "first_pass_job_id": None,
        }

    def _claim_phase2_slot_memory(
        self,
        user_id: str,
        *,
        claim_token: str,
        lease_seconds: int,
    ) -> dict[str, Any]:
        run = self._require_locked(user_id)
        if run.gates.get("candidateSelection") != "approved":
            return {"outcome": "gate_not_approved", "run": run.as_persist_payload()}
        if run.technical_scan_id:
            return {
                "outcome": "already_attached",
                "run": run.as_persist_payload(),
                "technical_scan_id": run.technical_scan_id,
            }
        now = datetime.now(UTC)
        expires = None
        if run.phase2_claim_expires_at:
            try:
                expires = _parse_iso_utc(str(run.phase2_claim_expires_at))
            except ValueError:
                expires = None
        held_by_other = (
            run.phase2_claim_token
            and run.phase2_claim_token != claim_token
            and expires is not None
            and expires > now
        )
        if held_by_other:
            return {"outcome": "claim_held", "run": run.as_persist_payload()}
        from datetime import timedelta

        run.phase2_claim_token = claim_token
        run.phase2_claim_expires_at = (
            now + timedelta(seconds=int(lease_seconds))
        ).isoformat()
        run.updated_at = now.isoformat()
        saved = self._persist_locked(run)
        return {
            "outcome": "claimed",
            "run": saved.as_persist_payload(),
            "pending_technical_scan_id": saved.pending_technical_scan_id,
        }

    def _load_first_pass_job(
        self, user_id: str, job_id: str | None
    ) -> dict[str, Any] | None:
        if not job_id:
            return None
        if self._test_memory is not None:
            # Unit tests may inject jobs via repository override.
            repo = self._repository
            getter = getattr(repo, "get_first_pass_job", None) if repo else None
            if callable(getter):
                return getter(job_id, user_id=user_id)
            return None
        from app.repositories.tw_research_repository import tw_research_repository

        return tw_research_repository.get_first_pass_job(job_id, user_id=user_id)

    def _count_first_pass_symbols(self, job_id: str | None) -> dict[str, int] | None:
        """Durable per-status symbol counts, or None when unavailable/unsupported.

        In-memory test repositories that do not implement
        ``count_first_pass_symbols`` (or that raise) fall back to job-dict keys.
        """
        if not job_id:
            return None
        if self._test_memory is not None:
            repo: Any = self._repository
        else:
            from app.repositories.tw_research_repository import tw_research_repository

            repo = tw_research_repository
        counter = getattr(repo, "count_first_pass_symbols", None) if repo else None
        if not callable(counter):
            return None
        try:
            counts = counter(job_id)
        except Exception:  # noqa: BLE001
            # Progress is best-effort; never fail reconcile on count errors.
            return None
        if not isinstance(counts, Mapping) or "total" not in counts:
            return None
        return {str(k): int(v) for k, v in counts.items()}

    def _load_scan(self, user_id: str, scan_id: str | None) -> dict[str, Any] | None:
        if not scan_id:
            return None
        if self._test_memory is not None:
            repo = self._repository
            getter = getattr(repo, "get_scan", None) if repo else None
            if callable(getter):
                row = getter(scan_id)
                if row is None:
                    return None
                if row.get("user_id") not in {None, user_id}:
                    return None
                return row
            return None
        from app.repositories.tw_research_repository import tw_research_repository

        row = tw_research_repository.get_scan(scan_id)
        if row is None:
            return None
        if row.get("user_id") not in {None, user_id}:
            return None
        return row


def _repository_scan_has_analysis(repo: Any, scan_id: str) -> bool:
    batched = getattr(repo, "scan_ids_with_analyzed_symbols", None)
    if callable(batched):
        return scan_id in batched([scan_id])
    # Lightweight repositories expose the stored symbol rows directly.
    lister = getattr(repo, "list_symbol_results", None)
    if not callable(lister):
        return False
    for row in lister(scan_id):
        payload = row.get("payload_json") or {}
        if is_verified_analyzed_evidence(
            readiness=row.get("readiness"),
            rejection_reason=payload.get("rejection_reason"),
            monthly=payload.get("monthly"),
            daily=payload.get("daily"),
        ):
            return True
    return False


def block_run_without_results(run: ResearchRun) -> None:
    """Keep a run with no analyzed stocks out of the analyst report decision."""
    run.phase = "phase2_technical"
    run.status = "gated"
    run.dimensions = {
        **run.dimensions,
        "monthlyTechnical": "completed_no_results",
        "dailyTechnical": "completed_no_results",
    }
    run.gates = {**run.gates, "reportDecision": "blocked_no_analyzed_results"}


def _last_error_from_job_notes(job: dict[str, Any], default: Any) -> Any:
    notes = list(job.get("notes") or [])
    for note in reversed(notes):
        text = str(note or "")
        if text.startswith("error:"):
            return text[len("error:") :]
        if text.startswith(_SYSTEMIC_PROGRAMMING_ERROR_PREFIX):
            return text
    return default


def _error_class_from_last_error(last_error: object) -> str:
    if str(last_error).startswith(_SYSTEMIC_PROGRAMMING_ERROR_PREFIX):
        return "programming_error"
    return str(last_error).split(":", 1)[0]


def _job_error_fields(job: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    last_error = job.get("last_error") or job.get("lastError")
    if not last_error:
        last_error = _last_error_from_job_notes(job, last_error)
    last_error_class = job.get("last_error_class") or job.get("lastErrorClass")
    next_retry_at = job.get("next_retry_at") or job.get("nextRetryAt")
    if not last_error_class and last_error:
        last_error_class = _error_class_from_last_error(last_error)
    return (
        str(last_error) if last_error else None,
        str(last_error_class) if last_error_class else None,
        next_retry_at if next_retry_at else None,
    )


research_run_store = ResearchRunStore()
