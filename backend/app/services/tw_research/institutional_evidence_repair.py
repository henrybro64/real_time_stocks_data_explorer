"""Targeted First-Pass institutional_5d reconciliation / repair (#362).

Historical repair only: dry-run writes a bound plan JSON; ``--apply`` requires that
plan plus ``--expected-snapshot-id`` and refuses on any mismatch. Snapshots are
built from the **active** snapshot records plus allowlisted session/lot patches.
No current-code collector defect is addressed here — ok-reuse explains persistence,
not origin.
"""

from __future__ import annotations

import copy
import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable, Mapping, Sequence

from app.services.tw_research.constants import FIRST_PASS_VERSION
from app.services.tw_research.first_pass_durable import first_pass_snapshot_id
from app.services.tw_research.institutional_evidence import (
    DEFAULT_REPAIR_LOT_KEYS,
    INSTITUTIONAL_FIELD,
    REPAIRABLE_LOT_KEYS,
    StoreInstitutionalShares,
    apply_institutional_session_patch,
    find_session_point,
    institutional_point_from_shares,
    resolve_market_from_payload,
)
from app.services.tw_research.repair_common import (
    downstream_equal,
    records_digest,
    stable_json,
    stock_id_of_record,
    symbol_from_stock_id,
)

StoreDayLoader = Callable[[str, str, str], StoreInstitutionalShares | None]


class InstitutionalRepairError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        detail: str | None = None,
        report: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(code if detail is None else f"{code}:{detail}")
        self.code = code
        self.detail = detail
        self.report = dict(report) if report is not None else None


@dataclass(frozen=True)
class InstitutionalRepairTarget:
    stock_id: str
    date: str
    lot_keys: tuple[str, ...] = DEFAULT_REPAIR_LOT_KEYS
    market: str | None = None
    symbol: str | None = None


@dataclass
class BoundTargetPlan:
    stock_id: str
    date: str
    market: str
    symbol: str
    lot_keys: tuple[str, ...]
    symbol_updated_at: str
    before_lots: dict[str, float]
    store_shares: dict[str, int]
    after_lots: dict[str, float]
    captured_at: str | None = None
    skipped_reason: str | None = None


@dataclass
class RepairPlanDocument:
    job_id: str
    active_snapshot_id: str
    active_snapshot_digest: str
    repair_id: str
    targets: list[BoundTargetPlan] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    drift: list[dict[str, Any]] = field(default_factory=list)
    downstream: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    plan_sha256: str = ""

    def to_dict(self, *, include_sha: bool = True) -> dict[str, Any]:
        payload = {
            "jobId": self.job_id,
            "activeSnapshotId": self.active_snapshot_id,
            "activeSnapshotDigest": self.active_snapshot_digest,
            "repairId": self.repair_id,
            "createdAt": self.created_at,
            "targets": [
                {
                    "stockId": item.stock_id,
                    "date": item.date,
                    "market": item.market,
                    "symbol": item.symbol,
                    "lotKeys": list(item.lot_keys),
                    "symbolUpdatedAt": item.symbol_updated_at,
                    "beforeLots": dict(item.before_lots),
                    "storeShares": dict(item.store_shares),
                    "afterLots": dict(item.after_lots),
                    "capturedAt": item.captured_at,
                }
                for item in self.targets
                if item.skipped_reason is None
            ],
            "skipped": list(self.skipped),
            "drift": list(self.drift),
            "downstream": dict(self.downstream),
        }
        if include_sha:
            payload["planSha256"] = plan_document_sha256(payload)
        return payload

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RepairPlanDocument:
        targets: list[BoundTargetPlan] = []
        for item in raw.get("targets") or []:
            if not isinstance(item, Mapping):
                continue
            targets.append(
                BoundTargetPlan(
                    stock_id=str(item["stockId"]),
                    date=str(item["date"]),
                    market=str(item["market"]),
                    symbol=str(item["symbol"]),
                    lot_keys=tuple(str(k) for k in item.get("lotKeys") or DEFAULT_REPAIR_LOT_KEYS),
                    symbol_updated_at=str(item["symbolUpdatedAt"]),
                    before_lots={str(k): float(v) for k, v in dict(item.get("beforeLots") or {}).items()},
                    store_shares={str(k): int(v) for k, v in dict(item.get("storeShares") or {}).items()},
                    after_lots={str(k): float(v) for k, v in dict(item.get("afterLots") or {}).items()},
                    captured_at=(
                        str(item["capturedAt"]) if item.get("capturedAt") is not None else None
                    ),
                )
            )
        return cls(
            job_id=str(raw["jobId"]),
            active_snapshot_id=str(raw["activeSnapshotId"]),
            active_snapshot_digest=str(raw["activeSnapshotDigest"]),
            repair_id=str(raw["repairId"]),
            targets=targets,
            skipped=list(raw.get("skipped") or []),
            drift=list(raw.get("drift") or []),
            downstream=dict(raw.get("downstream") or {}),
            created_at=str(raw.get("createdAt") or ""),
            plan_sha256=str(raw.get("planSha256") or ""),
        )


