"""#362 institutional First-Pass conversion helpers and historical repair planning."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.services.taiwan_market_data import net_shares_to_lots
from app.services.tw_research.institutional_evidence import (
    StoreInstitutionalShares,
    apply_institutional_session_patch,
    diff_institutional_session,
    institutional_point_from_shares,
    resolve_market_from_payload,
)
from app.services.tw_research.institutional_evidence_repair import (
    InstitutionalRepairError,
    InstitutionalRepairTarget,
    RepairPlanDocument,
    assert_job_safe_for_repair,
    build_repair_plan,
    dedupe_targets,
    detect_symbol_snapshot_drift,
    execute_institutional_repair,
    patch_record_institutional_sessions,
    plan_document_sha256,
)
from scripts.reconcile_first_pass_institutional_evidence import main as repair_cli_main

CONFIRMED_SHARE_CASES = [
    ("1303", "TWSE", "2026-12-03", 733900, 8649117),
    ("2379", "TWSE", "2026-12-03", -61995, 336658),
    ("3189", "TWSE", "2026-11-17", 107402, -91338),
    ("3231", "TWSE", "2026-12-03", -2468000, 791998),
    ("3529", "TPEx", "2026-12-03", 338851, 344853),
    ("5274", "TPEx", "2026-12-03", 26928, -840),
    ("8046", "TWSE", "2026-11-17", -2484012, -780065),
]


def _point(date: str, trust: float, total: float, *, foreign: float = 1.0, dealer: float = 2.0):
    return {
        "date": date,
        "foreignNetLots": foreign,
        "trustNetLots": trust,
        "dealerNetLots": dealer,
        "totalNetLots": total,
    }


def _record(
    stock_id: str,
    *,
    market: str,
    sessions: list[dict[str, Any]],
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fields = {
        "institutional_5d": {
            "field": "institutional_5d",
            "status": "ok",
            "source": "persisted:fixture",
            "captured_at": "2026-12-03T12:00:00+00:00",
            "value": sessions,
        },
        "margin": {"status": "ok", "value": {"keep": True}},
    }
    if extra_fields:
        fields.update(extra_fields)
    return {
        "stockId": stock_id,
        "market": market,
        "exchange": market,
        "symbol": stock_id.split(":", 1)[-1],
        "fields": fields,
    }


def test_confirmed_share_cases_convert_to_lots_via_helper() -> None:
    for symbol, _board, _date, trust_shares, total_shares in CONFIRMED_SHARE_CASES:
        assert net_shares_to_lots(trust_shares, symbol=symbol) == pytest.approx(
            trust_shares / 1000.0
        )
        assert net_shares_to_lots(total_shares, symbol=symbol) == pytest.approx(
            total_shares / 1000.0
        )


def test_institutional_point_and_5274_negative_fractional_total() -> None:
    for symbol, _board, trade_date, trust_shares, total_shares in CONFIRMED_SHARE_CASES:
        row = StoreInstitutionalShares(
            date=trade_date,
            symbol=symbol,
            foreign_net_shares=0,
            investment_trust_net_shares=trust_shares,
            dealer_net_shares=0,
            total_net_shares=total_shares,
        )
        point = institutional_point_from_shares(row, symbol=symbol)
        assert point["trustNetLots"] == net_shares_to_lots(trust_shares, symbol=symbol)
        assert point["totalNetLots"] == net_shares_to_lots(total_shares, symbol=symbol)
    assert institutional_point_from_shares(
        StoreInstitutionalShares(
            date="2026-12-03",
            symbol="5274",
            foreign_net_shares=0,
            investment_trust_net_shares=26928,
            dealer_net_shares=0,
            total_net_shares=-840,
        ),
        symbol="5274",
    )["totalNetLots"] == pytest.approx(-0.84)


def test_diff_detects_sign_changes_for_negative_totals() -> None:
    store = StoreInstitutionalShares(
        date="2026-11-17",
        symbol="3189",
        foreign_net_shares=0,
        investment_trust_net_shares=107402,
        dealer_net_shares=0,
        total_net_shares=-91338,
    )
    diffs = diff_institutional_session(
        stock_id="TW:3189",
        symbol="3189",
        date="2026-11-17",
        first_pass_field_value=[_point("2026-11-17", 1.0, 1.0)],
        store_row=store,
    )
    by_field = {item.field: item for item in diffs}
    assert by_field["totalNetLots"].expected_lots == pytest.approx(-91.338)
    assert by_field["totalNetLots"].differs is True


def test_session_patch_preserves_peer_lot_fields() -> None:
    value = [
        _point("2026-12-03", 1.0, 2.0, foreign=10.0, dealer=20.0),
        _point("2026-12-02", 8.0, 6.0),
    ]
    patched = apply_institutional_session_patch(
        value,
        date="2026-12-03",
        lot_updates={"trustNetLots": 733.9, "totalNetLots": 8649.117},
    )
    assert patched[0]["foreignNetLots"] == 10.0
    assert patched[0]["dealerNetLots"] == 20.0
    assert patched[1]["trustNetLots"] == 8.0


def test_ok_reuse_preserves_prior_institutional_payload_unchanged() -> None:
    """ok-reuse keeps prior institutional_5d; documents persistence, not origin."""
    from app.services.tw_research.first_pass import _provenance_from_mapping

    prior = {
        "status": "ok",
        "value": [_point("2026-12-03", 1.0, 2.0)],
        "source": "stale",
        "captured_at": "2026-12-03T00:00:00+00:00",
    }
    reused = _provenance_from_mapping("institutional_5d", prior)
    assert reused is not None
    assert reused.value == prior["value"]


def test_resolve_market_prefers_exchange_when_market_is_tw() -> None:
    assert resolve_market_from_payload({"market": "TW", "exchange": "tpex"}) == "TPEx"
    assert resolve_market_from_payload({"market": "twse"}) == "TWSE"
    with pytest.raises(ValueError, match="ambiguous_TW_market"):
        resolve_market_from_payload({"market": "TW"})


def test_dedupe_targets_keeps_last_market() -> None:
    targets = dedupe_targets(
        [
            InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE"),
            InstitutionalRepairTarget(stock_id="tw:1303", date="2026-12-03", market="TPEx"),
        ]
    )
    assert len(targets) == 1
    assert targets[0].market == "TPEx"


def _seven_case_state() -> dict[str, Any]:
    records = []
    store: dict[tuple[str, str, str], StoreInstitutionalShares] = {}
    symbol_rows: dict[str, dict[str, Any]] = {}
    stock_ids = []
    for symbol, board, trade_date, trust_shares, total_shares in CONFIRMED_SHARE_CASES:
        stock_id = f"TW:{symbol}"
        stock_ids.append(stock_id)
        wrong = _point(trade_date, 1.0, 2.0)
        sessions = [wrong] + [_point(f"2026-11-{20 + i:02d}", 0.0, 0.0) for i in range(4)]
        record = _record(stock_id, market=board, sessions=sessions)
        records.append(record)
        symbol_rows[stock_id] = {
            "stock_id": stock_id,
            "status": "ok",
            "payload": dict(record),
            "updated_at": "2026-12-04T00:00:00+00:00",
        }
        store[(board, symbol, trade_date)] = StoreInstitutionalShares(
            date=trade_date,
            symbol=symbol,
            foreign_net_shares=1000,
            investment_trust_net_shares=trust_shares,
            dealer_net_shares=2000,
            total_net_shares=total_shares,
        )
    digest = __import__("hashlib").sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return {
        "job": {
            "job_id": "fpj_test",
            "user_id": "u1",
            "status": "completed",
            "universe_version": "uv1",
            "universe_digest": "d" * 64,
            "stock_ids": stock_ids,
            "active_snapshot_id": "fps_old",
            "quality_status": "complete_attempted",
            "first_pass_version": "first-pass-v1",
            "reserve_expires_at": None,
            "notes_json": [],
        },
        "snapshot": {
            "snapshot_id": "fps_old",
            "content_digest": digest,
            "payload": {
                "records": records,
                "notes": [
                    "Immutable first-pass dataset for analyst review.",
                    "Not a Notion report list.",
                ],
                "budgetStopped": False,
                "releasedUnstarted": [],
                "durationMs": 0,
                "leaseLost": False,
            },
        },
        "symbols": symbol_rows,
        "store": store,
        "writes": 0,
    }


def test_seven_cases_end_to_end_plan_and_apply() -> None:
    state = _seven_case_state()

    def get_job(job_id: str):
        return dict(state["job"]) if job_id == "fpj_test" else None

    def get_snapshot(snapshot_id: str, user_id: str | None):
        if snapshot_id != state["job"]["active_snapshot_id"]:
            return None
        return dict(state["snapshot"])

    def get_symbol_row(job_id: str, stock_id: str):
        row = state["symbols"].get(stock_id)
        return dict(row) if row else None

    def load_store_day(market: str, symbol: str, d: str):
        return state["store"].get((market, symbol, d))

    def list_downstream(user_id, snapshot_id, digest):
        return {"candidateSets": [], "researchRuns": [], "exportManifests": []}

    targets = [
        InstitutionalRepairTarget(
            stock_id=f"TW:{symbol}", date=trade_date, market=board
        )
        for symbol, board, trade_date, _t, _tot in CONFIRMED_SHARE_CASES
    ]
    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=targets,
        get_job=get_job,
        get_snapshot=get_snapshot,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        list_downstream=list_downstream,
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    assert len(plan.targets) == 7
    by_stock = {item.stock_id: item for item in plan.targets}
    assert by_stock["TW:5274"].after_lots["totalNetLots"] == pytest.approx(-0.84)
    assert by_stock["TW:3189"].after_lots["totalNetLots"] == pytest.approx(-91.338)
    assert by_stock["TW:8046"].after_lots["totalNetLots"] == pytest.approx(-780.065)

    def apply_atomic(**kwargs):
        state["writes"] += 1
        # Simulate CAS success: update symbols + retarget job
        for update in kwargs["symbol_updates"]:
            sid = update["stock_id"]
            state["symbols"][sid]["payload"] = update["payload"]
            state["symbols"][sid]["updated_at"] = "2026-12-04T01:00:00+00:00"
        state["job"]["active_snapshot_id"] = kwargs["new_snapshot_id"]
        state["snapshot"] = {
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "payload": kwargs["new_snapshot_payload"],
        }
        assert kwargs["new_snapshot_payload"]["leaseLost"] is False
        assert "Not a Notion report list." in kwargs["new_snapshot_payload"]["notes"]
        assert kwargs["new_snapshot_payload"]["supersedes"]["snapshotId"] == "fps_old"
        return {
            "idempotent": False,
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "job": dict(state["job"]),
        }

    applied = execute_institutional_repair(
        job_id="fpj_test",
        plan=plan,
        expected_snapshot_id="fps_old",
        get_job=get_job,
        get_snapshot=get_snapshot,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        list_downstream=list_downstream,
        apply_atomic=apply_atomic,
        apply=True,
        repaired_at="2026-12-04T01:00:00+00:00",
    )
    assert applied["applied"] is True
    assert state["writes"] == 1
    payload_5274 = state["symbols"]["TW:5274"]["payload"]
    sessions = payload_5274["fields"]["institutional_5d"]["value"]
    point = next(item for item in sessions if item["date"] == "2026-12-03")
    assert point["totalNetLots"] == pytest.approx(-0.84)
    assert point["foreignNetLots"] == 1.0
    assert payload_5274["fields"]["margin"]["value"]["keep"] is True
    assert payload_5274["fields"]["institutional_5d"]["repairedFrom"] == "taiwan_institutional_daily"
    assert applied["newContentDigest"] == applied["contentDigest"]
    assert "exportChecksum" not in applied
    assert dry["plan"]["planSha256"]
    assert plan.plan_sha256 == dry["plan"]["planSha256"]

    # Idempotent: rebuild plan after repair → digest unchanged → no writes.
    dry2 = execute_institutional_repair(
        job_id="fpj_test",
        targets=targets,
        get_job=get_job,
        get_snapshot=get_snapshot,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        list_downstream=list_downstream,
        apply=False,
    )
    plan2 = RepairPlanDocument.from_dict(dry2["plan"])
    before_writes = state["writes"]
    active_before = state["job"]["active_snapshot_id"]

    idem = execute_institutional_repair(
        job_id="fpj_test",
        plan=plan2,
        expected_snapshot_id=active_before,
        get_job=get_job,
        get_snapshot=get_snapshot,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        list_downstream=list_downstream,
        apply_atomic=lambda **kwargs: (_ for _ in ()).throw(AssertionError("no write")),
        apply=True,
    )
    assert idem.get("idempotent") is True
    assert state["writes"] == before_writes
    assert state["job"]["active_snapshot_id"] == active_before


def test_refuse_unrelated_drift_stale_plan_skipped_and_non_completed() -> None:
    with pytest.raises(InstitutionalRepairError) as exc:
        assert_job_safe_for_repair({"status": "running", "active_snapshot_id": "x"})
    assert exc.value.code == "job_not_completed"

    import copy

    snap = _record("TW:1303", market="TWSE", sessions=[_point("2026-12-03", 1.0, 2.0)])
    symbol = copy.deepcopy(snap)
    symbol["fields"]["margin"] = {"status": "ok", "value": {"keep": False}}
    drift = detect_symbol_snapshot_drift(
        snapshot_records=[snap],
        symbol_payloads_by_id={"TW:1303": symbol},
        allowlisted={("TW:1303", "2026-12-03", "trustNetLots"), ("TW:1303", "2026-12-03", "totalNetLots")},
    )
    assert drift and drift[0]["reason"] == "unrelated_payload_drift"

    state = _seven_case_state()
    # Missing session → skipped; apply refuses.
    state["snapshot"]["payload"]["records"][0]["fields"]["institutional_5d"]["value"] = [
        _point("2026-01-01", 1.0, 2.0)
    ]
    state["symbols"]["TW:1303"]["payload"] = dict(state["snapshot"]["payload"]["records"][0])

    plan = build_repair_plan(
        job_id="fpj_test",
        targets=[InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE")],
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *args: {
            "candidateSets": [],
            "researchRuns": [],
            "exportManifests": [],
        },
    )
    assert plan.skipped
    assert plan.skipped[0]["reason"] == "session_date_missing"
    with pytest.raises(InstitutionalRepairError) as skipped_exc:
        execute_institutional_repair(
            job_id="fpj_test",
            plan=plan,
            expected_snapshot_id="fps_old",
            get_job=lambda job_id: dict(state["job"]),
            get_snapshot=lambda sid, uid: dict(state["snapshot"]),
            get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
            load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
            list_downstream=lambda *args: {
                "candidateSets": [],
                "researchRuns": [],
                "exportManifests": [],
            },
            apply_atomic=lambda **kwargs: (_ for _ in ()).throw(AssertionError("no write")),
            apply=True,
        )
    assert skipped_exc.value.code == "plan_has_skipped_targets"

    # Stale plan: updated_at changed
    good = _seven_case_state()
    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=[InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE")],
        get_job=lambda job_id: dict(good["job"]),
        get_snapshot=lambda sid, uid: dict(good["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(good["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: good["store"].get((market, symbol, d)),
        list_downstream=lambda *args: {
            "candidateSets": [],
            "researchRuns": [],
            "exportManifests": [],
        },
        apply=False,
    )
    plan_doc = RepairPlanDocument.from_dict(dry["plan"])
    good["symbols"]["TW:1303"]["updated_at"] = "2026-12-04T99:00:00+00:00"
    with pytest.raises(InstitutionalRepairError) as stale_exc:
        execute_institutional_repair(
            job_id="fpj_test",
            plan=plan_doc,
            expected_snapshot_id="fps_old",
            get_job=lambda job_id: dict(good["job"]),
            get_snapshot=lambda sid, uid: dict(good["snapshot"]),
            get_symbol_row=lambda job_id, stock_id: dict(good["symbols"][stock_id]),
            load_store_day=lambda market, symbol, d: good["store"].get((market, symbol, d)),
            list_downstream=lambda *args: {
                "candidateSets": [],
                "researchRuns": [],
                "exportManifests": [],
            },
            apply_atomic=lambda **kwargs: (_ for _ in ()).throw(AssertionError("no write")),
            apply=True,
        )
    assert stale_exc.value.code == "updated_at_mismatch"


def test_missing_session_refused_before_any_write() -> None:
    with pytest.raises(KeyError, match="institutional_session_not_found"):
        apply_institutional_session_patch(
            [_point("2026-01-01", 1.0, 2.0)],
            date="2026-12-03",
            lot_updates={"trustNetLots": 1.0},
        )


def test_blank_pe_and_zero_yield_preserved() -> None:
    record = _record(
        "TW:3363",
        market="TWSE",
        sessions=[_point("2026-11-18", 1.0, 1.0)],
        extra_fields={
            "official_pe": {"status": "unavailable", "reason": "peStatus=missing"},
            "official_dividend_yield": {"status": "ok", "value": {"yieldPercent": 0.0}},
            "official_pb": {"status": "unavailable", "reason": "historical_gap"},
        },
    )
    from app.services.tw_research.institutional_evidence_repair import BoundTargetPlan

    bound_plan = BoundTargetPlan(
        stock_id="TW:3363",
        date="2026-11-18",
        market="TWSE",
        symbol="3363",
        lot_keys=("trustNetLots", "totalNetLots"),
        symbol_updated_at="t",
        before_lots={"trustNetLots": 1.0, "totalNetLots": 1.0},
        store_shares={"trust": 1000, "total": 1000},
        after_lots={"trustNetLots": 1.0, "totalNetLots": 1.0},
    )
    patched = patch_record_institutional_sessions(
        record, bound=bound_plan, repair_id="r1", repaired_at="t1"
    )
    assert patched["fields"]["official_pe"]["reason"] == "peStatus=missing"
    assert patched["fields"]["official_dividend_yield"]["value"]["yieldPercent"] == 0.0
    assert patched["institutionalEvidenceRepairs"][0]["originalCapturedAt"]


def test_cli_parse_errors(tmp_path) -> None:
    assert repair_cli_main(["--job-id", "fpj", "--apply", "--i-understand"]) == 2
    assert (
        repair_cli_main(
            [
                "--job-id",
                "fpj",
                "--apply",
                "--plan",
                str(tmp_path / "missing.json"),
                "--expected-snapshot-id",
                "fps",
                "--i-understand",
            ]
        )
        == 2
    )
    assert (
        repair_cli_main(
            [
                "--job-id",
                "fpj",
                "--apply",
                "--plan",
                str(tmp_path / ".." / "outside.json"),
                "--expected-snapshot-id",
                "fps",
                "--i-understand",
            ]
        )
        == 2
    )
    with pytest.raises(SystemExit):
        repair_cli_main(["--job-id", "fpj", "--target", "BAD"])


def test_resolve_cli_json_path_allows_tmp_and_rejects_traversal(tmp_path, monkeypatch) -> None:
    from scripts.reconcile_first_pass_institutional_evidence import _resolve_cli_json_path

    monkeypatch.chdir(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text("{}", encoding="utf-8")
    assert _resolve_cli_json_path(str(plan), must_exist=True) == plan.resolve()
    with pytest.raises(ValueError, match="path_traversal_rejected"):
        _resolve_cli_json_path("../secret.json")
    with pytest.raises(ValueError, match="plan_path_must_end_with_json"):
        _resolve_cli_json_path(str(tmp_path / "plan.txt"))


def test_active_lease_refused() -> None:
    job = {
        "status": "completed",
        "active_snapshot_id": "fps",
        "reserve_expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
    with pytest.raises(InstitutionalRepairError) as exc:
        assert_job_safe_for_repair(job)
    assert exc.value.code == "active_lease"


def test_reconcile_notes_first_pass_snapshot_supersession() -> None:
    from types import SimpleNamespace

    from app.services.tw_research.research_run import ResearchRunStore

    service = ResearchRunStore.__new__(ResearchRunStore)
    notes: list[str] = []
    run = SimpleNamespace(
        user_id="u1",
        first_pass_job_id="fpj",
        first_pass_snapshot_id="fps_old",
        notes=notes,
        dimensions={},
        gates={},
        phase="phase1_first_pass",
        status="running",
        schedule_enabled=True,
        append_note=lambda note: notes.append(note),
    )
    service._load_first_pass_job = lambda user_id, job_id: {  # type: ignore[method-assign]
        "status": "completed",
        "active_snapshot_id": "fps_new",
        "universe_size": 1,
        "updated_at": "t",
    }
    service._count_first_pass_symbols = lambda job_id: {  # type: ignore[method-assign]
        "total": 1,
        "ok": 1,
        "partial": 0,
        "failed": 0,
    }
    service._reconcile_from_job_locked(run)
    assert run.first_pass_snapshot_id == "fps_new"
    assert any(n.startswith("first_pass_snapshot_superseded:fps_old->fps_new") for n in notes)


def _empty_downstream() -> dict[str, Any]:
    return {"candidateSets": [], "researchRuns": [], "exportManifests": []}


def test_apply_refuses_downstream_changed_when_candidate_added_after_dry_run() -> None:
    state = _seven_case_state()
    live_downstream = _empty_downstream()

    def list_downstream(*_args):
        return dict(live_downstream)

    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=[InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE")],
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=list_downstream,
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    live_downstream["candidateSets"] = [
        {
            "candidateSetId": "cs_after_dry",
            "version": 1,
            "firstPassSnapshotId": "fps_old",
            "firstPassDigest": plan.active_snapshot_digest,
        }
    ]
    with pytest.raises(InstitutionalRepairError) as exc:
        execute_institutional_repair(
            job_id="fpj_test",
            plan=plan,
            expected_snapshot_id="fps_old",
            get_job=lambda job_id: dict(state["job"]),
            get_snapshot=lambda sid, uid: dict(state["snapshot"]),
            get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
            load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
            list_downstream=list_downstream,
            apply_atomic=lambda **kwargs: (_ for _ in ()).throw(AssertionError("no write")),
            apply=True,
        )
    assert exc.value.code == "downstream_changed"
    assert exc.value.report is not None
    assert exc.value.report["downstream"]["candidateSets"][0]["candidateSetId"] == "cs_after_dry"


def test_apply_allows_reordered_downstream_but_refuses_real_addition() -> None:
    state = _seven_case_state()
    digest = state["snapshot"]["content_digest"]
    base_downstream = {
        "candidateSets": [
            {
                "candidateSetId": "cs_b",
                "version": 1,
                "firstPassSnapshotId": "fps_old",
                "firstPassDigest": digest,
            },
            {
                "candidateSetId": "cs_a",
                "version": 2,
                "firstPassSnapshotId": "fps_old",
                "firstPassDigest": digest,
            },
        ],
        "researchRuns": [
            {
                "researchRunId": "rr_2",
                "firstPassSnapshotId": "fps_old",
                "phase": "phase1_first_pass",
                "status": "running",
            },
            {
                "researchRunId": "rr_1",
                "firstPassSnapshotId": "fps_old",
                "phase": "phase1_first_pass",
                "status": "running",
            },
        ],
        "exportManifests": [
            {"snapshotId": "exp_b", "contentDigest": "d2", "qualityStatus": "ok"},
            {"snapshotId": "exp_a", "contentDigest": "d1", "qualityStatus": "ok"},
        ],
    }
    live_downstream = {
        "candidateSets": list(reversed(base_downstream["candidateSets"])),
        "researchRuns": list(reversed(base_downstream["researchRuns"])),
        "exportManifests": list(reversed(base_downstream["exportManifests"])),
    }

    def list_downstream(*_args):
        return {
            "candidateSets": list(live_downstream["candidateSets"]),
            "researchRuns": list(live_downstream["researchRuns"]),
            "exportManifests": list(live_downstream["exportManifests"]),
        }

    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=[InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE")],
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: dict(base_downstream),
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    assert plan.downstream["candidateSets"][0]["candidateSetId"] == "cs_b"

    wrote = {"n": 0}

    def apply_atomic(**kwargs):
        wrote["n"] += 1
        state["job"]["active_snapshot_id"] = kwargs["new_snapshot_id"]
        return {
            "idempotent": False,
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "job": dict(state["job"]),
        }

    applied = execute_institutional_repair(
        job_id="fpj_test",
        plan=plan,
        expected_snapshot_id="fps_old",
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=list_downstream,
        apply_atomic=apply_atomic,
        apply=True,
        acknowledge_supersession=True,
        repaired_at="2026-12-04T01:00:00+00:00",
    )
    assert applied["applied"] is True
    assert wrote["n"] == 1

    # Rebuild a fresh plan against the pre-apply snapshot for the addition case.
    state["job"]["active_snapshot_id"] = "fps_old"
    dry2 = execute_institutional_repair(
        job_id="fpj_test",
        targets=[InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE")],
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: dict(base_downstream),
        apply=False,
    )
    plan2 = RepairPlanDocument.from_dict(dry2["plan"])
    live_downstream["candidateSets"] = list(base_downstream["candidateSets"]) + [
        {
            "candidateSetId": "cs_new",
            "version": 1,
            "firstPassSnapshotId": "fps_old",
            "firstPassDigest": digest,
        }
    ]
    with pytest.raises(InstitutionalRepairError) as exc:
        execute_institutional_repair(
            job_id="fpj_test",
            plan=plan2,
            expected_snapshot_id="fps_old",
            get_job=lambda job_id: dict(state["job"]),
            get_snapshot=lambda sid, uid: dict(state["snapshot"]),
            get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
            load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
            list_downstream=list_downstream,
            apply_atomic=lambda **kwargs: (_ for _ in ()).throw(AssertionError("no write")),
            apply=True,
            acknowledge_supersession=True,
        )
    assert exc.value.code == "downstream_changed"


def test_apply_refuses_hand_cleared_plan_drift() -> None:
    state = _seven_case_state()
    # Unrelated field drift vs snapshot (not allowlisted institutional lots).
    drifted = __import__("copy").deepcopy(state["symbols"]["TW:2379"]["payload"])
    drifted["fields"]["margin"] = {"status": "ok", "value": {"keep": False}}
    state["symbols"]["TW:2379"]["payload"] = drifted

    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=[InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE")],
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    assert plan.drift
    plan.drift = []
    plan.plan_sha256 = plan_document_sha256(plan.to_dict(include_sha=False))
    with pytest.raises(InstitutionalRepairError) as exc:
        execute_institutional_repair(
            job_id="fpj_test",
            plan=plan,
            expected_snapshot_id="fps_old",
            get_job=lambda job_id: dict(state["job"]),
            get_snapshot=lambda sid, uid: dict(state["snapshot"]),
            get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
            load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
            list_downstream=lambda *_args: _empty_downstream(),
            apply_atomic=lambda **kwargs: (_ for _ in ()).throw(AssertionError("no write")),
            apply=True,
        )
    assert exc.value.code == "unrelated_drift"


def test_apply_refuses_tampered_plan_sha256() -> None:
    state = _seven_case_state()
    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=[InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE")],
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    plan.targets[0].after_lots["trustNetLots"] = 999.0
    with pytest.raises(InstitutionalRepairError) as exc:
        execute_institutional_repair(
            job_id="fpj_test",
            plan=plan,
            expected_snapshot_id="fps_old",
            get_job=lambda job_id: dict(state["job"]),
            get_snapshot=lambda sid, uid: dict(state["snapshot"]),
            get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
            load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
            list_downstream=lambda *_args: _empty_downstream(),
            apply_atomic=lambda **kwargs: (_ for _ in ()).throw(AssertionError("no write")),
            apply=True,
        )
    assert exc.value.code == "plan_sha256_mismatch"


def test_mixed_plan_skips_already_correct_target_from_writes_and_audit() -> None:
    state = _seven_case_state()
    # Make TW:2379 already match store lots so before == after.
    store_row = state["store"][("TWSE", "2379", "2026-12-03")]
    correct = {
        "date": "2026-12-03",
        "foreignNetLots": 1.0,
        "trustNetLots": net_shares_to_lots(
            store_row.investment_trust_net_shares, symbol="2379"
        ),
        "dealerNetLots": 2.0,
        "totalNetLots": net_shares_to_lots(store_row.total_net_shares, symbol="2379"),
    }
    for record in state["snapshot"]["payload"]["records"]:
        if record["stockId"] == "TW:2379":
            record["fields"]["institutional_5d"]["value"][0] = dict(correct)
    state["symbols"]["TW:2379"]["payload"] = dict(
        next(r for r in state["snapshot"]["payload"]["records"] if r["stockId"] == "TW:2379")
    )
    # Digest must match the mutated snapshot records.
    state["snapshot"]["content_digest"] = __import__("hashlib").sha256(
        json.dumps(
            state["snapshot"]["payload"]["records"],
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode()
    ).hexdigest()

    targets = [
        InstitutionalRepairTarget(stock_id="TW:1303", date="2026-12-03", market="TWSE"),
        InstitutionalRepairTarget(stock_id="TW:2379", date="2026-12-03", market="TWSE"),
    ]
    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=targets,
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    by_stock = {item.stock_id: item for item in plan.targets}
    assert by_stock["TW:2379"].before_lots == by_stock["TW:2379"].after_lots

    written: list[str] = []

    def apply_atomic(**kwargs):
        written.extend(update["stock_id"] for update in kwargs["symbol_updates"])
        supersede_targets = kwargs["new_snapshot_payload"]["supersedes"]["targets"]
        assert all(item["stockId"] != "TW:2379" for item in supersede_targets)
        for update in kwargs["symbol_updates"]:
            state["symbols"][update["stock_id"]]["payload"] = update["payload"]
        state["job"]["active_snapshot_id"] = kwargs["new_snapshot_id"]
        return {
            "idempotent": False,
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "job": dict(state["job"]),
        }

    applied = execute_institutional_repair(
        job_id="fpj_test",
        plan=plan,
        expected_snapshot_id="fps_old",
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, stock_id: dict(state["symbols"][stock_id]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply_atomic=apply_atomic,
        apply=True,
        repaired_at="2026-12-04T01:00:00+00:00",
    )
    assert written == ["TW:1303"]
    assert applied["unchanged"] == [
        {"stockId": "TW:2379", "date": "2026-12-03", "lotKeys": ["trustNetLots", "totalNetLots"]}
    ]
    assert "institutionalEvidenceRepairs" not in state["symbols"]["TW:2379"]["payload"]
    assert "institutionalEvidenceRepairs" in state["symbols"]["TW:1303"]["payload"]


def _two_date_stock_state(
    *,
    date_a: str = "2026-12-03",
    date_b: str = "2026-11-17",
    trust_a: int = 733900,
    total_a: int = 8649117,
    trust_b: int = 107402,
    total_b: int = -91338,
    correct_b: bool = False,
) -> dict[str, Any]:
    """Single-stock fixture with two institutional sessions (wrong lots by default)."""
    stock_id = "TW:1303"
    symbol = "1303"
    board = "TWSE"
    sessions = [
        _point(date_a, 1.0, 2.0),
        _point(
            date_b,
            float(net_shares_to_lots(trust_b, symbol=symbol)) if correct_b else 3.0,
            float(net_shares_to_lots(total_b, symbol=symbol)) if correct_b else 4.0,
        ),
        _point("2026-11-16", 0.0, 0.0),
        _point("2026-11-15", 0.0, 0.0),
        _point("2026-11-14", 0.0, 0.0),
    ]
    record = _record(stock_id, market=board, sessions=sessions)
    digest = __import__("hashlib").sha256(
        json.dumps([record], sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return {
        "job": {
            "job_id": "fpj_two_date",
            "user_id": "u1",
            "status": "completed",
            "universe_version": "uv1",
            "universe_digest": "d" * 64,
            "stock_ids": [stock_id],
            "active_snapshot_id": "fps_two_date",
            "quality_status": "complete_attempted",
            "first_pass_version": "first-pass-v1",
            "reserve_expires_at": None,
            "notes_json": [],
        },
        "snapshot": {
            "snapshot_id": "fps_two_date",
            "content_digest": digest,
            "payload": {
                "records": [record],
                "notes": [
                    "Immutable first-pass dataset for analyst review.",
                    "Not a Notion report list.",
                ],
                "budgetStopped": False,
                "releasedUnstarted": [],
                "durationMs": 0,
                "leaseLost": False,
            },
        },
        "symbols": {
            stock_id: {
                "stock_id": stock_id,
                "status": "ok",
                "payload": dict(record),
                "updated_at": "2026-12-04T00:00:00+00:00",
            }
        },
        "store": {
            (board, symbol, date_a): StoreInstitutionalShares(
                date=date_a,
                symbol=symbol,
                foreign_net_shares=1000,
                investment_trust_net_shares=trust_a,
                dealer_net_shares=2000,
                total_net_shares=total_a,
            ),
            (board, symbol, date_b): StoreInstitutionalShares(
                date=date_b,
                symbol=symbol,
                foreign_net_shares=1000,
                investment_trust_net_shares=trust_b,
                dealer_net_shares=2000,
                total_net_shares=total_b,
            ),
        },
        "date_a": date_a,
        "date_b": date_b,
        "stock_id": stock_id,
    }


def test_two_changed_dates_same_stock_one_symbol_update() -> None:
    state = _two_date_stock_state()
    date_a = state["date_a"]
    date_b = state["date_b"]
    stock_id = state["stock_id"]
    targets = [
        InstitutionalRepairTarget(stock_id=stock_id, date=date_a, market="TWSE"),
        InstitutionalRepairTarget(stock_id=stock_id, date=date_b, market="TWSE"),
    ]
    dry = execute_institutional_repair(
        job_id="fpj_two_date",
        targets=targets,
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, sid: dict(state["symbols"][sid]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    assert len(plan.targets) == 2

    symbol_update_count = {"n": 0}
    captured_updates: list[dict[str, Any]] = []

    def apply_atomic(**kwargs):
        symbol_update_count["n"] = len(kwargs["symbol_updates"])
        captured_updates.extend(kwargs["symbol_updates"])
        assert len(kwargs["symbol_updates"]) == 1
        update = kwargs["symbol_updates"][0]
        assert update["stock_id"] == stock_id
        payload = update["payload"]
        audits = payload["institutionalEvidenceRepairs"]
        assert len(audits) == 2
        assert {item["date"] for item in audits} == {date_a, date_b}
        sessions = payload["fields"]["institutional_5d"]["value"]
        by_date = {item["date"]: item for item in sessions}
        assert by_date[date_a]["trustNetLots"] == pytest.approx(733.9)
        assert by_date[date_a]["totalNetLots"] == pytest.approx(8649.117)
        assert by_date[date_b]["trustNetLots"] == pytest.approx(107.402)
        assert by_date[date_b]["totalNetLots"] == pytest.approx(-91.338)
        snap_records = kwargs["new_snapshot_payload"]["records"]
        assert len(snap_records) == 1
        assert snap_records[0]["institutionalEvidenceRepairs"] == audits
        snap_sessions = {
            item["date"]: item
            for item in snap_records[0]["fields"]["institutional_5d"]["value"]
        }
        assert snap_sessions[date_a]["totalNetLots"] == by_date[date_a]["totalNetLots"]
        assert snap_sessions[date_b]["totalNetLots"] == by_date[date_b]["totalNetLots"]
        state["symbols"][stock_id]["payload"] = payload
        state["job"]["active_snapshot_id"] = kwargs["new_snapshot_id"]
        state["snapshot"] = {
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "payload": kwargs["new_snapshot_payload"],
        }
        return {
            "idempotent": False,
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "job": dict(state["job"]),
        }

    applied = execute_institutional_repair(
        job_id="fpj_two_date",
        plan=plan,
        expected_snapshot_id="fps_two_date",
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, sid: dict(state["symbols"][sid]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply_atomic=apply_atomic,
        apply=True,
        repaired_at="2026-12-04T01:00:00+00:00",
    )
    assert applied["applied"] is True
    assert symbol_update_count["n"] == 1
    assert len(captured_updates) == 1


def test_same_stock_one_changed_one_unchanged_date_audits_only_changed() -> None:
    state = _two_date_stock_state(correct_b=True)
    date_a = state["date_a"]
    date_b = state["date_b"]
    stock_id = state["stock_id"]
    # Refresh digest after correct_b mutated sessions via helper.
    state["snapshot"]["content_digest"] = __import__("hashlib").sha256(
        json.dumps(
            state["snapshot"]["payload"]["records"],
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode()
    ).hexdigest()
    state["symbols"][stock_id]["payload"] = dict(state["snapshot"]["payload"]["records"][0])

    targets = [
        InstitutionalRepairTarget(stock_id=stock_id, date=date_a, market="TWSE"),
        InstitutionalRepairTarget(stock_id=stock_id, date=date_b, market="TWSE"),
    ]
    dry = execute_institutional_repair(
        job_id="fpj_two_date",
        targets=targets,
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, sid: dict(state["symbols"][sid]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply=False,
    )
    plan = RepairPlanDocument.from_dict(dry["plan"])
    by_date = {item.date: item for item in plan.targets}
    assert by_date[date_a].before_lots != by_date[date_a].after_lots
    assert by_date[date_b].before_lots == by_date[date_b].after_lots

    def apply_atomic(**kwargs):
        assert len(kwargs["symbol_updates"]) == 1
        payload = kwargs["symbol_updates"][0]["payload"]
        audits = payload["institutionalEvidenceRepairs"]
        assert len(audits) == 1
        assert audits[0]["date"] == date_a
        supersede = kwargs["new_snapshot_payload"]["supersedes"]["targets"]
        assert supersede == [
            {"stockId": stock_id, "date": date_a, "lotKeys": ["trustNetLots", "totalNetLots"]}
        ]
        sessions = {item["date"]: item for item in payload["fields"]["institutional_5d"]["value"]}
        # Unchanged date kept its already-correct lots; not re-audited.
        assert sessions[date_b]["trustNetLots"] == pytest.approx(107.402)
        assert sessions[date_a]["trustNetLots"] == pytest.approx(733.9)
        state["symbols"][stock_id]["payload"] = payload
        return {
            "idempotent": False,
            "snapshot_id": kwargs["new_snapshot_id"],
            "content_digest": kwargs["new_content_digest"],
            "job": dict(state["job"]),
        }

    applied = execute_institutional_repair(
        job_id="fpj_two_date",
        plan=plan,
        expected_snapshot_id="fps_two_date",
        get_job=lambda job_id: dict(state["job"]),
        get_snapshot=lambda sid, uid: dict(state["snapshot"]),
        get_symbol_row=lambda job_id, sid: dict(state["symbols"][sid]),
        load_store_day=lambda market, symbol, d: state["store"].get((market, symbol, d)),
        list_downstream=lambda *_args: _empty_downstream(),
        apply_atomic=apply_atomic,
        apply=True,
        repaired_at="2026-12-04T01:00:00+00:00",
    )
    assert applied["unchanged"] == [
        {
            "stockId": stock_id,
            "date": date_b,
            "lotKeys": ["trustNetLots", "totalNetLots"],
        }
    ]
