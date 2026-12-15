"""Bounded first-pass research evidence for the full configured universe (#335/#336).

Collects identity + cheap market/chip/valuation evidence for **every** selected
symbol without requiring technical day+month qualification and without invoking
second-pass MACD/KD. Missing fields stay explicitly unavailable — never
fabricated. Yahoo profitability is opt-in only.
"""

from __future__ import annotations

import logging
import re
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

logger = logging.getLogger(__name__)

from app.core.log_sanitize import sanitize_log_text, sanitize_traceback
from app.models.quote import CandleRecord
from app.models.stock import StockRecord
from app.services.daily_price_history_service import daily_price_history_service
from app.services.moving_average import completed_daily_candles
from app.services.quote_service import quote_service
from app.services.tw_institutional_service import (
    TaiwanInstitutionalInvestorsResult,
    tw_institutional_service,
)
from app.services.tw_margin_short_service import (
    TaiwanMarginShortResult,
    tw_margin_short_service,
)
from app.services.collector_deadline import (
    CollectorDeadlineExceeded,
    check_collector_deadline,
    collector_deadline_scope,
)
from app.services.tw_ownership_concentration_service import (
    TaiwanOwnershipConcentrationResult,
    tw_ownership_concentration_service,
)
from app.services.tw_research.constants import (
    FIRST_PASS_VERSION,
    PREFERRED_DAILY_HISTORY_LIMIT,
    PRICE_BASIS,
)
from app.services.tw_research.enrichment import (
    ProvenanceField,
    _enrich_institutional,
    _enrich_margin,
    _enrich_ownership,
    _enrich_valuation,
    EnrichmentResult,
)
from app.services.tw_research.price_basis import (
    RelativePriceBasisEvidence,
    evaluate_relative_price_basis,
)
from app.services.tw_research.universe import resolve_universe, UniverseSelector

StockLoader = Callable[[str], StockRecord | None]
HistoryCandlesLoader = Callable[[StockRecord], list[CandleRecord]]
InstitutionalLoader = Callable[[str, int], TaiwanInstitutionalInvestorsResult]
MarginLoader = Callable[[str, int], TaiwanMarginShortResult]
OwnershipLoader = Callable[[str], TaiwanOwnershipConcentrationResult]
KeyStatsLoader = Callable[[str], dict[str, object] | None]
ProfitabilityLoader = Callable[[str], dict[str, object] | None]
ThemeKeysLoader = Callable[[str], list[str]]

COLLECTOR_DEADLINE_EXCEEDED_REASON = "collector_deadline_exceeded"
_PRICE_BASIS_SOURCE = "tw_research.price_basis"
# Soft per-symbol wall-clock limit shared by First-Pass providers (#360).
# Budget-aware start: do not begin symbol N>1 when
# elapsed + symbol_deadline > time_budget (always allow the first symbol).
# Soft deadline cannot interrupt blocked I/O, so one in-flight symbol may still
# overrun; hard backstops remain curl 150s < Job 180s < lease 300s.
DEFAULT_SYMBOL_DEADLINE_SECONDS = 45.0

# Per-step companion fields produced by the same enrich helper (#394).
# Outputs are copied only when THAT step is reused — never from another step.
STEP_OUTPUTS: Mapping[str, tuple[str, ...]] = {
    "institutional_5d": (),
    "margin": ("margin_utilization",),
    "tdcc_holders_ge_400_lots": (),
    "official_pe": ("official_pb", "official_dividend_yield", "ttm_eps", "peg"),
}

# Stable per-symbol field set for completed first-pass payloads (#394).
CANONICAL_FIRST_PASS_FIELDS: frozenset[str] = frozenset(
    {
        "debt_metrics",
        "gross_operating_net_margins",
        "historical_pe_pb_range",
        "institutional_5d",
        "latest_completed_close",
        "margin",
        "margin_utilization",
        "monthly_revenue_yoy_mom",
        "official_dividend_yield",
        "official_pb",
        "official_pe",
        "operating_cash_flow",
        "peg",
        "relative_price_basis",
        "second_pass_macd_kd",
        "tdcc_holders_ge_400_lots",
        "ttm_eps",
    }
)

# Permanent / non-retryable field reason markers (substring match, lowercased).
# programming_error is a distinct class (see classify_field_reason) — not listed here.
_PERMANENT_FIELD_REASON_MARKERS = (
    "adapter_missing",
    "adapter_not_implemented",
    "not_implemented",
    "not_fetched",
    "synthetic_forbidden",
    "deferred_to_separate",
    "verified_eps_growth",
    "official_pb_not_present",
    "official_pb_not_retrieved",
    "official_yield_not_present",
    "official_yield_not_retrieved",
    "official_pe_no_recent_snapshot",
    "official_pe_symbol_not_in_snapshot",
    "same_definition_historical",
    "cash_flow_adapter",
    "balance_sheet_adapter",
    "real_monthly_revenue",
    "profitability_payload_empty",
    "stored_history_empty",
    "not_in_catalog",
    "unsupported",
    "permanently_unavailable",
)

_RETRYABLE_FIELD_CLASSES = frozenset(
    {
        "rate_limited",
        "timeout",
        "transient",
        "provider_validation",
        "stale",
    }
)

# Infrastructure / coordination failures must fail closed — never become
# ProvenanceField(status="unavailable") market-data gaps.
_INFRA_EXC_TYPE_NAMES = frozenset(
    {
        "OperationalError",
        "DBAPIError",
        "IntegrityError",
        "DataError",
        "InternalError",
        "InterfaceError",
        "DatabaseError",
        "SQLAlchemyError",
        "PendingRollbackError",
        "InvalidRequestError",
        "StatementError",
        "TwResearchDurableStoreError",
        "FirstPassDurableUnavailable",
        "FirstPassJobError",
        "ResearchMembershipUnavailable",
    }
)


def is_infrastructure_failure(exc: BaseException) -> bool:
    """True when ``exc`` is a DB/coordination failure, not a market-data fault."""
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        name = type(current).__name__
        module = str(getattr(type(current), "__module__", "") or "")
        if name in _INFRA_EXC_TYPE_NAMES:
            return True
        if module.startswith(("sqlalchemy.", "psycopg")):
            return True
        if "sqlalchemy" in module and "Error" in name:
            return True
        # Explicit markers used by durable first-pass / scan layers.
        if getattr(current, "operation", None) in {
            "persist_scan",
            "persist_symbol",
            "claim_first_pass_batch",
            "complete_first_pass_batch",
            "first_pass_snapshot",
            "create_first_pass_job",
        }:
            return True
        current = current.__cause__ or current.__context__
    return False