def plan_document_sha256(plan_payload: Mapping[str, Any]) -> str:
    """SHA-256 of canonical plan JSON, excluding ``planSha256`` itself."""
    payload = {key: value for key, value in dict(plan_payload).items() if key != "planSha256"}
    return hashlib.sha256(stable_json(payload).encode("utf-8")).hexdigest()


def dedupe_targets(
    targets: Sequence[InstitutionalRepairTarget],
) -> list[InstitutionalRepairTarget]:
    """Dedupe by (stock_id, date); later entries win for market/lot_keys."""
    ordered: dict[tuple[str, str], InstitutionalRepairTarget] = {}
    for target in targets:
        key = (str(target.stock_id).strip().upper(), str(target.date).strip())
        lot_keys = tuple(
            key_name
            for key_name in target.lot_keys
            if key_name in REPAIRABLE_LOT_KEYS
        ) or DEFAULT_REPAIR_LOT_KEYS
        ordered[key] = InstitutionalRepairTarget(
            stock_id=key[0],
            date=key[1],
            lot_keys=lot_keys,
            market=target.market,
            symbol=target.symbol,
        )
    return list(ordered.values())


def assert_job_safe_for_repair(job: Mapping[str, Any] | None) -> dict[str, Any]:
    if job is None:
        raise InstitutionalRepairError("job_not_found")
    status = str(job.get("status") or "")
    if status != "completed":
        raise InstitutionalRepairError("job_not_completed", detail=status or "missing")
    if job.get("deletion_state"):
        raise InstitutionalRepairError("job_deletion_in_progress")
    if not job.get("active_snapshot_id"):
        raise InstitutionalRepairError("active_snapshot_missing")
    reserve = job.get("reserve_expires_at")
    if reserve:
        try:
            parsed = datetime.fromisoformat(str(reserve).replace("Z", "+00:00"))
        except ValueError as exc:
            raise InstitutionalRepairError("invalid_lease_timestamp") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        if parsed > datetime.now(UTC):
            raise InstitutionalRepairError("active_lease")
    return dict(job)


def _allowlisted_paths(
    targets: Sequence[InstitutionalRepairTarget | BoundTargetPlan],
) -> set[tuple[str, str, str]]:
    paths: set[tuple[str, str, str]] = set()
    for target in targets:
        stock_id = str(target.stock_id).upper()
        date = str(target.date)
        for lot_key in target.lot_keys:
            paths.add((stock_id, date, str(lot_key)))
    return paths


