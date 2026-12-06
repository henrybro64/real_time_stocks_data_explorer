"""Targeted First-Pass official_pb / official_dividend_yield reconciliation (#362).

Historical repair only: operator-supplied dated TPEx peQryDate JSON is SHA-256
verified and parsed with the production TPEx parser. No live fetch and no typed
repair constants. Dry-run writes a bound plan; ``--apply`` requires that plan plus
``--expected-snapshot-id`` and reuses the institutional atomic CAS transaction
without weakening institutional drift masking.
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from app.repositories.tw_research_first_pass_dependents import (
    normalize_downstream_dependents,
)
from app.services.key_stats_service import _parse_tpex_pe_payload
from app.services.tw_research.first_pass_durable import first_pass_snapshot_id
from app.services.tw_research.institutional_evidence import normalize_taiwan_board
from app.services.tw_research.institutional_evidence_repair import (
    InstitutionalRepairError,
    assert_job_safe_for_repair,
    build_finalize_shaped_snapshot_payload,
)

PB_FIELD = "official_pb"
YIELD_FIELD = "official_dividend_yield"
PE_FIELD = "official_pe"
REPAIR_FIELDS = (PB_FIELD, YIELD_FIELD)
PB_SOURCE = "TPEx official daily P/B"
YIELD_SOURCE = "TPEx official daily yield"
PE_SOURCE_TPEX = "TPEx official daily P/E"
AUDIT_KEY = "valuationEvidenceRepairs"

# Authoritative blank official P/E on a published TPEx row (historical + current).
# Do not treat other non-retryable gaps (missing snapshot, not-in-snapshot,
# malformed/provider failures, bare official_pe_unavailable) as blank cells.
_AUTHORITATIVE_TPEX_BLANK_PE_REASONS = frozenset(
    {
        "TPEx official daily P/E did not report a usable P/E value (peStatus=missing).",
        # Short historical marker preserved on some frozen audits/fixtures.
        "peStatus=missing",
    }
)
# Exact (source, reason) pairs allowed in addition to current TPEx PE source +
# reasons above. key_stats_service is accepted only for this frozen production
# TW:3363 wording — never as a broad blank-P/E wildcard.
_AUTHORITATIVE_BLANK_PE_SOURCE_REASON_PAIRS = frozenset(
    {
        (
            "key_stats_service",
            "TPEx official daily P/E did not report a usable P/E value.",
        ),
    }
)

LoadEvidence = Callable[[str], Mapping[str, Any]]


class ValuationRepairError(InstitutionalRepairError):
    """Same shape as institutional errors; distinct type for callers/tests."""


@dataclass(frozen=True)
class ValuationEvidenceRef:
    """Operator-declared evidence file: path + expected SHA-256 + publication day."""

    path: str
    sha256: str
    evidence_date: str
    board: str = "TPEx"


@dataclass(frozen=True)
class ValuationRepairTarget:
    stock_id: str
    evidence_date: str
    evidence_sha256: str


@dataclass
class BoundValuationTarget:
    stock_id: str
    symbol: str
    evidence_date: str
    evidence_sha256: str
    symbol_updated_at: str
    pe_source_as_of: str | None
    pe_before: dict[str, Any] | None
    before_pb: dict[str, Any] | None
    before_yield: dict[str, Any] | None
    after_pb: dict[str, Any]
    after_yield: dict[str, Any]
    evidence_pe: float | None
    evidence_pe_blank: bool
    evidence_pb: float
    evidence_yield: float
    disposition: str  # needs_repair | exact_prior_repair
    skipped_reason: str | None = None


@dataclass
class ValuationRepairPlanDocument:
    job_id: str
    active_snapshot_id: str
    active_snapshot_digest: str
    repair_id: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    targets: list[BoundValuationTarget] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    drift: list[dict[str, Any]] = field(default_factory=list)
    downstream: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    plan_sha256: str = ""

    def to_dict(self, *, include_sha: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "jobId": self.job_id,
            "activeSnapshotId": self.active_snapshot_id,
            "activeSnapshotDigest": self.active_snapshot_digest,
            "repairId": self.repair_id,
            "createdAt": self.created_at,
            "evidence": list(self.evidence),
            "targets": [
                {
                    "stockId": item.stock_id,
                    "symbol": item.symbol,
                    "evidenceDate": item.evidence_date,
                    "evidenceSha256": item.evidence_sha256,
                    "symbolUpdatedAt": item.symbol_updated_at,
                    "peSourceAsOf": item.pe_source_as_of,
                    "peBefore": item.pe_before,
                    "beforePb": item.before_pb,
                    "beforeYield": item.before_yield,
                    "afterPb": item.after_pb,
                    "afterYield": item.after_yield,
                    "evidencePe": item.evidence_pe,
                    "evidencePeBlank": item.evidence_pe_blank,
                    "evidencePb": item.evidence_pb,
                    "evidenceYield": item.evidence_yield,
                    "disposition": item.disposition,
                }
                for item in self.targets
                if item.skipped_reason is None
            ],
            "skipped": list(self.skipped),
            "drift": list(self.drift),
            "downstream": dict(self.downstream),
        }
        if include_sha and self.plan_sha256:
            payload["planSha256"] = self.plan_sha256
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ValuationRepairPlanDocument:
        targets: list[BoundValuationTarget] = []
        for item in payload.get("targets") or []:
            if not isinstance(item, Mapping):
                continue
            targets.append(
                BoundValuationTarget(
                    stock_id=str(item["stockId"]),
                    symbol=str(item.get("symbol") or ""),
                    evidence_date=str(item["evidenceDate"]),
                    evidence_sha256=str(item["evidenceSha256"]),
                    symbol_updated_at=str(item.get("symbolUpdatedAt") or ""),
                    pe_source_as_of=(
                        None
                        if item.get("peSourceAsOf") is None
                        else str(item.get("peSourceAsOf"))
                    ),
                    pe_before=(
                        dict(item["peBefore"])
                        if isinstance(item.get("peBefore"), Mapping)
                        else None
                    ),
                    before_pb=(
                        dict(item["beforePb"])
                        if isinstance(item.get("beforePb"), Mapping)
                        else None
                    ),
                    before_yield=(
                        dict(item["beforeYield"])
                        if isinstance(item.get("beforeYield"), Mapping)
                        else None
                    ),
                    after_pb=dict(item["afterPb"]),
                    after_yield=dict(item["afterYield"]),
                    evidence_pe=(
                        None
                        if item.get("evidencePe") is None
                        else float(item["evidencePe"])
                    ),
                    evidence_pe_blank=bool(item.get("evidencePeBlank")),
                    evidence_pb=float(item["evidencePb"]),
                    evidence_yield=float(item["evidenceYield"]),
                    disposition=str(item.get("disposition") or "needs_repair"),
                )
            )
        return cls(
            job_id=str(payload["jobId"]),
            active_snapshot_id=str(payload["activeSnapshotId"]),
            active_snapshot_digest=str(payload["activeSnapshotDigest"]),
            repair_id=str(payload["repairId"]),
            evidence=[
                dict(item) for item in (payload.get("evidence") or []) if isinstance(item, Mapping)
            ],
            targets=targets,
            skipped=[
                dict(item) for item in (payload.get("skipped") or []) if isinstance(item, Mapping)
            ],
            drift=[
                dict(item) for item in (payload.get("drift") or []) if isinstance(item, Mapping)
            ],
            downstream=dict(payload.get("downstream") or {}),
            created_at=str(payload.get("createdAt") or ""),
            plan_sha256=str(payload.get("planSha256") or ""),
        )


def _stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _records_digest(records: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(_stable_json(list(records)).encode("utf-8")).hexdigest()


def plan_document_sha256(plan_payload: Mapping[str, Any]) -> str:
    payload = {key: value for key, value in dict(plan_payload).items() if key != "planSha256"}
    return hashlib.sha256(_stable_json(payload).encode("utf-8")).hexdigest()


def _downstream_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return _stable_json(normalize_downstream_dependents(left)) == _stable_json(
        normalize_downstream_dependents(right)
    )


def _stock_id_of_record(record: Mapping[str, Any]) -> str:
    return str(record.get("stockId") or record.get("stock_id") or "").strip().upper()


def _symbol_from_stock_id(stock_id: str) -> str:
    text = str(stock_id or "").strip().upper()
    if ":" in text:
        return text.split(":", 1)[1]
    return text


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_and_verify_tpex_evidence(
    *,
    path: Path,
    expected_sha256: str,
    evidence_date: str,
    board: str = "TPEx",
) -> dict[str, Any]:
    """Read operator-supplied TPEx JSON; verify hash/board/date; parse with production parser."""
    if str(board or "").strip().upper() != "TPEX":
        raise ValuationRepairError("evidence_board_not_tpex", detail=str(board))
    if not path.is_file():
        raise ValuationRepairError("evidence_file_missing", detail=str(path))
    actual = sha256_file(path)
    expected = str(expected_sha256 or "").strip().lower()
    if actual != expected:
        raise ValuationRepairError(
            "evidence_sha256_mismatch",
            detail=f"expected={expected} actual={actual}",
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValuationRepairError("evidence_json_invalid", detail=str(exc)) from exc
    parsed = _parse_tpex_pe_payload(payload)
    if parsed is None:
        raise ValuationRepairError("evidence_tpex_no_data")
    rows, publication_date = parsed
    if publication_date != evidence_date:
        raise ValuationRepairError(
            "evidence_date_mismatch",
            detail=f"expected={evidence_date} publication={publication_date}",
        )
    return {
        "path": str(path),
        "sha256": actual,
        "evidenceDate": evidence_date,
        "board": "TPEx",
        "rows": rows,
        "publicationDate": publication_date,
    }


def _field_dict(record: Mapping[str, Any], name: str) -> dict[str, Any] | None:
    fields = record.get("fields")
    if not isinstance(fields, Mapping):
        return None
    raw = fields.get(name)
    if not isinstance(raw, Mapping):
        return None
    return dict(raw)


def _is_authoritative_tpex_blank_pe_reason(reason: object) -> bool:
    text = str(reason or "").strip()
    if not text:
        return False
    if text in _AUTHORITATIVE_TPEX_BLANK_PE_REASONS:
        return True
    # Current key_stats wording variants that still cite TPEx + peStatus=missing.
    lower = text.lower()
    return (
        "tpex official daily p/e" in lower
        and "did not report a usable p/e value" in lower
        and "pestatus=missing" in lower
    )


def _is_authoritative_blank_pe_field(frozen_pe: Mapping[str, Any]) -> bool:
    source = str(frozen_pe.get("source") or "").strip()
    reason = str(frozen_pe.get("reason") or "").strip()
    if (source, reason) in _AUTHORITATIVE_BLANK_PE_SOURCE_REASON_PAIRS:
        return True
    if source != PE_SOURCE_TPEX:
        return False
    return _is_authoritative_tpex_blank_pe_reason(reason)


def _pe_values_match(
    *,
    frozen_pe: Mapping[str, Any] | None,
    evidence_pe: float | None,
    evidence_pe_blank: bool,
) -> bool:
    if frozen_pe is None:
        return False
    status = str(frozen_pe.get("status") or "")
    if evidence_pe_blank:
        if status != "unavailable":
            return False
        if not _is_authoritative_blank_pe_field(frozen_pe):
            return False
        value = frozen_pe.get("value")
        if value not in (None, {}):
            if isinstance(value, Mapping) and value.get("peRatio") is not None:
                return False
        return True
    if status != "ok":
        return False
    value = frozen_pe.get("value")
    if not isinstance(value, Mapping):
        return False
    pe_ratio = value.get("peRatio")
    if not isinstance(pe_ratio, (int, float)) or evidence_pe is None:
        return False
    return float(pe_ratio) == float(evidence_pe)


def require_tpex_record_identity(record: Mapping[str, Any]) -> str | None:
    """Return a skip reason when the frozen payload is not explicitly TPEx.

    Uses only the record's ``exchange`` / board-valued ``market`` fields. Does
    not infer TPEx from the evidence file. Catalog ``market=TW`` alone is not
    board identity.
    """
    exchange_norm = normalize_taiwan_board(record.get("exchange"))
    market_norm = normalize_taiwan_board(record.get("market"))
    if exchange_norm is not None and market_norm is not None and exchange_norm != market_norm:
        return "exchange_identity_conflict"
    board = exchange_norm or market_norm
    if board is None:
        return "exchange_identity_missing"
    if board != "TPEx":
        return "exchange_not_tpex"
    return None


def _pb_yield_field_ok(field: Mapping[str, Any] | None, *, kind: str) -> bool:
    if field is None:
        return False
    if str(field.get("status") or "") != "ok":
        return False
    value = field.get("value")
    if not isinstance(value, Mapping):
        return False
    if kind == "pb":
        return isinstance(value.get("pbRatio"), (int, float))
    return isinstance(value.get("dividendYieldPercent"), (int, float))


def _field_values_equal(left: Mapping[str, Any] | None, right: Mapping[str, Any] | None) -> bool:
    if left is None or right is None:
        return left is None and right is None
    return _stable_json(left) == _stable_json(right)


def _find_exact_prior_repair(
    record: Mapping[str, Any],
    *,
    evidence_sha256: str,
    after_pb: Mapping[str, Any],
    after_yield: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    audits = record.get(AUDIT_KEY)
    if not isinstance(audits, list):
        return None
    for entry in audits:
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("evidenceSha256") or "").lower() != evidence_sha256.lower():
            continue
        fields = entry.get("fields")
        if not isinstance(fields, Mapping):
            continue
        pb_side = fields.get(PB_FIELD)
        yield_side = fields.get(YIELD_FIELD)
        if not isinstance(pb_side, Mapping) or not isinstance(yield_side, Mapping):
            continue
        if _stable_json(pb_side.get("after")) != _stable_json(after_pb):
            continue
        if _stable_json(yield_side.get("after")) != _stable_json(after_yield):
            continue
        return entry
    return None


def build_repaired_pb_field(
    *,
    evidence_pb: float,
    source_as_of: str | None,
    captured_at: str | None,
) -> dict[str, Any]:
    return {
        "field": PB_FIELD,
        "status": "ok",
        "source": PB_SOURCE,
        "source_as_of": source_as_of,
        "captured_at": captured_at,
        "freshness_class": "quote_or_eod_day",
        "reason": None,
        "value": {"pbRatio": float(evidence_pb), "pbRatioType": "official_daily"},
    }


def build_repaired_yield_field(
    *,
    evidence_yield: float,
    source_as_of: str | None,
    captured_at: str | None,
) -> dict[str, Any]:
    return {
        "field": YIELD_FIELD,
        "status": "ok",
        "source": YIELD_SOURCE,
        "source_as_of": source_as_of,
        "captured_at": captured_at,
        "freshness_class": "quote_or_eod_day",
        "reason": None,
        "value": {
            "dividendYieldPercent": float(evidence_yield),
            "dividendYieldType": "official_daily",
        },
    }


def recompute_completeness_from_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    """Mirror ``first_pass._symbol_completeness`` against a frozen dict payload."""
    fields_raw = record.get("fields") if isinstance(record.get("fields"), Mapping) else {}
    fields = fields_raw if isinstance(fields_raw, Mapping) else {}
    statuses = [str((fields[key] or {}).get("status") or "") for key in fields]
    attempted = len(fields)
    ok = sum(1 for status in statuses if status == "ok")
    partial = sum(1 for status in statuses if status == "partial")
    unavailable = sum(1 for status in statuses if status == "unavailable")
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
    fund_fields = [fields[key] for key in fundamental_keys if key in fields]
    fund_ok = sum(
        1
        for item in fund_fields
        if isinstance(item, Mapping) and str(item.get("status") or "") == "ok"
    )
    name_status = str(record.get("nameStatus") or record.get("name_status") or "")
    return {
        "identityComplete": name_status == "ok" and record.get("error") is None,
        "fieldsAttempted": attempted,
        "fieldsOk": ok,
        "fieldsPartial": partial,
        "fieldsUnavailable": unavailable,
        "fundamentalFieldsAttempted": len(fund_fields),
        "fundamentalFieldsOk": fund_ok,
        "fundamentalComplete": False,
        "technicalSecondPassInvoked": False,
        "note": (
            "Attempted counts are denominators; ok counts are numerators. "
            "A finished first-pass run does not imply fundamental completeness."
        ),
    }


def pe_based_coverage_summary(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Mirror ``first_pass._coverage_summary`` PE numerators for assertions."""
    total = len(records)
    with_name = sum(
        1 for record in records if str(record.get("nameStatus") or record.get("name_status") or "") == "ok"
    )
    catalog_ok = sum(1 for record in records if record.get("error") is None)
    fund_ok_any = 0
    for record in records:
        pe = _field_dict(record, PE_FIELD)
        if pe is not None and str(pe.get("status") or "") == "ok":
            fund_ok_any += 1
    return {
        "symbolsRequestedAfterDedupe": total,
        "symbolsWithCatalogIdentity": catalog_ok,
        "symbolsWithVerifiedName": with_name,
        "symbolsWithOfficialPe": fund_ok_any,
        "validFundamentalRecords": fund_ok_any,
    }