@dataclass
class FirstPassSymbolRecord:
    stock_id: str
    stock_name: str | None
    name_status: Literal["ok", "unavailable"]
    name_source: str
    exchange: str | None
    market: str | None
    sector_theme_keys: list[str]
    first_pass_version: str = FIRST_PASS_VERSION
    fields: dict[str, ProvenanceField] = field(default_factory=dict)
    relative_price_basis: dict[str, Any] | None = None
    completeness: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stockId": self.stock_id,
            "stockName": self.stock_name,
            "nameStatus": self.name_status,
            "nameSource": self.name_source,
            "exchange": self.exchange,
            "market": self.market,
            "sectorThemeKeys": list(self.sector_theme_keys),
            "firstPassVersion": self.first_pass_version,
            "error": self.error,
            "fields": {key: asdict(value) for key, value in self.fields.items()},
            "relativePriceBasis": self.relative_price_basis,
            "completeness": self.completeness,
        }


@dataclass
class FirstPassBatchResult:
    first_pass_version: str
    universe_version: str
    requested_count: int
    collected_count: int
    deduped_count: int
    records: list[FirstPassSymbolRecord]
    coverage_summary: dict[str, Any]
    notes: list[str]
    budget_stopped: bool = False
    released_unstarted: list[str] = field(default_factory=list)
    duration_ms: int = 0
    lease_lost: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "firstPassVersion": self.first_pass_version,
            "universeVersion": self.universe_version,
            "requestedCount": self.requested_count,
            "collectedCount": self.collected_count,
            "dedupedCount": self.deduped_count,
            "records": [record.as_dict() for record in self.records],
            "coverageSummary": self.coverage_summary,
            "notes": list(self.notes),
            "budgetStopped": self.budget_stopped,
            "releasedUnstarted": list(self.released_unstarted),
            "durationMs": self.duration_ms,
            "leaseLost": self.lease_lost,
        }


_PROVIDER_DIAG_KEYS = (
    "requests",
    "timeouts",
    "retries",
    "rate_limited",
    "cache_hits",
    "cache_misses",
    "bytes",
)


def provider_budget_delta(
    before: Mapping[str, Mapping[str, float | int]] | None,
    after: Mapping[str, Mapping[str, float | int]] | None,
    *,
    max_providers: int = 8,
) -> dict[str, dict[str, int]]:
    """Non-negative per-provider counter deltas; capped provider count."""
    before_map = dict(before or {})
    after_map = dict(after or {})
    names = sorted(set(before_map) | set(after_map))
    providers: dict[str, dict[str, int]] = {}
    for index, name in enumerate(names):
        if index >= max_providers:
            break
        prev = dict(before_map.get(name) or {})
        nxt = dict(after_map.get(name) or {})
        delta = {
            key: max(0, int(nxt.get(key) or 0) - int(prev.get(key) or 0))
            for key in _PROVIDER_DIAG_KEYS
        }
        if any(delta.values()):
            providers[str(name)[:64]] = delta
    return providers


def bounded_provider_diagnostics(
    *,
    before: Mapping[str, Mapping[str, float | int]] | None = None,
    after: Mapping[str, Mapping[str, float | int]] | None = None,
    last_http: Any | None = None,
) -> dict[str, Any]:
    """Sanitized per-symbol provider deltas (not batch-cumulative totals)."""
    diagnostics: dict[str, Any] = {
        "providers": provider_budget_delta(before, after),
        "capturedAt": datetime.now(UTC).isoformat(),
    }
    if last_http is not None:
        diagnostics["lastHttp"] = {
            "classification": getattr(last_http, "classification", None),
            "statusCode": getattr(last_http, "status_code", None),
            "retryAfterSeconds": getattr(last_http, "retry_after_seconds", None)
            or getattr(last_http, "retry_after", None),
        }
    return diagnostics


def provider_exception_reason(exc: BaseException) -> str:  # NOSONAR(S3776) pre-existing classifier branches
    """Classify a provider exception into a durable, machine-readable reason."""
    if isinstance(exc, CollectorDeadlineExceeded):
        return COLLECTOR_DEADLINE_EXCEEDED_REASON
    name = type(exc).__name__
    text = str(exc)
    lower = f"{name} {text}".lower()
    retry_after = _extract_retry_after_seconds(exc)

    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None) if response is not None else None
    if status_code is None:
        status_code = getattr(exc, "status_code", None)
    try:
        status_int = int(status_code) if status_code is not None else None
    except (TypeError, ValueError):
        status_int = None

    # TypeError/AttributeError are almost always local contract bugs (wrong kwargs,
    # None attribute) — not provider blips. Check *before* message heuristics so a
    # TypeError whose text mentions "timeout"/"connection" is not misclassified as
    # transient (#348).
    if isinstance(exc, (TypeError, AttributeError)):
        return f"programming_error:{name}"
    # A known HTTP status is authoritative: the bare "429" text heuristic only
    # applies when no status is attached, because exception text often embeds
    # the request URL (e.g. TWSE ``date=20260429``) and would misclassify a 5xx
    # or JSON failure as a rate limit (#362 Post-D1).
    if (
        status_int == 429
        or (status_int is None and "429" in lower)
        or "rate limit" in lower
        or "too many requests" in lower
    ):
        suffix = f":retry_after={retry_after}" if retry_after is not None else ""
        return f"rate_limited:HTTP429:{name}{suffix}"
    if status_int is not None and status_int >= 500:
        return f"transient_http:{status_int}:{name}"
    if "timeout" in lower or "timed out" in lower:
        return f"transient_timeout:{name}"
    if "connection" in lower or "network" in lower or "temporarily" in lower:
        return f"transient_network:{name}"
    if "validat" in lower or "schema" in lower:
        return f"provider_validation:{name}"
    if "stale" in lower:
        return f"stale_data:{name}"
    return f"symbol_error:{name}"


def sanitize_exception_text(text: str, *, limit: int = 200) -> str:
    """Strip URL query strings and truncate — never log tokens/headers."""
    return sanitize_log_text(text, limit=limit)


