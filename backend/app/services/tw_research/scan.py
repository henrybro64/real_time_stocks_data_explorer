"""Bounded configurable Taiwan research batch scan (#312/#318/#320/#336).

Legacy / technical-first (``CALCULATION_VERSION``):
  Stage A: daily MACD/KD; Stage B: monthly MACD/KD for day-pass symbols only.

Candidate-derived monthly-first (``CALCULATION_VERSION_MONTHLY_FIRST``, #336):
  Stage A: monthly MACD/KD for every approved candidate; Stage B: daily MACD/KD
  only when the monthly stage passes (``MONTHLY_FIRST_DAILY_CONTINUATION_POLICY``).
  Monthly evidence is retained when daily is deferred or fails.

Checkpoint contract key:
  (trading_day, universe_version, calculation_version, symbol, scan_id)

Checkpoints and scan ledgers are persisted to PostgreSQL when DATABASE_URL is
configured (#318). Durable reads load committed rows and do not serve the
process-local cache. The cache is only the persist=False path.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, time as dt_time, timezone
from inspect import Parameter, signature
from threading import Event, Lock, Thread
from typing import Any, Literal, Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.models.quote import CandleRecord
from app.models.stock import StockRecord
from app.services.daily_price_history_service import (
    HistoryFetchStats,
    HistoryProvenance,
    daily_price_history_service,
)
from app.services.moving_average import completed_daily_candles
from app.services.quote_service import quote_service
from app.services.tw_research.constants import (
    CALCULATION_VERSION,
    CALCULATION_VERSION_MONTHLY_FIRST,
    DEFAULT_BUDGET_WINDOW_MONTH_FETCHES,
    DEFAULT_ENRICHMENT_WINDOW_SIZE,
    DEFAULT_MAX_ENRICHMENTS_PER_RUN,
    DEFAULT_MAX_IN_FLIGHT_SCAN_BATCHES,
    DEFAULT_MAX_UPSTREAM_MONTH_FETCHES,
    MIN_MONTHLY_BARS_FOR_MACD_KD,
    default_month_fetch_budget,
    DEFAULT_RUN_TIMEOUT_SECONDS,
    DEFAULT_TARGET_COUNT,
    ENRICH_BATCH_SIZE,
    HISTORY_BUDGET_EXHAUSTED_REASON,
    HISTORY_FLIGHT_LEASE_SECONDS,
    HISTORY_FLIGHT_MAX_CONSECUTIVE_RENEW_FAILURES,
    HISTORY_FLIGHT_POLL_INITIAL_SECONDS,
    HISTORY_FLIGHT_POLL_MAX_SECONDS,
    HISTORY_FLIGHT_RENEW_INTERVAL_SECONDS,
    HISTORY_FLIGHT_WAIT_MAX_SECONDS,
    MAX_ENRICHMENTS_PER_SCAN_CAP,
    MAX_UPSTREAM_MONTH_FETCHES_CAP,
    MONTHLY_FIRST_DAILY_CONTINUATION_POLICY,
    PREFERRED_DAILY_HISTORY_LIMIT,
    PRICE_BASIS,
    SCAN_BATCH_SIZE,
    STAGE_ORDER_DAILY_FIRST,
    STAGE_ORDER_MONTHLY_FIRST,
    TECHNICAL_STAGE_DAILY_FAIL,
    TECHNICAL_STAGE_DAILY_NOT_RUN,
    TECHNICAL_STAGE_DAILY_PASS,
    TECHNICAL_STAGE_DAILY_UNKNOWN,
    TECHNICAL_STAGE_DEFERRED,
    TECHNICAL_STAGE_MONTHLY_FAIL,
    TECHNICAL_STAGE_MONTHLY_PASS,
    TECHNICAL_STAGE_MONTHLY_UNKNOWN,
)
from app.services.tw_research.evaluation import derive_stage_progress, evaluation_counts
from app.services.tw_research.coverage import (
    derive_readiness,
    ensure_tw_sessions_for_history,
    preflight_tw_trading_calendars,
    validate_ohlcv_series,
)
from app.services.tw_research.enrichment import (
    enrich_qualified_symbol,
    is_technically_qualified,
)
from app.services.tw_research.indicators import (
    MacdKdSnapshot,
    assemble_monthly_candles,
    daily_macd_kd_snapshot,
    fifty_two_week_position,
    latest_sma,
    monthly_macd_kd_snapshot,
)
from app.services.tw_research.universe import (
    ResolvedUniverse,
    UniverseSelector,
    resolve_universe,
)
from app.services.tw_research.first_pass import _theme_keys_for
from app.services.tw_research.scan_results import reconcile_scan_rows, symbol_was_analyzed
from app.services.tw_research.trading_day import resolve_research_trading_day

TAIPEI = ZoneInfo("Asia/Taipei")
logger = logging.getLogger(__name__)
# Cross-scan single-flight for equivalent history downloads within one process (#329).
_HISTORY_FLIGHT_GUARD = Lock()
_HISTORY_FLIGHT_LOCKS: dict[str, Lock] = {}


def stage_order_for_calculation(calculation_version: str) -> str:
    """Return ``daily_first`` or ``monthly_first`` from a calculation version stamp."""
    if calculation_version == CALCULATION_VERSION_MONTHLY_FIRST or (
        "monthly_first" in (calculation_version or "")
    ):
        return STAGE_ORDER_MONTHLY_FIRST
    return STAGE_ORDER_DAILY_FIRST


def is_monthly_first_calculation(calculation_version: str) -> bool:
    return stage_order_for_calculation(calculation_version) == STAGE_ORDER_MONTHLY_FIRST


ScanStatus = Literal[
    "queued",
    "running",
    "partial",
    "budget_exhausted",
    "completed_processing",
    "completed_no_results",
    "verified_ready",
    "failed",
    "cancelled",
]
QualityStatus = Literal[
    "processed",
    "technically_qualified",
    "source_incomplete",
    "verified_ready",
    "completed_no_results",
]


class TwResearchConflictError(ValueError):
    """Caller must take an explicit action before retrying (HTTP 409)."""

    def __init__(
        self,
        message: str,
        *,
        scan_id: str | None = None,
        operation: str | None = None,
        code: str = "conflict",
    ) -> None:
        super().__init__(message)
        self.scan_id = scan_id
        self.operation = operation
        self.code = code


class TwResearchAdmissionError(RuntimeError):
    """Cluster-wide in-flight scan batch limit reached (HTTP 503, retryable)."""

    def __init__(
        self,
        message: str,
        *,
        scan_id: str | None = None,
        operation: str | None = None,
        in_flight: int | None = None,
        limit: int | None = None,
    ) -> None:
        super().__init__(message)
        self.scan_id = scan_id
        self.operation = operation
        self.in_flight = in_flight
        self.limit = limit
        self.retryable = True


_DURABLE_POSTGRES_UNAVAILABLE = (
    "Durable persistence is enabled but PostgreSQL is unavailable."
)


class TwResearchDurableStoreError(RuntimeError):
    """Durable PostgreSQL claim/write failed; caller should retry when available.

    Raised only when ``persist=True``. Memory-only scans (``persist=False``) never
    require PostgreSQL and are intentionally non-durable.
    """

    def __init__(
        self,
        message: str,
        *,
        scan_id: str | None = None,
        operation: str | None = None,
    ) -> None:
        super().__init__(message)
        self.scan_id = scan_id
        self.operation = operation
        self.retryable = True


class TwResearchHistoryCoordinationError(RuntimeError):
    """History-flight ownership was lost or became uncertain mid-fetch (#329).

    Not a definitive technical screening outcome. Callers must not persist a
    screening result for the affected symbol; a later worker may retry after
    reclaiming the flight. Upstream bars already written remain reusable.
    """

    def __init__(
        self,
        message: str,
        *,
        scan_id: str | None = None,
        stock_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.scan_id = scan_id
        self.stock_id = stock_id
        self.retryable = True
        self.operation = "history_flight"


class TwResearchScanLeaseStaleError(RuntimeError):
    """Technical symbol write rejected: scan-batch lease generation is stale (#329).

    Raised when a worker's ``scan_lease_generation`` no longer matches an active
    PostgreSQL batch lease. Callers must stop the batch without advancing the
    watermark or publishing a verified snapshot from the stale worker.
    """

    def __init__(
        self,
        message: str,
        *,
        scan_id: str | None = None,
        stock_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.scan_id = scan_id
        self.stock_id = stock_id
        self.retryable = True
        self.operation = "persist_symbol"


class HistoryLoader(Protocol):
    def __call__(
        self,
        stock: StockRecord,
        limit: int,
        *,
        max_month_fetches: int,
    ) -> tuple[list[CandleRecord], int]:
        """Return ``(candles, upstream_month_fetches_used)`` within the budget."""


StockLoader = Callable[[str], StockRecord | None]


@dataclass(frozen=True)
class CheckpointKey:
    trading_day: str
    universe_version: str
    calculation_version: str
    symbol: str
    scan_id: str = ""

    def as_tuple(self) -> tuple[str, str, str, str]:
        return (
            self.trading_day,
            self.universe_version,
            self.calculation_version,
            self.symbol,
        )


@dataclass
class SymbolScanRecord:
    stock_id: str
    stage: Literal["A", "B", "rejected"]
    readiness: Literal[
        "processed",
        "technically_qualified",
        "source_incomplete",
        "verified_ready",
        "rejected",
    ] = "processed"
    # Fine-grained monthly/daily lifecycle for monthly-first (#338). Persisted
    # inside payload_json; coarse ``stage`` remains A/B/rejected for legacy rows.
    technical_stage: str | None = None
    stock_name: str | None = None
    name_status: Literal["ok", "unavailable"] = "unavailable"
    daily: dict[str, Any] | None = None
    monthly: dict[str, Any] | None = None
    sma20: float | None = None
    sma60: float | None = None
    sma120: float | None = None
    sma240: float | None = None
    week52_position: float | None = None
    rejection_reason: str | None = None
    checkpoint: tuple[str, str, str, str] | None = None
    theme_keys: tuple[str, ...] = ()
    enrichment: dict[str, Any] | None = None
    coverage: dict[str, Any] | None = None


@dataclass
class ScanState:
    scan_id: str
    trading_day: str
    universe_version: str
    calculation_version: str
    selector: UniverseSelector
    stock_ids: tuple[str, ...]
    cursor: int = 0
    enrich_cursor: int = 0
    target_count: int = DEFAULT_TARGET_COUNT
    status: ScanStatus = "queued"
    quality_status: QualityStatus = "processed"
    records: dict[str, SymbolScanRecord] = field(default_factory=dict)
    day_pass_ids: list[str] = field(default_factory=list)
    qualified_ids: list[str] = field(default_factory=list)
    upstream_month_fetches: int = 0
    max_upstream_month_fetches: int = DEFAULT_MAX_UPSTREAM_MONTH_FETCHES
    enrichments_run: int = 0
    max_enrichments_per_run: int = DEFAULT_MAX_ENRICHMENTS_PER_RUN
    # Active enrichment lease generation; bumped by durable claim_enrichment_batch.
    enrich_lease_generation: int = 0
    # Active scan-batch lease generation; bumped by durable claim_scan_batch (#329).
    scan_lease_generation: int = 0
    budget_windows_opened: int = 0
    created_at: str = ""
    updated_at: str = ""
    notes: list[str] = field(default_factory=list)
    user_id: str | None = None
    active_snapshot_id: str | None = None
    # Optional immutable candidate-set provenance for second-pass scans (#336).
    candidate_provenance: dict[str, Any] | None = None
    # Lease deadlines copied from PostgreSQL. A status of "running" is not a heartbeat.
    reserve_expires_at: str | None = None
    enrich_reserve_expires_at: str | None = None
    run_lock: Lock = field(default_factory=Lock, repr=False, compare=False)

    def snapshot(self) -> dict[str, Any]:
        counts = evaluation_counts(
            stock_ids=self.stock_ids,
            records=self.records,
            cursor=self.cursor,
        )
        stage = derive_stage_progress(
            stock_ids=self.stock_ids,
            records=self.records,
            calculation_version=self.calculation_version,
        )
        return {
            "scanId": self.scan_id,
            "tradingDay": self.trading_day,
            "universeVersion": self.universe_version,
            "calculationVersion": self.calculation_version,
            "stageOrder": stage["stageOrder"],
            "stageProgressSemanticsVersion": stage["stageProgressSemanticsVersion"],
            "dailyContinuationPolicy": (
                MONTHLY_FIRST_DAILY_CONTINUATION_POLICY
                if is_monthly_first_calculation(self.calculation_version)
                else None
            ),
            "status": self.status,
            "qualityStatus": self.quality_status,
            "cursor": self.cursor,
            "enrichCursor": self.enrich_cursor,
            "universeSize": len(self.stock_ids),
            "processedCount": counts["processedCount"],
            "definitiveEvaluatedCount": counts["definitiveEvaluatedCount"],
            "budgetExhaustedCount": counts["budgetExhaustedCount"],
            "sourceIncompleteCount": counts["sourceIncompleteCount"],
            "unresolvedCount": counts["unresolvedCount"],
            "unprocessedCount": counts["unprocessedCount"],
            "remainingCount": counts["remainingCount"],
            "targetCount": self.target_count,
            # dayPass* = daily MACD/KD pass only (never monthly-first gate).
            "dayPassCount": stage["dayPassCount"],
            "dayPassIds": stage["dayPassIds"],
            "monthPassCount": stage["monthPassCount"],
            "monthPassIds": stage["monthPassIds"],
            "firstStagePassCount": stage["firstStagePassCount"],
            "firstStagePassIds": stage["firstStagePassIds"],
            "dualPassCount": stage["dualPassCount"],
            "dailyDeferredCount": stage["dailyDeferredCount"],
            "dailyNotRunByDesignCount": stage.get("dailyNotRunByDesignCount", 0),
            "dailyNotRunByDesignIds": list(stage.get("dailyNotRunByDesignIds") or []),
            "monthlyIncompleteCount": stage["monthlyIncompleteCount"],
            "monthlyIncompleteIds": list(stage.get("monthlyIncompleteIds") or []),
            "monthlyFailWatchlistCount": stage.get("monthlyFailWatchlistCount", 0),
            "monthlyFailWatchlistIds": list(stage.get("monthlyFailWatchlistIds") or []),
            "qualifiedCount": len(self.qualified_ids),
            "qualifiedIds": list(self.qualified_ids),
            "verifiedReadyCount": sum(
                1
                for record in self.records.values()
                if record.readiness == "verified_ready"
            ),
            "enrichmentsRun": self.enrichments_run,
            "maxEnrichmentsPerRun": self.max_enrichments_per_run,
            "upstreamMonthFetches": self.upstream_month_fetches,
            "maxUpstreamMonthFetches": self.max_upstream_month_fetches,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "notes": list(self.notes),
            "stockIds": list(self.stock_ids),
            "selectorMode": self.selector.mode,
            "candidateProvenance": (
                dict(self.candidate_provenance)
                if self.candidate_provenance is not None
                else None
            ),
            "ledger": [asdict(record) for record in self.records.values()],
            "activeSnapshotId": self.active_snapshot_id,
            "reserveExpiresAt": self.reserve_expires_at,
            "enrichReserveExpiresAt": self.enrich_reserve_expires_at,
            "workerActivity": describe_worker_activity(
                self.status,
                self.reserve_expires_at,
                self.enrich_reserve_expires_at,
            ),
            "checkpointsDurable": True,
            "checkpointsEphemeral": False,
            "checkpointContract": {
                "key": [
                    "trading_day",
                    "universe_version",
                    "calculation_version",
                    "symbol",
                    "scan_id",
                ],
                "durable": True,
                "note": (
                    "Persisted to PostgreSQL when DATABASE_URL is configured. "
                    "In-memory cache is a process accelerator only."
                ),
            },
        }


_NONTERMINAL_SCAN_STATUSES = {"queued", "running", "partial"}


def _as_utc(value: datetime | str | None) -> datetime | None:
    if value is None or value == "":
        return None
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def describe_worker_activity(
    status: str,
    reserve_expires_at: datetime | str | None,
    enrich_reserve_expires_at: datetime | str | None,
    *,
    now: datetime | None = None,
) -> str:
    """Lease-based liveness. A stored status of running is not a heartbeat."""
    current = now or datetime.now(timezone.utc)
    for lease in (reserve_expires_at, enrich_reserve_expires_at):
        expires = _as_utc(lease)
        if expires is not None and expires > current:
            return "active"
    if status in _NONTERMINAL_SCAN_STATUSES:
        return "unknown"
    return "idle"


def _history_flight_lock(stock_id: str) -> Lock:
    with _HISTORY_FLIGHT_GUARD:
        lock = _HISTORY_FLIGHT_LOCKS.get(stock_id)
        if lock is None:
            lock = Lock()
            _HISTORY_FLIGHT_LOCKS[stock_id] = lock
        return lock


def history_flight_identity(
    stock_id: str,
    *,
    limit: int,
    expect_through: str,
    provider: str = "tw_default",
) -> tuple[str, str]:
    """Return ``(flight_key, compatibility_key)`` for equivalent OHLCV backfills.

    Compatibility contract (#329): same symbol, unadjusted close basis, no
    corporate-action adjustment, same provider family, same bar limit, and the
    same required completed trading day (``expect_through``). Requests that
    differ on any of these fields must not share a ready marker.
    """
    compatibility = (
        f"{stock_id}|basis={PRICE_BASIS}|adj=none|provider={provider}"
        f"|limit={int(limit)}|through={expect_through}|bars=daily_v1"
    )
    flight_key = hashlib.sha256(compatibility.encode("utf-8")).hexdigest()[:48]
    return flight_key, compatibility


def stored_history_covers_requirement(
    stock: StockRecord,
    *,
    limit: int,
    expect_through: str,
) -> bool:
    """True when persisted bars cover the flight without missing upstream months."""
    try:
        candles, missing = daily_price_history_service.peek_daily_history(
            stock,
            "MAX",
            limit=limit,
        )
    except Exception:  # noqa: BLE001 — treat unreadable store as incomplete
        return False
    if missing or not candles:
        return False
    try:
        required = date.fromisoformat(expect_through)
    except ValueError:
        return bool(candles) and not missing
    latest = None
    for candle in reversed(candles):
        stamp = getattr(candle, "time", None) or ""
        try:
            latest = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).date()
            break
        except ValueError:
            continue
    if latest is None:
        return False
    return latest >= required


def _summary_from_state(state: ScanState) -> dict[str, Any]:
    universe_size = len(state.stock_ids)
    return {
        "scanId": state.scan_id,
        "tradingDay": state.trading_day,
        "universeVersion": state.universe_version,
        "calculationVersion": state.calculation_version,
        "status": state.status,
        "qualityStatus": state.quality_status,
        "targetCount": state.target_count,
        "universeSize": universe_size,
        "cursor": state.cursor,
        "remainingCount": max(0, universe_size - state.cursor),
        "updatedAt": state.updated_at,
        "activeSnapshotId": state.active_snapshot_id,
        "workerActivity": describe_worker_activity(
            state.status,
            state.reserve_expires_at,
            state.enrich_reserve_expires_at,
        ),
        "selectorMode": state.selector.mode,
        "themeKeys": list(state.selector.theme_keys),
        "stockIds": list(state.selector.stock_ids),
    }


def _summary_from_row(row: dict[str, Any]) -> dict[str, Any]:
    stock_ids = list(row.get("stock_ids_json") or [])
    selector = row.get("selector_json") or {}
    cursor = int(row.get("cursor") or 0)
    updated = row.get("updated_at")
    return {
        "scanId": row["scan_id"],
        "tradingDay": row["trading_day"],
        "universeVersion": row["universe_version"],
        "calculationVersion": row.get("calculation_version") or "",
        "status": row["status"],
        "qualityStatus": row.get("quality_status") or "processed",
        "targetCount": int(row.get("target_count") or 0),
        "universeSize": len(stock_ids),
        "cursor": cursor,
        "remainingCount": max(0, len(stock_ids) - cursor),
        "updatedAt": updated.isoformat()
        if hasattr(updated, "isoformat")
        else str(updated or ""),
        "activeSnapshotId": row.get("active_snapshot_id"),
        "workerActivity": describe_worker_activity(
            str(row.get("status") or ""),
            row.get("reserve_expires_at"),
            row.get("enrich_reserve_expires_at"),
        ),
        "selectorMode": selector.get("mode") or "starter_preset",
        "themeKeys": list(selector.get("themeKeys") or []),
        "stockIds": list(selector.get("stockIds") or []),
    }


class TwResearchScanService:
    def __init__(
        self,
        *,
        history_loader: HistoryLoader | None = None,
        stock_loader: StockLoader | None = None,
        persist: bool = True,
    ) -> None:
        """Create a scan service.

        ``persist=True`` (default) requires a configured PostgreSQL durable store
        for batch claims and writes. Failures raise ``TwResearchDurableStoreError``
        instead of silently falling back to memory-only execution.

        ``persist=False`` is the explicit in-memory path for unit tests and
        deliberate non-durable runs; it does not require PostgreSQL.
        """
        self._history_loader = history_loader or _default_history_loader
        self._stock_loader = stock_loader or quote_service.get_catalog_stock
        self._persist = persist
        self._lock = Lock()
        # Process-local accelerator for persist=False. Durable reads do not use it.
        self._scans: dict[str, ScanState] = {}
        # Stable across get_scan() reloads so two batches in this process still queue.
        self._run_locks: dict[str, Lock] = {}
        self._checkpoints: set[tuple[str, str, str, str]] = set()

    def _run_lock_for(self, scan_id: str) -> Lock:
        with self._lock:
            lock = self._run_locks.get(scan_id)
            if lock is None:
                lock = Lock()
                self._run_locks[scan_id] = lock
            return lock

    def create_scan(
        self,
        selector: UniverseSelector,
        *,
        target_count: int = DEFAULT_TARGET_COUNT,
        trading_day: str | None = None,
        max_upstream_month_fetches: int | None = None,
        max_enrichments_per_run: int = DEFAULT_MAX_ENRICHMENTS_PER_RUN,
        now: datetime | None = None,
        user_id: str | None = None,
        extra_notes: list[str] | None = None,
        candidate_provenance: dict[str, Any] | None = None,
        resolved_universe: ResolvedUniverse | None = None,
        calculation_version: str | None = None,
    ) -> ScanState:
        if target_count not in {10, 20}:
            # Output target only; never changes pass rules.
            raise ValueError("target_count must be 10 or 20")
        if max_enrichments_per_run < 0:
            raise ValueError("max_enrichments_per_run must be >= 0")
        selector, resolved = self._resolve_scan_universe(selector, resolved_universe)
        current = now or datetime.now(TAIPEI)
        day = resolve_research_trading_day(trading_day, now=current)
        stamp = current.isoformat()
        calc_version = calculation_version or CALCULATION_VERSION
        provenance = _scan_candidate_provenance(
            candidate_provenance,
            day=day,
            calc_version=calc_version,
            resolved=resolved,
        )
        state = ScanState(
            scan_id=str(uuid4()),
            trading_day=day,
            universe_version=resolved.universe_version,
            calculation_version=calc_version,
            selector=selector,
            stock_ids=resolved.stock_ids,
            target_count=target_count,
            status="queued",
            max_upstream_month_fetches=(
                default_month_fetch_budget(len(resolved.stock_ids))
                if max_upstream_month_fetches is None
                else max_upstream_month_fetches
            ),
            max_enrichments_per_run=max_enrichments_per_run,
            created_at=stamp,
            updated_at=stamp,
            notes=list(resolved.notes) + list(extra_notes or []),
            user_id=user_id,
            candidate_provenance=provenance,
        )
        # Rejected rows only appear on the legacy resolve path. Pre-resolved
        # candidate universes must already be exact/clean.
        for item in resolved.rejected:
            state.records[item.stock_id] = SymbolScanRecord(
                stock_id=item.stock_id,
                stage="rejected",
                readiness="rejected",
                rejection_reason=item.reason,
            )
        with self._lock:
            self._scans[state.scan_id] = state
        try:
            # Notes + candidate provenance are included in this first durable write.
            self._persist_scan(state, create=True)
            for record in state.records.values():
                self._persist_symbol(state, record)
        except TwResearchDurableStoreError:
            with self._lock:
                self._scans.pop(state.scan_id, None)
            raise
        return state

    def _resolve_scan_universe(
        self,
        selector: UniverseSelector,
        resolved_universe: ResolvedUniverse | None,
    ) -> tuple[UniverseSelector, ResolvedUniverse]:
        if resolved_universe is None:
            return selector, resolve_universe(
                selector, stock_resolver=self._stock_loader
            )
        # Candidate-derived path: use the caller's single authoritative
        # resolution. Do not re-query the catalog (avoids TOCTOU races).
        if resolved_universe.rejected:
            raise ValueError(
                "resolved_universe must not include rejected stocks; "
                "validate before create_scan"
            )
        if not resolved_universe.stock_ids:
            raise ValueError("resolved_universe requires at least one stock id")
        resolved = resolved_universe
        # Freeze selector membership to the validated IDs for persistence.
        selector = UniverseSelector(
            mode=selector.mode,
            theme_keys=selector.theme_keys,
            stock_ids=resolved.stock_ids
            if selector.mode == "stock_ids"
            else selector.stock_ids,
        )
        return selector, resolved

    def get_scan(self, scan_id: str) -> ScanState | None:
        """Return the scan.

        Durable mode always reads committed PostgreSQL rows. The process cache
        is not consulted, so a write from another worker or pod is visible and
        is not merged with a stale in-memory copy.
        """
        if not self._persist:
            with self._lock:
                return self._scans.get(scan_id)
        from app.services.tw_research.persistence import load_scan_state

        return load_scan_state(scan_id)

    def cancel_scan(self, scan_id: str, *, user_id: str) -> ScanState:
        """Fence leases and mark the owned scan cancelled. Idempotent."""
        if self._persist:
            from app.repositories.tw_research_repository import tw_research_repository

            row = tw_research_repository.cancel_scan(scan_id, user_id=user_id)
            if row is None:
                raise KeyError("technical_scan_not_found")
            state = self.get_scan(scan_id)
            if state is None:
                raise KeyError("technical_scan_not_found")
            return state
        with self._lock:
            state = self._scans.get(scan_id)
            if state is None or (state.user_id not in {None, user_id}):
                raise KeyError("technical_scan_not_found")
            if state.status != "cancelled":
                state.status = "cancelled"
                state.scan_lease_generation = int(state.scan_lease_generation or 0) + 1
                state.enrich_lease_generation = int(state.enrich_lease_generation or 0) + 1
                state.reserve_expires_at = None
                state.enrich_reserve_expires_at = None
                state.notes.append("cancelled_by_user")
                state.updated_at = datetime.now(TAIPEI).isoformat()
            return state

    def stamp_research_run_lineage_if_absent(
        self,
        state: ScanState,
        research_run_id: str | None,
    ) -> bool:
        """Persist Research Run ownership on the scan when not already recorded.

        Never overwrites an existing ``researchRunId`` (historical lineage stays
        stable). Returns True when a stamp was written.
        """
        run_id_text = (
            str(research_run_id).strip() if research_run_id is not None else ""
        )
        if not run_id_text:
            return False
        provenance = dict(getattr(state, "candidate_provenance", None) or {})
        existing = str(
            provenance.get("researchRunId") or provenance.get("research_run_id") or ""
        ).strip()
        if existing:
            return False
        provenance["researchRunId"] = run_id_text
        state.candidate_provenance = provenance
        if self._persist:
            self._persist_scan(state)
        else:
            with self._lock:
                self._scans[state.scan_id] = state
        return True

    def list_scans(self, user_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        """Recent scans for one user. Does not load symbol rows or upstream data."""
        bounded = max(1, min(int(limit), 50))
        if not self._persist:
            with self._lock:
                states = [
                    state for state in self._scans.values() if state.user_id == user_id
                ]
            states.sort(key=lambda state: state.updated_at or "", reverse=True)
            return [_summary_from_state(state) for state in states[:bounded]]
        from app.repositories.tw_research_repository import tw_research_repository

        if not tw_research_repository.is_available():
            raise TwResearchDurableStoreError(
                "Durable research store is unavailable",
                operation="list_scans",
            )
        try:
            rows = reconcile_scan_rows(
                tw_research_repository.list_scans_for_user(user_id, limit=bounded),
                tw_research_repository,
            )
        except Exception as exc:  # noqa: BLE001
            raise TwResearchDurableStoreError(
                "Failed to list research scans",
                operation="list_scans",
            ) from exc
        return [_summary_from_row(row) for row in rows]

    def get_scan_progress(
        self,
        scan_id: str,
        *,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Counters-only progress. Durable mode never returns a stale process cache."""
        if not self._persist:
            with self._lock:
                state = self._scans.get(scan_id)
            if state is None:
                return None
            if user_id is not None and state.user_id != user_id:
                return None
            snapshot = state.snapshot()
            from app.services.tw_research.persistence import progress_revision

            revision = progress_revision(
                updated_at=str(snapshot.get("updatedAt") or ""),
                status=str(snapshot.get("status") or ""),
                quality_status=str(snapshot.get("qualityStatus") or ""),
                cursor=int(snapshot.get("cursor") or 0),
                enrich_cursor=int(snapshot.get("enrichCursor") or 0),
                processed_count=int(snapshot.get("processedCount") or 0),
                upstream_month_fetches=int(snapshot.get("upstreamMonthFetches") or 0),
                enrichments_run=int(snapshot.get("enrichmentsRun") or 0),
                worker_activity=str(snapshot.get("workerActivity") or "unknown"),
                active_snapshot_id=snapshot.get("activeSnapshotId"),
            )
            return {
                "scanId": snapshot["scanId"],
                "tradingDay": snapshot["tradingDay"],
                "universeVersion": snapshot["universeVersion"],
                "status": snapshot["status"],
                "qualityStatus": snapshot["qualityStatus"],
                "cursor": snapshot["cursor"],
                "enrichCursor": snapshot["enrichCursor"],
                "universeSize": snapshot["universeSize"],
                "processedCount": snapshot["processedCount"],
                "definitiveEvaluatedCount": snapshot["definitiveEvaluatedCount"],
                "budgetExhaustedCount": snapshot["budgetExhaustedCount"],
                "sourceIncompleteCount": snapshot["sourceIncompleteCount"],
                "unresolvedCount": snapshot["unresolvedCount"],
                "unprocessedCount": snapshot["unprocessedCount"],
                "remainingCount": snapshot["remainingCount"],
                "targetCount": snapshot["targetCount"],
                "calculationVersion": snapshot.get("calculationVersion"),
                "stageOrder": snapshot.get("stageOrder"),
                "stageProgressSemanticsVersion": snapshot.get(
                    "stageProgressSemanticsVersion"
                ),
                "dayPassCount": snapshot["dayPassCount"],
                "monthPassCount": snapshot.get("monthPassCount", 0),
                "firstStagePassCount": snapshot.get("firstStagePassCount", 0),
                "dualPassCount": snapshot.get("dualPassCount", 0),
                "dailyDeferredCount": snapshot.get("dailyDeferredCount", 0),
                "monthlyIncompleteCount": snapshot.get("monthlyIncompleteCount", 0),
                "qualifiedCount": snapshot["qualifiedCount"],
                "enrichmentsRun": snapshot["enrichmentsRun"],
                "maxEnrichmentsPerRun": snapshot["maxEnrichmentsPerRun"],
                "upstreamMonthFetches": snapshot["upstreamMonthFetches"],
                "maxUpstreamMonthFetches": snapshot["maxUpstreamMonthFetches"],
                "createdAt": snapshot["createdAt"],
                "updatedAt": snapshot["updatedAt"],
                "activeSnapshotId": snapshot["activeSnapshotId"],
                "reserveExpiresAt": snapshot.get("reserveExpiresAt"),
                "enrichReserveExpiresAt": snapshot.get("enrichReserveExpiresAt"),
                "workerActivity": snapshot["workerActivity"],
                "ledgerRevision": revision,
                "includesLedger": False,
            }
        from app.services.tw_research.persistence import load_scan_progress

        return load_scan_progress(scan_id, user_id=user_id)

    def _remember_checkpoints(self, state: ScanState) -> None:
        with self._lock:
            for stock_id, record in state.records.items():
                if record.checkpoint is not None:
                    self._checkpoints.add(record.checkpoint)
                else:
                    self._checkpoints.add(
                        (
                            state.trading_day,
                            state.universe_version,
                            state.calculation_version,
                            stock_id,
                        )
                    )

    def resume_budget_window(
        self,
        scan_id: str,
        *,
        additional_month_fetches: int = DEFAULT_BUDGET_WINDOW_MONTH_FETCHES,
    ) -> ScanState:
        """Open a bounded history-budget window and reopen unresolved symbols (#329).

        Clears ``history_budget_exhausted`` results so a later batch can retry them
        without re-fetching already-validated warm OHLCV months. Does not raise the
        safety cap above ``MAX_UPSTREAM_MONTH_FETCHES_CAP``.

        Durable path is a single PostgreSQL transaction (FOR UPDATE) so concurrent
        resume requests cannot double-grant windows and mid-flight crashes cannot
        leave cursor/budget/symbol rows half-applied.
        """
        if additional_month_fetches <= 0:
            raise ValueError("additional_month_fetches must be > 0")
        if additional_month_fetches > DEFAULT_BUDGET_WINDOW_MONTH_FETCHES:
            raise ValueError(
                f"additional_month_fetches must be 1..{DEFAULT_BUDGET_WINDOW_MONTH_FETCHES}"
            )

        # verified_ready / completed_processing may still need a bounded reopen
        # after an early snapshot left unprocessed or budget-exhausted symbols.
        allowed = {
            "budget_exhausted",
            "partial",
            "running",
            "verified_ready",
            "completed_processing",
        }
        with self._run_lock_for(scan_id):
            state = self.get_scan(scan_id)
            if state is None:
                raise KeyError(f"Unknown scan_id: {scan_id}")

            if self._persist:
                return self._resume_budget_window_durable(
                    state,
                    additional_month_fetches=additional_month_fetches,
                    allowed_statuses=allowed,
                )

            if state.status == "failed":
                raise TwResearchConflictError(
                    "Cannot resume a failed scan; create a new scan after fixing persistence.",
                    scan_id=scan_id,
                    operation="resume_budget_window",
                    code="scan_failed",
                )
            if state.status not in allowed:
                raise TwResearchConflictError(
                    "Resume requires budget_exhausted/partial/running/"
                    f"verified_ready/completed_processing (got {state.status}).",
                    scan_id=scan_id,
                    operation="resume_budget_window",
                    code="resume_not_applicable",
                )

            prior_status = state.status
            cleared = self._clear_budget_exhausted_symbols(state)
            previous_max = state.max_upstream_month_fetches
            new_max = min(
                MAX_UPSTREAM_MONTH_FETCHES_CAP,
                previous_max + additional_month_fetches,
            )
            open_index = self._first_open_symbol_index(state)
            reopen_terminal_with_gap = prior_status in {
                "verified_ready",
                "completed_processing",
            } and open_index < len(state.stock_ids)
            if (
                prior_status != "budget_exhausted"
                and not cleared
                and not reopen_terminal_with_gap
            ):
                raise TwResearchConflictError(
                    "Resume requires budget_exhausted or retryable unresolved symbols.",
                    scan_id=scan_id,
                    operation="resume_budget_window",
                    code="resume_not_applicable",
                )
            if new_max <= previous_max and not cleared and not reopen_terminal_with_gap:
                raise TwResearchConflictError(
                    "Budget window already at the safety cap and no retryable symbols remain.",
                    scan_id=scan_id,
                    operation="resume_budget_window",
                    code="budget_cap_reached",
                )

            with self._lock:
                state.max_upstream_month_fetches = new_max
                state.budget_windows_opened = int(state.budget_windows_opened or 0) + 1
                state.cursor = self._first_open_symbol_index(state)
                if state.cursor >= len(state.stock_ids):
                    state.status = "completed_processing"
                else:
                    state.status = "partial"
                state.updated_at = datetime.now(TAIPEI).isoformat()
                state.notes.append(
                    "budget_window_opened:"
                    f"+{new_max - previous_max}:max={new_max}:cleared={len(cleared)}"
                )
                self._rebuild_aggregates_locked(state)
                self._refresh_status_locked(state)
            return state

    def resume_enrichment_window(
        self,
        scan_id: str,
        *,
        additional_enrichments: int = DEFAULT_ENRICHMENT_WINDOW_SIZE,
    ) -> ScanState:
        """Open another bounded enrichment window when the run budget is spent (#330).

        ``max_enrichments_per_run`` is a per-scan window allowance (not a lifetime
        prohibition). This raises it by ``additional_enrichments`` up to
        ``MAX_ENRICHMENTS_PER_SCAN_CAP``. Durable path is a single PostgreSQL
        transaction; concurrent grants and mid-lease resumes are rejected.
        """
        if additional_enrichments <= 0:
            raise ValueError("additional_enrichments must be > 0")
        if additional_enrichments > DEFAULT_ENRICHMENT_WINDOW_SIZE:
            raise ValueError(
                f"additional_enrichments must be 1..{DEFAULT_ENRICHMENT_WINDOW_SIZE}"
            )

        with self._run_lock_for(scan_id):
            state = self.get_scan(scan_id)
            if state is None:
                raise KeyError(f"Unknown scan_id: {scan_id}")
            if self._persist:
                return self._resume_enrichment_window_durable(
                    state, additional_enrichments=additional_enrichments
                )

            if state.status == "failed":
                raise TwResearchConflictError(
                    "Cannot resume enrichment on a failed scan.",
                    scan_id=scan_id,
                    operation="resume_enrichment_window",
                    code="scan_failed",
                )
            pending = [
                stock_id
                for stock_id in state.qualified_ids
                if stock_id in state.records
                and state.records[stock_id].enrichment is None
            ]
            if not pending:
                raise TwResearchConflictError(
                    "No pending enrichment remains.",
                    scan_id=scan_id,
                    operation="resume_enrichment_window",
                    code="enrichment_complete",
                )
            remaining = max(0, state.max_enrichments_per_run - state.enrichments_run)
            if remaining > 0:
                raise TwResearchConflictError(
                    "Enrichment budget still remains; resume not required.",
                    scan_id=scan_id,
                    operation="resume_enrichment_window",
                    code="enrichment_budget_remaining",
                )
            previous_max = state.max_enrichments_per_run
            new_max = min(
                MAX_ENRICHMENTS_PER_SCAN_CAP,
                previous_max + additional_enrichments,
            )
            if new_max <= previous_max:
                raise TwResearchConflictError(
                    "Enrichment window already at the safety cap.",
                    scan_id=scan_id,
                    operation="resume_enrichment_window",
                    code="enrichment_cap_reached",
                )
            with self._lock:
                state.max_enrichments_per_run = new_max
                state.notes.append(
                    "enrichment_window_opened:"
                    f"+{new_max - previous_max}:max={new_max}:pending={len(pending)}"
                )
                state.updated_at = datetime.now(TAIPEI).isoformat()
            return state

    def _resume_enrichment_window_durable(
        self,
        state: ScanState,
        *,
        additional_enrichments: int,
    ) -> ScanState:
        repo = self._require_durable_repository(
            scan_id=state.scan_id, operation="resume_enrichment_window"
        )
        result = self._run_durable(
            scan_id=state.scan_id,
            operation="resume_enrichment_window",
            action=lambda: repo.resume_enrichment_window(
                state.scan_id,
                additional_enrichments=additional_enrichments,
                max_cap=MAX_ENRICHMENTS_PER_SCAN_CAP,
            ),
            state=state,
        )
        if result is None:
            raise KeyError(f"Unknown scan_id: {state.scan_id}")
        if not result.get("ok"):
            code = str(result.get("code") or "conflict")
            messages = {
                "active_enrichment_lease": (
                    "Cannot resume enrichment while an enrichment lease is held."
                ),
                "enrichment_complete": "No pending enrichment remains.",
                "enrichment_budget_remaining": (
                    "Enrichment budget still remains; resume not required."
                ),
                "enrichment_cap_reached": "Enrichment window already at the safety cap.",
                "scan_failed": "Cannot resume enrichment on a failed scan.",
            }
            raise TwResearchConflictError(
                messages.get(code, f"Enrichment resume conflict ({code})."),
                scan_id=state.scan_id,
                operation="resume_enrichment_window",
                code=code,
            )
        self._hydrate_state_from_durable(state)
        return state

    def _resume_budget_window_durable(
        self,
        state: ScanState,
        *,
        additional_month_fetches: int,
        allowed_statuses: set[str],
    ) -> ScanState:
        repo = self._require_durable_repository(
            scan_id=state.scan_id, operation="resume_budget_window"
        )
        result = self._run_durable(
            scan_id=state.scan_id,
            operation="resume_budget_window",
            action=lambda: repo.resume_budget_window(
                state.scan_id,
                additional_month_fetches=additional_month_fetches,
                max_cap=MAX_UPSTREAM_MONTH_FETCHES_CAP,
                rejection_reason=HISTORY_BUDGET_EXHAUSTED_REASON,
                allowed_statuses=allowed_statuses,
            ),
            state=state,
        )
        if result is None:
            raise KeyError(f"Unknown scan_id: {state.scan_id}")
        if not result.get("ok"):
            code = str(result.get("code") or "conflict")
            messages = {
                "active_batch_lease": (
                    "Cannot resume while an active scan batch lease is held; retry later."
                ),
                "scan_failed": (
                    "Cannot resume a failed scan; create a new scan after fixing persistence."
                ),
                "resume_not_applicable": (
                    "Resume requires budget_exhausted/partial/running/"
                    "verified_ready/completed_processing with open work."
                ),
                "budget_cap_reached": (
                    "Budget window already at the safety cap and no retryable symbols remain."
                ),
            }
            raise TwResearchConflictError(
                messages.get(code, f"Resume conflict ({code})."),
                scan_id=state.scan_id,
                operation="resume_budget_window",
                code=code,
            )
        # Drop cleared budget rows from the process cache, then hydrate truth.
        cleared = set(result.get("cleared") or [])
        with self._lock:
            for stock_id in cleared:
                record = state.records.pop(stock_id, None)
                if record is None:
                    continue
                if record.checkpoint is not None:
                    self._checkpoints.discard(record.checkpoint)
                else:
                    self._checkpoints.discard(
                        (
                            state.trading_day,
                            state.universe_version,
                            state.calculation_version,
                            stock_id,
                        )
                    )
        self._hydrate_state_from_durable(state)
        refreshed = self.get_scan(state.scan_id)
        if refreshed is None:
            raise KeyError(f"Unknown scan_id: {state.scan_id}")
        return refreshed

    def run_batch(
        self,
        scan_id: str,
        *,
        batch_size: int = SCAN_BATCH_SIZE,
        now: datetime | None = None,
        timeout_seconds: int = DEFAULT_RUN_TIMEOUT_SECONDS,
    ) -> ScanState:
        """Process up to ``batch_size`` not-yet-scanned symbols (Stage A, then B)."""
        if batch_size <= 0 or batch_size > SCAN_BATCH_SIZE:
            raise ValueError(f"batch_size must be 1..{SCAN_BATCH_SIZE}")
        started = datetime.now(TAIPEI)

        # Serialize overlapping batch POSTs for the same scan (process lock +
        # durable SELECT FOR UPDATE claim when Postgres is available).
        # Reload inside the lock so a waiter does not apply a stale copy.
        with self._run_lock_for(scan_id):
            state = self.get_scan(scan_id)
            if state is None:
                raise KeyError(f"Unknown scan_id: {scan_id}")
            _ensure_batch_admissible(state, scan_id)
            # Admission is atomic inside durable claim_scan_batch (#329).
            self._remember_checkpoints(state)
            batch_ids = self._claim_batch_ids(state, batch_size=batch_size)
            if not batch_ids:
                # Already complete (None), active lease held by another worker,
                # or empty reservation.
                return state

            self._apply_calendar_preflight(state)

            calculation_now = _calculation_now(state.trading_day, override=now)
            for stock_id in batch_ids:
                if (datetime.now(TAIPEI) - started).total_seconds() > timeout_seconds:
                    # Rewind unprocessed reserved ids so a later batch can retry.
                    return self._stop_batch_partial(
                        state,
                        batch_ids,
                        stock_id,
                        note="Batch stopped: run timeout.",
                        dedupe_note=False,
                        rewind_durable=True,
                    )
                stopped = self._run_batch_symbol(
                    state, batch_ids, stock_id, calculation_now=calculation_now
                )
                if stopped is not None:
                    return stopped

            self._finish_scan_batch(state)
            return state

    def _run_batch_symbol(
        self,
        state: ScanState,
        batch_ids: list[str],
        stock_id: str,
        *,
        calculation_now: datetime,
    ) -> ScanState | None:
        """Process one reserved symbol; returns the state when the batch must stop."""
        try:
            self._process_symbol(state, stock_id, now=calculation_now)
        except TwResearchHistoryCoordinationError:
            # Ownership lost mid-fetch: rewind this and remaining reserved
            # ids without writing a definitive screening outcome.
            return self._stop_batch_partial(
                state,
                batch_ids,
                stock_id,
                note=f"history_flight_coordination_lost:{stock_id}",
                dedupe_note=True,
                rewind_durable=True,
            )
        except TwResearchScanLeaseStaleError:
            # Another worker reclaimed the batch (or lease expired). Stop
            # without completing under the stale generation.
            return self._stop_batch_partial(
                state,
                batch_ids,
                stock_id,
                note=f"scan_lease_stale_write_rejected:{stock_id}",
                dedupe_note=True,
                rewind_durable=False,
            )
        except TwResearchDurableStoreError:
            # Required durable write failed — stop the batch; do not
            # convert this into a per-symbol screening error.
            raise
        except Exception as exc:  # noqa: BLE001 — isolate per symbol
            self._record_symbol_error(state, stock_id, exc)
        return None

    def _apply_calendar_preflight(self, state: ScanState) -> None:
        # Bounded TW calendar preflight for indicator warm-up years; missing
        # years fail closed in coverage and can continue on later batches.
        calendar_preflight = preflight_tw_trading_calendars(
            trading_day=state.trading_day,
            allow_network=True,
        )
        if calendar_preflight.get("ok"):
            return
        missing = ",".join(
            str(year) for year in calendar_preflight.get("missing") or []
        )
        note = f"trading_calendar_preflight_missing:{missing or 'unknown'}"
        with self._lock:
            if note not in state.notes:
                state.notes.append(note)
            state.updated_at = datetime.now(TAIPEI).isoformat()
        # Persist outside self._lock — DB work must not nest with hydrate/rewind.
        self._persist_scan(state)

    def _stop_batch_partial(
        self,
        state: ScanState,
        batch_ids: list[str],
        stock_id: str,
        *,
        note: str,
        dedupe_note: bool,
        rewind_durable: bool,
    ) -> ScanState:
        with self._lock:
            remaining = batch_ids[batch_ids.index(stock_id) :]
            state.cursor = max(0, state.cursor - len(remaining))
            state.status = "partial"
            if not dedupe_note or note not in state.notes:
                state.notes.append(note)
            state.updated_at = datetime.now(TAIPEI).isoformat()
        # Persist/rewind acquire repository locks and self._lock — outside.
        self._persist_scan(state)
        if rewind_durable:
            self._rewind_durable_cursor(state)
        return state

    def _record_symbol_error(
        self, state: ScanState, stock_id: str, exc: Exception
    ) -> None:
        record = SymbolScanRecord(
            stock_id=stock_id,
            stage="A",
            readiness="processed",
            rejection_reason=f"symbol_error:{type(exc).__name__}",
            checkpoint=CheckpointKey(
                trading_day=state.trading_day,
                universe_version=state.universe_version,
                calculation_version=state.calculation_version,
                symbol=stock_id,
                scan_id=state.scan_id,
            ).as_tuple(),
        )
        with self._lock:
            state.records[stock_id] = record
            self._checkpoints.add(record.checkpoint)  # type: ignore[arg-type]
        self._persist_symbol(state, record)

    def _finish_scan_batch(self, state: ScanState) -> None:
        with self._lock:
            self._rebuild_aggregates_locked(state)
            self._refresh_status_locked(state)
            state.updated_at = datetime.now(TAIPEI).isoformat()
            state.notes.append(
                "target_count is an output target only and does not relax pass rules."
            )
        self._persist_scan(state)
        self._complete_durable_batch(state)
        if state.status != "failed":
            self._maybe_finalize(state)

    def _process_symbol(
        self, state: ScanState, stock_id: str, *, now: datetime
    ) -> None:
        checkpoint = CheckpointKey(
            trading_day=state.trading_day,
            universe_version=state.universe_version,
            calculation_version=state.calculation_version,
            symbol=stock_id,
            scan_id=state.scan_id,
        )
        with self._lock:
            if checkpoint.as_tuple() in self._checkpoints and stock_id in state.records:
                return
            # Reserve checkpoint before any upstream work so concurrent batches skip.
            self._checkpoints.add(checkpoint.as_tuple())

        stock = self._stock_loader(stock_id)
        if stock is None:
            self._record_not_in_catalog(state, stock_id, checkpoint)
            return

        display_name = (stock.name_zh_tw or stock.name or "").strip() or None
        name_status: Literal["ok", "unavailable"] = (
            "ok" if display_name else "unavailable"
        )

        with self._lock:
            remaining_budget = max(
                0, state.max_upstream_month_fetches - state.upstream_month_fetches
            )

        # Process lock + durable cross-pod history flight (#329).
        # Fetch stats travel explicitly with the load result — never reuse a
        # prior symbol's ContextVar stash after a failed/partial load.
        with _history_flight_lock(stock_id):
            candles, months_used, fetch_stats = self._load_history_single_flight(
                state,
                stock,
                remaining_budget=remaining_budget,
            )
        with self._lock:
            state.upstream_month_fetches += months_used
            remaining_after = max(
                0, state.max_upstream_month_fetches - state.upstream_month_fetches
            )

        completed = completed_daily_candles(candles, "TW", now=now)
        closures = ensure_tw_sessions_for_history(
            completed, _expect_through_day(state.trading_day)
        )
        daily_coverage = validate_ohlcv_series(
            completed,
            market="TW",
            check_calendar_gaps=True,
            allow_holiday_fetch=False,
            expect_through=_expect_through_day(state.trading_day),
        )
        daily_coverage_payload = {
            **_daily_coverage_payload(daily_coverage),
            "unscheduledClosures": closures,
        }
        budget_blocked = (
            months_used == 0 and remaining_budget <= 0 and not candles
        ) or (not candles and remaining_after <= 0 and months_used == 0)
        # The loader reports whether missing months were left unfetched (#413).
        history_budget_truncated = bool(
            fetch_stats is not None and fetch_stats.stopped_budget_exhausted
        )
        first_bar = completed[0].time[:10] if completed else None
        last_bar = completed[-1].time[:10] if completed else None
        history_provenance = daily_price_history_service.resolve_history_provenance(
            stock,
            fetch_stats=fetch_stats,
            first_bar_as_of=first_bar,
            last_bar_as_of=last_bar,
            limit=PREFERRED_DAILY_HISTORY_LIMIT,
            # months_used is attempt budget only — not collection evidence.
            months_fetched=0,
        )

        if is_monthly_first_calculation(state.calculation_version):
            evaluate_symbol = self._evaluate_monthly_first_symbol
        else:
            evaluate_symbol = self._evaluate_daily_first_symbol
        record, monthly_coverage_ok = evaluate_symbol(
            state=state,
            stock_id=stock_id,
            display_name=display_name,
            name_status=name_status,
            checkpoint=checkpoint,
            candles=candles,
            completed=completed,
            now=now,
            daily_coverage=daily_coverage,
            daily_coverage_payload=daily_coverage_payload,
            budget_blocked=budget_blocked,
            history_budget_truncated=history_budget_truncated,
            history_provenance=history_provenance,
        )
        _apply_final_readiness(
            state,
            record,
            daily_coverage_ok=daily_coverage.ok,
            monthly_coverage_ok=monthly_coverage_ok,
        )

        record.theme_keys = _theme_keys_for(stock_id)
        with self._lock:
            state.records[stock_id] = record
        self._persist_symbol(state, record)

    def _record_not_in_catalog(
        self, state: ScanState, stock_id: str, checkpoint: CheckpointKey
    ) -> None:
        record = SymbolScanRecord(
            stock_id=stock_id,
            stage="rejected",
            readiness="rejected",
            rejection_reason="not_in_catalog",
            stock_name=None,
            name_status="unavailable",
            checkpoint=checkpoint.as_tuple(),
        )
        with self._lock:
            state.records[stock_id] = record
        self._persist_symbol(state, record)

    def _evaluate_daily_first_symbol(
        self,
        *,
        state: ScanState,
        stock_id: str,
        display_name: str | None,
        name_status: Literal["ok", "unavailable"],
        checkpoint: CheckpointKey,
        candles: list[CandleRecord],
        completed: list[CandleRecord],
        now: datetime,
        daily_coverage: Any,
        daily_coverage_payload: dict[str, Any],
        budget_blocked: bool,
        history_budget_truncated: bool = False,
        history_provenance: HistoryProvenance | None = None,
    ) -> tuple[SymbolScanRecord, bool]:
        """Legacy Stage A daily → Stage B monthly for day-pass symbols."""
        del daily_coverage  # payload already normalized
        daily = daily_macd_kd_snapshot(candles, market="TW", now=now)
        record = SymbolScanRecord(
            stock_id=stock_id,
            stage="A",
            readiness="processed",
            stock_name=display_name,
            name_status=name_status,
            daily=_snapshot_dict(daily, history_provenance=history_provenance),
            checkpoint=checkpoint.as_tuple(),
            coverage={"daily": daily_coverage_payload},
        )
        monthly_coverage_ok = False
        # A definitive daily failure does not need monthly evaluation.
        deferred = _deferred_budget_record(
            record,
            candles=candles,
            completed=completed,
            now=now,
            truncated=history_budget_truncated and daily.pass_status != "fail",
            blocked=False,
        )
        if deferred is not None:
            record.rejection_reason = deferred.rejection_reason
            record.readiness = deferred.readiness
            return record, monthly_coverage_ok
        if daily.pass_status == "pass":
            if budget_blocked and not candles:
                record.rejection_reason = HISTORY_BUDGET_EXHAUSTED_REASON
                record.readiness = "rejected"
            else:
                monthly = monthly_macd_kd_snapshot(candles, market="TW", now=now)
                monthly_bars = assemble_monthly_candles(completed, now=now)
                from app.services.tw_research.coverage import monthly_series_verified

                monthly_coverage = monthly_series_verified(
                    completed,
                    monthly_bars,
                    market="TW",
                    allow_holiday_fetch=False,
                )
                monthly_coverage_ok = monthly_coverage.ok
                record.stage = "B"
                record.monthly = _snapshot_dict(
                    monthly, history_provenance=history_provenance
                )
                self._attach_stage_b_levels(record, completed)
                record.coverage = {
                    **(record.coverage or {}),
                    "monthly": {
                        "ok": monthly_coverage.ok,
                        "reason": monthly_coverage.reason,
                        "barCount": monthly_coverage.bar_count,
                        "missingTradingDays": list(
                            monthly_coverage.missing_trading_days
                        ),
                    },
                }
                with self._lock:
                    state.day_pass_ids.append(stock_id)
                    if is_technically_qualified(record):
                        state.qualified_ids.append(stock_id)
        elif budget_blocked:
            record.rejection_reason = HISTORY_BUDGET_EXHAUSTED_REASON
            record.readiness = "rejected"
        return record, monthly_coverage_ok

    def _evaluate_monthly_first_symbol(
        self,
        *,
        state: ScanState,
        stock_id: str,
        display_name: str | None,
        name_status: Literal["ok", "unavailable"],
        checkpoint: CheckpointKey,
        candles: list[CandleRecord],
        completed: list[CandleRecord],
        now: datetime,
        daily_coverage: Any,
        daily_coverage_payload: dict[str, Any],
        budget_blocked: bool,
        history_budget_truncated: bool = False,
        history_provenance: HistoryProvenance | None = None,
    ) -> tuple[SymbolScanRecord, bool]:
        """Candidate #338 Stage A monthly → Stage B daily (continuation policy)."""
        del daily_coverage
        override_ids = _daily_override_ids(state)

        deferred = _deferred_budget_record(
            SymbolScanRecord(
                stock_id=stock_id,
                stage="rejected",
                readiness="rejected",
                technical_stage=TECHNICAL_STAGE_DEFERRED,
                stock_name=display_name,
                name_status=name_status,
                checkpoint=checkpoint.as_tuple(),
                coverage={"daily": daily_coverage_payload},
            ),
            candles=candles,
            completed=completed,
            now=now,
            truncated=history_budget_truncated,
            blocked=budget_blocked,
        )
        if deferred is not None:
            return deferred, False

        monthly = monthly_macd_kd_snapshot(candles, market="TW", now=now)
        monthly_bars = assemble_monthly_candles(completed, now=now)
        from app.services.tw_research.coverage import monthly_series_verified

        monthly_coverage = monthly_series_verified(
            completed,
            monthly_bars,
            market="TW",
            allow_holiday_fetch=False,
        )
        monthly_coverage_ok = monthly_coverage.ok
        monthly_quality = monthly.quality
        monthly_stage = _monthly_technical_stage(monthly.pass_status)
        record = SymbolScanRecord(
            stock_id=stock_id,
            stage="A",
            readiness="processed",
            technical_stage=monthly_stage,
            stock_name=display_name,
            name_status=name_status,
            monthly=_snapshot_dict(monthly, history_provenance=history_provenance),
            daily=None,
            checkpoint=checkpoint.as_tuple(),
            coverage={
                "monthly": {
                    "ok": monthly_coverage.ok,
                    "reason": monthly_coverage.reason,
                    "barCount": monthly_coverage.bar_count,
                    "missingTradingDays": list(monthly_coverage.missing_trading_days),
                },
                "daily": {
                    **daily_coverage_payload,
                    "deferred": True,
                    "reason": "awaiting_monthly_gate",
                    "continuationPolicy": MONTHLY_FIRST_DAILY_CONTINUATION_POLICY,
                },
            },
        )

        monthly_eligible = (
            monthly_quality == "ok"
            and monthly_coverage_ok
            and monthly.pass_status == "pass"
        )
        analyst_override = stock_id.upper() in override_ids

        if not monthly_eligible and not analyst_override:
            self._mark_monthly_first_daily_not_run(
                record,
                monthly_coverage_ok=monthly_coverage_ok,
                monthly_quality=monthly_quality,
                daily_coverage_payload=daily_coverage_payload,
            )
            return record, monthly_coverage_ok

        # Monthly pass (or analyst daily override) → Stage B daily on same history.
        daily = daily_macd_kd_snapshot(candles, market="TW", now=now)
        record.stage = "B"
        record.technical_stage = _daily_technical_stage(daily.pass_status)
        daily_payload = _snapshot_dict(daily, history_provenance=history_provenance)
        if analyst_override and not monthly_eligible:
            daily_payload = {
                **daily_payload,
                "analystDailyOverride": True,
                "monthlyGate": monthly.pass_status,
                "monthlyQuality": monthly_quality,
            }
        record.daily = daily_payload
        self._attach_stage_b_levels(record, completed)
        record.coverage = {
            **(record.coverage or {}),
            "daily": {
                **daily_coverage_payload,
                "deferred": False,
                "executionStatus": daily.pass_status,
                "reason": None,
                "continuationPolicy": MONTHLY_FIRST_DAILY_CONTINUATION_POLICY,
                "analystDailyOverride": analyst_override and not monthly_eligible,
            },
        }
        with self._lock:
            # day_pass_ids always means daily MACD/KD pass (literal), not monthly gate.
            if daily.pass_status == "pass":
                state.day_pass_ids.append(stock_id)
            if is_technically_qualified(record):
                state.qualified_ids.append(stock_id)
        return record, monthly_coverage_ok

    @staticmethod
    def _mark_monthly_first_daily_not_run(
        record: SymbolScanRecord,
        *,
        monthly_coverage_ok: bool,
        monthly_quality: str | None,
        daily_coverage_payload: dict[str, Any],
    ) -> None:
        from app.services.tw_research.constants import DAILY_NOT_RUN_BY_DESIGN

        skip_reason = _monthly_skip_reason(monthly_coverage_ok, monthly_quality)
        record.daily = _not_run_daily_payload(
            reason=skip_reason,
            monthly_quality=monthly_quality,
            override_available=True,
        )
        record.technical_stage = TECHNICAL_STAGE_DAILY_NOT_RUN
        if skip_reason == "monthly_coverage_unverified":
            record.readiness = "source_incomplete"
        record.coverage = {
            **(record.coverage or {}),
            "daily": {
                **daily_coverage_payload,
                "deferred": True,
                "executionStatus": DAILY_NOT_RUN_BY_DESIGN,
                "reason": skip_reason,
                "continuationPolicy": MONTHLY_FIRST_DAILY_CONTINUATION_POLICY,
                "monthlyQuality": monthly_quality,
            },
        }

    @staticmethod
    def _attach_stage_b_levels(
        record: SymbolScanRecord, completed: list[CandleRecord]
    ) -> None:
        record.sma20 = latest_sma(completed, 20)
        record.sma60 = latest_sma(completed, 60)
        record.sma120 = latest_sma(completed, 120)
        record.sma240 = latest_sma(completed, 240)
        record.week52_position = fifty_two_week_position(completed)

    def run_enrichment_batch(
        self,
        scan_id: str,
        *,
        batch_size: int = ENRICH_BATCH_SIZE,
        now: datetime | None = None,
        enricher: Callable[..., Any] | None = None,
    ) -> ScanState:
        """Enrich up to ``batch_size`` dual-pass symbols that still lack enrichment (#313)."""
        if batch_size <= 0 or batch_size > ENRICH_BATCH_SIZE:
            raise ValueError(f"batch_size must be 1..{ENRICH_BATCH_SIZE}")
        enrich_fn = enricher or enrich_qualified_symbol

        with self._run_lock_for(scan_id):
            state = self.get_scan(scan_id)
            if state is None:
                raise KeyError(f"Unknown scan_id: {scan_id}")
            if state.status == "cancelled":
                raise TwResearchConflictError(
                    "Technical scan was cancelled and cannot accept enrichment batches.",
                    scan_id=scan_id,
                    operation="run_enrichment_batch",
                    code="technical_scan_cancelled",
                )
            self._remember_checkpoints(state)
            batch_ids, remaining_budget = self._claim_enrichment_ids(
                state, batch_size=batch_size
            )
            if remaining_budget <= 0 and not batch_ids:
                with self._lock:
                    state.notes.append(
                        "Enrichment stopped: max_enrichments_per_run budget exhausted."
                    )
                    state.updated_at = datetime.now(TAIPEI).isoformat()
                self._persist_scan(state)
                return state
            if not batch_ids:
                # Active enrichment lease held by another worker.
                return state

            calculation_now = _calculation_now(state.trading_day, override=now)
            try:
                self._enrich_claimed_symbols(
                    state,
                    batch_ids,
                    enrich_fn=enrich_fn,
                    calculation_now=calculation_now,
                )
            except TwResearchScanLeaseStaleError as exc:
                raise TwResearchConflictError(
                    "Technical scan was cancelled and cannot accept enrichment batches.",
                    scan_id=scan_id,
                    operation="run_enrichment_batch",
                    code="technical_scan_cancelled",
                ) from exc

            self._complete_durable_enrichment(state)
            with self._lock:
                state.updated_at = datetime.now(TAIPEI).isoformat()
                state.notes.append(
                    "Missing chip/valuation data is per-field unavailable; "
                    "it does not convert a technical pass into a fail."
                )
            self._persist_scan(state)
            # Newer immutable snapshot; prior finalized snapshots remain unchanged.
            if state.status != "failed":
                self._maybe_finalize(state, allow_verified_refresh=True)
            return state

    def _enrich_claimed_symbols(
        self,
        state: ScanState,
        batch_ids: list[str],
        *,
        enrich_fn: Callable[..., Any],
        calculation_now: datetime,
    ) -> None:
        for stock_id in batch_ids:
            self._enrich_symbol(
                state,
                stock_id,
                enrich_fn=enrich_fn,
                calculation_now=calculation_now,
            )

    def _enrich_symbol(
        self,
        state: ScanState,
        stock_id: str,
        *,
        enrich_fn: Callable[..., Any],
        calculation_now: datetime,
    ) -> None:
        with self._lock:
            prior_record = state.records.get(stock_id)
            prior_week52 = (
                prior_record.week52_position if prior_record is not None else None
            )
        payload = _invoke_enricher(
            enrich_fn,
            stock_id,
            calculation_now=calculation_now,
            prior_week52=prior_week52,
        )
        record_to_persist: SymbolScanRecord | None = None
        with self._lock:
            record = state.records.get(stock_id)
            if record is not None:
                record.enrichment = payload
                record_to_persist = record
        if record_to_persist is not None:
            self._persist_symbol(state, record_to_persist)

    def _refresh_status_locked(self, state: ScanState) -> None:
        if state.status == "failed":
            return
        if _has_budget_exhausted_symbols(state):
            # Cursor may have passed a truncated symbol; the scan stays resumable.
            state.status = "budget_exhausted"
        elif state.cursor >= len(state.stock_ids):
            if _scan_analyzed_count(state) == 0:
                state.status = "completed_no_results"
            else:
                state.status = "completed_processing"
        elif state.upstream_month_fetches >= state.max_upstream_month_fetches:
            state.status = "budget_exhausted"
        elif state.status not in {"partial", "failed"}:
            state.status = "running"

        state.quality_status = self._quality_status_for(state)

    @staticmethod
    def _quality_status_for(state: ScanState) -> QualityStatus:
        verified = sum(
            1
            for record in state.records.values()
            if record.readiness == "verified_ready"
        )
        incomplete = sum(
            1
            for record in state.records.values()
            if record.readiness == "source_incomplete"
        )
        qualified = sum(
            1
            for record in state.records.values()
            if record.readiness in {"technically_qualified", "verified_ready"}
            or is_technically_qualified(record)
        )
        # Scan-level verified_ready is reserved for successful immutable finalize.
        if state.active_snapshot_id and state.status == "verified_ready":
            quality = "verified_ready"
        elif state.status == "completed_no_results":
            quality = "completed_no_results"
        elif state.status in {"completed_processing", "budget_exhausted"}:
            # Finalize-eligible; incompletes are labeled via sourceCompleteness.
            quality = (
                "source_incomplete" if incomplete else "technically_qualified"
            )
        elif incomplete:
            quality = "source_incomplete"
        elif qualified or verified:
            quality = "technically_qualified"
        else:
            quality = "processed"

        return quality

    def _maybe_finalize(
        self, state: ScanState, *, allow_verified_refresh: bool = False
    ) -> None:
        if not self._persist:
            return
        if (
            state.status in {"budget_exhausted", "completed_no_results"}
            or _has_budget_exhausted_symbols(state)
            or _scan_analyzed_count(state) == 0
        ):
            return
        publishable_status = {
            "completed_processing",
            "verified_ready",
        }
        publishable_quality = {
            "technically_qualified",
            "verified_ready",
            "source_incomplete",
            "processed",
        }
        refreshing_verified = (
            state.status == "verified_ready" and allow_verified_refresh
        )
        if not refreshing_verified:
            if state.status not in publishable_status:
                return
            if state.quality_status not in publishable_quality:
                return
        from app.services.tw_research.persistence import finalize_verified_snapshot

        # Refresh path: keep verified status so finalize accepts the ledger.
        if refreshing_verified:
            state.quality_status = "verified_ready"

        finalized = finalize_verified_snapshot(state, user_id=state.user_id)
        if finalized is None and state.status != "failed":
            # Never advertise verified without a snapshot row.
            note = "finalize_deferred_or_failed"
            if note not in state.notes:
                state.notes.append(note)
            self._persist_scan(state)

    def _require_durable_repository(self, *, scan_id: str, operation: str):
        from app.repositories.tw_research_repository import tw_research_repository

        if not tw_research_repository.is_available():
            raise TwResearchDurableStoreError(
                _DURABLE_POSTGRES_UNAVAILABLE,
                scan_id=scan_id,
                operation=operation,
            )
        return tw_research_repository

    def _run_durable(
        self,
        *,
        scan_id: str,
        operation: str,
        action: Callable[[], Any],
        failure_note: str | None = None,
        state: ScanState | None = None,
    ) -> Any:
        """Execute a durable repository call; never fall back to memory on error."""
        try:
            return action()
        except Exception as exc:  # noqa: BLE001 — surface as retryable durable failure
            logger.exception(
                "tw_research durable %s failed scan_id=%s",
                operation,
                scan_id,
            )
            if failure_note is not None and state is not None:
                from app.services.tw_research.persistence import mark_persist_failure

                mark_persist_failure(state, f"{failure_note}:{type(exc).__name__}")
            raise TwResearchDurableStoreError(
                f"Durable {operation} failed ({type(exc).__name__}).",
                scan_id=scan_id,
                operation=operation,
            ) from exc

    def _first_open_symbol_index(self, state: ScanState) -> int:
        """Index of the first universe symbol without a non-retryable result."""
        for index, stock_id in enumerate(state.stock_ids):
            record = state.records.get(stock_id)
            if record is None:
                return index
            if record.rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON:
                return index
        return len(state.stock_ids)

    def _clear_budget_exhausted_symbols(self, state: ScanState) -> list[str]:
        """Drop retryable budget-exhausted rows so a new window can reclaim them."""
        with self._lock:
            cleared: list[str] = [
                stock_id
                for stock_id, record in state.records.items()
                if record.rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON
            ]
            for stock_id in cleared:
                record = state.records.pop(stock_id)
                if record.checkpoint is not None:
                    self._checkpoints.discard(record.checkpoint)
                else:
                    self._checkpoints.discard(
                        (
                            state.trading_day,
                            state.universe_version,
                            state.calculation_version,
                            stock_id,
                        )
                    )
        if cleared and self._persist:
            repo = self._require_durable_repository(
                scan_id=state.scan_id, operation="delete_budget_exhausted_symbols"
            )
            self._run_durable(
                scan_id=state.scan_id,
                operation="delete_budget_exhausted_symbols",
                action=lambda: repo.delete_symbol_results_by_rejection(
                    state.scan_id,
                    rejection_reason=HISTORY_BUDGET_EXHAUSTED_REASON,
                ),
                state=state,
            )
        return cleared

    def _invoke_history_loader(
        self,
        stock: StockRecord,
        limit: int,
        *,
        max_month_fetches: int,
    ) -> tuple[list[CandleRecord], int, HistoryFetchStats | None]:
        """Call the injected HistoryLoader and capture per-call fetch stats.

        Clears any prior ContextVar stash before the call so a failed previous
        symbol cannot leak into this one. Custom loaders that do not publish
        stats yield ``None`` (unknown provenance) rather than inherited data.
        """
        _LAST_HISTORY_FETCH_STATS.set(None)
        try:
            candles, months_used = self._history_loader(
                stock, limit, max_month_fetches=max_month_fetches
            )
            stats = _LAST_HISTORY_FETCH_STATS.get()
            return candles, months_used, stats
        finally:
            # Always drop thread-local stash — stats travel via the return value.
            _LAST_HISTORY_FETCH_STATS.set(None)

    def _load_history_single_flight(
        self,
        state: ScanState,
        stock: StockRecord,
        *,
        remaining_budget: int,
    ) -> tuple[list[CandleRecord], int, HistoryFetchStats | None]:
        """Deduplicate compatible upstream OHLCV backfills across pods (#329).

        Short DB transactions acquire/renew/complete a fenced lease. Waiting
        workers poll with bounded backoff. A ``ready`` marker is never treated as
        proof of coverage — waiters validate persisted bars first and only then
        load with budget 0. Incomplete ready/incomplete markers force
        re-coordination before any positive upstream budget is spent.

        Returns ``(candles, months_attempted, fetch_stats)``. ``fetch_stats`` is
        ``None`` when the loader did not publish verified metadata.
        """
        limit = PREFERRED_DAILY_HISTORY_LIMIT
        if not self._persist:
            return self._invoke_history_loader(
                stock, limit, max_month_fetches=remaining_budget
            )

        from app.repositories.tw_research_repository import tw_research_repository

        if not tw_research_repository.is_available():
            _LAST_HISTORY_FETCH_STATS.set(None)
            raise TwResearchDurableStoreError(
                "Durable history flight coordination requires PostgreSQL.",
                scan_id=state.scan_id,
                operation="history_flight",
            )

        # Warm path: validated store coverage needs no flight / no upstream.
        if stored_history_covers_requirement(
            stock, limit=limit, expect_through=state.trading_day
        ):
            return self._invoke_history_loader(stock, limit, max_month_fetches=0)

        flight_key, compatibility = history_flight_identity(
            stock.id,
            limit=limit,
            expect_through=state.trading_day,
        )
        owner_token = f"{state.scan_id}:{uuid4().hex[:12]}"
        acquired_generation, ready_result = self._await_history_flight(
            tw_research_repository,
            state,
            stock,
            limit=limit,
            flight_key=flight_key,
            compatibility=compatibility,
            owner_token=owner_token,
        )
        if ready_result is not None:
            return ready_result

        if acquired_generation is None:
            _LAST_HISTORY_FETCH_STATS.set(None)
            raise TwResearchHistoryCoordinationError(
                "History flight acquired without a generation; retry reclaim.",
                scan_id=state.scan_id,
                stock_id=stock.id,
            )
        stop_renew = Event()
        renew_state: dict[str, Any] = {"stale": False, "consecutive_failures": 0}

        def _renew_loop() -> None:
            self._renew_history_flight_loop(
                tw_research_repository,
                stock,
                stop_renew=stop_renew,
                renew_state=renew_state,
                flight_key=flight_key,
                owner_token=owner_token,
                generation=acquired_generation,
            )

        renew_thread = Thread(
            target=_renew_loop, name="tw-history-flight-renew", daemon=True
        )
        renew_thread.start()
        success = False
        coverage_complete = False
        candles: list[CandleRecord] = []
        months_used = 0
        fetch_stats: HistoryFetchStats | None = None
        try:
            candles, months_used, fetch_stats = self._invoke_history_loader(
                stock, limit, max_month_fetches=remaining_budget
            )
            success = True
            coverage_complete = stored_history_covers_requirement(
                stock, limit=limit, expect_through=state.trading_day
            )
        finally:
            stop_renew.set()
            renew_thread.join(timeout=1.0)
            self._complete_history_flight(
                tw_research_repository,
                stock,
                renew_state=renew_state,
                flight_key=flight_key,
                owner_token=owner_token,
                generation=acquired_generation,
                success=success,
                coverage_complete=coverage_complete,
            )
        if renew_state["stale"]:
            # Ownership lost during fetch: do not return a coordinated success
            # that would drive screening/persistence under a stolen lease.
            # Loader stats (if any) are discarded with the failed coordination.
            _LAST_HISTORY_FETCH_STATS.set(None)
            raise TwResearchHistoryCoordinationError(
                "History flight lease lost or uncertain during upstream fetch; "
                "retry after reclaim.",
                scan_id=state.scan_id,
                stock_id=stock.id,
            )
        return candles, months_used, fetch_stats

    def _acquire_history_flight_claim(
        self,
        repository: Any,
        state: ScanState,
        stock: StockRecord,
        *,
        flight_key: str,
        compatibility: str,
        owner_token: str,
    ) -> dict[str, Any]:
        try:
            return repository.acquire_history_flight(
                flight_key=flight_key,
                stock_id=stock.id,
                compatibility_key=compatibility,
                owner_token=owner_token,
                lease_seconds=HISTORY_FLIGHT_LEASE_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001
            _LAST_HISTORY_FETCH_STATS.set(None)
            raise TwResearchDurableStoreError(
                f"History flight acquire failed ({type(exc).__name__}).",
                scan_id=state.scan_id,
                operation="history_flight",
            ) from exc

    def _await_history_flight(
        self,
        repository: Any,
        state: ScanState,
        stock: StockRecord,
        *,
        limit: int,
        flight_key: str,
        compatibility: str,
        owner_token: str,
    ) -> tuple[
        int | None,
        tuple[list[CandleRecord], int, HistoryFetchStats | None] | None,
    ]:
        """Poll for flight ownership; returns ``(generation, None)`` or ``(None, loaded)``."""
        deadline = time.monotonic() + HISTORY_FLIGHT_WAIT_MAX_SECONDS
        sleep_for = HISTORY_FLIGHT_POLL_INITIAL_SECONDS
        while True:
            claim = self._acquire_history_flight_claim(
                repository,
                state,
                stock,
                flight_key=flight_key,
                compatibility=compatibility,
                owner_token=owner_token,
            )
            status = str(claim.get("status") or "")
            if status == "acquired":
                return int(claim["generation"]), None
            if status == "ready" and stored_history_covers_requirement(
                stock, limit=limit, expect_through=state.trading_day
            ):
                return None, self._invoke_history_loader(
                    stock, limit, max_month_fetches=0
                )
            # Misleading/expired ready without coverage — keep waiting or reclaim.
            if time.monotonic() >= deadline:
                claim = self._acquire_history_flight_claim(
                    repository,
                    state,
                    stock,
                    flight_key=flight_key,
                    compatibility=compatibility,
                    owner_token=owner_token,
                )
                if claim.get("status") == "acquired":
                    return int(claim["generation"]), None
                # Still busy without validated coverage: do not persist a
                # definitive source_incomplete outcome for a temporary wait.
                _LAST_HISTORY_FETCH_STATS.set(None)
                raise TwResearchHistoryCoordinationError(
                    "History flight wait timed out without ownership or "
                    "validated coverage; retry after the leader finishes.",
                    scan_id=state.scan_id,
                    stock_id=stock.id,
                )
            time.sleep(sleep_for)
            sleep_for = min(sleep_for * 2, HISTORY_FLIGHT_POLL_MAX_SECONDS)

    @staticmethod
    def _renew_history_flight_loop(
        repository: Any,
        stock: StockRecord,
        *,
        stop_renew: Event,
        renew_state: dict[str, Any],
        flight_key: str,
        owner_token: str,
        generation: int,
    ) -> None:
        while not stop_renew.wait(HISTORY_FLIGHT_RENEW_INTERVAL_SECONDS):
            try:
                renewed = repository.renew_history_flight(
                    flight_key=flight_key,
                    owner_token=owner_token,
                    generation=generation,
                    lease_seconds=HISTORY_FLIGHT_LEASE_SECONDS,
                )
            except Exception:  # noqa: BLE001 — bound consecutive outages
                renew_state["consecutive_failures"] = (
                    int(renew_state["consecutive_failures"]) + 1
                )
                logger.warning(
                    "tw_research history flight renew failed",
                    exc_info=True,
                    extra={
                        "stock_id": stock.id,
                        "flight_key": flight_key,
                        "consecutive_failures": renew_state["consecutive_failures"],
                    },
                )
                if (
                    int(renew_state["consecutive_failures"])
                    >= HISTORY_FLIGHT_MAX_CONSECUTIVE_RENEW_FAILURES
                ):
                    # Fail closed: lease may already be stolen; do not publish ready.
                    renew_state["stale"] = True
                    return
                continue
            renew_state["consecutive_failures"] = 0
            if not renewed.get("ok"):
                renew_state["stale"] = True
                return

    @staticmethod
    def _complete_history_flight(
        repository: Any,
        stock: StockRecord,
        *,
        renew_state: dict[str, Any],
        flight_key: str,
        owner_token: str,
        generation: int,
        success: bool,
        coverage_complete: bool,
    ) -> None:
        try:
            # Stale / ownership-uncertain leaders must not publish ready.
            # In-flight HTTP may already have persisted bars idempotently;
            # coordination fails closed so waiters re-acquire before more
            # upstream work rather than trusting a false ready marker.
            if renew_state["stale"]:
                repository.complete_history_flight(
                    flight_key=flight_key,
                    owner_token=owner_token,
                    generation=generation,
                    success=False,
                    coverage_complete=False,
                )
            else:
                repository.complete_history_flight(
                    flight_key=flight_key,
                    owner_token=owner_token,
                    generation=generation,
                    success=success,
                    coverage_complete=coverage_complete,
                )
        except Exception:  # noqa: BLE001 — lease expiry recovers
            logger.warning(
                "tw_research history flight complete failed",
                exc_info=True,
                extra={"stock_id": stock.id, "flight_key": flight_key},
            )

    def _claim_batch_ids(
        self, state: ScanState, *, batch_size: int
    ) -> list[str] | None:
        """Reserve next symbol slice; None means already complete.

        When ``persist=True``, reservations must succeed in PostgreSQL. Failures
        raise ``TwResearchDurableStoreError`` and never fall back to memory.
        """
        # budget_exhausted is handled before claim (explicit resume required).
        terminal = {"completed_processing", "completed_no_results", "verified_ready"}
        if not self._persist:
            with self._lock:
                if state.status in terminal and state.cursor >= len(state.stock_ids):
                    return None
                if state.status == "queued":
                    state.status = "running"
                cursor = state.cursor
                batch_ids = list(state.stock_ids[cursor : cursor + batch_size])
                state.cursor = cursor + len(batch_ids)
                self._persist_scan(state)
                return batch_ids

        repo = self._require_durable_repository(
            scan_id=state.scan_id, operation="claim_scan_batch"
        )
        claimed = self._run_durable(
            scan_id=state.scan_id,
            operation="claim_scan_batch",
            action=lambda: repo.claim_scan_batch(
                state.scan_id,
                batch_size=batch_size,
                terminal_statuses=terminal,
                max_in_flight=DEFAULT_MAX_IN_FLIGHT_SCAN_BATCHES,
            ),
        )
        if claimed is None:
            raise TwResearchDurableStoreError(
                "Durable scan row missing for claim.",
                scan_id=state.scan_id,
                operation="claim_scan_batch",
            )
        if claimed.get("cancelled"):
            raise TwResearchConflictError(
                "Technical scan was cancelled and cannot accept batches.",
                scan_id=state.scan_id,
                operation="run_batch",
                code="technical_scan_cancelled",
            )
        if claimed.get("admission_denied"):
            raise TwResearchAdmissionError(
                "Too many in-flight Taiwan research batches; retry after a lease expires.",
                scan_id=state.scan_id,
                operation="run_batch",
                in_flight=int(claimed.get("in_flight") or 0),
                limit=int(claimed.get("limit") or DEFAULT_MAX_IN_FLIGHT_SCAN_BATCHES),
            )
        # Pull peer-worker symbol results / counters before processing.
        self._hydrate_state_from_durable(state)
        with self._lock:
            reserved_from = int(claimed.get("reserved_from", state.cursor))
            batch_ids = list(claimed.get("batch_ids") or [])
            # In-memory cursor tracks the reservation end for timeout rewind.
            state.cursor = reserved_from + len(batch_ids)
            state.status = claimed["scan"]["status"]  # type: ignore[assignment]
            state.scan_lease_generation = int(
                claimed.get("lease_generation")
                or claimed["scan"].get("scan_lease_generation")
                or 0
            )
            state.updated_at = datetime.now(TAIPEI).isoformat()
        if claimed.get("already_complete"):
            return None
        if claimed.get("lease_held"):
            return []
        return batch_ids

    def _claim_enrichment_ids(
        self, state: ScanState, *, batch_size: int
    ) -> tuple[list[str], int]:
        if not self._persist:
            with self._lock:
                pending = [
                    stock_id
                    for stock_id in state.qualified_ids
                    if stock_id in state.records
                    and state.records[stock_id].enrichment is None
                ]
                remaining_budget = state.max_enrichments_per_run - state.enrichments_run
                batch_ids = pending[: min(batch_size, max(0, remaining_budget))]
                return batch_ids, remaining_budget

        repo = self._require_durable_repository(
            scan_id=state.scan_id, operation="claim_enrichment_batch"
        )
        claimed = self._run_durable(
            scan_id=state.scan_id,
            operation="claim_enrichment_batch",
            action=lambda: repo.claim_enrichment_batch(
                state.scan_id, batch_size=batch_size
            ),
        )
        if claimed is None:
            raise TwResearchDurableStoreError(
                "Durable scan row missing for enrichment claim.",
                scan_id=state.scan_id,
                operation="claim_enrichment_batch",
            )
        if claimed.get("cancelled"):
            raise TwResearchConflictError(
                "Technical scan was cancelled and cannot accept enrichment batches.",
                scan_id=state.scan_id,
                operation="run_enrichment_batch",
                code="technical_scan_cancelled",
            )
        self._hydrate_state_from_durable(state)
        with self._lock:
            state.enrich_cursor = int(claimed["scan"]["enrich_cursor"])
            state.enrichments_run = int(
                claimed["scan"].get("enrichments_run", state.enrichments_run)
            )
            state.enrich_lease_generation = int(
                claimed.get("lease_generation")
                or claimed["scan"].get("enrich_lease_generation")
                or 0
            )
            remaining = int(claimed["remaining_budget"])
            if claimed.get("lease_held"):
                return [], remaining
            pending = list(claimed.get("batch_ids") or [])
        return pending, remaining

    def _complete_durable_enrichment(self, state: ScanState) -> None:
        if not self._persist:
            with self._lock:
                state.enrichments_run = sum(
                    1
                    for stock_id in state.qualified_ids
                    if stock_id in state.records
                    and state.records[stock_id].enrichment is not None
                )
            return
        repo = self._require_durable_repository(
            scan_id=state.scan_id, operation="complete_enrichment_batch"
        )
        lease_generation = (
            int(getattr(state, "enrich_lease_generation", 0) or 0) or None
        )
        completed = self._run_durable(
            scan_id=state.scan_id,
            operation="complete_enrichment_batch",
            action=lambda: repo.complete_enrichment_batch(
                state.scan_id,
                lease_generation=lease_generation,
            ),
            failure_note="complete_enrichment",
            state=state,
        )
        if completed is None:
            return
        with self._lock:
            state.enrich_cursor = int(completed["enrich_cursor"])
            state.enrichments_run = int(completed["enrichments_run"])
        # Hydrate outside self._lock: hydrate acquires the same non-reentrant lock.
        self._hydrate_state_from_durable(state)

    def _rewind_durable_cursor(self, state: ScanState) -> None:
        if not self._persist:
            return
        repo = self._require_durable_repository(
            scan_id=state.scan_id, operation="rewind_scan_cursor"
        )
        self._run_durable(
            scan_id=state.scan_id,
            operation="rewind_scan_cursor",
            action=lambda: repo.rewind_scan_cursor(
                state.scan_id, new_cursor=state.cursor, status=state.status
            ),
            failure_note="rewind_cursor",
            state=state,
        )
        self._hydrate_state_from_durable(state)

    def _complete_durable_batch(self, state: ScanState) -> None:
        if not self._persist:
            return
        repo = self._require_durable_repository(
            scan_id=state.scan_id, operation="complete_scan_batch"
        )
        lease_generation = int(getattr(state, "scan_lease_generation", 0) or 0) or None
        completed = self._run_durable(
            scan_id=state.scan_id,
            operation="complete_scan_batch",
            action=lambda: repo.complete_scan_batch(
                state.scan_id,
                status=state.status,
                lease_generation=lease_generation,
            ),
            failure_note="complete_batch",
            state=state,
        )
        if completed is None:
            return
        if completed.get("stale_lease"):
            with self._lock:
                note = "scan_batch_lease_stale_complete_rejected"
                if note not in state.notes:
                    state.notes.append(note)
            self._hydrate_state_from_durable(state)
            return
        with self._lock:
            state.cursor = int(completed["cursor"])
            state.status = completed["status"]  # type: ignore[assignment]

    def _hydrate_state_from_durable(self, state: ScanState) -> None:
        """Merge durable scan/symbol rows into the in-memory cache (multi-worker)."""
        if not self._persist:
            return
        from app.services.tw_research.persistence import load_scan_state

        loaded = load_scan_state(state.scan_id)
        if loaded is None:
            return
        with self._lock:
            state.cursor = loaded.cursor
            state.enrich_cursor = loaded.enrich_cursor
            state.status = loaded.status
            state.quality_status = loaded.quality_status
            state.upstream_month_fetches = loaded.upstream_month_fetches
            state.enrichments_run = loaded.enrichments_run
            state.enrich_lease_generation = int(
                getattr(loaded, "enrich_lease_generation", 0) or 0
            )
            state.scan_lease_generation = int(
                getattr(loaded, "scan_lease_generation", 0) or 0
            )
            state.budget_windows_opened = int(
                getattr(loaded, "budget_windows_opened", 0) or 0
            )
            state.max_upstream_month_fetches = int(
                getattr(
                    loaded,
                    "max_upstream_month_fetches",
                    state.max_upstream_month_fetches,
                )
            )
            state.max_enrichments_per_run = int(
                getattr(
                    loaded, "max_enrichments_per_run", state.max_enrichments_per_run
                )
            )
            state.active_snapshot_id = loaded.active_snapshot_id
            state.notes = list(loaded.notes)
            for stock_id, record in loaded.records.items():
                state.records[stock_id] = record
                if record.checkpoint is not None:
                    self._checkpoints.add(record.checkpoint)
            self._rebuild_aggregates_locked(state)

    def _rebuild_aggregates_locked(self, state: ScanState) -> None:
        # Persist day_pass_ids as daily-pass only; progress/snapshot derive richer
        # stage counters from symbol evidence via derive_stage_progress.
        stage = derive_stage_progress(
            stock_ids=state.stock_ids,
            records=state.records,
            calculation_version=state.calculation_version,
        )
        state.day_pass_ids = list(stage["dayPassIds"])
        state.qualified_ids = [
            stock_id
            for stock_id in state.stock_ids
            if (record := state.records.get(stock_id)) is not None
            and (
                record.readiness in {"technically_qualified", "verified_ready"}
                or is_technically_qualified(record)
            )
        ]

    def _persist_scan(self, state: ScanState, *, create: bool = False) -> None:
        if not self._persist:
            return
        from app.repositories.tw_research_repository import tw_research_repository
        from app.services.tw_research.persistence import persist_scan

        if not tw_research_repository.is_available():
            raise TwResearchDurableStoreError(
                _DURABLE_POSTGRES_UNAVAILABLE,
                scan_id=state.scan_id,
                operation="persist_scan",
            )
        if not persist_scan(state, user_id=state.user_id, create=create):
            raise TwResearchDurableStoreError(
                "Durable scan write failed.",
                scan_id=state.scan_id,
                operation="persist_scan",
            )

    def _persist_symbol(self, state: ScanState, record: SymbolScanRecord) -> None:
        if not self._persist:
            return
        from app.repositories.tw_research_repository import tw_research_repository
        from app.services.tw_research.persistence import persist_symbol

        if not tw_research_repository.is_available():
            raise TwResearchDurableStoreError(
                _DURABLE_POSTGRES_UNAVAILABLE,
                scan_id=state.scan_id,
                operation="persist_symbol",
            )
        enrich_lease_generation = None
        scan_lease_generation = None
        if record.enrichment is not None:
            # Enrichment path: fence enrichment only (independent of scan batch).
            enrich_lease_generation = (
                int(getattr(state, "enrich_lease_generation", 0) or 0) or None
            )
        else:
            # Technical screening under a claimed scan batch (generation > 0).
            # Seed rows / fixtures leave generation at 0 and remain unfenced.
            scan_lease_generation = (
                int(getattr(state, "scan_lease_generation", 0) or 0) or None
            )
        if not persist_symbol(
            state,
            record,
            enrich_lease_generation=enrich_lease_generation,
            scan_lease_generation=scan_lease_generation,
        ):
            if "scan_lease_stale_write_rejected" in state.notes:
                raise TwResearchScanLeaseStaleError(
                    f"Stale scan-batch lease rejected technical write for {record.stock_id}.",
                    scan_id=state.scan_id,
                    stock_id=record.stock_id,
                )
            raise TwResearchDurableStoreError(
                f"Durable symbol write failed for {record.stock_id}.",
                scan_id=state.scan_id,
                operation="persist_symbol",
            )


def _invoke_enricher(
    enrich_fn: Callable[..., Any],
    stock_id: str,
    *,
    calculation_now: datetime,
    prior_week52: float | None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"now": calculation_now}
    try:
        parameters = signature(enrich_fn).parameters
    except (TypeError, ValueError):
        parameters = {}
    accepts_var_kw = any(
        parameter.kind == Parameter.VAR_KEYWORD for parameter in parameters.values()
    )
    if accepts_var_kw or "prior_week52_position" in parameters:
        kwargs["prior_week52_position"] = prior_week52
    try:
        enriched = enrich_fn(stock_id, **kwargs)
        payload = enriched.as_dict() if hasattr(enriched, "as_dict") else enriched
        return (
            payload
            if isinstance(payload, dict)
            else {"stockId": stock_id, "fields": {}}
        )
    except Exception as exc:  # noqa: BLE001 — isolate per symbol
        return {
            "stockId": stock_id,
            "qualified": True,
            "error": f"symbol_error:{type(exc).__name__}",
            "fields": {},
        }


def _calculation_now(trading_day: str, *, override: datetime | None) -> datetime:
    """Anchor indicators to the scan trading day (after TW cash close).

    An explicit ``override`` is honored only when its calendar date matches
    ``trading_day`` (unit tests). Cross-day overrides are ignored so resumed
    batches cannot mix sessions under one trading-day key.
    """
    day = date.fromisoformat(trading_day)
    if override is not None and override.astimezone(TAIPEI).date() == day:
        return override.astimezone(TAIPEI)
    return datetime.combine(day, dt_time(14, 0), tzinfo=TAIPEI)


def _ensure_batch_admissible(state: ScanState, scan_id: str) -> None:
    if state.status == "cancelled":
        raise TwResearchConflictError(
            "Technical scan was cancelled and cannot accept batches.",
            scan_id=scan_id,
            operation="run_batch",
            code="technical_scan_cancelled",
        )
    if state.status == "budget_exhausted":
        # Do not silently burn zero-budget claims as HTTP 200 progress.
        raise TwResearchConflictError(
            "Scan history budget is exhausted. Open a resume window before running another batch.",
            scan_id=scan_id,
            operation="run_batch",
            code="budget_resume_required",
        )


def _apply_final_readiness(
    state: ScanState,
    record: SymbolScanRecord,
    *,
    daily_coverage_ok: bool,
    monthly_coverage_ok: bool,
) -> None:
    # Keep rejections and monthly-first coverage gates (e.g. monthly_coverage_unverified).
    if record.readiness in ("rejected", "source_incomplete"):
        return
    monthly_first = is_monthly_first_calculation(state.calculation_version)
    if (
        monthly_first
        and record.monthly
        and (record.monthly.get("quality") or "") != "ok"
        and record.stage == "A"
    ):
        # Incomplete monthly history is not a screening fail.
        record.readiness = "source_incomplete"
        return
    use_monthly_coverage = record.stage == "B" or (
        monthly_first and record.monthly is not None
    )
    record.readiness = derive_readiness(
        stage=record.stage,
        daily_pass=(record.daily or {}).get("passStatus"),
        monthly_pass=(record.monthly or {}).get("passStatus")
        if record.monthly
        else None,
        daily_coverage_ok=daily_coverage_ok,
        monthly_coverage_ok=monthly_coverage_ok
        if use_monthly_coverage
        else daily_coverage_ok,
        rejection_reason=record.rejection_reason,
    )


def _scan_candidate_provenance(
    candidate_provenance: dict[str, Any] | None,
    *,
    day: str,
    calc_version: str,
    resolved: ResolvedUniverse,
) -> dict[str, Any] | None:
    provenance = dict(candidate_provenance) if candidate_provenance else None
    if provenance is None:
        return None
    provenance.setdefault("tradingDay", day)
    provenance.setdefault("calculationVersion", calc_version)
    provenance.setdefault("stageOrder", stage_order_for_calculation(calc_version))
    provenance.setdefault("universeVersion", resolved.universe_version)
    provenance.setdefault("approvedStockIds", list(resolved.stock_ids))
    if is_monthly_first_calculation(calc_version):
        provenance.setdefault(
            "dailyContinuationPolicy",
            MONTHLY_FIRST_DAILY_CONTINUATION_POLICY,
        )
    return provenance


def _expect_through_day(trading_day: str) -> date | None:
    try:
        return date.fromisoformat(trading_day)
    except ValueError:
        return None


def _daily_coverage_payload(daily_coverage: Any) -> dict[str, Any]:
    return {
        "ok": daily_coverage.ok,
        "reason": daily_coverage.reason,
        "barCount": daily_coverage.bar_count,
        "missingTradingDays": list(daily_coverage.missing_trading_days),
        "duplicateDates": list(daily_coverage.duplicate_dates),
        "invalidBars": daily_coverage.invalid_bars,
        "priceBasis": daily_coverage.price_basis,
    }


def _daily_override_ids(state: ScanState) -> set[str]:
    provenance = state.candidate_provenance or {}
    raw_overrides = provenance.get("dailyOverrideIds") or provenance.get(
        "daily_override_ids"
    )
    if isinstance(raw_overrides, (list, tuple, set)):
        return {str(item).strip().upper() for item in raw_overrides if item}
    return set()


def _has_budget_exhausted_symbols(state: ScanState) -> bool:
    return any(
        record.rejection_reason == HISTORY_BUDGET_EXHAUSTED_REASON
        for record in state.records.values()
    )


def _deferred_budget_record(
    base: SymbolScanRecord,
    *,
    candles: list[CandleRecord],
    completed: list[CandleRecord],
    now: datetime,
    truncated: bool,
    blocked: bool,
) -> SymbolScanRecord | None:
    """Build a resumable result when the fetch budget left history incomplete."""
    coverage = dict(base.coverage or {})
    if not (blocked and not candles):
        if not truncated:
            return None
        monthly_count = len(assemble_monthly_candles(completed, now=now))
        if monthly_count >= MIN_MONTHLY_BARS_FOR_MACD_KD:
            return None
        coverage["monthly"] = {
            "ok": False,
            "reason": HISTORY_BUDGET_EXHAUSTED_REASON,
            "barCount": monthly_count,
            "missingTradingDays": [],
        }
    return replace(
        base,
        stage="rejected",
        readiness="rejected",
        technical_stage=TECHNICAL_STAGE_DEFERRED,
        rejection_reason=HISTORY_BUDGET_EXHAUSTED_REASON,
        daily=None,
        coverage=coverage,
    )


def _scan_analyzed_count(state: ScanState) -> int:
    """Symbols that count as verified analyzed evidence."""
    return sum(1 for record in state.records.values() if symbol_was_analyzed(record))


def _monthly_technical_stage(pass_status: str | None) -> str:
    if pass_status == "pass":
        return TECHNICAL_STAGE_MONTHLY_PASS
    if pass_status == "fail":
        return TECHNICAL_STAGE_MONTHLY_FAIL
    return TECHNICAL_STAGE_MONTHLY_UNKNOWN


def _daily_technical_stage(pass_status: str | None) -> str:
    if pass_status == "pass":
        return TECHNICAL_STAGE_DAILY_PASS
    if pass_status == "fail":
        return TECHNICAL_STAGE_DAILY_FAIL
    return TECHNICAL_STAGE_DAILY_UNKNOWN


def _monthly_skip_reason(monthly_coverage_ok: bool, monthly_quality: str | None) -> str:
    if not monthly_coverage_ok:
        return "monthly_coverage_unverified"
    if monthly_quality != "ok":
        return "monthly_indicators_incomplete"
    return "monthly_screen_failed"


def _snapshot_dict(
    snapshot: MacdKdSnapshot,
    *,
    history_provenance: HistoryProvenance | None = None,
) -> dict[str, Any]:
    source_provider = snapshot.source_provider
    cache_location = snapshot.history_cache_location
    history_origin = snapshot.history_origin
    if history_provenance is not None:
        source_provider = history_provenance.source_provider
        cache_location = history_provenance.history_cache_location
        history_origin = history_provenance.history_origin
    return {
        "asOf": snapshot.as_of,
        "dif": snapshot.dif,
        "signal": snapshot.signal,
        "osc": snapshot.osc,
        "k": snapshot.k,
        "d": snapshot.d,
        "passStatus": snapshot.pass_status,
        "executionStatus": snapshot.pass_status,
        "quality": snapshot.quality,
        "priceBasis": snapshot.price_basis,
        "calculationVersion": snapshot.calculation_version,
        "barCount": snapshot.bar_count,
        "timeframe": snapshot.timeframe,
        "sourceProvider": source_provider,
        "historyCacheLocation": cache_location,
        "historyOrigin": history_origin,
        "firstBarAsOf": snapshot.first_bar_as_of,
        "lastBarAsOf": snapshot.last_bar_as_of,
        "calculatedAt": snapshot.calculated_at,
    }


def _not_run_daily_payload(
    *,
    reason: str,
    monthly_quality: str | None = None,
    override_available: bool = False,
) -> dict[str, Any]:
    """Daily MACD/KD intentionally skipped (#338). Not a technical fail."""
    from app.services.tw_research.constants import (
        CALCULATION_VERSION_MONTHLY_FIRST,
        DAILY_NOT_RUN_BY_DESIGN,
        MONTHLY_FIRST_DAILY_CONTINUATION_POLICY,
        PRICE_BASIS,
    )

    return {
        "asOf": None,
        "dif": None,
        "signal": None,
        "osc": None,
        "k": None,
        "d": None,
        "passStatus": None,
        "executionStatus": DAILY_NOT_RUN_BY_DESIGN,
        "quality": "unavailable",
        "priceBasis": PRICE_BASIS,
        "calculationVersion": CALCULATION_VERSION_MONTHLY_FIRST,
        "barCount": 0,
        "timeframe": "daily",
        "reason": reason,
        "continuationPolicy": MONTHLY_FIRST_DAILY_CONTINUATION_POLICY,
        "monthlyQuality": monthly_quality,
        "analystDailyOverrideAvailable": override_available,
        "note": (
            "Daily MACD/KD was not run by design after the monthly gate; "
            "this is not a technical fail."
        ),
    }


_LAST_HISTORY_FETCH_STATS: ContextVar[HistoryFetchStats | None] = ContextVar(
    "tw_research_last_history_fetch_stats",
    default=None,
)


def _default_history_loader(
    stock: StockRecord,
    limit: int,
    *,
    max_month_fetches: int,
) -> tuple[list[CandleRecord], int]:
    from app.services.providers.tw_provider import TWProvider

    provider = quote_service.providers.get("TW") or TWProvider()
    candles, months_attempted, stats = (
        daily_price_history_service.get_daily_history_within_budget(
            stock,
            "MAX",
            limit=limit,
            provider=provider,
            max_month_fetches=max_month_fetches,
        )
    )
    # Stash honest fetch stats for provenance (HistoryLoader stays 2-tuple).
    _LAST_HISTORY_FETCH_STATS.set(stats)
    return candles, months_attempted


tw_research_scan_service = TwResearchScanService()