def detect_valuation_symbol_snapshot_drift(
    *,
    snapshot_records: Sequence[Mapping[str, Any]],
    symbol_payloads_by_id: Mapping[str, Mapping[str, Any]],
    allowlisted_stock_ids: set[str],
) -> list[dict[str, Any]]:
    """Whole-universe drift; mask only valuation repair fields for allowlisted stocks.

    Does not broaden institutional lot masking — institutional_5d remains fully
    compared. Allowlisted stocks may differ only on official_pb, official_dividend_yield,
    completeness, and valuationEvidenceRepairs.
    """
    drift: list[dict[str, Any]] = []
    snap_by_id = {_stock_id_of_record(record): dict(record) for record in snapshot_records}
    symbol_ids = set(symbol_payloads_by_id)
    snap_ids = set(snap_by_id)
    for missing in sorted(snap_ids - symbol_ids):
        drift.append({"stockId": missing, "reason": "symbol_row_missing"})
    for extra in sorted(symbol_ids - snap_ids):
        drift.append({"stockId": extra, "reason": "symbol_row_not_in_snapshot"})

    for stock_id in sorted(snap_ids & symbol_ids):
        snap_cmp = copy.deepcopy(snap_by_id[stock_id])
        sym_cmp = copy.deepcopy(dict(symbol_payloads_by_id[stock_id]))
        if stock_id in allowlisted_stock_ids:
            for side in (snap_cmp, sym_cmp):
                fields = side.get("fields")
                if isinstance(fields, dict):
                    for name in REPAIR_FIELDS:
                        if name in fields:
                            fields[name] = "__ALLOWLISTED__"
                side["completeness"] = "__ALLOWLISTED__"
                side[AUDIT_KEY] = "__ALLOWLISTED__"
        if _stable_json(snap_cmp) != _stable_json(sym_cmp):
            drift.append({"stockId": stock_id, "reason": "unrelated_payload_drift"})
    return drift