def log_isolated_fault(
    *,
    stock_id: str,
    stage: str,
    source: str,
    exc: BaseException,
    reason: str,
    job_id: str | None = None,
) -> None:
    """Emit one sanitized WARNING for an isolated collector/enrichment fault.

    Never passes ``exc_info`` / the original exception to ``logging``: raw
    tracebacks can embed provider URLs with query tokens. For programming
    errors a sanitized, length-capped traceback travels in ``extra`` instead.
    """
    programming = classify_field_reason(reason) == "programming_error"
    safe = sanitize_exception_text(str(exc))
    extra: dict[str, Any] = {
        "stock_id": stock_id,
        "stage": stage,
        "field": stage,
        "source": source,
        "exc_class": type(exc).__name__,
        "reason": reason,
        "job_id": job_id,
        "fault_detail": safe,
    }
    if programming:
        extra["traceback_sanitized"] = sanitize_traceback(
            "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        )
    logger.warning(
        "first_pass_isolated_fault %s",
        safe,
        extra=extra,
        exc_info=False,
    )


def classify_field_reason(reason: str | None) -> str:
    """Map a ProvenanceField reason to a durable failure class."""
    text = str(reason or "").strip().lower()
    if not text:
        return "unknown"
    # Distinct class — never auto-retried, not lumped into permanent markers.
    if text.startswith("programming_error:"):
        return "programming_error"
    # Soft per-symbol deadline: retry on a later claim (treated like a timeout).
    if text.startswith(COLLECTOR_DEADLINE_EXCEEDED_REASON):
        return "timeout"
    if any(marker in text for marker in _PERMANENT_FIELD_REASON_MARKERS):
        return "permanent"
    if text.startswith("rate_limited") or "429" in text or "rate limit" in text:
        return "rate_limited"
    if text.startswith("transient_timeout") or "timeout" in text:
        return "timeout"
    if text.startswith(("transient_network", "transient_http")):
        return "transient"
    if text.startswith("provider_validation"):
        return "provider_validation"
    if text.startswith(("stale_data", "stale:")):
        return "stale"
    if text.startswith("symbol_error:"):
        # Legacy catch-all from earlier collectors — treat as transient so retries fire.
        return "transient"
    return "unavailable"


def field_reason_is_retryable(reason: str | None) -> bool:
    return classify_field_reason(reason) in _RETRYABLE_FIELD_CLASSES


def dominant_transient_field_error(
    fields: Mapping[str, ProvenanceField] | Mapping[str, Mapping[str, Any]],
) -> str | None:
    """Pick the most actionable transient field failure for retry metadata."""
    ranked: list[tuple[int, str]] = []
    priority = {
        "rate_limited": 0,
        "timeout": 1,
        "transient": 2,
        "provider_validation": 3,
        "stale": 4,
    }
    for key, raw in fields.items():
        if isinstance(raw, ProvenanceField):
            status = raw.status
            reason = raw.reason
        else:
            status = str(raw.get("status") or "")
            reason = raw.get("reason")
        if status not in {"unavailable", "partial"}:
            continue
        failure_class = classify_field_reason(str(reason) if reason is not None else None)
        if failure_class not in _RETRYABLE_FIELD_CLASSES:
            continue
        ranked.append((priority.get(failure_class, 9), str(reason or f"field_error:{key}")))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0])
    return ranked[0][1]


def retry_after_seconds_from_reason(reason: str | None) -> int | None:
    text = str(reason or "")
    match = re.search(r"retry_after=(\d+)", text)
    if not match:
        return None
    try:
        return max(0, int(match.group(1)))
    except ValueError:
        return None


def _extract_retry_after_seconds(exc: BaseException) -> int | None:
    for attr in ("retry_after", "retry_after_seconds"):
        value = getattr(exc, attr, None)
        if value is None:
            continue
        try:
            return max(0, int(float(value)))
        except (TypeError, ValueError):
            continue
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if not headers:
        return None
    raw = None
    try:
        raw = headers.get("Retry-After") or headers.get("retry-after")
    except Exception:  # noqa: BLE001
        raw = None
    if raw is None:
        return None
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return None


def _provenance_from_mapping(field_name: str, raw: Mapping[str, Any]) -> ProvenanceField | None:
    status = str(raw.get("status") or "")
    if status != "ok":
        return None
    return ProvenanceField(
        field=str(raw.get("field") or field_name),
        status="ok",
        source=str(raw.get("source") or "reused_prior_ok"),
        source_as_of=raw.get("source_as_of") or raw.get("sourceAsOf"),
        captured_at=str(raw.get("captured_at") or raw.get("capturedAt") or ""),
        freshness_class=str(
            raw.get("freshness_class") or raw.get("freshnessClass") or "reused"
        ),
        reason=raw.get("reason"),
        value=raw.get("value"),
    )


def _provenance_from_mapping_any_status(
    field_name: str, raw: Mapping[str, Any]
) -> ProvenanceField | None:
    """Copy a prior field preserving status/reason/source/source_as_of/captured_at (#394).

    Missing ``source`` or ``captured_at`` returns None so the whole step re-runs
    instead of inventing placeholders.
    """
    status = str(raw.get("status") or "")
    if status not in {"ok", "partial", "unavailable"}:
        return None
    source_raw = raw.get("source")
    if source_raw is None or str(source_raw).strip() == "":
        return None
    captured_raw = raw.get("captured_at")
    if captured_raw is None:
        captured_raw = raw.get("capturedAt")
    if captured_raw is None or str(captured_raw).strip() == "":
        return None
    return ProvenanceField(
        field=str(raw.get("field") or field_name),
        status=status,  # type: ignore[arg-type]
        source=str(source_raw),
        source_as_of=raw.get("source_as_of") or raw.get("sourceAsOf"),
        captured_at=str(captured_raw),
        freshness_class=str(
            raw.get("freshness_class") or raw.get("freshnessClass") or "reused"
        ),
        reason=raw.get("reason"),
        value=raw.get("value"),
    )


def _try_reuse_step(
    field_name: str,
    *,
    prior_fields: Mapping[str, Any],
    scratch: EnrichmentResult,
) -> bool:
    """Reuse a step's primary (ok-only) plus every declared STEP_OUTPUT (#394).

    Returns True when the step was reused and the caller should skip ``action()``.
    Re-runs the whole step when any declared output is missing from prior_fields
    or carries a retryable reason.
    """
    prior_raw = prior_fields.get(field_name)
    if not isinstance(prior_raw, Mapping):
        return False
    primary = _provenance_from_mapping(field_name, prior_raw)
    if primary is None:
        return False

    outputs = STEP_OUTPUTS.get(field_name, ())
    copied_outputs: list[tuple[str, ProvenanceField]] = []
    for sibling in outputs:
        sibling_raw = prior_fields.get(sibling)
        if not isinstance(sibling_raw, Mapping):
            return False
        if field_reason_is_retryable(sibling_raw.get("reason")):
            return False
        sibling_field = _provenance_from_mapping_any_status(sibling, sibling_raw)
        if sibling_field is None:
            return False
        copied_outputs.append((sibling, sibling_field))

    scratch.fields[field_name] = primary
    for sibling, sibling_field in copied_outputs:
        if sibling not in scratch.fields:
            scratch.fields[sibling] = sibling_field
    return True


