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
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable, Mapping, Sequence

from app.repositories.tw_research_first_pass_dependents import (
    normalize_downstream_dependents,
)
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
    return hashlib.sha256(_stable_json(payload).encode("utf-8")).hexdigest()


def _downstream_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return _stable_json(normalize_downstream_dependents(left)) == _stable_json(
        normalize_downstream_dependents(right)
    )


def _symbol_from_stock_id(stock_id: str) -> str:
    text = str(stock_id or "").strip().upper()
    if ":" in text:
        return text.split(":", 1)[1]
    return text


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


def _stock_id_of_record(record: Mapping[str, Any]) -> str:
    return str(record.get("stockId") or record.get("stock_id") or "").strip().upper()


def _stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _records_digest(records: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(_stable_json(list(records)).encode("utf-8")).hexdigest()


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


def detect_symbol_snapshot_drift(
    *,
    snapshot_records: Sequence[Mapping[str, Any]],
    symbol_payloads_by_id: Mapping[str, Mapping[str, Any]],
    allowlisted: set[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    """List non-allowlisted differences between active snapshot and current symbol rows."""
    drift: list[dict[str, Any]] = []
    snap_by_id = {_stock_id_of_record(record): dict(record) for record in snapshot_records}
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
            value = _institutional_value(side)
            if value is None:
                continue
            fields = side.setdefault("fields", {})
            institutional = fields.setdefault(INSTITUTIONAL_FIELD, {})
            masked: list[dict[str, Any]] = []
            for point in value:
                date = str(point.get("date") or "")
                masked_point = dict(point)
                for lot_key in list(masked_point.keys()):
                    if (stock_id, date, lot_key) in allowlisted:
                        masked_point[lot_key] = "__ALLOWLISTED__"
                masked.append(masked_point)
            institutional["value"] = masked
        if _stable_json(snap_cmp) != _stable_json(sym_cmp):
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
        return BoundTargetPlan(
            stock_id=stock_id,
            date=target.date,
            market="",
            symbol=_symbol_from_stock_id(stock_id),
            lot_keys=target.lot_keys,
            symbol_updated_at=symbol_updated_at,
            before_lots={},
            store_shares={},
            after_lots={},
            skipped_reason="stock_not_in_universe",
        )
    symbol = str(target.symbol or record.get("symbol") or _symbol_from_stock_id(stock_id))
    try:
        market = resolve_market_from_payload(record, fallback=target.market)
    except ValueError as exc:
        return BoundTargetPlan(
            stock_id=stock_id,
            date=target.date,
            market=str(target.market or ""),
            symbol=symbol,
            lot_keys=target.lot_keys,
            symbol_updated_at=symbol_updated_at,
            before_lots={},
            store_shares={},
            after_lots={},
            skipped_reason=str(exc),
        )
    fields = record.get("fields") if isinstance(record.get("fields"), Mapping) else {}
    institutional = fields.get(INSTITUTIONAL_FIELD) if isinstance(fields, Mapping) else None
    if not isinstance(institutional, Mapping):
        return BoundTargetPlan(
            stock_id=stock_id,
            date=target.date,
            market=market,
            symbol=symbol,
            lot_keys=target.lot_keys,
            symbol_updated_at=symbol_updated_at,
            before_lots={},
            store_shares={},
            after_lots={},
            skipped_reason="institutional_field_missing",
        )
    if str(institutional.get("status") or "") != "ok":
        return BoundTargetPlan(
            stock_id=stock_id,
            date=target.date,
            market=market,
            symbol=symbol,
            lot_keys=target.lot_keys,
            symbol_updated_at=symbol_updated_at,
            before_lots={},
            store_shares={},
            after_lots={},
            skipped_reason="institutional_status_not_ok",
        )
    point = find_session_point(institutional.get("value"), date=target.date)
    if point is None:
        return BoundTargetPlan(
            stock_id=stock_id,
            date=target.date,
            market=market,
            symbol=symbol,
            lot_keys=target.lot_keys,
            symbol_updated_at=symbol_updated_at,
            before_lots={},
            store_shares={},
            after_lots={},
            skipped_reason="session_date_missing",
        )
    before_lots: dict[str, float] = {}
    for lot_key in target.lot_keys:
        raw = point.get(lot_key)
        if not isinstance(raw, (int, float)):
            return BoundTargetPlan(
                stock_id=stock_id,
                date=target.date,
                market=market,
                symbol=symbol,
                lot_keys=target.lot_keys,
                symbol_updated_at=symbol_updated_at,
                before_lots={},
                store_shares={},
                after_lots={},
                skipped_reason=f"lot_key_not_numeric:{lot_key}",
            )
        before_lots[lot_key] = float(raw)

    store_row = load_store_day(market, symbol, target.date)
    if store_row is None:
        return BoundTargetPlan(
            stock_id=stock_id,
            date=target.date,
            market=market,
            symbol=symbol,
            lot_keys=target.lot_keys,
            symbol_updated_at=symbol_updated_at,
            before_lots=before_lots,
            store_shares={},
            after_lots={},
            skipped_reason="store_row_missing",
        )
    expected = institutional_point_from_shares(store_row, symbol=symbol)
    after_lots = {key: float(expected[key]) for key in target.lot_keys}
    store_shares = {
        _share_key_for_lot(key): int(
            {
                "foreignNetLots": store_row.foreign_net_shares,
                "trustNetLots": store_row.investment_trust_net_shares,
                "dealerNetLots": store_row.dealer_net_shares,
                "totalNetLots": store_row.total_net_shares,
            }[key]
        )
        for key in target.lot_keys
    }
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
    by_id = {_stock_id_of_record(record): copy.deepcopy(dict(record)) for record in snapshot_records}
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
        by_id[_stock_id_of_record(record)]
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
    digest = str(snap.get("content_digest") or _records_digest(snapshot_records))
    universe = {str(item).upper() for item in (job.get("stock_ids") or [])}
    deduped = dedupe_targets(targets)
    allowlisted = _allowlisted_paths(deduped)

    symbol_payloads: dict[str, dict[str, Any]] = {}
    symbol_updated: dict[str, str] = {}
    for stock_id in universe:
        row = get_symbol_row(job_id, stock_id)
        if row is None:
            continue
        symbol_payloads[stock_id] = dict(row.get("payload") or {})
        symbol_updated[stock_id] = str(row.get("updated_at") or "")

    drift = detect_symbol_snapshot_drift(
        snapshot_records=snapshot_records,
        symbol_payloads_by_id=symbol_payloads,
        allowlisted=allowlisted,
    )

    snap_by_id = {_stock_id_of_record(record): record for record in snapshot_records}
    bound_targets: list[BoundTargetPlan] = []
    skipped: list[dict[str, Any]] = []
    for target in deduped:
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
            skipped.append(
                {
                    "stockId": bound.stock_id,
                    "date": bound.date,
                    "reason": bound.skipped_reason,
                }
            )
            continue
        # Prefer before lots from the active snapshot record (authoritative).
        snap_record = snap_by_id.get(stock_id)
        if snap_record is not None:
            rebound = _validate_target_against_record(
                target=target,
                record=snap_record,
                symbol_updated_at=updated_at,
                universe=universe,
                load_store_day=load_store_day,
            )
            if rebound.skipped_reason:
                skipped.append(
                    {
                        "stockId": stock_id,
                        "date": target.date,
                        "reason": rebound.skipped_reason,
                    }
                )
                continue
            bound = rebound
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
    recomputed_sha = plan_document_sha256(plan.to_dict(include_sha=False))
    if not plan.plan_sha256 or plan.plan_sha256 != recomputed_sha:
        raise InstitutionalRepairError("plan_sha256_mismatch")
    if str(job.get("active_snapshot_id")) != plan.active_snapshot_id:
        raise InstitutionalRepairError("snapshot_mismatch", detail="active_changed")
    if expected_snapshot_id != plan.active_snapshot_id:
        raise InstitutionalRepairError("expected_snapshot_mismatch")
    snap = get_snapshot(plan.active_snapshot_id, str(job.get("user_id") or "") or None)
    if snap is None:
        raise InstitutionalRepairError("active_snapshot_missing")
    if str(snap.get("content_digest")) != plan.active_snapshot_digest:
        raise InstitutionalRepairError("snapshot_digest_mismatch")
    if plan.skipped:
        raise InstitutionalRepairError("plan_has_skipped_targets")

    snap_records = [
        dict(item)
        for item in ((snap.get("payload") or {}).get("records") or [])
        if isinstance(item, Mapping)
    ]
    universe = {str(item).upper() for item in (job.get("stock_ids") or [])}
    symbol_payloads: dict[str, dict[str, Any]] = {}
    for stock_id in universe:
        row = get_symbol_row(plan.job_id, stock_id)
        if row is None:
            continue
        symbol_payloads[stock_id] = dict(row.get("payload") or {})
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

    snap_by_id = {_stock_id_of_record(item): item for item in snap_records}
    for bound in plan.targets:
        row = get_symbol_row(plan.job_id, bound.stock_id)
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
    return live_drift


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
            if plan is None:
                raise InstitutionalRepairError("plan_required")
            if not expected_snapshot_id:
                raise InstitutionalRepairError("expected_snapshot_id_required")
            if plan.job_id != job_id:
                raise InstitutionalRepairError("plan_job_mismatch")
            job = assert_job_safe_for_repair(get_job(job_id))
            live_drift = verify_plan_still_matches(
                plan=plan,
                job=job,
                get_symbol_row=get_symbol_row,
                get_snapshot=get_snapshot,
                load_store_day=load_store_day,
                expected_snapshot_id=expected_snapshot_id,
            )
            report["drift"] = live_drift
            # Always re-list dependents at apply time (never reuse the dry-run list alone).
            downstream = list_downstream(
                str(job.get("user_id") or ""),
                plan.active_snapshot_id,
                plan.active_snapshot_digest,
            )
            report["downstream"] = downstream
            if not _downstream_equal(downstream, plan.downstream):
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
                report["idempotent"] = True
                report["snapshotId"] = plan.active_snapshot_id
                report["contentDigest"] = plan.active_snapshot_digest
                report["newContentDigest"] = plan.active_snapshot_digest
                report["message"] = "lots_already_match_no_writes"
                return report

            snap = get_snapshot(plan.active_snapshot_id, str(job.get("user_id") or "") or None)
            assert snap is not None
            snap_records = [
                dict(item)
                for item in ((snap.get("payload") or {}).get("records") or [])
                if isinstance(item, Mapping)
            ]
            patched_records = build_repaired_snapshot_records(
                snapshot_records=snap_records,
                bound_targets=changed_targets,
                repair_id=plan.repair_id,
                repaired_at=stamp,
            )
            new_digest = _records_digest(patched_records)
            report["newContentDigest"] = new_digest
            if new_digest == plan.active_snapshot_digest:
                report["idempotent"] = True
                report["snapshotId"] = plan.active_snapshot_id
                report["contentDigest"] = plan.active_snapshot_digest
                report["message"] = "digest_unchanged_no_writes"
                return report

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
            try:
                applied = apply_atomic(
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
            except ValueError as exc:
                if str(exc).startswith("downstream_changed"):
                    raise InstitutionalRepairError(
                        "downstream_changed",
                        detail=str(exc),
                    ) from exc
                raise
            report["applied"] = True
            report["snapshotId"] = applied.get("snapshot_id") or new_snapshot_id
            report["contentDigest"] = new_digest
            report["newContentDigest"] = new_digest
            report["previousSnapshotId"] = plan.active_snapshot_id
            report["repairId"] = plan.repair_id
            report["atomic"] = applied
            return report

        # Dry-run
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