def _build_after_fields(
    *,
    record: Mapping[str, Any],
    evidence_pb: float,
    evidence_yield: float,
    pe_as_of: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    before_pb = _field_dict(record, PB_FIELD)
    before_yield = _field_dict(record, YIELD_FIELD)
    pb_captured = None if before_pb is None else before_pb.get("captured_at") or before_pb.get("capturedAt")
    yield_captured = (
        None if before_yield is None else before_yield.get("captured_at") or before_yield.get("capturedAt")
    )
    after_pb = build_repaired_pb_field(
        evidence_pb=evidence_pb,
        source_as_of=pe_as_of,
        captured_at=str(pb_captured) if pb_captured is not None else None,
    )
    after_yield = build_repaired_yield_field(
        evidence_yield=evidence_yield,
        source_as_of=pe_as_of,
        captured_at=str(yield_captured) if yield_captured is not None else None,
    )
    return after_pb, after_yield


def bind_valuation_target(
    *,
    target: ValuationRepairTarget,
    record: Mapping[str, Any],
    symbol_updated_at: str,
    universe: set[str],
    evidence_by_sha: Mapping[str, Mapping[str, Any]],
) -> BoundValuationTarget:
    stock_id = str(target.stock_id).strip().upper()
    symbol = _symbol_from_stock_id(stock_id)
    base = BoundValuationTarget(
        stock_id=stock_id,
        symbol=symbol,
        evidence_date=str(target.evidence_date),
        evidence_sha256=str(target.evidence_sha256).lower(),
        symbol_updated_at=symbol_updated_at,
        pe_source_as_of=None,
        pe_before=None,
        before_pb=None,
        before_yield=None,
        after_pb={},
        after_yield={},
        evidence_pe=None,
        evidence_pe_blank=False,
        evidence_pb=0.0,
        evidence_yield=0.0,
        disposition="needs_repair",
    )
    if stock_id not in universe:
        base.skipped_reason = "stock_not_in_universe"
        return base
    identity_reason = require_tpex_record_identity(record)
    if identity_reason is not None:
        base.skipped_reason = identity_reason
        return base
    evidence = evidence_by_sha.get(str(target.evidence_sha256).lower())
    if evidence is None:
        base.skipped_reason = "evidence_not_loaded"
        return base
    if str(evidence.get("evidenceDate")) != str(target.evidence_date):
        base.skipped_reason = "evidence_date_mismatch"
        return base
    rows = evidence.get("rows")
    if not isinstance(rows, Mapping):
        base.skipped_reason = "evidence_rows_missing"
        return base
    row = rows.get(symbol)
    if not isinstance(row, Mapping):
        base.skipped_reason = "symbol_missing_from_evidence"
        return base

    evidence_pb_raw = row.get("pbRatio")
    evidence_yield_raw = row.get("dividendYieldPercent")
    if not isinstance(evidence_pb_raw, (int, float)):
        base.skipped_reason = "evidence_pb_missing"
        return base
    if not isinstance(evidence_yield_raw, (int, float)):
        base.skipped_reason = "evidence_yield_missing"
        return base
    evidence_pe = row.get("peRatio")
    pe_status = row.get("peStatus")
    evidence_pe_blank = evidence_pe is None and pe_status == "missing"
    if evidence_pe is None and not evidence_pe_blank:
        base.skipped_reason = "evidence_pe_unusable"
        return base
    if evidence_pe is not None and not isinstance(evidence_pe, (int, float)):
        base.skipped_reason = "evidence_pe_unusable"
        return base

    pe_field = _field_dict(record, PE_FIELD)
    if pe_field is None:
        base.skipped_reason = "official_pe_missing"
        return base
    pe_as_of = pe_field.get("source_as_of") or pe_field.get("sourceAsOf")
    pe_as_of_str = str(pe_as_of) if pe_as_of is not None else None
    if pe_as_of_str != str(target.evidence_date):
        base.skipped_reason = "pe_source_as_of_mismatch"
        return base
    if not _pe_values_match(
        frozen_pe=pe_field,
        evidence_pe=float(evidence_pe) if isinstance(evidence_pe, (int, float)) else None,
        evidence_pe_blank=evidence_pe_blank,
    ):
        base.skipped_reason = "evidence_pe_mismatch"
        return base

    after_pb, after_yield = _build_after_fields(
        record=record,
        evidence_pb=float(evidence_pb_raw),
        evidence_yield=float(evidence_yield_raw),
        pe_as_of=pe_as_of_str,
    )
    before_pb = _field_dict(record, PB_FIELD)
    before_yield = _field_dict(record, YIELD_FIELD)
    base.pe_source_as_of = pe_as_of_str
    base.pe_before = dict(pe_field)
    base.before_pb = before_pb
    base.before_yield = before_yield
    base.after_pb = after_pb
    base.after_yield = after_yield
    base.evidence_pe = float(evidence_pe) if isinstance(evidence_pe, (int, float)) else None
    base.evidence_pe_blank = evidence_pe_blank
    base.evidence_pb = float(evidence_pb_raw)
    base.evidence_yield = float(evidence_yield_raw)

    matches_after = _field_values_equal(before_pb, after_pb) and _field_values_equal(
        before_yield, after_yield
    )
    prior = _find_exact_prior_repair(
        record,
        evidence_sha256=base.evidence_sha256,
        after_pb=after_pb,
        after_yield=after_yield,
    )
    # Exact completed repair is idempotent only when both fields already match
    # the evidence-shaped after values and the audit entry is present.
    if matches_after and prior is not None:
        base.disposition = "exact_prior_repair"
        return base
    # Refuse any already-populated field outside that exact prior (including
    # partial population of only P/B or only yield — patch always replaces both).
    pb_populated = _pb_yield_field_ok(before_pb, kind="pb")
    yield_populated = _pb_yield_field_ok(before_yield, kind="yield")
    if pb_populated or yield_populated:
        base.skipped_reason = (
            "partially_populated_without_prior_repair"
            if pb_populated != yield_populated
            else "already_populated_without_prior_repair"
        )
        return base
    base.disposition = "needs_repair"
    return base


def patch_record_valuation_fields(
    record: Mapping[str, Any],
    *,
    bound: BoundValuationTarget,
    repair_id: str,
    repaired_at: str,
) -> dict[str, Any]:
    out = copy.deepcopy(dict(record))
    fields = out.setdefault("fields", {})
    if not isinstance(fields, dict):
        raise ValuationRepairError("fields_missing")
    pe_before = copy.deepcopy(_field_dict(out, PE_FIELD))
    before_pb = copy.deepcopy(_field_dict(out, PB_FIELD))
    before_yield = copy.deepcopy(_field_dict(out, YIELD_FIELD))
    fields[PB_FIELD] = copy.deepcopy(bound.after_pb)
    fields[YIELD_FIELD] = copy.deepcopy(bound.after_yield)
    # Preserve PE and unrelated fields; recompute completeness only.
    out["completeness"] = recompute_completeness_from_payload(out)
    audit = list(out.get(AUDIT_KEY) or [])
    audit.append(
        {
            "repairId": repair_id,
            "evidenceSha256": bound.evidence_sha256,
            "evidenceDate": bound.evidence_date,
            "board": "TPEx",
            "repairedAt": repaired_at,
            "fields": {
                PB_FIELD: {"before": before_pb, "after": copy.deepcopy(bound.after_pb)},
                YIELD_FIELD: {
                    "before": before_yield,
                    "after": copy.deepcopy(bound.after_yield),
                },
            },
            "preservedOfficialPe": pe_before,
            "provenance": {
                "kind": "historical_tpex_valuation_repair",
                "issue": 362,
                "parser": "_parse_tpex_pe_payload",
                "deploymentVersionAttribution": "unverified",
            },
        }
    )
    out[AUDIT_KEY] = audit
    return out


def build_repaired_valuation_snapshot_records(
    *,
    snapshot_records: Sequence[Mapping[str, Any]],
    bound_targets: Sequence[BoundValuationTarget],
    repair_id: str,
    repaired_at: str,
) -> list[dict[str, Any]]:
    by_id = {_stock_id_of_record(record): copy.deepcopy(dict(record)) for record in snapshot_records}
    for bound in bound_targets:
        if bound.disposition != "needs_repair":
            continue
        record = by_id.get(bound.stock_id)
        if record is None:
            raise ValuationRepairError("snapshot_record_missing", detail=bound.stock_id)
        by_id[bound.stock_id] = patch_record_valuation_fields(
            record,
            bound=bound,
            repair_id=repair_id,
            repaired_at=repaired_at,
        )
    return [by_id[_stock_id_of_record(record)] for record in snapshot_records]


def build_valuation_symbol_updates(
    *,
    job_id: str,
    changed_targets: Sequence[BoundValuationTarget],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    repair_id: str,
    repaired_at: str,
) -> list[dict[str, Any]]:
    updates: list[dict[str, Any]] = []
    for bound in changed_targets:
        row = get_symbol_row(job_id, bound.stock_id)
        if row is None:
            raise ValuationRepairError("symbol_result_missing", detail=bound.stock_id)
        if str(row.get("updated_at") or "") != bound.symbol_updated_at:
            raise ValuationRepairError("updated_at_mismatch", detail=bound.stock_id)
        payload = patch_record_valuation_fields(
            dict(row.get("payload") or {}),
            bound=bound,
            repair_id=repair_id,
            repaired_at=repaired_at,
        )
        updates.append(
            {
                "stock_id": bound.stock_id,
                "status": str(row.get("status") or "ok"),
                "payload": payload,
                "expected_updated_at": bound.symbol_updated_at,
            }
        )
    return updates


def dedupe_valuation_targets(
    targets: Sequence[ValuationRepairTarget],
) -> list[ValuationRepairTarget]:
    ordered: dict[str, ValuationRepairTarget] = {}
    for target in targets:
        stock_id = str(target.stock_id).strip().upper()
        ordered[stock_id] = ValuationRepairTarget(
            stock_id=stock_id,
            evidence_date=str(target.evidence_date).strip(),
            evidence_sha256=str(target.evidence_sha256).strip().lower(),
        )
    return list(ordered.values())


def build_valuation_repair_plan(
    *,
    job_id: str,
    targets: Sequence[ValuationRepairTarget],
    evidence_refs: Sequence[ValuationEvidenceRef],
    get_job: Callable[[str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    list_downstream: Callable[[str, str, str], dict[str, Any]],
    resolve_evidence_path: Callable[[str], Path] | None = None,
    repair_id: str | None = None,
    created_at: str | None = None,
) -> ValuationRepairPlanDocument:
    job = assert_job_safe_for_repair(get_job(job_id))
    snapshot_id = str(job["active_snapshot_id"])
    snap = get_snapshot(snapshot_id, str(job.get("user_id") or "") or None)
    if snap is None:
        raise ValuationRepairError("active_snapshot_missing")
    snap_payload = dict(snap.get("payload") or {})
    snapshot_records = [
        dict(item) for item in (snap_payload.get("records") or []) if isinstance(item, Mapping)
    ]
    digest = str(snap.get("content_digest") or _records_digest(snapshot_records))
    universe = {str(item).upper() for item in (job.get("stock_ids") or [])}
    deduped = dedupe_valuation_targets(targets)

    evidence_by_sha: dict[str, dict[str, Any]] = {}
    evidence_meta: list[dict[str, Any]] = []
    path_resolver = resolve_evidence_path or (lambda raw: Path(raw).expanduser().resolve())
    for ref in evidence_refs:
        loaded = load_and_verify_tpex_evidence(
            path=path_resolver(ref.path),
            expected_sha256=ref.sha256,
            evidence_date=ref.evidence_date,
            board=ref.board,
        )
        sha = str(loaded["sha256"]).lower()
        evidence_by_sha[sha] = loaded
        evidence_meta.append(
            {
                "path": loaded["path"],
                "sha256": sha,
                "evidenceDate": loaded["evidenceDate"],
                "board": "TPEx",
                "symbolCount": len(loaded["rows"]),
            }
        )

    symbol_payloads: dict[str, dict[str, Any]] = {}
    symbol_updated: dict[str, str] = {}
    for stock_id in universe:
        row = get_symbol_row(job_id, stock_id)
        if row is None:
            continue
        symbol_payloads[stock_id] = dict(row.get("payload") or {})
        symbol_updated[stock_id] = str(row.get("updated_at") or "")

    allowlisted = {item.stock_id.upper() for item in deduped}
    drift = detect_valuation_symbol_snapshot_drift(
        snapshot_records=snapshot_records,
        symbol_payloads_by_id=symbol_payloads,
        allowlisted_stock_ids=allowlisted,
    )

    snap_by_id = {_stock_id_of_record(record): record for record in snapshot_records}
    bound_targets: list[BoundValuationTarget] = []
    skipped: list[dict[str, Any]] = []
    for target in deduped:
        stock_id = target.stock_id.upper()
        record = snap_by_id.get(stock_id) or symbol_payloads.get(stock_id) or {}
        bound = bind_valuation_target(
            target=target,
            record=record,
            symbol_updated_at=symbol_updated.get(stock_id, ""),
            universe=universe,
            evidence_by_sha=evidence_by_sha,
        )
        if bound.skipped_reason:
            skipped.append(
                {
                    "stockId": bound.stock_id,
                    "evidenceDate": bound.evidence_date,
                    "reason": bound.skipped_reason,
                }
            )
            continue
        snap_record = snap_by_id.get(stock_id)
        if snap_record is not None:
            rebound = bind_valuation_target(
                target=target,
                record=snap_record,
                symbol_updated_at=symbol_updated.get(stock_id, ""),
                universe=universe,
                evidence_by_sha=evidence_by_sha,
            )
            if rebound.skipped_reason:
                skipped.append(
                    {
                        "stockId": stock_id,
                        "evidenceDate": target.evidence_date,
                        "reason": rebound.skipped_reason,
                    }
                )
                continue
            bound = rebound
        symbol_payload = symbol_payloads.get(stock_id)
        if symbol_payload is not None:
            symbol_bound = bind_valuation_target(
                target=target,
                record=symbol_payload,
                symbol_updated_at=symbol_updated.get(stock_id, ""),
                universe=universe,
                evidence_by_sha=evidence_by_sha,
            )
            if symbol_bound.skipped_reason:
                skipped.append(
                    {
                        "stockId": stock_id,
                        "evidenceDate": target.evidence_date,
                        "reason": f"symbol:{symbol_bound.skipped_reason}",
                    }
                )
                continue
            if symbol_bound.disposition != bound.disposition:
                skipped.append(
                    {
                        "stockId": stock_id,
                        "evidenceDate": target.evidence_date,
                        "reason": "symbol_disposition_mismatch",
                    }
                )
                continue
        bound_targets.append(bound)

    downstream = list_downstream(
        str(job.get("user_id") or ""),
        snapshot_id,
        digest,
    )
    plan = ValuationRepairPlanDocument(
        job_id=job_id,
        active_snapshot_id=snapshot_id,
        active_snapshot_digest=digest,
        repair_id=repair_id or f"val_repair_{uuid.uuid4().hex[:16]}",
        evidence=evidence_meta,
        targets=bound_targets,
        skipped=skipped,
        drift=drift,
        downstream=downstream,
        created_at=created_at or datetime.now(UTC).isoformat(),
    )
    plan.plan_sha256 = plan_document_sha256(plan.to_dict(include_sha=False))
    return plan


def verify_valuation_plan_still_matches(
    *,
    plan: ValuationRepairPlanDocument,
    job: Mapping[str, Any],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    evidence_by_sha: Mapping[str, Mapping[str, Any]],
    expected_snapshot_id: str,
) -> list[dict[str, Any]]:
    recomputed_sha = plan_document_sha256(plan.to_dict(include_sha=False))
    if not plan.plan_sha256 or plan.plan_sha256 != recomputed_sha:
        raise ValuationRepairError("plan_sha256_mismatch")
    if str(job.get("active_snapshot_id")) != plan.active_snapshot_id:
        raise ValuationRepairError("snapshot_mismatch", detail="active_changed")
    if expected_snapshot_id != plan.active_snapshot_id:
        raise ValuationRepairError("expected_snapshot_mismatch")
    snap = get_snapshot(plan.active_snapshot_id, str(job.get("user_id") or "") or None)
    if snap is None:
        raise ValuationRepairError("active_snapshot_missing")
    if str(snap.get("content_digest")) != plan.active_snapshot_digest:
        raise ValuationRepairError("snapshot_digest_mismatch")
    if plan.skipped:
        raise ValuationRepairError("plan_has_skipped_targets")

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
    allowlisted = {item.stock_id for item in plan.targets}
    live_drift = detect_valuation_symbol_snapshot_drift(
        snapshot_records=snap_records,
        symbol_payloads_by_id=symbol_payloads,
        allowlisted_stock_ids=allowlisted,
    )
    if live_drift:
        raise ValuationRepairError(
            "unrelated_drift",
            detail=f"{len(live_drift)} drifted symbols",
        )

    snap_by_id = {_stock_id_of_record(item): item for item in snap_records}
    for bound in plan.targets:
        row = get_symbol_row(plan.job_id, bound.stock_id)
        if row is None:
            raise ValuationRepairError("symbol_result_missing", detail=bound.stock_id)
        if str(row.get("updated_at") or "") != bound.symbol_updated_at:
            raise ValuationRepairError("updated_at_mismatch", detail=bound.stock_id)
        record = snap_by_id.get(bound.stock_id)
        if record is None:
            raise ValuationRepairError("snapshot_record_missing", detail=bound.stock_id)
        target = ValuationRepairTarget(
            stock_id=bound.stock_id,
            evidence_date=bound.evidence_date,
            evidence_sha256=bound.evidence_sha256,
        )
        rebound = bind_valuation_target(
            target=target,
            record=record,
            symbol_updated_at=bound.symbol_updated_at,
            universe={bound.stock_id},
            evidence_by_sha=evidence_by_sha,
        )
        if rebound.skipped_reason:
            raise ValuationRepairError("target_no_longer_valid", detail=rebound.skipped_reason)
        if rebound.disposition != bound.disposition:
            raise ValuationRepairError("disposition_mismatch", detail=bound.stock_id)
        if _stable_json(rebound.after_pb) != _stable_json(bound.after_pb):
            raise ValuationRepairError("after_pb_mismatch", detail=bound.stock_id)
        if _stable_json(rebound.after_yield) != _stable_json(bound.after_yield):
            raise ValuationRepairError("after_yield_mismatch", detail=bound.stock_id)
        if _stable_json(rebound.before_pb) != _stable_json(bound.before_pb):
            raise ValuationRepairError("before_pb_mismatch", detail=bound.stock_id)
        if _stable_json(rebound.before_yield) != _stable_json(bound.before_yield):
            raise ValuationRepairError("before_yield_mismatch", detail=bound.stock_id)

        # Drift allowlist masks PB/yield on allowlisted stocks, so exact-prior /
        # needs-repair must also rebind the live symbol payload before no-op or patch.
        symbol_payload = dict(row.get("payload") or {})
        symbol_bound = bind_valuation_target(
            target=target,
            record=symbol_payload,
            symbol_updated_at=bound.symbol_updated_at,
            universe={bound.stock_id},
            evidence_by_sha=evidence_by_sha,
        )
        if symbol_bound.skipped_reason:
            raise ValuationRepairError(
                "symbol_target_no_longer_valid",
                detail=f"{bound.stock_id}:{symbol_bound.skipped_reason}",
            )
        if symbol_bound.disposition != bound.disposition:
            raise ValuationRepairError(
                "exact_prior_symbol_mismatch"
                if bound.disposition == "exact_prior_repair"
                else "symbol_disposition_mismatch",
                detail=bound.stock_id,
            )
        if bound.disposition == "exact_prior_repair":
            if not (
                _field_values_equal(symbol_bound.before_pb, bound.after_pb)
                and _field_values_equal(symbol_bound.before_yield, bound.after_yield)
            ):
                raise ValuationRepairError(
                    "exact_prior_symbol_mismatch",
                    detail=bound.stock_id,
                )
        elif not (
            _field_values_equal(symbol_bound.before_pb, bound.before_pb)
            and _field_values_equal(symbol_bound.before_yield, bound.before_yield)
        ):
            raise ValuationRepairError(
                "symbol_before_mismatch",
                detail=bound.stock_id,
            )
    return live_drift


def execute_valuation_repair(
    *,
    job_id: str,
    targets: Sequence[ValuationRepairTarget] | None = None,
    evidence_refs: Sequence[ValuationEvidenceRef] | None = None,
    plan: ValuationRepairPlanDocument | None = None,
    expected_snapshot_id: str | None = None,
    get_job: Callable[[str], dict[str, Any] | None],
    get_snapshot: Callable[[str, str | None], dict[str, Any] | None],
    get_symbol_row: Callable[[str, str], dict[str, Any] | None],
    list_downstream: Callable[[str, str, str], dict[str, Any]],
    resolve_evidence_path: Callable[[str], Path] | None = None,
    apply_atomic: Callable[..., dict[str, Any]] | None = None,
    apply: bool = False,
    acknowledge_supersession: bool = False,
    repaired_at: str | None = None,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "jobId": job_id,
        "dryRun": not apply,
        "applied": False,
        "error": None,
    }
    try:
        path_resolver = resolve_evidence_path or (lambda raw: Path(raw).expanduser().resolve())
        if apply:
            if plan is None:
                raise ValuationRepairError("plan_required")
            if not expected_snapshot_id:
                raise ValuationRepairError("expected_snapshot_id_required")
            if plan.job_id != job_id:
                raise ValuationRepairError("plan_job_mismatch")
            job = assert_job_safe_for_repair(get_job(job_id))

            evidence_by_sha: dict[str, dict[str, Any]] = {}
            for meta in plan.evidence:
                loaded = load_and_verify_tpex_evidence(
                    path=path_resolver(str(meta["path"])),
                    expected_sha256=str(meta["sha256"]),
                    evidence_date=str(meta["evidenceDate"]),
                    board=str(meta.get("board") or "TPEx"),
                )
                evidence_by_sha[str(loaded["sha256"]).lower()] = loaded

            live_drift = verify_valuation_plan_still_matches(
                plan=plan,
                job=job,
                get_symbol_row=get_symbol_row,
                get_snapshot=get_snapshot,
                evidence_by_sha=evidence_by_sha,
                expected_snapshot_id=expected_snapshot_id,
            )
            report["drift"] = live_drift
            downstream = list_downstream(
                str(job.get("user_id") or ""),
                plan.active_snapshot_id,
                plan.active_snapshot_digest,
            )
            report["downstream"] = downstream
            if not _downstream_equal(downstream, plan.downstream):
                raise ValuationRepairError(
                    "downstream_changed",
                    detail="fresh dependents differ from plan.downstream",
                )
            has_downstream = any(
                downstream.get(key)
                for key in ("candidateSets", "researchRuns", "exportManifests")
            )
            if has_downstream and not acknowledge_supersession:
                raise ValuationRepairError("acknowledge_supersession_required")

            stamp = repaired_at or datetime.now(UTC).isoformat()
            changed = [item for item in plan.targets if item.disposition == "needs_repair"]
            exact_prior = [
                item for item in plan.targets if item.disposition == "exact_prior_repair"
            ]
            report["exactPriorRepair"] = [
                {"stockId": item.stock_id, "evidenceDate": item.evidence_date}
                for item in exact_prior
            ]
            if plan.targets and not changed:
                report["idempotent"] = True
                report["snapshotId"] = plan.active_snapshot_id
                report["contentDigest"] = plan.active_snapshot_digest
                report["newContentDigest"] = plan.active_snapshot_digest
                report["message"] = "exact_prior_repair_no_writes"
                return report

            snap = get_snapshot(plan.active_snapshot_id, str(job.get("user_id") or "") or None)
            assert snap is not None
            snap_records = [
                dict(item)
                for item in ((snap.get("payload") or {}).get("records") or [])
                if isinstance(item, Mapping)
            ]
            coverage_before = pe_based_coverage_summary(snap_records)
            patched_records = build_repaired_valuation_snapshot_records(
                snapshot_records=snap_records,
                bound_targets=changed,
                repair_id=plan.repair_id,
                repaired_at=stamp,
            )
            coverage_after = pe_based_coverage_summary(patched_records)
            if coverage_before != coverage_after:
                raise ValuationRepairError(
                    "pe_coverage_changed",
                    detail=_stable_json({"before": coverage_before, "after": coverage_after}),
                )
            new_digest = _records_digest(patched_records)
            report["newContentDigest"] = new_digest
            if new_digest == plan.active_snapshot_digest:
                report["idempotent"] = True
                report["snapshotId"] = plan.active_snapshot_id
                report["contentDigest"] = plan.active_snapshot_digest
                report["message"] = "digest_unchanged_no_writes"
                return report

            symbol_updates = build_valuation_symbol_updates(
                job_id=job_id,
                changed_targets=changed,
                get_symbol_row=get_symbol_row,
                repair_id=plan.repair_id,
                repaired_at=stamp,
            )
            # Symbol payloads must equal replacement snapshot records for patched ids.
            patched_by_id = {_stock_id_of_record(item): item for item in patched_records}
            for update in symbol_updates:
                stock_id = str(update["stock_id"])
                if _stable_json(update["payload"]) != _stable_json(patched_by_id[stock_id]):
                    raise ValuationRepairError(
                        "symbol_snapshot_payload_mismatch",
                        detail=stock_id,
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
                    "kind": "valuation_evidence_repair",
                    "targets": [
                        {
                            "stockId": item.stock_id,
                            "evidenceDate": item.evidence_date,
                            "evidenceSha256": item.evidence_sha256,
                            "fields": list(REPAIR_FIELDS),
                        }
                        for item in changed
                    ],
                },
            )
            if apply_atomic is None:
                raise ValuationRepairError("apply_atomic_required")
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
                        f"valuation_evidence_repair:{plan.repair_id}:"
                        f"{plan.active_snapshot_id}->{new_snapshot_id}"
                    ),
                    expected_downstream=downstream,
                )
            except ValueError as exc:
                if str(exc).startswith("downstream_changed"):
                    raise ValuationRepairError(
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
            report["peCoverage"] = coverage_after
            return report

        if targets is None:
            raise ValuationRepairError("targets_required")
        if evidence_refs is None:
            raise ValuationRepairError("evidence_required")
        built = build_valuation_repair_plan(
            job_id=job_id,
            targets=targets,
            evidence_refs=evidence_refs,
            get_job=get_job,
            get_snapshot=get_snapshot,
            get_symbol_row=get_symbol_row,
            list_downstream=list_downstream,
            resolve_evidence_path=path_resolver,
        )
        report["plan"] = built.to_dict()
        report["activeSnapshotId"] = built.active_snapshot_id
        report["activeSnapshotDigest"] = built.active_snapshot_digest
        report["drift"] = built.drift
        report["skipped"] = built.skipped
        report["downstream"] = built.downstream
        report["actionable"] = sum(
            1 for item in built.targets if item.disposition == "needs_repair"
        )
        report["exactPriorRepair"] = sum(
            1 for item in built.targets if item.disposition == "exact_prior_repair"
        )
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
        wrapped = ValuationRepairError("unexpected_failure", detail=str(exc), report=report)
        raise wrapped from exc