def _collect_symbol_with_diagnostics(  # NOSONAR(S107) mirrors _collect_one loader fan-in
    stock_id: str,
    *,
    stock_loader: StockLoader,
    candles_loader: HistoryCandlesLoader,
    institutional_loader: InstitutionalLoader,
    margin_loader: MarginLoader,
    ownership_loader: OwnershipLoader,
    key_stats_loader: KeyStatsLoader,
    profitability_loader: ProfitabilityLoader | None,
    theme_keys_loader: ThemeKeysLoader,
    include_nonofficial_margins: bool,
    captured_at: str,
    now: datetime | None,
    previous_fields: Mapping[str, Any] | None,
    job_id: str | None,
    symbol_deadline_seconds: float | None,
    clock: Callable[[], float],
) -> FirstPassSymbolRecord:
    """Collect one symbol and attach per-symbol provider budget deltas (#362)."""
    from app.services.http_client import (
        clear_last_http_fetch_error,
        get_last_http_fetch_error,
        snapshot_provider_request_budget,
    )

    clear_last_http_fetch_error()
    budget_before = snapshot_provider_request_budget()
    try:
        record = _collect_one(
            stock_id,
            stock_loader=stock_loader,
            candles_loader=candles_loader,
            institutional_loader=institutional_loader,
            margin_loader=margin_loader,
            ownership_loader=ownership_loader,
            key_stats_loader=key_stats_loader,
            profitability_loader=profitability_loader,
            theme_keys_loader=theme_keys_loader,
            include_nonofficial_margins=include_nonofficial_margins,
            captured_at=captured_at,
            now=now,
            previous_fields=previous_fields,
            job_id=job_id,
            symbol_deadline_seconds=symbol_deadline_seconds,
            clock=clock,
        )
    except Exception as exc:  # noqa: BLE001 — isolate unexpected per-symbol faults
        if is_infrastructure_failure(exc):
            raise
        reason = provider_exception_reason(exc)
        log_isolated_fault(
            stock_id=stock_id,
            stage="symbol",
            source="collect_first_pass_batch",
            exc=exc,
            reason=reason,
            job_id=job_id,
        )
        record = FirstPassSymbolRecord(
            stock_id=stock_id,
            stock_name=None,
            name_status="unavailable",
            name_source="catalog",
            exchange=None,
            market=None,
            sector_theme_keys=[],
            error=reason,
        )
        record.completeness = _symbol_completeness(record)
    setattr(
        record,
        "_provider_diagnostics",
        bounded_provider_diagnostics(
            before=budget_before,
            after=snapshot_provider_request_budget(),
            last_http=get_last_http_fetch_error(),
        ),
    )
    return record


def collect_first_pass_batch(  # NOSONAR(S3776, S107) loader fan-in API; body extracted
    stock_ids: Sequence[str],
    *,
    universe_version: str | None = None,
    stock_loader: StockLoader | None = None,
    candles_loader: HistoryCandlesLoader | None = None,
    institutional_loader: InstitutionalLoader | None = None,
    margin_loader: MarginLoader | None = None,
    ownership_loader: OwnershipLoader | None = None,
    key_stats_loader: KeyStatsLoader | None = None,
    profitability_loader: ProfitabilityLoader | None = None,
    theme_keys_loader: ThemeKeysLoader | None = None,
    include_nonofficial_margins: bool = False,
    now: datetime | None = None,
    previous_fields_by_stock: Mapping[str, Mapping[str, Any]] | None = None,
    time_budget_seconds: float | None = None,
    monotonic_clock: Callable[[], float] | None = None,
    job_id: str | None = None,
    lease_renew: Callable[[], bool] | None = None,
    lease_lost_check: Callable[[], bool] | None = None,
    symbol_deadline_seconds: float | None = DEFAULT_SYMBOL_DEADLINE_SECONDS,
    on_symbol_collected: Callable[[FirstPassSymbolRecord], bool] | None = None,
) -> FirstPassBatchResult:
    """Collect first-pass evidence for a **deduplicated** ID list.

    Dedup happens before any loader call so multi-sector membership cannot
    trigger duplicate upstream work for the same symbol in one batch.

    Per-symbol failures are isolated: one stock raising does not abort the batch.
    Previously successful fields may be reused to avoid repeating expensive fetches.

    When ``time_budget_seconds`` is set, stop **before** starting a symbol once
    the batch cannot finish another full soft deadline inside the budget:
    ``elapsed + symbol_deadline_seconds > time_budget_seconds`` (always allow
    the first symbol). When ``symbol_deadline_seconds`` is ``None``, keep the
    legacy check ``elapsed >= time_budget_seconds``. Unstarted ids are returned
    in ``released_unstarted`` (attempts unchanged).

    When ``lease_renew`` is set, call it after each finished symbol. If it returns
    False the batch stops with ``lease_lost`` and that symbol is **not** handed to
    ``on_symbol_collected`` (another worker may own the lease).

    ``lease_lost_check`` (e.g. a heartbeat thread's event) is consulted before
    every symbol and again after collection, before renew/persist; when it
    reports True the remaining ids are released without persisting the
    in-flight symbol.

    ``symbol_deadline_seconds`` is a soft per-symbol limit shared by provider
    steps: once elapsed, skipped fields become unavailable with
    ``collector_deadline_exceeded`` while peer fields already collected are
    unaffected. Soft deadline cannot interrupt blocked I/O.

    ``on_symbol_collected`` runs only after a successful lease renew/check for
    crash-safe incremental persistence (#360). Return False to stop the batch
    (upsert fence / generation mismatch).
    """
    deduped = dedupe_stock_ids(stock_ids)
    loader = stock_loader or quote_service.get_catalog_stock
    themes = theme_keys_loader or (lambda sid: list(_theme_keys_for(sid)))
    version = universe_version or f"first-pass:{len(deduped)}"
    captured_at = datetime.now(UTC).isoformat()
    calculation_now = now
    prior_map = previous_fields_by_stock or {}
    records: list[FirstPassSymbolRecord] = []
    clock = monotonic_clock or time.monotonic
    started_at = clock()
    budget_stopped = False
    lease_lost = False
    released_unstarted: list[str] = []

    for index, stock_id in enumerate(deduped):
        if lease_lost_check is not None and lease_lost_check():
            lease_lost = True
            released_unstarted = list(deduped[index:])
            break
        if time_budget_seconds is not None and index > 0:
            elapsed = clock() - started_at
            budget = float(time_budget_seconds)
            if symbol_deadline_seconds is not None:
                # Ceiling: refuse a new symbol that cannot finish its soft
                # deadline inside the remaining batch budget (#360 amendment).
                if elapsed + float(symbol_deadline_seconds) > budget:
                    budget_stopped = True
                    released_unstarted = list(deduped[index:])
                    break
            elif elapsed >= budget:
                budget_stopped = True
                released_unstarted = list(deduped[index:])
                break
        record = _collect_symbol_with_diagnostics(
            stock_id,
            stock_loader=loader,
            candles_loader=candles_loader or _default_stored_candles_loader,
            institutional_loader=institutional_loader or _default_institutional,
            margin_loader=margin_loader or _default_margin,
            ownership_loader=ownership_loader or _default_ownership,
            key_stats_loader=key_stats_loader or _default_key_stats,
            profitability_loader=profitability_loader,
            theme_keys_loader=themes,
            include_nonofficial_margins=include_nonofficial_margins,
            captured_at=captured_at,
            now=calculation_now,
            previous_fields=prior_map.get(stock_id),
            job_id=job_id,
            symbol_deadline_seconds=symbol_deadline_seconds,
            clock=clock,
        )
        records.append(record)
        # Renew/check **before** incremental persist so a lost lease never writes.
        renew_failed = lease_renew is not None and not lease_renew()
        if renew_failed or (lease_lost_check is not None and lease_lost_check()):
            lease_lost = True
            released_unstarted = list(deduped[index + 1 :])
            break
        if on_symbol_collected is not None and not on_symbol_collected(record):
            lease_lost = True
            released_unstarted = list(deduped[index + 1 :])
            break

    duration_ms = int(max(0.0, (clock() - started_at) * 1000.0))
    coverage = _coverage_summary(records)
    notes = [
        "First-pass is candidate-independent evidence for the external analyst.",
        "Technical MACD/KD second-pass is intentionally not invoked here.",
        "Missing PEG/revenue/OCF/debt never become fabricated values.",
        "include_nonofficial_margins defaults false to avoid unbounded Yahoo fan-out.",
        "Stock Ticker does not decide Notion report inclusion from this pack.",
        "Per-symbol acquisition faults are isolated; batch continues for peers.",
    ]
    if budget_stopped:
        notes.append(
            f"time_budget_stopped after {len(records)} symbols; "
            f"{len(released_unstarted)} released unstarted."
        )
    if lease_lost:
        notes.append(
            f"lease_lost after {len(records)} symbols; "
            "unfenced in-flight symbol was not persisted."
        )
    return FirstPassBatchResult(
        first_pass_version=FIRST_PASS_VERSION,
        universe_version=version,
        requested_count=len(stock_ids),
        collected_count=len(records),
        deduped_count=len(deduped),
        records=records,
        coverage_summary=coverage,
        notes=notes,
        budget_stopped=budget_stopped,
        released_unstarted=released_unstarted,
        duration_ms=duration_ms,
        lease_lost=lease_lost,
    )


