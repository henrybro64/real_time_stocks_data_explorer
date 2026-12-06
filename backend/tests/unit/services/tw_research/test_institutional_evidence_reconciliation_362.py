"""#362 institutional First-Pass evidence conversion, reuse bypass, and repair."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.services.taiwan_market_data import net_shares_to_lots
from app.services.tw_research.first_pass import _collect_one
from app.services.tw_research.first_pass_job import _merge_preserved_ok_fields
from app.services.tw_research.institutional_evidence import (
    StoreInstitutionalShares,
    apply_institutional_session_patch,
    diff_institutional_session,
    institutional_point_from_shares,
)
from app.services.tw_research.institutional_evidence_repair import (
    InstitutionalRepairError,
    InstitutionalRepairTarget,
    assert_job_safe_for_repair,
    execute_institutional_repair,
    patch_payload_institutional_sessions,
    plan_institutional_repairs,
)

# Confirmed official share pairs (SHA-256 export ee9177f4… / independent reconciliation).
CONFIRMED_SHARE_CASES = [
    ("1303", "2026-12-03", 733900, 8649117),
    ("2379", "2026-12-03", -61995, 336658),
    ("3189", "2026-11-17", 107402, -91338),
    ("3231", "2026-12-03", -2468000, 791998),
    ("3529", "2026-12-03", 338851, 344853),
    ("5274", "2026-12-03", 26928, -840),
    ("8046", "2026-11-17", -2484012, -780065),
]


def _stock(symbol: str, *, market: str = "TW", exchange: str = "TWSE"):
    from tests.support import stock_record

    return stock_record(
        f"TW:{symbol}",
        market=market,
        symbol=symbol,
        name=symbol,
        exchange=exchange,
        currency="TWD",
        timezone="Asia/Taipei",
    )


def test_confirmed_share_cases_convert_to_lots_via_helper() -> None:
    for symbol, _date, trust_shares, total_shares in CONFIRMED_SHARE_CASES:
        assert net_shares_to_lots(trust_shares, symbol=symbol) == pytest.approx(
            trust_shares / 1000.0
        )
        assert net_shares_to_lots(total_shares, symbol=symbol) == pytest.approx(
            total_shares / 1000.0
        )


def test_institutional_point_matches_store_shares_for_confirmed_cases() -> None:
    for symbol, trade_date, trust_shares, total_shares in CONFIRMED_SHARE_CASES:
        row = StoreInstitutionalShares(
            date=trade_date,
            symbol=symbol,
            foreign_net_shares=0,
            investment_trust_net_shares=trust_shares,
            dealer_net_shares=0,
            total_net_shares=total_shares,
        )
        point = institutional_point_from_shares(row, symbol=symbol)
        assert point["date"] == trade_date
        assert point["trustNetLots"] == net_shares_to_lots(trust_shares, symbol=symbol)
        assert point["totalNetLots"] == net_shares_to_lots(total_shares, symbol=symbol)


def test_diff_detects_wrong_first_pass_lots_and_sign_changes() -> None:
    symbol = "2379"
    trade_date = "2026-12-03"
    store = StoreInstitutionalShares(
        date=trade_date,
        symbol=symbol,
        foreign_net_shares=1000,
        investment_trust_net_shares=-61995,
        dealer_net_shares=2000,
        total_net_shares=336658,
    )
    wrong_fp = [
        {
            "date": trade_date,
            "foreignNetLots": 1.0,
            "trustNetLots": 61.995,  # sign flipped vs store
            "dealerNetLots": 2.0,
            "totalNetLots": -336.658,  # sign flipped
        }
    ]
    diffs = diff_institutional_session(
        stock_id="TW:2379",
        symbol=symbol,
        date=trade_date,
        first_pass_field_value=wrong_fp,
        store_row=store,
    )
    by_field = {item.field: item for item in diffs}
    assert by_field["trustNetLots"].differs is True
    assert by_field["trustNetLots"].expected_lots == pytest.approx(-61.995)
    assert by_field["totalNetLots"].differs is True
    assert by_field["totalNetLots"].expected_lots == pytest.approx(336.658)


def test_session_patch_preserves_peer_lot_fields() -> None:
    value = [
        {
            "date": "2026-12-03",
            "foreignNetLots": 10.0,
            "trustNetLots": 1.0,
            "dealerNetLots": 2.0,
            "totalNetLots": 3.0,
        },
        {
            "date": "2026-12-02",
            "foreignNetLots": 9.0,
            "trustNetLots": 8.0,
            "dealerNetLots": 7.0,
            "totalNetLots": 6.0,
        },
    ]
    patched = apply_institutional_session_patch(
        value,
        date="2026-12-03",
        lot_updates={"trustNetLots": 733.9, "totalNetLots": 8649.117},
    )
    assert patched[0]["foreignNetLots"] == 10.0
    assert patched[0]["dealerNetLots"] == 2.0
    assert patched[0]["trustNetLots"] == 733.9
    assert patched[1]["trustNetLots"] == 8.0  # other session untouched


def test_prior_ok_institutional_reuse_freezes_wrong_lots() -> None:
    """Reproduced defect: status=ok institutional_5d is reused verbatim."""
    symbol = "1303"
    trade_date = "2026-12-03"
    wrong_value = [
        {
            "date": trade_date,
            "foreignNetLots": 0.0,
            "trustNetLots": 1.0,
            "dealerNetLots": 0.0,
            "totalNetLots": 2.0,
        }
    ] * 5
    correct_row = StoreInstitutionalShares(
        date=trade_date,
        symbol=symbol,
        foreign_net_shares=0,
        investment_trust_net_shares=733900,
        dealer_net_shares=0,
        total_net_shares=8649117,
    )

    class _Inst:
        history = tuple(
            type(
                "R",
                (),
                {
                    "date": trade_date,
                    "foreign_net_shares": correct_row.foreign_net_shares,
                    "investment_trust_net_shares": correct_row.investment_trust_net_shares,
                    "dealer_net_shares": correct_row.dealer_net_shares,
                    "total_net_shares": correct_row.total_net_shares,
                },
            )()
            for _ in range(5)
        )
        latest_date = trade_date
        source = "persisted:TWSE"

    loaders = {
        "institutional_loader": lambda stock_id, days: _Inst(),
        "margin_loader": lambda stock_id, days: type(
            "M", (), {"history": (), "summary": None, "latest_date": None, "source": "x"}
        )(),
        "ownership_loader": lambda stock_id: type(
            "O", (), {"points": (), "as_of": None, "source": "x"}
        )(),
        "key_stats_loader": lambda stock_id: {},
        "candles_loader": lambda stock: [],
        "theme_keys_loader": lambda stock_id: [],
        "stock_loader": lambda stock_id: _stock(symbol),
    }
    prior = {
        "institutional_5d": {
            "field": "institutional_5d",
            "status": "ok",
            "source": "stale",
            "captured_at": "2026-12-03T00:00:00+00:00",
            "value": wrong_value,
        }
    }
    record = _collect_one(
        f"TW:{symbol}",
        previous_fields=prior,
        captured_at="2026-12-04T00:00:00+00:00",
        include_nonofficial_margins=False,
        profitability_loader=None,
        now=None,
        **loaders,
    )
    assert record.fields["institutional_5d"].status == "ok"
    assert record.fields["institutional_5d"].value == wrong_value


def test_force_refetch_fields_bypasses_ok_institutional_reuse() -> None:
    symbol = "1303"
    trade_date = "2026-12-03"
    wrong_value = [
        {
            "date": trade_date,
            "foreignNetLots": 0.0,
            "trustNetLots": 1.0,
            "dealerNetLots": 0.0,
            "totalNetLots": 2.0,
        }
    ] * 5

    rows = []
    for i in range(5):
        d = "2026-12-03" if i == 4 else f"2026-11-{20 + i:02d}"
        rows.append(
            type(
                "R",
                (),
                {
                    "date": d,
                    "foreign_net_shares": 0,
                    "investment_trust_net_shares": 733900 if i == 4 else 1000,
                    "dealer_net_shares": 0,
                    "total_net_shares": 8649117 if i == 4 else 1000,
                },
            )()
        )

    class _InstFresh:
        history = tuple(rows)
        latest_date = "2026-12-03"
        source = "persisted:TWSE"

    loaders = {
        "institutional_loader": lambda stock_id, days: _InstFresh(),
        "margin_loader": lambda stock_id, days: type(
            "M", (), {"history": (), "summary": None, "latest_date": None, "source": "x"}
        )(),
        "ownership_loader": lambda stock_id: type(
            "O", (), {"points": (), "as_of": None, "source": "x"}
        )(),
        "key_stats_loader": lambda stock_id: {},
        "candles_loader": lambda stock: [],
        "theme_keys_loader": lambda stock_id: [],
        "stock_loader": lambda stock_id: _stock(symbol),
    }
    prior = {
        "_forceRefetchFields": ["institutional_5d"],
        "institutional_5d": {
            "field": "institutional_5d",
            "status": "ok",
            "source": "stale",
            "captured_at": "2026-12-03T00:00:00+00:00",
            "value": wrong_value,
        },
    }
    record = _collect_one(
        f"TW:{symbol}",
        previous_fields=prior,
        captured_at="2026-12-04T00:00:00+00:00",
        include_nonofficial_margins=False,
        profitability_loader=None,
        now=None,
        **loaders,
    )
    value = record.fields["institutional_5d"].value
    assert isinstance(value, list)
    last = value[-1]
    assert last["trustNetLots"] == pytest.approx(733.9)
    assert last["totalNetLots"] == pytest.approx(8649.117)


def test_merge_preserved_ok_skips_force_refetch_keys() -> None:
    prior = {
        "institutional_5d": {"status": "ok", "value": {"lots": 1}},
        "margin": {"status": "ok", "value": {"x": 1}},
    }
    current = {
        "institutional_5d": {"status": "unavailable", "reason": "transient_http:503"},
        "margin": {"status": "unavailable", "reason": "transient_http:503"},
    }
    merged = _merge_preserved_ok_fields(
        prior, current, force_refetch_fields={"institutional_5d"}
    )
    assert merged["institutional_5d"]["status"] == "unavailable"
    assert merged["margin"]["status"] == "ok"


def test_repair_dry_run_and_apply_with_guards_and_snapshot_supersession() -> None:
    trade_date = "2026-12-03"
    store = StoreInstitutionalShares(
        date=trade_date,
        symbol="1303",
        foreign_net_shares=1000,
        investment_trust_net_shares=733900,
        dealer_net_shares=2000,
        total_net_shares=8649117,
    )
    wrong_sessions = [
        {
            "date": trade_date,
            "foreignNetLots": 1.0,
            "trustNetLots": 1.0,
            "dealerNetLots": 2.0,
            "totalNetLots": 2.0,
        }
    ] + [
        {
            "date": f"2026-11-{20 + i:02d}",
            "foreignNetLots": 0.0,
            "trustNetLots": 0.0,
            "dealerNetLots": 0.0,
            "totalNetLots": 0.0,
        }
        for i in range(4)
    ]
    payload = {
        "stockId": "TW:1303",
        "market": "TWSE",
        "fields": {
            "institutional_5d": {
                "status": "ok",
                "value": wrong_sessions,
            },
            "margin": {"status": "ok", "value": {"keep": True}},
        },
    }
    state: dict[str, Any] = {
        "job": {
            "job_id": "fpj_test",
            "user_id": "u1",
            "status": "completed",
            "universe_version": "uv1",
            "universe_digest": "d" * 64,
            "stock_ids": ["TW:1303"],
            "active_snapshot_id": "fps_old",
            "quality_status": "complete_attempted",
            "first_pass_version": "first-pass-v1",
            "reserve_expires_at": None,
        },
        "symbol": {
            "stock_id": "TW:1303",
            "status": "ok",
            "payload": payload,
            "updated_at": "2026-12-04T00:00:00+00:00",
        },
        "snapshots": [],
    }

    def get_job(job_id: str):
        return dict(state["job"]) if job_id == "fpj_test" else None

    def get_symbol_row(job_id: str, stock_id: str):
        if job_id != "fpj_test" or stock_id != "TW:1303":
            return None
        return {
            "stock_id": stock_id,
            "status": state["symbol"]["status"],
            "payload": dict(state["symbol"]["payload"]),
            "updated_at": state["symbol"]["updated_at"],
        }

    def load_store_day(market: str, symbol: str, d: str):
        assert market == "TWSE"
        assert symbol == "1303"
        assert d == trade_date
        return store

    def update_symbol_payload(**kwargs):
        if kwargs.get("expected_updated_at") != state["symbol"]["updated_at"]:
            return False
        state["symbol"]["payload"] = kwargs["payload"]
        state["symbol"]["updated_at"] = "2026-12-04T01:00:00+00:00"
        return True

    def list_snapshot_payloads(job_id: str):
        return [dict(state["symbol"]["payload"])]

    def save_snapshot(**kwargs):
        state["snapshots"].append(kwargs)
        return {
            "snapshot_id": kwargs["snapshot_id"],
            "content_digest": kwargs["content_digest"],
        }

    def set_job_snapshot(job_id, *, snapshot_id, quality_status):
        state["job"]["active_snapshot_id"] = snapshot_id
        state["job"]["quality_status"] = quality_status
        return dict(state["job"])

    target = InstitutionalRepairTarget(
        stock_id="TW:1303",
        date=trade_date,
        market="TWSE",
        expected_old_lots={"trustNetLots": 1.0, "totalNetLots": 2.0},
    )

    dry = execute_institutional_repair(
        job_id="fpj_test",
        targets=[target],
        get_job=get_job,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        update_symbol_payload=update_symbol_payload,
        list_snapshot_payloads=list_snapshot_payloads,
        save_snapshot=save_snapshot,
        set_job_snapshot=set_job_snapshot,
        apply=False,
    )
    assert dry["dryRun"] is True
    assert dry["actionable"] == 1
    assert dry["diffs"][0]["diffs"][0]["expectedLots"] == pytest.approx(733.9)

    applied = execute_institutional_repair(
        job_id="fpj_test",
        targets=[target],
        get_job=get_job,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        update_symbol_payload=update_symbol_payload,
        list_snapshot_payloads=list_snapshot_payloads,
        save_snapshot=save_snapshot,
        set_job_snapshot=set_job_snapshot,
        apply=True,
        repaired_at="2026-12-04T01:00:00+00:00",
    )
    assert applied["dryRun"] is False
    assert len(applied["applied"]) == 1
    sessions = state["symbol"]["payload"]["fields"]["institutional_5d"]["value"]
    point = next(item for item in sessions if item["date"] == trade_date)
    assert point["trustNetLots"] == pytest.approx(733.9)
    assert point["totalNetLots"] == pytest.approx(8649.117)
    assert point["foreignNetLots"] == 1.0  # peer field preserved
    assert state["symbol"]["payload"]["fields"]["margin"]["value"]["keep"] is True
    assert applied["snapshot"]["previousSnapshotId"] == "fps_old"
    assert applied["snapshot"]["snapshotId"] != "fps_old"
    assert state["job"]["active_snapshot_id"] == applied["snapshot"]["snapshotId"]

    # Idempotent: second dry-run finds no actionable diffs.
    # expected_old no longer matches → skipped unless cleared.
    target2 = InstitutionalRepairTarget(
        stock_id="TW:1303",
        date=trade_date,
        market="TWSE",
    )
    again = execute_institutional_repair(
        job_id="fpj_test",
        targets=[target2],
        get_job=get_job,
        get_symbol_row=get_symbol_row,
        load_store_day=load_store_day,
        update_symbol_payload=update_symbol_payload,
        list_snapshot_payloads=list_snapshot_payloads,
        save_snapshot=save_snapshot,
        set_job_snapshot=set_job_snapshot,
        apply=False,
    )
    assert again["actionable"] == 0
    assert again["unchanged"]


def test_repair_refuses_active_lease_and_unexpected_old() -> None:
    job = {
        "job_id": "fpj",
        "status": "running",
        "reserve_expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
    with pytest.raises(InstitutionalRepairError) as exc:
        assert_job_safe_for_repair(job)
    assert exc.value.code == "active_lease"

    payload = {
        "market": "TWSE",
        "fields": {
            "institutional_5d": {
                "status": "ok",
                "value": [
                    {
                        "date": "2026-12-03",
                        "trustNetLots": 9.0,
                        "totalNetLots": 8.0,
                        "foreignNetLots": 0.0,
                        "dealerNetLots": 0.0,
                    }
                ],
            }
        },
    }
    plan = plan_institutional_repairs(
        job_id="fpj",
        targets=[
            InstitutionalRepairTarget(
                stock_id="TW:1303",
                date="2026-12-03",
                market="TWSE",
                expected_old_lots={"trustNetLots": 1.0, "totalNetLots": 2.0},
            )
        ],
        get_symbol_row=lambda job_id, stock_id: {
            "payload": payload,
            "status": "ok",
            "updated_at": "t0",
        },
        load_store_day=lambda market, symbol, d: StoreInstitutionalShares(
            date=d,
            symbol=symbol,
            foreign_net_shares=0,
            investment_trust_net_shares=733900,
            dealer_net_shares=0,
            total_net_shares=8649117,
        ),
    )
    assert plan[0].skipped_reason and plan[0].skipped_reason.startswith(
        "unexpected_old_value"
    )


def test_zero_yield_remains_valid_and_blank_pe_untouched_by_institutional_patch() -> None:
    """Historical P/B/yield omissions are out of scope; blank PE / zero yield preserved."""
    payload = {
        "market": "TWSE",
        "fields": {
            "institutional_5d": {
                "status": "ok",
                "value": [
                    {
                        "date": "2026-11-18",
                        "foreignNetLots": 0.0,
                        "trustNetLots": 1.0,
                        "dealerNetLots": 0.0,
                        "totalNetLots": 1.0,
                    }
                ],
            },
            "official_pe": {"status": "unavailable", "reason": "peStatus=missing"},
            "official_dividend_yield": {"status": "ok", "value": {"yieldPercent": 0.0}},
            "official_pb": {"status": "unavailable", "reason": "historical_gap"},
        },
    }
    store = StoreInstitutionalShares(
        date="2026-11-18",
        symbol="3363",
        foreign_net_shares=0,
        investment_trust_net_shares=1000,
        dealer_net_shares=0,
        total_net_shares=1000,
    )
    patched = patch_payload_institutional_sessions(
        payload,
        symbol="3363",
        date="2026-11-18",
        store_row=store,
        lot_keys=("trustNetLots", "totalNetLots"),
    )
    assert patched["fields"]["official_pe"]["reason"] == "peStatus=missing"
    assert patched["fields"]["official_dividend_yield"]["value"]["yieldPercent"] == 0.0
    assert patched["fields"]["official_pb"]["status"] == "unavailable"
