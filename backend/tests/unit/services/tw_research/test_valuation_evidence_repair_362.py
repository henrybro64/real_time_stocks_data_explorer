"""#362 historical TPEx valuation First-Pass repair planning and apply semantics."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from app.services.tw_research.valuation_evidence_repair import (
    AUDIT_KEY,
    PB_FIELD,
    YIELD_FIELD,
    ValuationEvidenceRef,
    ValuationRepairError,
    ValuationRepairPlanDocument,
    ValuationRepairTarget,
    bind_valuation_target,
    build_repaired_valuation_snapshot_records,
    detect_valuation_symbol_snapshot_drift,
    execute_valuation_repair,
    load_and_verify_tpex_evidence,
    pe_based_coverage_summary,
    plan_document_sha256,
    recompute_completeness_from_payload,
    sha256_file,
)
from tests.unit.services.test_key_stats_service import _tpex_pe_qry_payload

ACCEPTANCE = [
    ("TW:3081", "3081", "2026-11-18", "20261118", "45.12", 29.01, 0.24, False),
    ("TW:3363", "3363", "2026-11-18", "20261118", "N/A", 6.28, 0.0, True),
    ("TW:4979", "4979", "2026-11-18", "20261118", "22.50", 9.79, 0.66, False),
    ("TW:6274", "6274", "2026-11-17", "20261117", "18.40", 8.41, 0.95, False),
]


def _unavailable_pb_yield(*, as_of: str, captured_at: str = "2026-11-19T01:00:00+00:00") -> dict:
    return {
        PB_FIELD: {
            "field": PB_FIELD,
            "status": "unavailable",
            "source": "key_stats_service",
            "source_as_of": as_of,
            "captured_at": captured_at,
            "reason": "official_pb_not_present_in_valuation_snapshot",
            "value": None,
        },
        YIELD_FIELD: {
            "field": YIELD_FIELD,
            "status": "unavailable",
            "source": "key_stats_service",
            "source_as_of": as_of,
            "captured_at": captured_at,
            "reason": "official_yield_not_present_in_valuation_snapshot",
            "value": None,
        },
    }


def _pe_field(*, as_of: str, pe: float | None, blank: bool) -> dict[str, Any]:
    if blank:
        return {
            "field": "official_pe",
            "status": "unavailable",
            "source": "TPEx official daily P/E",
            "source_as_of": as_of,
            "captured_at": "2026-11-19T01:00:00+00:00",
            "reason": "TPEx official daily P/E did not report a usable P/E value (peStatus=missing).",
            "value": None,
        }
    return {
        "field": "official_pe",
        "status": "ok",
        "source": "TPEx official daily P/E",
        "source_as_of": as_of,
        "captured_at": "2026-11-19T01:00:00+00:00",
        "value": {"peRatio": pe, "peRatioType": "official_daily"},
    }


def _gap_record(
    stock_id: str,
    *,
    as_of: str,
    pe: float | None,
    blank: bool,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fields = {
        "official_pe": _pe_field(as_of=as_of, pe=pe, blank=blank),
        **_unavailable_pb_yield(as_of=as_of),
        "institutional_5d": {
            "status": "ok",
            "value": [{"date": as_of, "trustNetLots": 1.0}],
        },
        "margin": {"status": "ok", "value": {"keep": True}},
    }
    if extra_fields:
        fields.update(extra_fields)
    record = {
        "stockId": stock_id,
        "symbol": stock_id.split(":", 1)[-1],
        "market": "TPEx",
        "exchange": "TPEx",
        "nameStatus": "ok",
        "status": "ok",
        "error": None,
        "fields": fields,
    }
    record["completeness"] = recompute_completeness_from_payload(record)
    return record


def _write_evidence(tmp_path: Path, *, cases: list[tuple], date: str, yyyymmdd: str) -> tuple[Path, str]:
    # One file may hold multiple symbols for the same publication date.
    fields = [
        "股票代號",
        "公司名稱",
        "本益比",
        "每股股利",
        "股利年度",
        "殖利率(%)",
        "股價淨值比",
        "財報年/季",
    ]
    data = []
    for _sid, symbol, case_date, _ymd, pe, pb, yld, _blank in cases:
        if case_date != date:
            continue
        data.append(
            [symbol, "Co", pe, "1.0", "113", f"{yld:.2f}", f"{pb:.2f}", "113/1"]
        )
    payload = {
        "stat": "ok",
        "date": yyyymmdd,
        "tables": [{"fields": fields, "data": data}],
    }
    path = tmp_path / f"tpex-{date}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path, sha256_file(path)


def _memory_job(
    *,
    job_id: str,
    snap_id: str,
    records: list[dict[str, Any]],
    digest: str,
    updated_at: str = "2026-11-19T02:00:00+00:00",
    downstream: dict[str, Any] | None = None,
):
    stock_ids = [_r["stockId"] for _r in records]
    job = {
        "job_id": job_id,
        "user_id": "u-val",
        "status": "completed",
        "active_snapshot_id": snap_id,
        "stock_ids": stock_ids,
        "universe_version": "uv1",
        "universe_digest": "b" * 64,
        "first_pass_version": "first-pass-v1",
        "deletion_state": None,
        "reserve_expires_at": None,
    }
    snap = {
        "snapshot_id": snap_id,
        "content_digest": digest,
        "payload": {"records": copy.deepcopy(records)},
        "user_id": "u-val",
    }
    symbols = {
        item["stockId"]: {
            "stock_id": item["stockId"],
            "status": "ok",
            "payload": copy.deepcopy(item),
            "updated_at": updated_at,
        }
        for item in records
    }
    state = {
        "job": job,
        "snap": snap,
        "symbols": symbols,
        "downstream": downstream
        or {"candidateSets": [], "researchRuns": [], "exportManifests": []},
        "applies": [],
    }

    def get_job(_jid: str):
        return dict(state["job"])

    def get_snapshot(_sid: str, user_id=None):  # noqa: ANN001
        del user_id
        if _sid != state["snap"]["snapshot_id"]:
            return None
        return copy.deepcopy(state["snap"])

    def get_symbol(job_id_arg: str, stock_id: str):
        del job_id_arg
        row = state["symbols"].get(stock_id)
        return copy.deepcopy(row) if row else None

    def list_downstream(user_id: str, snapshot_id: str, digest_arg: str):
        del user_id, snapshot_id, digest_arg
        return copy.deepcopy(state["downstream"])

    def apply_atomic(**kwargs):
        state["applies"].append(kwargs)
        # Simulate CAS success: retarget job + replace symbol payloads.
        for update in kwargs["symbol_updates"]:
            sid = update["stock_id"]
            state["symbols"][sid] = {
                "stock_id": sid,
                "status": update["status"],
                "payload": copy.deepcopy(update["payload"]),
                "updated_at": "2026-11-20T00:00:00+00:00",
            }
        state["job"]["active_snapshot_id"] = kwargs["new_snapshot_id"]
        state["snap"] = {
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "payload": copy.deepcopy(kwargs["new_snapshot_payload"]),
            "user_id": "u-val",
        }
        return {"snapshot_id": kwargs["new_snapshot_id"], "idempotent": False}

    return state, get_job, get_snapshot, get_symbol, list_downstream, apply_atomic


def test_load_evidence_hash_date_board_refusals(tmp_path: Path) -> None:
    path, digest = _write_evidence(
        tmp_path,
        cases=[ACCEPTANCE[0]],
        date="2026-11-18",
        yyyymmdd="20261118",
    )
    with pytest.raises(ValuationRepairError, match="evidence_sha256_mismatch"):
        load_and_verify_tpex_evidence(
            path=path,
            expected_sha256="0" * 64,
            evidence_date="2026-11-18",
        )
    with pytest.raises(ValuationRepairError, match="evidence_date_mismatch"):
        load_and_verify_tpex_evidence(
            path=path,
            expected_sha256=digest,
            evidence_date="2026-11-17",
        )
    with pytest.raises(ValuationRepairError, match="evidence_board_not_tpex"):
        load_and_verify_tpex_evidence(
            path=path,
            expected_sha256=digest,
            evidence_date="2026-11-18",
            board="TWSE",
        )


def test_bind_four_targets_including_blank_pe_zero_yield(tmp_path: Path) -> None:
    path_18, sha_18 = _write_evidence(
        tmp_path,
        cases=ACCEPTANCE[:3],
        date="2026-11-18",
        yyyymmdd="20261118",
    )
    path_17, sha_17 = _write_evidence(
        tmp_path,
        cases=[ACCEPTANCE[3]],
        date="2026-11-17",
        yyyymmdd="20261117",
    )
    evidence = {
        sha_18: load_and_verify_tpex_evidence(
            path=path_18, expected_sha256=sha_18, evidence_date="2026-11-18"
        ),
        sha_17: load_and_verify_tpex_evidence(
            path=path_17, expected_sha256=sha_17, evidence_date="2026-11-17"
        ),
    }
    universe = {item[0] for item in ACCEPTANCE}
    for stock_id, _sym, as_of, _ymd, pe, pb, yld, blank in ACCEPTANCE:
        sha = sha_18 if as_of == "2026-11-18" else sha_17
        record = _gap_record(
            stock_id,
            as_of=as_of,
            pe=None if blank else float(pe),
            blank=blank,
        )
        bound = bind_valuation_target(
            target=ValuationRepairTarget(
                stock_id=stock_id, evidence_date=as_of, evidence_sha256=sha
            ),
            record=record,
            symbol_updated_at="t1",
            universe=universe,
            evidence_by_sha=evidence,
        )
        assert bound.skipped_reason is None
        assert bound.disposition == "needs_repair"
        assert bound.evidence_pb == pytest.approx(pb)
        assert bound.evidence_yield == pytest.approx(yld)
        assert bound.evidence_pe_blank is blank
        assert bound.after_pb["value"]["pbRatio"] == pytest.approx(pb)
        assert bound.after_yield["value"]["dividendYieldPercent"] == pytest.approx(yld)


def test_refuse_partially_populated_pb_only(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[0]], date="2026-11-18", yyyymmdd="20261118"
    )
    evidence = {
        sha: load_and_verify_tpex_evidence(
            path=path, expected_sha256=sha, evidence_date="2026-11-18"
        )
    }
    record = _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)
    # Existing P/B only — must refuse rather than overwrite while filling yield.
    record["fields"][PB_FIELD] = {
        "field": PB_FIELD,
        "status": "ok",
        "source": "some_other_source",
        "source_as_of": "2026-11-18",
        "captured_at": "2026-11-19T01:00:00+00:00",
        "value": {"pbRatio": 3.2, "pbRatioType": "official_daily"},
    }
    bound = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=record,
        symbol_updated_at="t",
        universe={"TW:3081"},
        evidence_by_sha=evidence,
    )
    assert bound.skipped_reason == "partially_populated_without_prior_repair"


def test_exact_prior_refuses_when_symbol_row_diverges(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[1]], date="2026-11-18", yyyymmdd="20261118"
    )
    evidence_refs = [
        ValuationEvidenceRef(path=str(path), sha256=sha, evidence_date="2026-11-18")
    ]
    targets = [
        ValuationRepairTarget(
            stock_id="TW:3363", evidence_date="2026-11-18", evidence_sha256=sha
        )
    ]
    gap = _gap_record("TW:3363", as_of="2026-11-18", pe=None, blank=True)
    evidence = {
        sha: load_and_verify_tpex_evidence(
            path=path, expected_sha256=sha, evidence_date="2026-11-18"
        )
    }
    bound = bind_valuation_target(
        target=targets[0],
        record=gap,
        symbol_updated_at="t1",
        universe={"TW:3363"},
        evidence_by_sha=evidence,
    )
    repaired = build_repaired_valuation_snapshot_records(
        snapshot_records=[gap],
        bound_targets=[bound],
        repair_id="val_repair_prior",
        repaired_at="2026-12-01T00:00:00+00:00",
    )[0]
    # Snapshot looks exact-prior; symbol row still has the historical gap.
    digest = hashlib.sha256(
        json.dumps([repaired], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    state, get_job, get_snap, get_sym, list_down, apply_atomic = _memory_job(
        job_id="fpj_div",
        snap_id="fps_div",
        records=[repaired],
        digest=digest,
        updated_at="t1",
    )
    state["symbols"]["TW:3363"]["payload"] = copy.deepcopy(gap)
    state["symbols"]["TW:3363"]["updated_at"] = "t1"

    dry = execute_valuation_repair(
        job_id="fpj_div",
        targets=targets,
        evidence_refs=evidence_refs,
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    assert dry["skipped"]
    assert dry["skipped"][0]["reason"] == "symbol_disposition_mismatch"

    # Force a plan that only inspected the snapshot (simulate stale plan) and
    # ensure apply still refuses before exact_prior_repair_no_writes.
    forced = ValuationRepairPlanDocument.from_dict(
        {
            **{
                k: v
                for k, v in {
                    "jobId": "fpj_div",
                    "activeSnapshotId": "fps_div",
                    "activeSnapshotDigest": digest,
                    "repairId": "val_repair_forced",
                    "createdAt": "2026-12-01T00:00:00+00:00",
                    "evidence": [
                        {
                            "path": str(path),
                            "sha256": sha,
                            "evidenceDate": "2026-11-18",
                            "board": "TPEx",
                            "symbolCount": 1,
                        }
                    ],
                    "targets": [
                        {
                            "stockId": "TW:3363",
                            "symbol": "3363",
                            "evidenceDate": "2026-11-18",
                            "evidenceSha256": sha,
                            "symbolUpdatedAt": "t1",
                            "peSourceAsOf": "2026-11-18",
                            "peBefore": repaired["fields"]["official_pe"],
                            "beforePb": repaired["fields"][PB_FIELD],
                            "beforeYield": repaired["fields"][YIELD_FIELD],
                            "afterPb": repaired["fields"][PB_FIELD],
                            "afterYield": repaired["fields"][YIELD_FIELD],
                            "evidencePe": None,
                            "evidencePeBlank": True,
                            "evidencePb": 6.28,
                            "evidenceYield": 0.0,
                            "disposition": "exact_prior_repair",
                        }
                    ],
                    "skipped": [],
                    "drift": [],
                    "downstream": state["downstream"],
                }.items()
            }
        }
    )
    forced.plan_sha256 = plan_document_sha256(forced.to_dict(include_sha=False))
    with pytest.raises(ValuationRepairError, match="exact_prior_symbol_mismatch"):
        execute_valuation_repair(
            job_id="fpj_div",
            plan=forced,
            expected_snapshot_id="fps_div",
            get_job=get_job,
            get_snapshot=get_snap,
            get_symbol_row=get_sym,
            list_downstream=list_down,
            resolve_evidence_path=lambda p: Path(p),
            apply_atomic=apply_atomic,
            apply=True,
        )
    assert state["applies"] == []


def test_refusals_pe_mismatch_and_already_populated(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[0]], date="2026-11-18", yyyymmdd="20261118"
    )
    evidence = {
        sha: load_and_verify_tpex_evidence(
            path=path, expected_sha256=sha, evidence_date="2026-11-18"
        )
    }
    # Wrong PE value
    bad_pe = _gap_record("TW:3081", as_of="2026-11-18", pe=1.0, blank=False)
    bound = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=bad_pe,
        symbol_updated_at="t",
        universe={"TW:3081"},
        evidence_by_sha=evidence,
    )
    assert bound.skipped_reason == "evidence_pe_mismatch"

    # Already ok without prior repair
    ok_record = _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)
    ok_record["fields"][PB_FIELD] = {
        "field": PB_FIELD,
        "status": "ok",
        "source": "TPEx official daily P/B",
        "source_as_of": "2026-11-18",
        "captured_at": "2026-11-19T01:00:00+00:00",
        "value": {"pbRatio": 29.01, "pbRatioType": "official_daily"},
    }
    ok_record["fields"][YIELD_FIELD] = {
        "field": YIELD_FIELD,
        "status": "ok",
        "source": "TPEx official daily yield",
        "source_as_of": "2026-11-18",
        "captured_at": "2026-11-19T01:00:00+00:00",
        "value": {"dividendYieldPercent": 0.24, "dividendYieldType": "official_daily"},
    }
    bound2 = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=ok_record,
        symbol_updated_at="t",
        universe={"TW:3081"},
        evidence_by_sha=evidence,
    )
    assert bound2.skipped_reason == "already_populated_without_prior_repair"


def test_exact_prior_repair_vs_already_ok(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[1]], date="2026-11-18", yyyymmdd="20261118"
    )
    evidence = {
        sha: load_and_verify_tpex_evidence(
            path=path, expected_sha256=sha, evidence_date="2026-11-18"
        )
    }
    record = _gap_record("TW:3363", as_of="2026-11-18", pe=None, blank=True)
    bound = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3363", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=record,
        symbol_updated_at="t",
        universe={"TW:3363"},
        evidence_by_sha=evidence,
    )
    repaired = build_repaired_valuation_snapshot_records(
        snapshot_records=[record],
        bound_targets=[bound],
        repair_id="val_repair_test",
        repaired_at="2026-12-01T00:00:00+00:00",
    )[0]
    rebound = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3363", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=repaired,
        symbol_updated_at="t",
        universe={"TW:3363"},
        evidence_by_sha=evidence,
    )
    assert rebound.skipped_reason is None
    assert rebound.disposition == "exact_prior_repair"
    assert repaired["fields"]["official_pe"]["status"] == "unavailable"
    assert repaired["fields"][YIELD_FIELD]["value"]["dividendYieldPercent"] == 0.0


def test_allowlisted_diff_completeness_peers_and_coverage(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[0]], date="2026-11-18", yyyymmdd="20261118"
    )
    evidence = {
        sha: load_and_verify_tpex_evidence(
            path=path, expected_sha256=sha, evidence_date="2026-11-18"
        )
    }
    target = _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)
    peer = _gap_record("TW:9999", as_of="2026-11-18", pe=10.0, blank=False)
    before_completeness = copy.deepcopy(target["completeness"])
    before_coverage = pe_based_coverage_summary([target, peer])
    bound = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=target,
        symbol_updated_at="t",
        universe={"TW:3081", "TW:9999"},
        evidence_by_sha=evidence,
    )
    patched = build_repaired_valuation_snapshot_records(
        snapshot_records=[target, peer],
        bound_targets=[bound],
        repair_id="r1",
        repaired_at="2026-12-01T00:00:00+00:00",
    )
    assert patched[1] == peer  # peer untouched
    assert patched[0]["fields"]["official_pe"] == target["fields"]["official_pe"]
    assert patched[0]["fields"]["institutional_5d"] == target["fields"]["institutional_5d"]
    assert patched[0]["fields"]["margin"] == target["fields"]["margin"]
    assert patched[0]["completeness"]["fieldsOk"] == before_completeness["fieldsOk"] + 2
    assert patched[0]["completeness"]["fieldsUnavailable"] == (
        before_completeness["fieldsUnavailable"] - 2
    )
    assert pe_based_coverage_summary(patched) == before_coverage
    # Drift: allowlisted target may diverge on PB/yield; peer must match.
    symbol_payloads = {
        "TW:3081": patched[0],
        "TW:9999": peer,
    }
    drift = detect_valuation_symbol_snapshot_drift(
        snapshot_records=[target, peer],
        symbol_payloads_by_id=symbol_payloads,
        allowlisted_stock_ids={"TW:3081"},
    )
    assert drift == []
    # Unrelated peer drift refused
    drifted_peer = copy.deepcopy(peer)
    drifted_peer["fields"]["margin"] = {"status": "ok", "value": {"keep": False}}
    drift2 = detect_valuation_symbol_snapshot_drift(
        snapshot_records=[target, peer],
        symbol_payloads_by_id={"TW:3081": target, "TW:9999": drifted_peer},
        allowlisted_stock_ids={"TW:3081"},
    )
    assert any(item["reason"] == "unrelated_payload_drift" for item in drift2)


def test_execute_apply_and_exact_repeat_no_second_snapshot(tmp_path: Path) -> None:
    path_18, sha_18 = _write_evidence(
        tmp_path, cases=ACCEPTANCE[:3], date="2026-11-18", yyyymmdd="20261118"
    )
    path_17, sha_17 = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[3]], date="2026-11-17", yyyymmdd="20261117"
    )
    records = [
        _gap_record(
            sid,
            as_of=as_of,
            pe=None if blank else float(pe),
            blank=blank,
        )
        for sid, _sym, as_of, _ymd, pe, _pb, _yld, blank in ACCEPTANCE
    ]
    digest = hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    state, get_job, get_snap, get_sym, list_down, apply_atomic = _memory_job(
        job_id="fpj_val",
        snap_id="fps_val",
        records=records,
        digest=digest,
    )
    targets = [
        ValuationRepairTarget(
            stock_id=sid,
            evidence_date=as_of,
            evidence_sha256=sha_18 if as_of == "2026-11-18" else sha_17,
        )
        for sid, _sym, as_of, *_rest in ACCEPTANCE
    ]
    evidence_refs = [
        ValuationEvidenceRef(path=str(path_18), sha256=sha_18, evidence_date="2026-11-18"),
        ValuationEvidenceRef(path=str(path_17), sha256=sha_17, evidence_date="2026-11-17"),
    ]
    dry = execute_valuation_repair(
        job_id="fpj_val",
        targets=targets,
        evidence_refs=evidence_refs,
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    assert dry["actionable"] == 4
    plan = ValuationRepairPlanDocument.from_dict(dry["plan"])
    assert plan.plan_sha256 == plan_document_sha256(plan.to_dict(include_sha=False))

    applied = execute_valuation_repair(
        job_id="fpj_val",
        plan=plan,
        expected_snapshot_id="fps_val",
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply_atomic=apply_atomic,
        apply=True,
    )
    assert applied["applied"] is True
    assert len(state["applies"]) == 1
    new_snap_id = applied["snapshotId"]
    # Symbol payloads equal replacement snapshot records; digest recomputed
    snap_records = state["snap"]["payload"]["records"]
    assert state["snap"]["content_digest"] == applied["newContentDigest"]
    for update in state["applies"][0]["symbol_updates"]:
        match = next(r for r in snap_records if r["stockId"] == update["stock_id"])
        assert update["payload"] == match
        assert match[AUDIT_KEY]
        assert match["fields"][PB_FIELD]["status"] == "ok"
        assert match["fields"]["official_pe"]["source_as_of"] in {
            "2026-11-17",
            "2026-11-18",
        }

    # Rebuild plan against repaired job: exact prior → no second write
    dry2 = execute_valuation_repair(
        job_id="fpj_val",
        targets=targets,
        evidence_refs=evidence_refs,
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    plan2 = ValuationRepairPlanDocument.from_dict(dry2["plan"])
    assert dry2["actionable"] == 0
    assert dry2["exactPriorRepair"] == 4
    assert plan2.active_snapshot_id == new_snap_id
    repeat = execute_valuation_repair(
        job_id="fpj_val",
        plan=plan2,
        expected_snapshot_id=new_snap_id,
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply_atomic=apply_atomic,
        apply=True,
    )
    assert repeat.get("idempotent") is True
    assert repeat.get("message") == "exact_prior_repair_no_writes"
    assert len(state["applies"]) == 1  # no second atomic apply


def test_unrelated_drift_and_downstream_changed_refused(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[0]], date="2026-11-18", yyyymmdd="20261118"
    )
    records = [
        _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False),
        _gap_record("TW:9999", as_of="2026-11-18", pe=10.0, blank=False),
    ]
    digest = "a" * 64
    state, get_job, get_snap, get_sym, list_down, apply_atomic = _memory_job(
        job_id="fpj_d",
        snap_id="fps_d",
        records=records,
        digest=digest,
        downstream={"candidateSets": [{"id": "cs1"}], "researchRuns": [], "exportManifests": []},
    )
    evidence_refs = [
        ValuationEvidenceRef(path=str(path), sha256=sha, evidence_date="2026-11-18")
    ]
    targets = [
        ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        )
    ]
    dry = execute_valuation_repair(
        job_id="fpj_d",
        targets=targets,
        evidence_refs=evidence_refs,
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    plan = ValuationRepairPlanDocument.from_dict(dry["plan"])

    # Peer unrelated drift at apply
    state["symbols"]["TW:9999"]["payload"]["fields"]["margin"] = {
        "status": "unavailable",
        "reason": "changed",
    }
    with pytest.raises(ValuationRepairError, match="unrelated_drift"):
        execute_valuation_repair(
            job_id="fpj_d",
            plan=plan,
            expected_snapshot_id="fps_d",
            get_job=get_job,
            get_snapshot=get_snap,
            get_symbol_row=get_sym,
            list_downstream=list_down,
            resolve_evidence_path=lambda p: Path(p),
            apply_atomic=apply_atomic,
            apply=True,
            acknowledge_supersession=True,
        )

    # Restore peer; downstream change inside apply window
    state["symbols"]["TW:9999"]["payload"] = copy.deepcopy(records[1])

    def list_down_changed(user_id, snapshot_id, digest_arg):  # noqa: ANN001
        del user_id, snapshot_id, digest_arg
        return {
            "candidateSets": [{"id": "cs1"}, {"id": "cs2"}],
            "researchRuns": [],
            "exportManifests": [],
        }

    with pytest.raises(ValuationRepairError, match="downstream_changed"):
        execute_valuation_repair(
            job_id="fpj_d",
            plan=plan,
            expected_snapshot_id="fps_d",
            get_job=get_job,
            get_snapshot=get_snap,
            get_symbol_row=get_sym,
            list_downstream=list_down_changed,
            resolve_evidence_path=lambda p: Path(p),
            apply_atomic=apply_atomic,
            apply=True,
            acknowledge_supersession=True,
        )


def test_downstream_changed_inside_transaction_refused(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[0]], date="2026-11-18", yyyymmdd="20261118"
    )
    records = [_gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)]
    state, get_job, get_snap, get_sym, list_down, _apply = _memory_job(
        job_id="fpj_txn",
        snap_id="fps_txn",
        records=records,
        digest="c" * 64,
    )
    dry = execute_valuation_repair(
        job_id="fpj_txn",
        targets=[
            ValuationRepairTarget(
                stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
            )
        ],
        evidence_refs=[
            ValuationEvidenceRef(path=str(path), sha256=sha, evidence_date="2026-11-18")
        ],
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    plan = ValuationRepairPlanDocument.from_dict(dry["plan"])

    def apply_atomic_downstream_race(**kwargs):
        del kwargs
        raise ValueError("downstream_changed:in_transaction")

    with pytest.raises(ValuationRepairError, match="downstream_changed"):
        execute_valuation_repair(
            job_id="fpj_txn",
            plan=plan,
            expected_snapshot_id="fps_txn",
            get_job=get_job,
            get_snapshot=get_snap,
            get_symbol_row=get_sym,
            list_downstream=list_down,
            resolve_evidence_path=lambda p: Path(p),
            apply_atomic=apply_atomic_downstream_race,
            apply=True,
        )
    assert state["job"]["active_snapshot_id"] == "fps_txn"


# Exact frozen production TW:3363 official_pe (First-Pass capture).
PRODUCTION_TW3363_OFFICIAL_PE = {
    "field": "official_pe",
    "value": None,
    "reason": "TPEx official daily P/E did not report a usable P/E value.",
    "source": "key_stats_service",
    "status": "unavailable",
    "captured_at": "2026-11-18T14:20:01.168774+00:00",
    "source_as_of": "2026-11-18",
    "freshness_class": "quote_or_eod_day",
}


def test_pe_values_match_blank_requires_authoritative_tpex_reason() -> None:
    from app.services.tw_research.valuation_evidence_repair import _pe_values_match

    blank_ok = {
        "status": "unavailable",
        "source": "TPEx official daily P/E",
        "reason": "TPEx official daily P/E did not report a usable P/E value (peStatus=missing).",
        "value": None,
    }
    assert (
        _pe_values_match(frozen_pe=blank_ok, evidence_pe=None, evidence_pe_blank=True) is True
    )
    # Historical short marker still accepted when source is TPEx official.
    assert (
        _pe_values_match(
            frozen_pe={
                "status": "unavailable",
                "source": "TPEx official daily P/E",
                "reason": "peStatus=missing",
                "value": None,
            },
            evidence_pe=None,
            evidence_pe_blank=True,
        )
        is True
    )
    # Exact production TW:3363 source/reason pair.
    assert (
        _pe_values_match(
            frozen_pe=PRODUCTION_TW3363_OFFICIAL_PE,
            evidence_pe=None,
            evidence_pe_blank=True,
        )
        is True
    )
    rejected_reasons = (
        "official_pe_symbol_not_in_snapshot",
        "official_pe_no_recent_snapshot",
        "TPEx official daily P/E returned a malformed P/E value.",
        "official_pe_unavailable",
        "transient_timeout:TimeoutError",
        None,
        "",
    )
    for reason in rejected_reasons:
        frozen = {
            "status": "unavailable",
            "source": "TPEx official daily P/E",
            "reason": reason,
            "value": None,
        }
        assert (
            _pe_values_match(frozen_pe=frozen, evidence_pe=None, evidence_pe_blank=True) is False
        ), reason
    # key_stats_service is not a broad wildcard — only the exact production reason.
    assert (
        _pe_values_match(
            frozen_pe={
                "status": "unavailable",
                "source": "key_stats_service",
                "reason": "official_pe_symbol_not_in_snapshot",
                "value": None,
            },
            evidence_pe=None,
            evidence_pe_blank=True,
        )
        is False
    )
    assert (
        _pe_values_match(
            frozen_pe={
                "status": "unavailable",
                "source": "key_stats_service",
                "reason": (
                    "TPEx official daily P/E did not report a usable P/E value "
                    "(peStatus=missing)."
                ),
                "value": None,
            },
            evidence_pe=None,
            evidence_pe_blank=True,
        )
        is False
    )
    # Wrong board source even with blank wording.
    assert (
        _pe_values_match(
            frozen_pe={
                "status": "unavailable",
                "source": "TWSE official daily P/E",
                "reason": (
                    "TWSE official daily P/E did not report a usable P/E value "
                    "(peStatus=missing)."
                ),
                "value": None,
            },
            evidence_pe=None,
            evidence_pe_blank=True,
        )
        is False
    )


def test_production_tw3363_blank_pe_dry_run_and_apply_preserve_pe(
    tmp_path: Path,
) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[1]], date="2026-11-18", yyyymmdd="20261118"
    )
    record = _gap_record("TW:3363", as_of="2026-11-18", pe=None, blank=True)
    record["fields"]["official_pe"] = copy.deepcopy(PRODUCTION_TW3363_OFFICIAL_PE)
    record["completeness"] = recompute_completeness_from_payload(record)
    pe_before = copy.deepcopy(record["fields"]["official_pe"])
    digest = hashlib.sha256(
        json.dumps([record], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    state, get_job, get_snap, get_sym, list_down, apply_atomic = _memory_job(
        job_id="fpj_3363",
        snap_id="fps_3363",
        records=[record],
        digest=digest,
        updated_at="2026-11-18T14:20:01.168774+00:00",
    )
    targets = [
        ValuationRepairTarget(
            stock_id="TW:3363", evidence_date="2026-11-18", evidence_sha256=sha
        )
    ]
    evidence_refs = [
        ValuationEvidenceRef(path=str(path), sha256=sha, evidence_date="2026-11-18")
    ]
    dry = execute_valuation_repair(
        job_id="fpj_3363",
        targets=targets,
        evidence_refs=evidence_refs,
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    assert dry["actionable"] == 1
    assert dry["skipped"] == []
    plan = ValuationRepairPlanDocument.from_dict(dry["plan"])
    assert plan.targets[0].evidence_pe_blank is True
    assert plan.targets[0].after_pb["value"]["pbRatio"] == pytest.approx(6.28)
    assert plan.targets[0].after_yield["value"]["dividendYieldPercent"] == pytest.approx(0.0)
    assert plan.targets[0].pe_before == pe_before

    applied = execute_valuation_repair(
        job_id="fpj_3363",
        plan=plan,
        expected_snapshot_id="fps_3363",
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply_atomic=apply_atomic,
        apply=True,
    )
    assert applied["applied"] is True
    assert len(state["applies"]) == 1
    repaired = state["symbols"]["TW:3363"]["payload"]
    snap_record = state["snap"]["payload"]["records"][0]
    assert repaired == snap_record
    assert repaired["fields"]["official_pe"] == pe_before
    assert repaired["fields"][PB_FIELD]["value"]["pbRatio"] == pytest.approx(6.28)
    assert repaired["fields"][YIELD_FIELD]["value"]["dividendYieldPercent"] == pytest.approx(
        0.0
    )


def test_refuse_twse_and_missing_exchange_identity(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[0]], date="2026-11-18", yyyymmdd="20261118"
    )
    evidence = {
        sha: load_and_verify_tpex_evidence(
            path=path, expected_sha256=sha, evidence_date="2026-11-18"
        )
    }
    twse = _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)
    twse["exchange"] = "TWSE"
    twse["market"] = "TWSE"
    bound = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=twse,
        symbol_updated_at="t",
        universe={"TW:3081"},
        evidence_by_sha=evidence,
    )
    assert bound.skipped_reason == "exchange_not_tpex"

    missing = _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)
    missing["exchange"] = None
    missing["market"] = "TW"
    bound2 = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=missing,
        symbol_updated_at="t",
        universe={"TW:3081"},
        evidence_by_sha=evidence,
    )
    assert bound2.skipped_reason == "exchange_identity_missing"

    conflict = _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)
    conflict["exchange"] = "TPEx"
    conflict["market"] = "TWSE"
    bound3 = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=conflict,
        symbol_updated_at="t",
        universe={"TW:3081"},
        evidence_by_sha=evidence,
    )
    assert bound3.skipped_reason == "exchange_identity_conflict"


def test_snapshot_symbol_exchange_disagreement_refused_before_apply(
    tmp_path: Path,
) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[0]], date="2026-11-18", yyyymmdd="20261118"
    )
    snap = _gap_record("TW:3081", as_of="2026-11-18", pe=45.12, blank=False)
    symbol = copy.deepcopy(snap)
    symbol["exchange"] = "TWSE"
    symbol["market"] = "TWSE"
    digest = hashlib.sha256(
        json.dumps([snap], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    state, get_job, get_snap, get_sym, list_down, apply_atomic = _memory_job(
        job_id="fpj_ex",
        snap_id="fps_ex",
        records=[snap],
        digest=digest,
        updated_at="t-ex",
    )
    state["symbols"]["TW:3081"]["payload"] = symbol

    dry = execute_valuation_repair(
        job_id="fpj_ex",
        targets=[
            ValuationRepairTarget(
                stock_id="TW:3081", evidence_date="2026-11-18", evidence_sha256=sha
            )
        ],
        evidence_refs=[
            ValuationEvidenceRef(path=str(path), sha256=sha, evidence_date="2026-11-18")
        ],
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    assert dry["actionable"] == 0
    assert dry["skipped"]
    assert dry["skipped"][0]["reason"] == "symbol:exchange_not_tpex"

    # Forced plan that only validated the TPEx snapshot must still refuse apply
    # when the live symbol row is TWSE — before any atomic write.
    plan = ValuationRepairPlanDocument.from_dict(
        {
            "jobId": "fpj_ex",
            "activeSnapshotId": "fps_ex",
            "activeSnapshotDigest": digest,
            "repairId": "val_repair_ex",
            "createdAt": "2026-12-01T00:00:00+00:00",
            "evidence": [
                {
                    "path": str(path),
                    "sha256": sha,
                    "evidenceDate": "2026-11-18",
                    "board": "TPEx",
                    "symbolCount": 1,
                }
            ],
            "targets": [
                {
                    "stockId": "TW:3081",
                    "symbol": "3081",
                    "evidenceDate": "2026-11-18",
                    "evidenceSha256": sha,
                    "symbolUpdatedAt": "t-ex",
                    "peSourceAsOf": "2026-11-18",
                    "peBefore": snap["fields"]["official_pe"],
                    "beforePb": snap["fields"][PB_FIELD],
                    "beforeYield": snap["fields"][YIELD_FIELD],
                    "afterPb": {
                        "field": PB_FIELD,
                        "status": "ok",
                        "source": "TPEx official daily P/B",
                        "source_as_of": "2026-11-18",
                        "captured_at": "2026-11-19T01:00:00+00:00",
                        "freshness_class": "quote_or_eod_day",
                        "reason": None,
                        "value": {"pbRatio": 29.01, "pbRatioType": "official_daily"},
                    },
                    "afterYield": {
                        "field": YIELD_FIELD,
                        "status": "ok",
                        "source": "TPEx official daily yield",
                        "source_as_of": "2026-11-18",
                        "captured_at": "2026-11-19T01:00:00+00:00",
                        "freshness_class": "quote_or_eod_day",
                        "reason": None,
                        "value": {
                            "dividendYieldPercent": 0.24,
                            "dividendYieldType": "official_daily",
                        },
                    },
                    "evidencePe": 45.12,
                    "evidencePeBlank": False,
                    "evidencePb": 29.01,
                    "evidenceYield": 0.24,
                    "disposition": "needs_repair",
                }
            ],
            "skipped": [],
            "drift": [],
            "downstream": state["downstream"],
        }
    )
    plan.plan_sha256 = plan_document_sha256(plan.to_dict(include_sha=False))
    # Exchange is outside the valuation allowlist, so apply refuses as unrelated
    # drift before any atomic write (dry-run already reported symbol:exchange_not_tpex).
    with pytest.raises(ValuationRepairError, match="unrelated_drift"):
        execute_valuation_repair(
            job_id="fpj_ex",
            plan=plan,
            expected_snapshot_id="fps_ex",
            get_job=get_job,
            get_snapshot=get_snap,
            get_symbol_row=get_sym,
            list_downstream=list_down,
            resolve_evidence_path=lambda p: Path(p),
            apply_atomic=apply_atomic,
            apply=True,
        )
    assert state["applies"] == []


def test_non_authoritative_blank_pe_refused_before_apply(tmp_path: Path) -> None:
    path, sha = _write_evidence(
        tmp_path, cases=[ACCEPTANCE[1]], date="2026-11-18", yyyymmdd="20261118"
    )
    # Evidence blank PE (3363) but frozen reason is not-in-snapshot — refuse.
    record = _gap_record("TW:3363", as_of="2026-11-18", pe=None, blank=True)
    record["fields"]["official_pe"]["reason"] = "official_pe_symbol_not_in_snapshot"
    digest = hashlib.sha256(
        json.dumps([record], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    state, get_job, get_snap, get_sym, list_down, apply_atomic = _memory_job(
        job_id="fpj_blank",
        snap_id="fps_blank",
        records=[record],
        digest=digest,
    )
    dry = execute_valuation_repair(
        job_id="fpj_blank",
        targets=[
            ValuationRepairTarget(
                stock_id="TW:3363", evidence_date="2026-11-18", evidence_sha256=sha
            )
        ],
        evidence_refs=[
            ValuationEvidenceRef(path=str(path), sha256=sha, evidence_date="2026-11-18")
        ],
        get_job=get_job,
        get_snapshot=get_snap,
        get_symbol_row=get_sym,
        list_downstream=list_down,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    assert dry["actionable"] == 0
    assert dry["skipped"][0]["reason"] == "evidence_pe_mismatch"
    assert state["applies"] == []
    # Legitimate TW:3363 blank reason still binds (zero yield preserved in after).
    good = _gap_record("TW:3363", as_of="2026-11-18", pe=None, blank=True)
    evidence = {
        sha: load_and_verify_tpex_evidence(
            path=path, expected_sha256=sha, evidence_date="2026-11-18"
        )
    }
    bound = bind_valuation_target(
        target=ValuationRepairTarget(
            stock_id="TW:3363", evidence_date="2026-11-18", evidence_sha256=sha
        ),
        record=good,
        symbol_updated_at="t",
        universe={"TW:3363"},
        evidence_by_sha=evidence,
    )
    assert bound.skipped_reason is None
    assert bound.disposition == "needs_repair"
    assert bound.evidence_pe_blank is True
    assert bound.after_yield["value"]["dividendYieldPercent"] == 0.0


def test_cli_job_not_completed_prints_json_and_exits_1(monkeypatch, capsys) -> None:
    from scripts import reconcile_first_pass_valuation_evidence as cli

    class _StubRepo:
        def get_first_pass_job(self, job_id: str):
            return {
                "job_id": job_id,
                "status": "running",
                "active_snapshot_id": "fps_x",
                "user_id": "u1",
                "stock_ids": ["TW:3081"],
            }

        def get_first_pass_snapshot(self, *args, **kwargs):
            raise AssertionError("should not load snapshot before job gate")

        def get_first_pass_symbol(self, *args, **kwargs):
            raise AssertionError("should not load symbol before job gate")

        def list_first_pass_snapshot_dependents(self, *args, **kwargs):
            raise AssertionError("should not list downstream before job gate")

        def apply_first_pass_institutional_repair(self, *args, **kwargs):
            raise AssertionError("should not apply")

    monkeypatch.setattr(cli, "tw_research_repository", _StubRepo())
    sha = "a" * 64
    code = cli.main(
        [
            "--job-id",
            "fpj_running",
            "--evidence",
            f"./missing.json@{sha}@2026-11-18",
            "--target",
            f"TW:3081@2026-11-18@{sha}",
        ]
    )
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == "job_not_completed"