def collect_first_pass_for_universe(
    selector: UniverseSelector,
    *,
    stock_ids_override: Sequence[str] | None = None,
    **kwargs: Any,
) -> FirstPassBatchResult:
    """Resolve universe (dedupe) then collect first-pass evidence."""
    if stock_ids_override is not None:
        resolved_ids = _dedupe_stock_ids(stock_ids_override)
        version = f"explicit:{len(resolved_ids)}"
    else:
        resolved = resolve_universe(selector)
        resolved_ids = list(resolved.stock_ids)
        version = resolved.universe_version
    return collect_first_pass_batch(
        resolved_ids,
        universe_version=version,
        **kwargs,
    )


def _attach_monthly_revenue_field(  # NOSONAR(S3776) pre-existing revenue field branches
    scratch: EnrichmentResult,
    *,
    stock_id: str,
    captured_at: str,
) -> None:
    """Populate monthly_revenue_yoy_mom from stored official observations only."""
    if "monthly_revenue_yoy_mom" in scratch.fields:
        return
    reason = "official_monthly_revenue_not_collected"
    source = "tw_official_monthly_revenue"
    value: dict[str, object] | None = None
    source_as_of: str | None = None
    status: Literal["ok", "unavailable"] = "unavailable"
    try:
        from app.db.session import SessionLocal
        from app.services.tw_monthly_revenue.service import get_monthly_revenue_for_stock

        if SessionLocal is not None:
            with SessionLocal() as session:
                observation = get_monthly_revenue_for_stock(session, stock_id)
            if observation is not None:
                status = "ok"
                reason = None
                # Prefer canonical YYYY-MM reporting period for source_as_of.
                source_as_of = str(observation.get("reportingPeriod") or "") or None
                if not source_as_of:
                    yyyymm = str(observation.get("reportingPeriodYyyymm") or "")
                    if len(yyyymm) == 6 and yyyymm.isdigit():
                        source_as_of = f"{yyyymm[:4]}-{yyyymm[4:6]}"
                value = {
                    "reportingPeriod": observation.get("reportingPeriod"),
                    "revenueNtThousand": observation.get("revenueNtThousand"),
                    "momPercent": observation.get("momPercent"),
                    "yoyPercent": observation.get("yoyPercent"),
                    "missingFields": observation.get("missingFields") or {},
                    "stale": bool(observation.get("stale")),
                }
    except Exception as exc:  # noqa: BLE001 — keep first-pass honest on DB errors
        message = str(exc).lower()
        missing_table = (
            "no such table" in message
            or ("relation" in message and "does not exist" in message)
            or ("table" in message and "does not exist" in message)
        )
        if missing_table:
            # Migration not applied yet — honest gap, not an infrastructure outage.
            reason = "official_monthly_revenue_not_collected"
        elif is_infrastructure_failure(exc):
            # Connection / coordination faults must fail closed for retry eligibility.
            raise
        else:
            reason = f"official_monthly_revenue_read_failed:{type(exc).__name__}"
            logger.warning(
                "monthly revenue lookup failed",
                extra={
                    "event": "first_pass.monthly_revenue_read_failed",
                    "stock_id": stock_id,
                    "error_type": type(exc).__name__,
                },
            )

    scratch.fields["monthly_revenue_yoy_mom"] = ProvenanceField(
        field="monthly_revenue_yoy_mom",
        status=status,
        source=source,
        source_as_of=source_as_of,
        captured_at=captured_at,
        freshness_class="monthly_closed_month",
        reason=reason,
        value=value,
    )