def _institutional_value(record: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    fields = record.get("fields")
    if not isinstance(fields, Mapping):
        return None
    institutional = fields.get(INSTITUTIONAL_FIELD)
    if not isinstance(institutional, Mapping):
        return None
    value = institutional.get("value")
    if not isinstance(value, list):
        return None
    return [dict(item) for item in value if isinstance(item, dict)]


def _masked_session_point(
    point: dict[str, Any],
    *,
    stock_id: str,
    allowlisted: set[tuple[str, str, str]],
) -> dict[str, Any]:
    date = str(point.get("date") or "")
    masked_point = dict(point)
    for lot_key in list(masked_point.keys()):
        if (stock_id, date, lot_key) in allowlisted:
            masked_point[lot_key] = "__ALLOWLISTED__"
    return masked_point


def _mask_allowlisted_lots(
    side: dict[str, Any],
    *,
    stock_id: str,
    allowlisted: set[tuple[str, str, str]],
) -> None:
    value = _institutional_value(side)
    if value is None:
        return
    fields = side.setdefault("fields", {})
    institutional = fields.setdefault(INSTITUTIONAL_FIELD, {})
    institutional["value"] = [
        _masked_session_point(point, stock_id=stock_id, allowlisted=allowlisted)
        for point in value
    ]


def detect_symbol_snapshot_drift(
    *,
    snapshot_records: Sequence[Mapping[str, Any]],
    symbol_payloads_by_id: Mapping[str, Mapping[str, Any]],
    allowlisted: set[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    """List non-allowlisted differences between active snapshot and current symbol rows."""
    drift: list[dict[str, Any]] = []
    snap_by_id = {stock_id_of_record(record): dict(record) for record in snapshot_records}
    symbol_ids = set(symbol_payloads_by_id)
    snap_ids = set(snap_by_id)
    for missing in sorted(snap_ids - symbol_ids):
        drift.append({"stockId": missing, "reason": "symbol_row_missing"})
    for extra in sorted(symbol_ids - snap_ids):
        drift.append({"stockId": extra, "reason": "symbol_row_not_in_snapshot"})

    for stock_id in sorted(snap_ids & symbol_ids):
        snap = snap_by_id[stock_id]
        symbol = dict(symbol_payloads_by_id[stock_id])
        # Compare full payloads with allowlisted institutional lot keys masked.
        snap_cmp = copy.deepcopy(snap)
        sym_cmp = copy.deepcopy(symbol)
        for side in (snap_cmp, sym_cmp):
            _mask_allowlisted_lots(side, stock_id=stock_id, allowlisted=allowlisted)
        if stable_json(snap_cmp) != stable_json(sym_cmp):
            drift.append(
                {
                    "stockId": stock_id,
                    "reason": "unrelated_payload_drift",
                }
            )
    return drift


def _share_key_for_lot(lot_key: str) -> str:
    return {
        "foreignNetLots": "foreign",
        "trustNetLots": "trust",
        "dealerNetLots": "dealer",
        "totalNetLots": "total",
    }[lot_key]


def _skipped_target_plan(
    *,
    stock_id: str,
    target: InstitutionalRepairTarget,
    market: str,
    symbol: str,
    symbol_updated_at: str,
    reason: str,
    before_lots: dict[str, float] | None = None,
) -> BoundTargetPlan:
    return BoundTargetPlan(
        stock_id=stock_id,
        date=target.date,
        market=market,
        symbol=symbol,
        lot_keys=target.lot_keys,
        symbol_updated_at=symbol_updated_at,
        before_lots={} if before_lots is None else before_lots,
        store_shares={},
        after_lots={},
        skipped_reason=reason,
    )


def _institutional_mapping(record: Mapping[str, Any]) -> Mapping[str, Any] | None:
    fields = record.get("fields") if isinstance(record.get("fields"), Mapping) else {}
    institutional = fields.get(INSTITUTIONAL_FIELD) if isinstance(fields, Mapping) else None
    return institutional if isinstance(institutional, Mapping) else None


def _session_point_for_target(
    institutional: Mapping[str, Any] | None,
    *,
    date: str,
) -> tuple[dict[str, Any] | None, str]:
    if institutional is None:
        return None, "institutional_field_missing"
    if str(institutional.get("status") or "") != "ok":
        return None, "institutional_status_not_ok"
    point = find_session_point(institutional.get("value"), date=date)
    if point is None:
        return None, "session_date_missing"
    return point, ""


def _numeric_before_lots(
    point: Mapping[str, Any],
    lot_keys: Sequence[str],
) -> tuple[dict[str, float], str | None]:
    before_lots: dict[str, float] = {}
    for lot_key in lot_keys:
        raw = point.get(lot_key)
        if not isinstance(raw, (int, float)):
            return {}, lot_key
        before_lots[lot_key] = float(raw)
    return before_lots, None


def _store_shares_for_lots(
    store_row: StoreInstitutionalShares,
    lot_keys: Sequence[str],
) -> dict[str, int]:
    return {
        _share_key_for_lot(key): int(
            {
                "foreignNetLots": store_row.foreign_net_shares,
                "trustNetLots": store_row.investment_trust_net_shares,
                "dealerNetLots": store_row.dealer_net_shares,
                "totalNetLots": store_row.total_net_shares,
            }[key]
        )
        for key in lot_keys
    }


def _validate_target_against_record(
    *,
    target: InstitutionalRepairTarget,
    record: Mapping[str, Any],
    symbol_updated_at: str,
    universe: set[str],
    load_store_day: StoreDayLoader,
) -> BoundTargetPlan:
    stock_id = str(target.stock_id).upper()
    if stock_id not in universe:
        return _skipped_target_plan(
            stock_id=stock_id,
            target=target,
            market="",
            symbol=symbol_from_stock_id(stock_id),
            symbol_updated_at=symbol_updated_at,
            reason="stock_not_in_universe",
        )
    symbol = str(target.symbol or record.get("symbol") or symbol_from_stock_id(stock_id))
    try:
        market = resolve_market_from_payload(record, fallback=target.market)
    except ValueError as exc:
        return _skipped_target_plan(
            stock_id=stock_id,
            target=target,
            market=str(target.market or ""),
            symbol=symbol,
            symbol_updated_at=symbol_updated_at,
            reason=str(exc),
        )
    institutional = _institutional_mapping(record)
    point, skip_reason = _session_point_for_target(institutional, date=target.date)
    if point is None or institutional is None:
        return _skipped_target_plan(
            stock_id=stock_id,
            target=target,
            market=market,
            symbol=symbol,
            symbol_updated_at=symbol_updated_at,
            reason=skip_reason,
        )
    before_lots, bad_lot_key = _numeric_before_lots(point, target.lot_keys)
    if bad_lot_key is not None:
        return _skipped_target_plan(
            stock_id=stock_id,
            target=target,
            market=market,
            symbol=symbol,
            symbol_updated_at=symbol_updated_at,
            reason=f"lot_key_not_numeric:{bad_lot_key}",
        )

    store_row = load_store_day(market, symbol, target.date)
    if store_row is None:
        return _skipped_target_plan(
            stock_id=stock_id,
            target=target,
            market=market,
            symbol=symbol,
            symbol_updated_at=symbol_updated_at,
            reason="store_row_missing",
            before_lots=before_lots,
        )
    expected = institutional_point_from_shares(store_row, symbol=symbol)
    after_lots = {key: float(expected[key]) for key in target.lot_keys}
    store_shares = _store_shares_for_lots(store_row, target.lot_keys)
    captured = institutional.get("captured_at") or institutional.get("capturedAt")
    return BoundTargetPlan(
        stock_id=stock_id,
        date=target.date,
        market=market,
        symbol=symbol,
        lot_keys=target.lot_keys,
        symbol_updated_at=symbol_updated_at,
        before_lots=before_lots,
        store_shares=store_shares,
        after_lots=after_lots,
        captured_at=str(captured) if captured is not None else None,
    )


def patch_record_institutional_sessions(
    record: Mapping[str, Any],
    *,
    bound: BoundTargetPlan,
    repair_id: str,
    repaired_at: str,
    store_source: str = "taiwan_institutional_daily",
) -> dict[str, Any]:
    """Patch one snapshot/symbol record; audit before/after on institutional_5d."""
    out = copy.deepcopy(dict(record))
    fields = out.setdefault("fields", {})
    if not isinstance(fields, dict):
        raise InstitutionalRepairError("fields_missing")
    institutional = fields.get(INSTITUTIONAL_FIELD)
    if not isinstance(institutional, dict):
        raise InstitutionalRepairError("institutional_field_missing")
    original_captured = institutional.get("captured_at") or institutional.get("capturedAt")
    before_point = find_session_point(institutional.get("value"), date=bound.date)
    before_snapshot = {
        key: (None if before_point is None else before_point.get(key)) for key in bound.lot_keys
    }
    institutional["value"] = apply_institutional_session_patch(
        institutional.get("value"),
        date=bound.date,
        lot_updates=bound.after_lots,
    )
    institutional["repairedFrom"] = store_source
    institutional["repairedAt"] = repaired_at
    audit = list(out.get("institutionalEvidenceRepairs") or [])
    audit.append(
        {
            "repairId": repair_id,
            "field": INSTITUTIONAL_FIELD,
            "date": bound.date,
            "lotKeys": list(bound.lot_keys),
            "source": store_source,
            "sourceDate": bound.date,
            "originalCapturedAt": original_captured,
            "repairedAt": repaired_at,
            "before": before_snapshot,
            "after": dict(bound.after_lots),
            "storeShares": dict(bound.store_shares),
        }
    )
    out["institutionalEvidenceRepairs"] = audit
    return out


def build_repaired_snapshot_records(
    *,
    snapshot_records: Sequence[Mapping[str, Any]],
    bound_targets: Sequence[BoundTargetPlan],
    repair_id: str,
    repaired_at: str,
) -> list[dict[str, Any]]:
    by_id = {stock_id_of_record(record): copy.deepcopy(dict(record)) for record in snapshot_records}
    for bound in bound_targets:
        record = by_id.get(bound.stock_id)
        if record is None:
            raise InstitutionalRepairError("snapshot_record_missing", detail=bound.stock_id)
        by_id[bound.stock_id] = patch_record_institutional_sessions(
            record,
            bound=bound,
            repair_id=repair_id,
            repaired_at=repaired_at,
        )
    # Preserve snapshot order.
    return [
        by_id[stock_id_of_record(record)]
        for record in snapshot_records
    ]


def group_changed_targets_by_stock(
    changed_targets: Sequence[BoundTargetPlan],
) -> list[tuple[str, list[BoundTargetPlan]]]:
    """Preserve first-seen stock order; accumulate multiple dates per stock."""
    grouped: dict[str, list[BoundTargetPlan]] = {}
    order: list[str] = []
    for bound in changed_targets:
        stock_id = str(bound.stock_id)
        if stock_id not in grouped:
            grouped[stock_id] = []
            order.append(stock_id)
        grouped[stock_id].append(bound)
    return [(stock_id, grouped[stock_id]) for stock_id in order]


def build_symbol_updates_for_changed_targets(
    *,
    job_id: str,
    changed_targets: Sequence[BoundTargetPlan],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    repair_id: str,
    repaired_at: str,
) -> list[dict[str, Any]]:
    """One CAS update per stock: load once, apply all changed session patches.

    Unchanged sessions are not passed in ``changed_targets`` and therefore are
    neither rewritten nor audited. Multiple dates for the same stock share a
    single ``expected_updated_at`` from the plan binding.
    """
    updates: list[dict[str, Any]] = []
    for stock_id, bounds in group_changed_targets_by_stock(changed_targets):
        row = get_symbol_row(job_id, stock_id)
        if row is None:
            raise InstitutionalRepairError("symbol_result_missing", detail=stock_id)
        expected_updated_at = bounds[0].symbol_updated_at
        for bound in bounds[1:]:
            if str(bound.symbol_updated_at) != str(expected_updated_at):
                raise InstitutionalRepairError(
                    "symbol_updated_at_inconsistent",
                    detail=stock_id,
                )
        payload: dict[str, Any] = dict(row.get("payload") or {})
        for bound in bounds:
            payload = patch_record_institutional_sessions(
                payload,
                bound=bound,
                repair_id=repair_id,
                repaired_at=repaired_at,
            )
        updates.append(
            {
                "stock_id": stock_id,
                "status": str(row.get("status") or "ok"),
                "payload": payload,
                "expected_updated_at": expected_updated_at,
            }
        )
    return updates


def build_finalize_shaped_snapshot_payload(
    *,
    job: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    supersedes: Mapping[str, Any],
) -> dict[str, Any]:
    """Match ``FirstPassJobService._maybe_finalize`` wrapper keys."""
    stock_ids = list(job.get("stock_ids") or [])
    return {
        "firstPassVersion": str(job.get("first_pass_version") or FIRST_PASS_VERSION),
        "universeVersion": job["universe_version"],
        "requestedCount": len(stock_ids),
        "collectedCount": len(records),
        "dedupedCount": len(stock_ids),
        "records": list(records),
        "coverageSummary": {
            "symbolsRequestedAfterDedupe": len(stock_ids),
            "symbolsPersisted": len(records),
            "note": "Snapshot includes every frozen-universe symbol attempted.",
        },
        "notes": [
            "Immutable first-pass dataset for analyst review.",
            "Not a Notion report list.",
        ],
        "budgetStopped": False,
        "releasedUnstarted": [],
        "durationMs": 0,
        "leaseLost": False,
        "universeDigest": job.get("universe_digest"),
        "jobId": job["job_id"],
        "supersedes": dict(supersedes),
    }


def _load_symbol_rows(
    *,
    job_id: str,
    universe: set[str],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    symbol_payloads: dict[str, dict[str, Any]] = {}
    symbol_updated: dict[str, str] = {}
    for stock_id in universe:
        row = get_symbol_row(job_id, stock_id)
        if row is None:
            continue
        symbol_payloads[stock_id] = dict(row.get("payload") or {})
        symbol_updated[stock_id] = str(row.get("updated_at") or "")
    return symbol_payloads, symbol_updated


def _skipped_entry(stock_id: str, date: str, reason: str) -> dict[str, Any]:
    return {"stockId": stock_id, "date": date, "reason": reason}


def _bind_plan_target(
    *,
    target: InstitutionalRepairTarget,
    snap_by_id: Mapping[str, dict[str, Any]],
    symbol_payloads: Mapping[str, dict[str, Any]],
    symbol_updated: Mapping[str, str],
    universe: set[str],
    load_store_day: StoreDayLoader,
) -> tuple[BoundTargetPlan | None, dict[str, Any] | None]:
    stock_id = target.stock_id.upper()
    record = snap_by_id.get(stock_id) or symbol_payloads.get(stock_id) or {}
    updated_at = symbol_updated.get(stock_id, "")
    bound = _validate_target_against_record(
        target=target,
        record=record,
        symbol_updated_at=updated_at,
        universe=universe,
        load_store_day=load_store_day,
    )
    if bound.skipped_reason:
        return None, _skipped_entry(bound.stock_id, bound.date, bound.skipped_reason)
    # Prefer before lots from the active snapshot record (authoritative).
    snap_record = snap_by_id.get(stock_id)
    if snap_record is None:
        return bound, None
    rebound = _validate_target_against_record(
        target=target,
        record=snap_record,
        symbol_updated_at=updated_at,
        universe=universe,
        load_store_day=load_store_day,
    )
    if rebound.skipped_reason:
        return None, _skipped_entry(stock_id, target.date, rebound.skipped_reason)
    return rebound, None


def build_repair_plan(
    *,
    job_id: str,
    targets: Sequence[InstitutionalRepairTarget],
    get_job: Callable[[str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
    list_downstream: Callable[[str, str, str], dict[str, Any]],
    repair_id: str | None = None,
    created_at: str | None = None,
) -> RepairPlanDocument:
    job = assert_job_safe_for_repair(get_job(job_id))
    snapshot_id = str(job["active_snapshot_id"])
    snap = get_snapshot(snapshot_id, str(job.get("user_id") or "") or None)
    if snap is None:
        raise InstitutionalRepairError("active_snapshot_missing")
    snap_payload = dict(snap.get("payload") or {})
    snapshot_records = [
        dict(item) for item in (snap_payload.get("records") or []) if isinstance(item, Mapping)
    ]
    digest = str(snap.get("content_digest") or records_digest(snapshot_records))
    universe = {str(item).upper() for item in (job.get("stock_ids") or [])}
    deduped = dedupe_targets(targets)
    allowlisted = _allowlisted_paths(deduped)

    symbol_payloads, symbol_updated = _load_symbol_rows(
        job_id=job_id,
        universe=universe,
        get_symbol_row=get_symbol_row,
    )

    drift = detect_symbol_snapshot_drift(
        snapshot_records=snapshot_records,
        symbol_payloads_by_id=symbol_payloads,
        allowlisted=allowlisted,
    )

    snap_by_id = {stock_id_of_record(record): record for record in snapshot_records}
    bound_targets: list[BoundTargetPlan] = []
    skipped: list[dict[str, Any]] = []
    for target in deduped:
        bound, skip = _bind_plan_target(
            target=target,
            snap_by_id=snap_by_id,
            symbol_payloads=symbol_payloads,
            symbol_updated=symbol_updated,
            universe=universe,
            load_store_day=load_store_day,
        )
        if skip is not None:
            skipped.append(skip)
        elif bound is not None:
            bound_targets.append(bound)

    downstream = list_downstream(
        str(job.get("user_id") or ""),
        snapshot_id,
        digest,
    )
    plan = RepairPlanDocument(
        job_id=job_id,
        active_snapshot_id=snapshot_id,
        active_snapshot_digest=digest,
        repair_id=repair_id or f"repair_{uuid.uuid4().hex[:16]}",
        targets=bound_targets,
        skipped=skipped,
        drift=drift,
        downstream=downstream,
        created_at=created_at or datetime.now(UTC).isoformat(),
    )
    plan.plan_sha256 = plan_document_sha256(plan.to_dict(include_sha=False))
    return plan


def _lot_maps_equal(left: Mapping[str, float], right: Mapping[str, float]) -> bool:
    if set(left) != set(right):
        return False
    return all(float(left[key]) == float(right[key]) for key in left)


def _share_maps_equal(left: Mapping[str, int], right: Mapping[str, int]) -> bool:
    if set(left) != set(right):
        return False
    return all(int(left[key]) == int(right[key]) for key in left)


def _snapshot_payload_records(snap: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in ((snap.get("payload") or {}).get("records") or [])
        if isinstance(item, Mapping)
    ]


def _assert_plan_binding(
    *,
    plan: RepairPlanDocument,
    job: Mapping[str, Any],
    expected_snapshot_id: str,
) -> None:
    recomputed_sha = plan_document_sha256(plan.to_dict(include_sha=False))
    if not plan.plan_sha256 or plan.plan_sha256 != recomputed_sha:
        raise InstitutionalRepairError("plan_sha256_mismatch")
    if str(job.get("active_snapshot_id")) != plan.active_snapshot_id:
        raise InstitutionalRepairError("snapshot_mismatch", detail="active_changed")
    if expected_snapshot_id != plan.active_snapshot_id:
        raise InstitutionalRepairError("expected_snapshot_mismatch")


def _verify_bound_target(
    *,
    bound: BoundTargetPlan,
    job_id: str,
    snap_by_id: Mapping[str, dict[str, Any]],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
) -> None:
    row = get_symbol_row(job_id, bound.stock_id)
    if row is None:
        raise InstitutionalRepairError("symbol_result_missing", detail=bound.stock_id)
    if str(row.get("updated_at") or "") != bound.symbol_updated_at:
        raise InstitutionalRepairError("updated_at_mismatch", detail=bound.stock_id)
    record = snap_by_id.get(bound.stock_id)
    if record is None:
        raise InstitutionalRepairError("snapshot_record_missing", detail=bound.stock_id)
    rebound = _validate_target_against_record(
        target=InstitutionalRepairTarget(
            stock_id=bound.stock_id,
            date=bound.date,
            lot_keys=bound.lot_keys,
            market=bound.market,
            symbol=bound.symbol,
        ),
        record=record,
        symbol_updated_at=bound.symbol_updated_at,
        universe={bound.stock_id},
        load_store_day=load_store_day,
    )
    if rebound.skipped_reason:
        raise InstitutionalRepairError("target_no_longer_valid", detail=rebound.skipped_reason)
    if not _lot_maps_equal(rebound.before_lots, bound.before_lots):
        raise InstitutionalRepairError("before_lots_mismatch", detail=bound.stock_id)
    if not _share_maps_equal(rebound.store_shares, bound.store_shares):
        raise InstitutionalRepairError("store_shares_mismatch", detail=bound.stock_id)
    if not _lot_maps_equal(rebound.after_lots, bound.after_lots):
        raise InstitutionalRepairError("after_lots_mismatch", detail=bound.stock_id)


def verify_plan_still_matches(
    *,
    plan: RepairPlanDocument,
    job: Mapping[str, Any],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
    expected_snapshot_id: str,
) -> list[dict[str, Any]]:
    """Re-verify bound targets and recompute whole-universe drift at apply time.

    Returns the freshly computed drift list (never trusts ``plan.drift``).
    """
    _assert_plan_binding(plan=plan, job=job, expected_snapshot_id=expected_snapshot_id)
    snap = get_snapshot(plan.active_snapshot_id, str(job.get("user_id") or "") or None)
    if snap is None:
        raise InstitutionalRepairError("active_snapshot_missing")
    if str(snap.get("content_digest")) != plan.active_snapshot_digest:
        raise InstitutionalRepairError("snapshot_digest_mismatch")
    if plan.skipped:
        raise InstitutionalRepairError("plan_has_skipped_targets")

    snap_records = _snapshot_payload_records(snap)
    universe = {str(item).upper() for item in (job.get("stock_ids") or [])}
    symbol_payloads, _ = _load_symbol_rows(
        job_id=plan.job_id,
        universe=universe,
        get_symbol_row=get_symbol_row,
    )
    live_drift = detect_symbol_snapshot_drift(
        snapshot_records=snap_records,
        symbol_payloads_by_id=symbol_payloads,
        allowlisted=_allowlisted_paths(plan.targets),
    )
    if live_drift:
        raise InstitutionalRepairError(
            "unrelated_drift",
            detail=f"{len(live_drift)} drifted symbols",
        )

    snap_by_id = {stock_id_of_record(item): item for item in snap_records}
    for bound in plan.targets:
        _verify_bound_target(
            bound=bound,
            job_id=plan.job_id,
            snap_by_id=snap_by_id,
            get_symbol_row=get_symbol_row,
            load_store_day=load_store_day,
        )
    return live_drift


def _fresh_downstream_or_raise(
    *,
    report: dict[str, Any],
    plan: RepairPlanDocument,
    job: Mapping[str, Any],
    list_downstream: Callable[[str, str, str], dict[str, Any]],
    acknowledge_supersession: bool,
) -> dict[str, Any]:
    # Always re-list dependents at apply time (never reuse the dry-run list alone).
    downstream = list_downstream(
        str(job.get("user_id") or ""),
        plan.active_snapshot_id,
        plan.active_snapshot_digest,
    )
    report["downstream"] = downstream
    if not downstream_equal(downstream, plan.downstream):
        raise InstitutionalRepairError(
            "downstream_changed",
            detail="fresh dependents differ from plan.downstream",
        )
    has_downstream = any(
        downstream.get(key)
        for key in ("candidateSets", "researchRuns", "exportManifests")
    )
    if has_downstream and not acknowledge_supersession:
        raise InstitutionalRepairError("acknowledge_supersession_required")
    return downstream


def _idempotent_report(
    report: dict[str, Any],
    plan: RepairPlanDocument,
    *,
    message: str,
) -> dict[str, Any]:
    report["idempotent"] = True
    report["snapshotId"] = plan.active_snapshot_id
    report["contentDigest"] = plan.active_snapshot_digest
    report["newContentDigest"] = plan.active_snapshot_digest
    report["message"] = message
    return report


def _call_apply_atomic(
    apply_atomic: Callable[..., dict[str, Any]],
    **kwargs: Any,
) -> dict[str, Any]:
    try:
        return apply_atomic(**kwargs)
    except ValueError as exc:
        if str(exc).startswith("downstream_changed"):
            raise InstitutionalRepairError(
                "downstream_changed",
                detail=str(exc),
            ) from exc
        raise


def _write_repaired_snapshot(
    *,
    report: dict[str, Any],
    job_id: str,
    plan: RepairPlanDocument,
    job: Mapping[str, Any],
    changed_targets: list[BoundTargetPlan],
    stamp: str,
    downstream: dict[str, Any],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    apply_atomic: Callable[..., dict[str, Any]] | None,
) -> dict[str, Any]:
    snap = get_snapshot(plan.active_snapshot_id, str(job.get("user_id") or "") or None)
    assert snap is not None
    patched_records = build_repaired_snapshot_records(
        snapshot_records=_snapshot_payload_records(snap),
        bound_targets=changed_targets,
        repair_id=plan.repair_id,
        repaired_at=stamp,
    )
    new_digest = records_digest(patched_records)
    report["newContentDigest"] = new_digest
    if new_digest == plan.active_snapshot_digest:
        return _idempotent_report(report, plan, message="digest_unchanged_no_writes")

    symbol_updates = build_symbol_updates_for_changed_targets(
        job_id=job_id,
        changed_targets=changed_targets,
        get_symbol_row=get_symbol_row,
        repair_id=plan.repair_id,
        repaired_at=stamp,
    )

    new_snapshot_id = first_pass_snapshot_id(
        user_id=str(job["user_id"]), content_digest=new_digest
    )
    wrapper = build_finalize_shaped_snapshot_payload(
        job=job,
        records=patched_records,
        supersedes={
            "snapshotId": plan.active_snapshot_id,
            "contentDigest": plan.active_snapshot_digest,
            "repairId": plan.repair_id,
            "targets": [
                {
                    "stockId": item.stock_id,
                    "date": item.date,
                    "lotKeys": list(item.lot_keys),
                }
                for item in changed_targets
            ],
        },
    )
    if apply_atomic is None:
        raise InstitutionalRepairError("apply_atomic_required")
    applied = _call_apply_atomic(
        apply_atomic,
        job_id=job_id,
        expected_active_snapshot_id=plan.active_snapshot_id,
        repair_id=plan.repair_id,
        symbol_updates=symbol_updates,
        new_snapshot_id=new_snapshot_id,
        new_content_digest=new_digest,
        new_snapshot_payload=wrapper,
        job_note=(
            f"institutional_evidence_repair:{plan.repair_id}:"
            f"{plan.active_snapshot_id}->{new_snapshot_id}"
        ),
        expected_downstream=downstream,
    )
    report["applied"] = True
    report["snapshotId"] = applied.get("snapshot_id") or new_snapshot_id
    report["contentDigest"] = new_digest
    report["newContentDigest"] = new_digest
    report["previousSnapshotId"] = plan.active_snapshot_id
    report["repairId"] = plan.repair_id
    report["atomic"] = applied
    return report


def _apply_institutional_repair(
    *,
    report: dict[str, Any],
    job_id: str,
    plan: RepairPlanDocument | None,
    expected_snapshot_id: str | None,
    get_job: Callable[[str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
    list_downstream: Callable[[str, str, str], dict[str, Any]],
    apply_atomic: Callable[..., dict[str, Any]] | None,
    acknowledge_supersession: bool,
    repaired_at: str | None,
) -> dict[str, Any]:
    if plan is None:
        raise InstitutionalRepairError("plan_required")
    if not expected_snapshot_id:
        raise InstitutionalRepairError("expected_snapshot_id_required")
    if plan.job_id != job_id:
        raise InstitutionalRepairError("plan_job_mismatch")
    job = assert_job_safe_for_repair(get_job(job_id))
    report["drift"] = verify_plan_still_matches(
        plan=plan,
        job=job,
        get_symbol_row=get_symbol_row,
        get_snapshot=get_snapshot,
        load_store_day=load_store_day,
        expected_snapshot_id=expected_snapshot_id,
    )
    downstream = _fresh_downstream_or_raise(
        report=report,
        plan=plan,
        job=job,
        list_downstream=list_downstream,
        acknowledge_supersession=acknowledge_supersession,
    )

    stamp = repaired_at or datetime.now(UTC).isoformat()
    changed_targets = [
        bound
        for bound in plan.targets
        if not _lot_maps_equal(bound.before_lots, bound.after_lots)
    ]
    unchanged_targets = [
        bound
        for bound in plan.targets
        if _lot_maps_equal(bound.before_lots, bound.after_lots)
    ]
    report["unchanged"] = [
        {"stockId": item.stock_id, "date": item.date, "lotKeys": list(item.lot_keys)}
        for item in unchanged_targets
    ]
    if plan.targets and not changed_targets:
        return _idempotent_report(report, plan, message="lots_already_match_no_writes")

    return _write_repaired_snapshot(
        report=report,
        job_id=job_id,
        plan=plan,
        job=job,
        changed_targets=changed_targets,
        stamp=stamp,
        downstream=downstream,
        get_snapshot=get_snapshot,
        get_symbol_row=get_symbol_row,
        apply_atomic=apply_atomic,
    )


def _dry_run_institutional_repair(
    *,
    report: dict[str, Any],
    job_id: str,
    targets: Sequence[InstitutionalRepairTarget] | None,
    get_job: Callable[[str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
    list_downstream: Callable[[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    if targets is None:
        raise InstitutionalRepairError("targets_required")
    built = build_repair_plan(
        job_id=job_id,
        targets=targets,
        get_job=get_job,
        get_snapshot=get_snapshot,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        list_downstream=list_downstream,
    )
    report["plan"] = built.to_dict()
    report["activeSnapshotId"] = built.active_snapshot_id
    report["activeSnapshotDigest"] = built.active_snapshot_digest
    report["drift"] = built.drift
    report["skipped"] = built.skipped
    report["downstream"] = built.downstream
    report["actionable"] = len(built.targets)
    return report


def execute_institutional_repair(
    *,
    job_id: str,
    targets: Sequence[InstitutionalRepairTarget] | None = None,
    plan: RepairPlanDocument | None = None,
    expected_snapshot_id: str | None = None,
    get_job: Callable[[str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
    list_downstream: Callable[[str, str, str], dict[str, Any]],
    apply_atomic: Callable[..., dict[str, Any]] | None = None,
    apply: bool = False,
    acknowledge_supersession: bool = False,
    repaired_at: str | None = None,
) -> dict[str, Any]:
    """Dry-run builds a bound plan; apply requires that plan and snapshot CAS."""
    report: dict[str, Any] = {
        "jobId": job_id,
        "dryRun": not apply,
        "applied": False,
        "error": None,
    }
    try:
        if apply:
            return _apply_institutional_repair(
                report=report,
                job_id=job_id,
                plan=plan,
                expected_snapshot_id=expected_snapshot_id,
                get_job=get_job,
                get_snapshot=get_snapshot,
                get_symbol_row=get_symbol_row,
                load_store_day=load_store_day,
                list_downstream=list_downstream,
                apply_atomic=apply_atomic,
                acknowledge_supersession=acknowledge_supersession,
                repaired_at=repaired_at,
            )
        return _dry_run_institutional_repair(
            report=report,
            job_id=job_id,
            targets=targets,
            get_job=get_job,
            get_snapshot=get_snapshot,
            get_symbol_row=get_symbol_row,
            load_store_day=load_store_day,
            list_downstream=list_downstream,
        )
    except Exception as exc:  # noqa: BLE001 — always attach partial report
        report["error"] = {
            "type": type(exc).__name__,
            "code": getattr(exc, "code", None),
            "detail": getattr(exc, "detail", None) or str(exc),
        }
        if isinstance(exc, InstitutionalRepairError):
            exc.report = dict(report)
            raise
        wrapped = InstitutionalRepairError(
            "unexpected_failure", detail=str(exc), report=report
        )
        raise wrapped from exc
