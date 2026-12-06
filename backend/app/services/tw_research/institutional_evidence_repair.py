"""Targeted First-Pass institutional_5d reconciliation / repair (#362).

Default mode is dry-run. Apply rewrites trust/total (or listed) lot fields from
verified ``taiwan_institutional_daily`` share rows via ``net_shares_to_lots``,
then supersedes the job's active snapshot. Does not reopen research runs,
replay the universe, or call upstream institutional APIs.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable, Mapping, Sequence

from app.services.tw_research.constants import FIRST_PASS_VERSION
from app.services.tw_research.first_pass_durable import first_pass_snapshot_id
from app.services.tw_research.institutional_evidence import (
    DEFAULT_REPAIR_LOT_KEYS,
    INSTITUTIONAL_FIELD,
    StoreInstitutionalShares,
    apply_institutional_session_patch,
    diff_institutional_session,
    diffs_as_dicts,
    find_session_point,
    guard_unexpected_old_lots,
    institutional_point_from_shares,
    parse_force_refetch_fields,
)

StoreDayLoader = Callable[[str, str, str], StoreInstitutionalShares | None]
# (market, symbol, date) -> row


@dataclass(frozen=True)
class InstitutionalRepairTarget:
    stock_id: str
    date: str
    lot_keys: tuple[str, ...] = DEFAULT_REPAIR_LOT_KEYS
    expected_old_lots: Mapping[str, float | None] | None = None
    market: str | None = None
    symbol: str | None = None


@dataclass(frozen=True)
class InstitutionalRepairPlanItem:
    target: InstitutionalRepairTarget
    symbol: str
    market: str
    diffs: tuple[Any, ...]
    skipped_reason: str | None = None

    @property
    def needs_repair(self) -> bool:
        return self.skipped_reason is None and any(diff.differs for diff in self.diffs)


class InstitutionalRepairError(RuntimeError):
    def __init__(self, code: str, *, detail: str | None = None) -> None:
        super().__init__(code if detail is None else f"{code}:{detail}")
        self.code = code
        self.detail = detail


def _symbol_from_stock_id(stock_id: str) -> str:
    text = str(stock_id or "").strip().upper()
    if ":" in text:
        return text.split(":", 1)[1]
    return text


def _market_from_payload(payload: Mapping[str, Any], fallback: str | None) -> str:
    if fallback:
        return str(fallback).strip()
    market = payload.get("market") or payload.get("exchange")
    text = str(market or "").strip()
    if text.upper() in {"TWSE", "TPEX"}:
        return "TPEx" if text.upper() == "TPEX" else "TWSE"
    if text.upper() == "TW":
        # Catalog market code alone is ambiguous; callers should pass market.
        raise InstitutionalRepairError("market_required", detail="ambiguous_TW_market")
    if not text:
        raise InstitutionalRepairError("market_required")
    return text


def plan_institutional_repairs(
    *,
    job_id: str,
    targets: Sequence[InstitutionalRepairTarget],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
) -> list[InstitutionalRepairPlanItem]:
    """Build field-level before/after diffs against verified store rows."""
    planned: list[InstitutionalRepairPlanItem] = []
    for target in targets:
        row = get_symbol_row(job_id, target.stock_id)
        if row is None:
            planned.append(
                InstitutionalRepairPlanItem(
                    target=target,
                    symbol=_symbol_from_stock_id(target.stock_id),
                    market=str(target.market or ""),
                    diffs=(),
                    skipped_reason="symbol_result_missing",
                )
            )
            continue
        payload = dict(row.get("payload") or {})
        symbol = str(target.symbol or payload.get("symbol") or _symbol_from_stock_id(target.stock_id))
        try:
            market = _market_from_payload(payload, target.market)
        except InstitutionalRepairError as exc:
            planned.append(
                InstitutionalRepairPlanItem(
                    target=target,
                    symbol=symbol,
                    market=str(target.market or ""),
                    diffs=(),
                    skipped_reason=exc.code,
                )
            )
            continue
        fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
        institutional = fields.get(INSTITUTIONAL_FIELD) if isinstance(fields, dict) else None
        value = institutional.get("value") if isinstance(institutional, dict) else None
        store_row = load_store_day(market, symbol, target.date)
        if store_row is None:
            planned.append(
                InstitutionalRepairPlanItem(
                    target=target,
                    symbol=symbol,
                    market=market,
                    diffs=(),
                    skipped_reason="store_row_missing",
                )
            )
            continue
        if target.expected_old_lots:
            point = find_session_point(value, date=target.date)
            problems = guard_unexpected_old_lots(
                point=point, expected_old=target.expected_old_lots
            )
            if problems:
                planned.append(
                    InstitutionalRepairPlanItem(
                        target=target,
                        symbol=symbol,
                        market=market,
                        diffs=(),
                        skipped_reason="unexpected_old_value:" + ",".join(problems),
                    )
                )
                continue
        diffs = tuple(
            diff_institutional_session(
                stock_id=target.stock_id,
                symbol=symbol,
                date=target.date,
                first_pass_field_value=value,
                store_row=store_row,
                lot_keys=target.lot_keys,
            )
        )
        planned.append(
            InstitutionalRepairPlanItem(
                target=target,
                symbol=symbol,
                market=market,
                diffs=diffs,
            )
        )
    return planned


def patch_payload_institutional_sessions(
    payload: Mapping[str, Any],
    *,
    symbol: str,
    date: str,
    store_row: StoreInstitutionalShares,
    lot_keys: Sequence[str],
    repaired_at: str | None = None,
) -> dict[str, Any]:
    """Return a copy of the symbol payload with one institutional session patched."""
    out = json.loads(json.dumps(payload, default=str))
    fields = out.setdefault("fields", {})
    if not isinstance(fields, dict):
        raise InstitutionalRepairError("fields_missing")
    institutional = fields.get(INSTITUTIONAL_FIELD)
    if not isinstance(institutional, dict):
        raise InstitutionalRepairError("institutional_field_missing")
    expected = institutional_point_from_shares(store_row, symbol=symbol)
    updates = {key: expected.get(key) for key in lot_keys}
    institutional["value"] = apply_institutional_session_patch(
        institutional.get("value"),
        date=date,
        lot_updates=updates,
    )
    audit = list(out.get("institutionalEvidenceRepairs") or [])
    audit.append(
        {
            "field": INSTITUTIONAL_FIELD,
            "date": date,
            "lotKeys": list(lot_keys),
            "source": "taiwan_institutional_daily",
            "repairedAt": repaired_at or datetime.now(UTC).isoformat(),
            "beforeAfter": {
                key: {
                    "after": updates.get(key),
                }
                for key in lot_keys
            },
        }
    )
    out["institutionalEvidenceRepairs"] = audit
    # Clear one-shot force markers so apply does not leave reclaim flags behind.
    out.pop("forceRefetchFields", None)
    return out


def assert_job_safe_for_repair(job: Mapping[str, Any] | None) -> dict[str, Any]:
    if job is None:
        raise InstitutionalRepairError("job_not_found")
    status = str(job.get("status") or "")
    if status in {"failed", "cancelled"}:
        raise InstitutionalRepairError("job_terminal", detail=status)
    if job.get("deletion_state"):
        raise InstitutionalRepairError("job_deletion_in_progress")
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


def rebuild_active_snapshot_from_symbol_payloads(
    *,
    job: Mapping[str, Any],
    payloads: Sequence[Mapping[str, Any]],
    save_snapshot: Callable[..., dict[str, Any]],
    set_job_snapshot: Callable[..., dict[str, Any] | None],
) -> dict[str, Any]:
    """Create a new immutable snapshot from current symbol payloads and retarget the job.

    Prior snapshot rows are left intact (digest-addressed supersession).
    """
    job_id = str(job["job_id"])
    user_id = str(job["user_id"])
    payload_list = [dict(item) for item in payloads]
    digest = hashlib.sha256(
        json.dumps(payload_list, sort_keys=True, separators=(",", ":"), default=str).encode(
            "utf-8"
        )
    ).hexdigest()
    snapshot_id = first_pass_snapshot_id(user_id=user_id, content_digest=digest)
    wrapper = {
        "firstPassVersion": FIRST_PASS_VERSION,
        "universeVersion": job["universe_version"],
        "requestedCount": len(job.get("stock_ids") or []),
        "collectedCount": len(payload_list),
        "dedupedCount": len(job.get("stock_ids") or []),
        "records": payload_list,
        "universeDigest": job.get("universe_digest"),
        "jobId": job_id,
        "notes": [
            "Immutable first-pass dataset for analyst review.",
            "Superseded after institutional evidence repair (#362).",
        ],
        "coverageSummary": {
            "symbolsRequestedAfterDedupe": len(job.get("stock_ids") or []),
            "symbolsPersisted": len(payload_list),
            "note": "Snapshot rebuilt from repaired symbol payloads.",
        },
    }
    saved = save_snapshot(
        snapshot_id=snapshot_id,
        user_id=user_id,
        universe_version=str(job["universe_version"]),
        first_pass_version=str(job.get("first_pass_version") or FIRST_PASS_VERSION),
        content_digest=digest,
        payload=wrapper,
        stock_ids=list(job.get("stock_ids") or []),
    )
    updated_job = set_job_snapshot(
        job_id,
        snapshot_id=saved["snapshot_id"],
        quality_status=str(job.get("quality_status") or "complete_attempted"),
    )
    return {
        "previousSnapshotId": job.get("active_snapshot_id"),
        "snapshotId": saved["snapshot_id"],
        "contentDigest": saved["content_digest"],
        "job": updated_job,
    }


def execute_institutional_repair(
    *,
    job_id: str,
    targets: Sequence[InstitutionalRepairTarget],
    get_job: Callable[[str], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    load_store_day: StoreDayLoader,
    update_symbol_payload: Callable[..., bool],
    list_snapshot_payloads: Callable[[str], list[dict[str, Any]]],
    save_snapshot: Callable[..., dict[str, Any]],
    set_job_snapshot: Callable[..., dict[str, Any] | None],
    apply: bool = False,
    repaired_at: str | None = None,
) -> dict[str, Any]:
    """Dry-run (default) or apply store-backed institutional session repairs."""
    job = assert_job_safe_for_repair(get_job(job_id))
    plan = plan_institutional_repairs(
        job_id=job_id,
        targets=targets,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
    )
    actionable = [item for item in plan if item.needs_repair]
    report: dict[str, Any] = {
        "jobId": job_id,
        "dryRun": not apply,
        "activeSnapshotId": job.get("active_snapshot_id"),
        "targets": len(targets),
        "actionable": len(actionable),
        "skipped": [
            {
                "stockId": item.target.stock_id,
                "date": item.target.date,
                "reason": item.skipped_reason,
            }
            for item in plan
            if item.skipped_reason
        ],
        "unchanged": [
            {
                "stockId": item.target.stock_id,
                "date": item.target.date,
                "diffs": diffs_as_dicts(item.diffs),
            }
            for item in plan
            if item.skipped_reason is None and not item.needs_repair
        ],
        "diffs": [
            {
                "stockId": item.target.stock_id,
                "date": item.target.date,
                "market": item.market,
                "symbol": item.symbol,
                "diffs": diffs_as_dicts(item.diffs),
            }
            for item in actionable
        ],
        "applied": [],
        "snapshot": None,
    }
    if not apply:
        return report

    if any(item.skipped_reason and item.skipped_reason.startswith("unexpected_old") for item in plan):
        raise InstitutionalRepairError("unexpected_old_values")
    if any(item.skipped_reason == "store_row_missing" for item in plan):
        raise InstitutionalRepairError("store_row_missing")

    # Re-check lease immediately before writes.
    job = assert_job_safe_for_repair(get_job(job_id))
    stamp = repaired_at or datetime.now(UTC).isoformat()
    for item in actionable:
        row = get_symbol_row(job_id, item.target.stock_id)
        if row is None:
            raise InstitutionalRepairError("symbol_result_missing", detail=item.target.stock_id)
        expected_updated_at = row.get("updated_at")
        store_row = load_store_day(item.market, item.symbol, item.target.date)
        if store_row is None:
            raise InstitutionalRepairError("store_row_missing", detail=item.target.stock_id)
        patched = patch_payload_institutional_sessions(
            row.get("payload") or {},
            symbol=item.symbol,
            date=item.target.date,
            store_row=store_row,
            lot_keys=item.target.lot_keys,
            repaired_at=stamp,
        )
        ok = update_symbol_payload(
            job_id=job_id,
            stock_id=item.target.stock_id,
            status=str(row.get("status") or "ok"),
            payload=patched,
            expected_updated_at=expected_updated_at,
        )
        if not ok:
            raise InstitutionalRepairError("concurrent_symbol_change", detail=item.target.stock_id)
        report["applied"].append(
            {
                "stockId": item.target.stock_id,
                "date": item.target.date,
                "lotKeys": list(item.target.lot_keys),
            }
        )

    if job.get("active_snapshot_id") or actionable:
        payloads = list_snapshot_payloads(job_id)
        report["snapshot"] = rebuild_active_snapshot_from_symbol_payloads(
            job=job,
            payloads=payloads,
            save_snapshot=save_snapshot,
            set_job_snapshot=set_job_snapshot,
        )
    return report


def force_refetch_fields_from_payload(payload: Mapping[str, Any] | None) -> set[str]:
    if not isinstance(payload, Mapping):
        return set()
    return parse_force_refetch_fields(payload.get("forceRefetchFields"))