def _collect_one(  # NOSONAR(S3776, S107) pre-existing collector fan-in; not restructured in #362
    stock_id: str,
    *,
    stock_loader: StockLoader,
    candles_loader: HistoryCandlesLoader,
    institutional_loader: InstitutionalLoader,
    margin_loader: MarginLoader,
    ownership_loader: OwnershipLoader,
    key_stats_loader: KeyStatsLoader,
    profitability_loader: ProfitabilityLoader | None,
    theme_keys_loader: ThemeKeysLoader,
    include_nonofficial_margins: bool,
    captured_at: str,
    now: datetime | None,
    previous_fields: Mapping[str, Any] | None = None,
    job_id: str | None = None,
    symbol_deadline_seconds: float | None = None,
    clock: Callable[[], float] | None = None,
) -> FirstPassSymbolRecord:
    stock = stock_loader(stock_id)
    if stock is None:
        record = FirstPassSymbolRecord(
            stock_id=stock_id,
            stock_name=None,
            name_status="unavailable",
            name_source="catalog",
            exchange=None,
            market=None,
            sector_theme_keys=[],
            error="not_in_catalog",
        )
        record.completeness = _symbol_completeness(record)
        return record

    name, name_status = _display_name(stock)
    record = FirstPassSymbolRecord(
        stock_id=stock.id,
        stock_name=name,
        name_status=name_status,
        name_source="catalog",
        exchange=stock.exchange,
        market=stock.market,
        sector_theme_keys=list(theme_keys_loader(stock.id)),
    )

    prior_fields = dict(previous_fields or {})

    # Reuse enrichment step helpers via a temporary EnrichmentResult.
    scratch = EnrichmentResult(stock_id=stock.id, qualified=True)
    mono = clock or time.monotonic
    deadline_at = (
        mono() + float(symbol_deadline_seconds)
        if symbol_deadline_seconds is not None
        else None
    )
    steps: list[tuple[str, str, str, Callable[[], None]]] = [
        (
            "institutional_5d",
            "tw_institutional_service",
            "quote_or_eod_day",
            lambda: _enrich_institutional(
                scratch,
                stock.id,
                loader=institutional_loader,
                captured_at=captured_at,
                symbol=stock.symbol,
            ),
        ),
        (
            "margin",
            "tw_margin_short_service",
            "quote_or_eod_day",
            lambda: _enrich_margin(
                scratch,
                stock.id,
                loader=margin_loader,
                captured_at=captured_at,
            ),
        ),
        (
            "tdcc_holders_ge_400_lots",
            "tw_ownership_concentration_service",
            "tdcc_weekly",
            # Nested ownership uses the same absolute deadline (never extends).
            # Soft deadline cannot interrupt blocked I/O; late returns are overwritten.
            lambda: _enrich_ownership_with_deadline(
                scratch,
                stock.id,
                loader=ownership_loader,
                captured_at=captured_at,
                deadline_at=deadline_at,
                clock=mono,
            ),
        ),
        (
            "official_pe",
            "key_stats_service",
            "quote_or_eod_day",
            lambda: _enrich_valuation(
                scratch,
                stock.id,
                loader=key_stats_loader,
                captured_at=captured_at,
            ),
        ),
    ]
    with collector_deadline_scope(deadline_at, mono):
        for field_name, source, freshness_class, action in steps:
            if _try_reuse_step(
                field_name, prior_fields=prior_fields, scratch=scratch
            ):
                continue
            try:
                check_collector_deadline()
                action()
            except CollectorDeadlineExceeded:
                scratch.fields[field_name] = ProvenanceField(
                    field=field_name,
                    status="unavailable",
                    source=source,
                    captured_at=captured_at,
                    freshness_class=freshness_class,
                    reason=COLLECTOR_DEADLINE_EXCEEDED_REASON,
                )
                continue
            except Exception as exc:  # noqa: BLE001 — isolate per source
                if is_infrastructure_failure(exc):
                    raise
                reason = provider_exception_reason(exc)
                if reason == COLLECTOR_DEADLINE_EXCEEDED_REASON or isinstance(
                    exc, CollectorDeadlineExceeded
                ):
                    reason = COLLECTOR_DEADLINE_EXCEEDED_REASON
                log_isolated_fault(
                    stock_id=stock.id,
                    stage=field_name,
                    source=source,
                    exc=exc,
                    reason=reason,
                    job_id=job_id,
                )
                scratch.fields[field_name] = ProvenanceField(
                    field=field_name,
                    status="unavailable",
                    source=source,
                    captured_at=captured_at,
                    freshness_class=freshness_class,
                    reason=reason,
                )

    # Explicit not-implemented / unavailable fundamentals (no fabrication).
    # official_pb / official_dividend_yield may already be set by _enrich_valuation
    # from TWSE BWIBBU / TPEx official daily valuation fields.
    _attach_monthly_revenue_field(scratch, stock_id=stock.id, captured_at=captured_at)

    for field_name, source, freshness_class, reason in (
        (
            "operating_cash_flow",
            "none",
            "earnings_quarterly",
            "cash_flow_adapter_not_implemented",
        ),
        (
            "debt_metrics",
            "none",
            "earnings_quarterly",
            "balance_sheet_adapter_not_implemented",
        ),
        (
            "historical_pe_pb_range",
            "none",
            "computed",
            "same_definition_historical_valuation_source_not_verified",
        ),
    ):
        if field_name not in scratch.fields:
            scratch.fields[field_name] = ProvenanceField(
                field=field_name,
                status="unavailable",
                source=source,
                captured_at=captured_at,
                freshness_class=freshness_class,
                reason=reason,
            )
    # When PE is unavailable with a retryable reason (e.g. deadline skip) and
    # siblings were neither produced nor reused, mirror that reason instead of
    # claiming an official blank (#360 2026-12-08 amendment). Valuation that ran
    # without PB/yield keeps the existing not_present wording below.
    pe_field = scratch.fields.get("official_pe")
    pe_retryable_reason = (
        str(pe_field.reason)
        if pe_field is not None
        and pe_field.status == "unavailable"
        and field_reason_is_retryable(pe_field.reason)
        else None
    )
    if "official_pb" not in scratch.fields:
        scratch.fields["official_pb"] = ProvenanceField(
            field="official_pb",
            status="unavailable",
            source="key_stats_service",
            captured_at=captured_at,
            freshness_class="quote_or_eod_day",
            reason=pe_retryable_reason or "official_pb_not_present_in_valuation_snapshot",
        )
    if "official_dividend_yield" not in scratch.fields:
        scratch.fields["official_dividend_yield"] = ProvenanceField(
            field="official_dividend_yield",
            status="unavailable",
            source="key_stats_service",
            captured_at=captured_at,
            freshness_class="quote_or_eod_day",
            reason=(
                pe_retryable_reason
                or "official_yield_not_present_in_valuation_snapshot"
            ),
        )
    if pe_retryable_reason is not None and "ttm_eps" not in scratch.fields:
        scratch.fields["ttm_eps"] = ProvenanceField(
            field="ttm_eps",
            status="unavailable",
            source="key_stats_service",
            captured_at=captured_at,
            freshness_class="earnings_quarterly",
            reason=pe_retryable_reason,
        )

    if "peg" not in scratch.fields:
        scratch.fields["peg"] = ProvenanceField(
            field="peg",
            status="unavailable",
            source="none",
            captured_at=captured_at,
            freshness_class="earnings_quarterly",
            reason="verified_eps_growth_denominator_unavailable",
        )

    prior_margins = prior_fields.get("gross_operating_net_margins")
    reused_margins = (
        _provenance_from_mapping("gross_operating_net_margins", prior_margins)
        if isinstance(prior_margins, Mapping)
        else None
    )
    if reused_margins is not None:
        scratch.fields["gross_operating_net_margins"] = reused_margins
    else:
        _apply_margins(
            scratch,
            stock_id=stock.id,
            include_nonofficial_margins=include_nonofficial_margins,
            profitability_loader=profitability_loader,
            captured_at=captured_at,
        )

    candles: list[CandleRecord] = []
    prior_close = prior_fields.get("latest_completed_close")
    reused_close = (
        _provenance_from_mapping("latest_completed_close", prior_close)
        if isinstance(prior_close, Mapping)
        else None
    )
    prior_basis_field = prior_fields.get("relative_price_basis")
    reused_basis = (
        _provenance_from_mapping("relative_price_basis", prior_basis_field)
        if isinstance(prior_basis_field, Mapping)
        else None
    )

    if reused_close is not None and reused_basis is not None:
        scratch.fields["latest_completed_close"] = reused_close
        scratch.fields["relative_price_basis"] = reused_basis
        # Prefer the full top-level evidence object; fall back to provenance value
        # (which stores basis.as_dict() for newly written fields).
        prior_full = prior_fields.get("relativePriceBasis")
        if isinstance(prior_full, dict):
            record.relative_price_basis = dict(prior_full)
        elif isinstance(prior_basis_field, Mapping) and isinstance(
            prior_basis_field.get("value"), dict
        ):
            record.relative_price_basis = dict(prior_basis_field["value"])
    else:
        # Candle history participates in the same absolute per-symbol deadline.
        # Soft deadline cannot interrupt blocked I/O inside the loader; we still
        # refuse to start when remaining time is exhausted and mark fields honestly.
        candle_deadline_hit = False
        try:
            with collector_deadline_scope(deadline_at, mono):
                check_collector_deadline()
                candles = list(candles_loader(stock) or [])
            # Soft deadline cannot interrupt blocked I/O; overwrite late returns.
            if deadline_at is not None and mono() >= float(deadline_at):
                raise CollectorDeadlineExceeded(COLLECTOR_DEADLINE_EXCEEDED_REASON)
        except CollectorDeadlineExceeded:
            candle_deadline_hit = True
            scratch.fields["latest_completed_close"] = ProvenanceField(
                field="latest_completed_close",
                status="unavailable",
                source="daily_price_history_service",
                captured_at=captured_at,
                freshness_class="quote_or_eod_day",
                reason=COLLECTOR_DEADLINE_EXCEEDED_REASON,
            )
            candles = []
        except Exception as exc:  # noqa: BLE001 — isolate candle retrieval
            if is_infrastructure_failure(exc):
                raise
            reason = provider_exception_reason(exc)
            log_isolated_fault(
                stock_id=stock.id,
                stage="latest_completed_close",
                source="daily_price_history_service",
                exc=exc,
                reason=reason,
                job_id=job_id,
            )
            scratch.fields["latest_completed_close"] = ProvenanceField(
                field="latest_completed_close",
                status="unavailable",
                source="daily_price_history_service",
                captured_at=captured_at,
                freshness_class="quote_or_eod_day",
                reason=reason,
            )
            candles = []
        else:
            completed = completed_daily_candles(candles, "TW", now=now)
            if completed:
                as_of = datetime.fromisoformat(completed[-1].time).date().isoformat()
                scratch.fields["latest_completed_close"] = ProvenanceField(
                    field="latest_completed_close",
                    status="ok",
                    source="daily_price_history_service",
                    source_as_of=as_of,
                    captured_at=captured_at,
                    freshness_class="quote_or_eod_day",
                    value={
                        "close": float(completed[-1].close),
                        "priceBasis": PRICE_BASIS,
                        "sessionCount": len(completed),
                    },
                )
            else:
                scratch.fields["latest_completed_close"] = ProvenanceField(
                    field="latest_completed_close",
                    status="unavailable",
                    source="daily_price_history_service",
                    captured_at=captured_at,
                    freshness_class="quote_or_eod_day",
                    reason="stored_history_empty_or_incomplete",
                )

        if candle_deadline_hit:
            # Do not compute a "valid" price basis from an incomplete candle fetch.
            scratch.fields["relative_price_basis"] = ProvenanceField(
                field="relative_price_basis",
                status="unavailable",
                source=_PRICE_BASIS_SOURCE,
                captured_at=captured_at,
                freshness_class="computed",
                reason=COLLECTOR_DEADLINE_EXCEEDED_REASON,
            )
        else:
            pe_value = None
            pe_field = scratch.fields.get("official_pe")
            if pe_field is not None and isinstance(pe_field.value, dict):
                raw_pe = pe_field.value.get("peRatio")
                if isinstance(raw_pe, (int, float)):
                    pe_value = float(raw_pe)

            try:
                basis: RelativePriceBasisEvidence = evaluate_relative_price_basis(
                    candles,
                    market="TW",
                    now=now,
                    official_pe=pe_value,
                )
                record.relative_price_basis = basis.as_dict()
                scratch.fields["relative_price_basis"] = ProvenanceField(
                    field="relative_price_basis",
                    status="ok" if basis.category != "insufficient_data" else "unavailable",
                    source=_PRICE_BASIS_SOURCE,
                    source_as_of=basis.as_of,
                    captured_at=captured_at,
                    freshness_class="computed",
                    reason=None if basis.category != "insufficient_data" else basis.rationale,
                    # Store the full evidence object so retries can reuse it verbatim.
                    value=basis.as_dict(),
                )
            except Exception as exc:  # noqa: BLE001
                # Isolate price-basis calculation faults from the symbol collector.
                if is_infrastructure_failure(exc):
                    raise
                reason = provider_exception_reason(exc)
                log_isolated_fault(
                    stock_id=stock.id,
                    stage="relative_price_basis",
                    source=_PRICE_BASIS_SOURCE,
                    exc=exc,
                    reason=reason,
                    job_id=job_id,
                )
                scratch.fields["relative_price_basis"] = ProvenanceField(
                    field="relative_price_basis",
                    status="unavailable",
                    source=_PRICE_BASIS_SOURCE,
                    captured_at=captured_at,
                    freshness_class="computed",
                    reason=reason,
                )

    # Cheap trend summary only — not second-pass MACD/KD.
    scratch.fields["second_pass_macd_kd"] = ProvenanceField(
        field="second_pass_macd_kd",
        status="unavailable",
        source="deferred",
        captured_at=captured_at,
        freshness_class="computed",
        reason="deferred_to_separate_technical_pass;not_invoked_in_first_pass",
    )

    record.fields = dict(scratch.fields)
    transient = dominant_transient_field_error(record.fields)
    if transient and not record.error:
        # Surface field-level transient faults so durable retry metadata attaches.
        record.error = transient
    record.completeness = _symbol_completeness(record)
    return record


def _enrich_ownership_with_deadline(
    scratch: EnrichmentResult,
    stock_id: str,
    *,
    loader: OwnershipLoader,
    captured_at: str,
    deadline_at: float | None,
    clock: Callable[[], float],
) -> None:
    """Run the ownership step under the shared absolute soft deadline.

    Nested scopes never extend a parent (see ``collector_deadline_scope``).
    The deadline is exposed to the ownership service (Friday/probe/retry loops
    stop between iterations). If the loader still returns after the deadline
    elapsed, the field is overwritten as unavailable so a slow symbol never
    claims fresh evidence it exceeded the budget for. Peer fields are untouched.
    """
    if deadline_at is None:
        _enrich_ownership(
            scratch, stock_id, loader=loader, captured_at=captured_at
        )
        return
    absolute_deadline = float(deadline_at)
    with collector_deadline_scope(absolute_deadline, clock):
        _enrich_ownership(
            scratch, stock_id, loader=loader, captured_at=captured_at
        )
    if clock() >= absolute_deadline:
        scratch.fields["tdcc_holders_ge_400_lots"] = ProvenanceField(
            field="tdcc_holders_ge_400_lots",
            status="unavailable",
            source="tw_ownership_concentration_service",
            captured_at=captured_at,
            freshness_class="tdcc_weekly",
            reason=COLLECTOR_DEADLINE_EXCEEDED_REASON,
        )


def _apply_margins(
    scratch: EnrichmentResult,
    *,
    stock_id: str,
    include_nonofficial_margins: bool,
    profitability_loader: ProfitabilityLoader | None,
    captured_at: str,
) -> None:
    if not include_nonofficial_margins:
        scratch.fields["gross_operating_net_margins"] = ProvenanceField(
            field="gross_operating_net_margins",
            status="unavailable",
            source="tw_profitability_service",
            captured_at=captured_at,
            freshness_class="earnings_quarterly",
            reason="not_fetched;set_include_nonofficial_margins_true_to_opt_in_yahoo",
        )
        return

    loader = profitability_loader or _default_profitability
    try:
        payload = loader(stock_id)
    except Exception as exc:  # noqa: BLE001
        if is_infrastructure_failure(exc):
            raise
        scratch.fields["gross_operating_net_margins"] = ProvenanceField(
            field="gross_operating_net_margins",
            status="unavailable",
            source="tw_profitability_service",
            captured_at=captured_at,
            freshness_class="earnings_quarterly",
            reason=provider_exception_reason(exc),
        )
        return

    if not payload:
        scratch.fields["gross_operating_net_margins"] = ProvenanceField(
            field="gross_operating_net_margins",
            status="unavailable",
            source="tw_profitability_service",
            captured_at=captured_at,
            freshness_class="earnings_quarterly",
            reason="profitability_payload_empty",
        )
        return

    scratch.fields["gross_operating_net_margins"] = ProvenanceField(
        field="gross_operating_net_margins",
        status="partial",
        source=str(payload.get("source") or "yahoo_finance_quarterly_income"),
        source_as_of=str(payload.get("asOf")) if payload.get("asOf") else None,
        captured_at=captured_at,
        freshness_class="earnings_quarterly",
        reason="nonofficial_yahoo_quarterly;mops_xbrl_not_wired",
        value=payload,
    )


def _theme_keys_for(stock_id: str) -> tuple[str, ...]:
    try:
        from app.services.stock_theme_service import DEFAULT_THEME_ASSIGNMENTS

        for assignment in DEFAULT_THEME_ASSIGNMENTS:
            if assignment.stock_id == stock_id:
                return tuple(assignment.theme_keys)
    except Exception:  # noqa: BLE001 — themes are optional metadata
        return ()
    return ()


def _display_name(stock: StockRecord) -> tuple[str | None, Literal["ok", "unavailable"]]:
    name = (stock.name_zh_tw or stock.name or "").strip()
    if name:
        return name, "ok"
    return None, "unavailable"


def _default_stored_candles_loader(stock: StockRecord) -> list[CandleRecord]:
    candles, _missing = daily_price_history_service.peek_daily_history(
        stock,
        "MAX",
        limit=PREFERRED_DAILY_HISTORY_LIMIT,
    )
    return list(candles)


def _default_institutional(stock_id: str, days: int) -> TaiwanInstitutionalInvestorsResult:
    return tw_institutional_service.get_institutional_investors(stock_id, days=days)


def _default_margin(stock_id: str, days: int) -> TaiwanMarginShortResult:
    return tw_margin_short_service.get_margin_short(stock_id, days=days)


def _default_ownership(stock_id: str) -> TaiwanOwnershipConcentrationResult:
    # Service kw is ``range_name`` (not ``range``). Wrong kw → TypeError on every
    # live first-pass symbol (#348).
    return tw_ownership_concentration_service.get_ownership_concentration(
        stock_id, range_name="3M"
    )


def _default_key_stats(stock_id: str) -> dict[str, object] | None:
    # Valuation-only: never backfill 1Y candle history during first-pass collection.
    from app.services.key_stats_service import get_valuation_statistics

    return get_valuation_statistics(stock_id)


def _default_profitability(stock_id: str) -> dict[str, object] | None:
    from app.services.tw_profitability_service import tw_profitability_service

    result = tw_profitability_service.get_profitability(stock_id)
    if result is None:
        return None
    latest = result.points[-1] if result.points else None
    return {
        "source": result.source,
        "asOf": result.as_of,
        "stale": result.stale,
        "latest": None
        if latest is None
        else {
            "fiscalQuarter": latest.fiscal_quarter,
            "periodEnd": latest.period_end,
            "grossMarginPercent": latest.gross_margin_percent,
            "operatingMarginPercent": latest.operating_margin_percent,
            "netMarginPercent": latest.net_margin_percent,
        },
    }


def dedupe_stock_ids(stock_ids: Sequence[str]) -> list[str]:
    """Canonical TW stock-id dedupe (order-preserving). Used before batchLimit."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in stock_ids:
        key = str(raw).strip().upper()
        if not key:
            continue
        if not key.startswith("TW:") and key.isdigit():
            key = f"TW:{key}"
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


# Back-compat alias for internal callers / older tests.
_dedupe_stock_ids = dedupe_stock_ids


def _symbol_completeness(record: FirstPassSymbolRecord) -> dict[str, Any]:
    attempted = len(record.fields)
    ok = sum(1 for f in record.fields.values() if f.status == "ok")
    partial = sum(1 for f in record.fields.values() if f.status == "partial")
    unavailable = sum(1 for f in record.fields.values() if f.status == "unavailable")
    fundamental_keys = {
        "official_pe",
        "ttm_eps",
        "peg",
        "official_pb",
        "official_dividend_yield",
        "monthly_revenue_yoy_mom",
        "gross_operating_net_margins",
        "operating_cash_flow",
        "debt_metrics",
        "historical_pe_pb_range",
    }
    fund_fields = [record.fields[k] for k in fundamental_keys if k in record.fields]
    fund_ok = sum(1 for f in fund_fields if f.status == "ok")
    return {
        "identityComplete": record.name_status == "ok" and record.error is None,
        "fieldsAttempted": attempted,
        "fieldsOk": ok,
        "fieldsPartial": partial,
        "fieldsUnavailable": unavailable,
        "fundamentalFieldsAttempted": len(fund_fields),
        "fundamentalFieldsOk": fund_ok,
        "fundamentalComplete": False,  # never claim complete while core adapters missing
        "technicalSecondPassInvoked": False,
        "note": (
            "Attempted counts are denominators; ok counts are numerators. "
            "A finished first-pass run does not imply fundamental completeness."
        ),
    }


def _coverage_summary(records: list[FirstPassSymbolRecord]) -> dict[str, Any]:
    total = len(records)
    with_name = sum(1 for r in records if r.name_status == "ok")
    catalog_ok = sum(1 for r in records if r.error is None)
    fund_ok_any = 0
    for record in records:
        pe = record.fields.get("official_pe")
        if pe is not None and pe.status == "ok":
            fund_ok_any += 1
    return {
        "symbolsRequestedAfterDedupe": total,
        "symbolsWithCatalogIdentity": catalog_ok,
        "symbolsWithVerifiedName": with_name,
        "symbolsWithOfficialPe": fund_ok_any,
        "validFundamentalRecords": fund_ok_any,
        "denominators": {
            "universeSymbols": total,
            "fundamentalFieldsCore": "see per-record completeness.fundamentalFieldsAttempted",
        },
        "note": (
            f"{fund_ok_any}/{total} symbols have verified official PE; "
            "this is not full fundamental completeness."
        ),
    }
