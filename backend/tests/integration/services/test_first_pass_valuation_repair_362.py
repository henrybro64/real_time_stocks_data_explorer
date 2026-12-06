"""PostgreSQL atomic First-Pass valuation repair (#362).

Requires disposable DATABASE_URL + ALLOW_DESTRUCTIVE_DB_TESTS (integration conftest).
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.models import (
    TwResearchFirstPassJob,
    TwResearchFirstPassSnapshot,
    TwResearchFirstPassSymbolResult,
    User,
)
from app.db.session import SessionLocal
from app.repositories.tw_research_repository import tw_research_repository
from app.services.tw_research.valuation_evidence_repair import (
    PB_FIELD,
    YIELD_FIELD,
    ValuationEvidenceRef,
    ValuationRepairPlanDocument,
    ValuationRepairTarget,
    execute_valuation_repair,
    recompute_completeness_from_payload,
    sha256_file,
)

pytestmark = pytest.mark.integration


def _ensure_user(user_id: str) -> None:
    assert SessionLocal is not None
    with SessionLocal() as session:
        if session.get(User, user_id) is None:
            session.add(User(id=user_id, username=user_id, password_hash=None))
            session.commit()


def _gap_record(stock_id: str, *, as_of: str, pe: float | None, blank: bool) -> dict[str, Any]:
    pe_field = (
        {
            "field": "official_pe",
            "status": "unavailable",
            "source": "TPEx official daily P/E",
            "source_as_of": as_of,
            "captured_at": "2026-11-19T01:00:00+00:00",
            "reason": "TPEx official daily P/E did not report a usable P/E value (peStatus=missing).",
            "value": None,
        }
        if blank
        else {
            "field": "official_pe",
            "status": "ok",
            "source": "TPEx official daily P/E",
            "source_as_of": as_of,
            "captured_at": "2026-11-19T01:00:00+00:00",
            "value": {"peRatio": pe, "peRatioType": "official_daily"},
        }
    )
    record = {
        "stockId": stock_id,
        "symbol": stock_id.split(":", 1)[-1],
        "market": "TPEx",
        "exchange": "TPEx",
        "nameStatus": "ok",
        "error": None,
        "fields": {
            "official_pe": pe_field,
            PB_FIELD: {
                "field": PB_FIELD,
                "status": "unavailable",
                "source": "key_stats_service",
                "source_as_of": as_of,
                "captured_at": "2026-11-19T01:00:00+00:00",
                "reason": "official_pb_not_present_in_valuation_snapshot",
                "value": None,
            },
            YIELD_FIELD: {
                "field": YIELD_FIELD,
                "status": "unavailable",
                "source": "key_stats_service",
                "source_as_of": as_of,
                "captured_at": "2026-11-19T01:00:00+00:00",
                "reason": "official_yield_not_present_in_valuation_snapshot",
                "value": None,
            },
            "margin": {"status": "ok", "value": {"keep": True}},
        },
    }
    record["completeness"] = recompute_completeness_from_payload(record)
    return record


def _seed_two_symbol_valuation_job() -> dict[str, Any]:
    assert SessionLocal is not None
    user_id = f"u-val-{uuid4().hex[:8]}"
    job_id = f"fpj-val-{uuid4().hex[:8]}"
    snap_id = f"fps-val-{uuid4().hex[:8]}"
    stock_a = "TW:3081"
    stock_b = "TW:3363"
    _ensure_user(user_id)
    now = datetime.now(timezone.utc)
    record_a = _gap_record(stock_a, as_of="2026-11-18", pe=45.12, blank=False)
    record_b = _gap_record(stock_b, as_of="2026-11-18", pe=None, blank=True)
    digest = hashlib.sha256(
        json.dumps([record_a, record_b], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with SessionLocal() as session:
        session.add(
            TwResearchFirstPassSnapshot(
                snapshot_id=snap_id,
                user_id=user_id,
                universe_version="uv1",
                first_pass_version="first-pass-v1",
                content_digest=digest,
                payload_json={"records": [record_a, record_b]},
                stock_ids_json=[stock_a, stock_b],
                created_at=now,
            )
        )
        session.add(
            TwResearchFirstPassJob(
                job_id=job_id,
                user_id=user_id,
                universe_version="uv1",
                universe_digest="f" * 64,
                membership_version=1,
                first_pass_version="first-pass-v1",
                stock_ids_json=[stock_a, stock_b],
                selector_json={},
                status="completed",
                quality_status="complete_attempted",
                cursor=2,
                reserve_cursor=2,
                reserve_expires_at=None,
                lease_generation=1,
                active_snapshot_id=snap_id,
                notes_json=[],
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            TwResearchFirstPassSymbolResult(
                job_id=job_id,
                stock_id=stock_a,
                status="ok",
                payload_json=record_a,
                lease_generation=1,
                updated_at=now,
            )
        )
        session.add(
            TwResearchFirstPassSymbolResult(
                job_id=job_id,
                stock_id=stock_b,
                status="ok",
                payload_json=record_b,
                lease_generation=1,
                updated_at=now,
            )
        )
        session.commit()
    return {
        "user_id": user_id,
        "job_id": job_id,
        "snap_id": snap_id,
        "stock_a": stock_a,
        "stock_b": stock_b,
        "digest": digest,
        "record_a": record_a,
        "record_b": record_b,
    }


def _write_evidence(tmp_path: Path) -> tuple[Path, str]:
    # Combined Nov-18 file with both symbols (incl. blank PE + zero yield).
    payload = {
        "stat": "ok",
        "date": "20261118",
        "tables": [
            {
                "fields": [
                    "股票代號",
                    "公司名稱",
                    "本益比",
                    "每股股利",
                    "股利年度",
                    "殖利率(%)",
                    "股價淨值比",
                    "財報年/季",
                ],
                "data": [
                    ["3081", "A", "45.12", "1", "113", "0.24", "29.01", "113/1"],
                    ["3363", "B", "N/A", "1", "113", "0.00", "6.28", "113/1"],
                ],
            }
        ],
    }
    path = tmp_path / "tpex-2026-11-18.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path, sha256_file(path)


def test_postgres_two_symbol_conflict_rolls_back_valuation_repair(tmp_path: Path) -> None:
    """Conflict on the second symbol must leave the first payload and snapshot untouched."""
    del tmp_path  # evidence not required for direct atomic CAS conflict
    seeded = _seed_two_symbol_valuation_job()
    row_a = tw_research_repository.get_first_pass_symbol(seeded["job_id"], seeded["stock_a"])
    row_b = tw_research_repository.get_first_pass_symbol(seeded["job_id"], seeded["stock_b"])
    assert row_a is not None and row_b is not None
    expected_a = row_a["updated_at"]
    original_a = dict(row_a["payload"])
    patched_a = copy.deepcopy(original_a)
    patched_a["fields"][PB_FIELD] = {
        "field": PB_FIELD,
        "status": "ok",
        "source": "TPEx official daily P/B",
        "source_as_of": "2026-11-18",
        "captured_at": "2026-11-19T01:00:00+00:00",
        "value": {"pbRatio": 29.01, "pbRatioType": "official_daily"},
    }
    new_id = f"fps-val-conflict-{uuid4().hex[:8]}"

    with pytest.raises(ValueError, match="updated_at_conflict"):
        tw_research_repository.apply_first_pass_institutional_repair(
            job_id=seeded["job_id"],
            expected_active_snapshot_id=seeded["snap_id"],
            repair_id="val_repair_conflict",
            symbol_updates=[
                {
                    "stock_id": seeded["stock_a"],
                    "status": "ok",
                    "payload": patched_a,
                    "expected_updated_at": expected_a,
                },
                {
                    "stock_id": seeded["stock_b"],
                    "status": "ok",
                    "payload": {"stockId": seeded["stock_b"], "patched": True},
                    "expected_updated_at": "1999-01-01T00:00:00+00:00",
                },
            ],
            new_snapshot_id=new_id,
            new_content_digest="g" * 64,
            new_snapshot_payload={"records": []},
            job_note="valuation_should_roll_back",
        )

    assert SessionLocal is not None
    with SessionLocal() as session:
        job = session.get(TwResearchFirstPassJob, seeded["job_id"])
        assert job is not None
        assert job.active_snapshot_id == seeded["snap_id"]
        assert session.get(TwResearchFirstPassSnapshot, new_id) is None
        symbol_a = session.execute(
            select(TwResearchFirstPassSymbolResult).where(
                TwResearchFirstPassSymbolResult.job_id == seeded["job_id"],
                TwResearchFirstPassSymbolResult.stock_id == seeded["stock_a"],
            )
        ).scalar_one()
        assert symbol_a.payload_json["fields"][PB_FIELD]["status"] == "unavailable"
        snapshots = (
            session.execute(
                select(TwResearchFirstPassSnapshot).where(
                    TwResearchFirstPassSnapshot.user_id == seeded["user_id"]
                )
            )
            .scalars()
            .all()
        )
        assert len(snapshots) == 1
        assert snapshots[0].snapshot_id == seeded["snap_id"]


def test_postgres_valuation_repair_success_and_symbol_matches_snapshot(
    tmp_path: Path,
) -> None:
    seeded = _seed_two_symbol_valuation_job()
    path, sha = _write_evidence(tmp_path)
    repo = tw_research_repository

    def list_downstream(user_id: str, snapshot_id: str, digest: str) -> dict[str, Any]:
        return repo.list_first_pass_snapshot_dependents(
            user_id=user_id,
            snapshot_id=snapshot_id,
            content_digest=digest,
        )

    dry = execute_valuation_repair(
        job_id=seeded["job_id"],
        targets=[
            ValuationRepairTarget(
                stock_id=seeded["stock_a"],
                evidence_date="2026-11-18",
                evidence_sha256=sha,
            ),
            ValuationRepairTarget(
                stock_id=seeded["stock_b"],
                evidence_date="2026-11-18",
                evidence_sha256=sha,
            ),
        ],
        evidence_refs=[
            ValuationEvidenceRef(path=str(path), sha256=sha, evidence_date="2026-11-18")
        ],
        get_job=lambda jid: repo.get_first_pass_job(jid),
        get_snapshot=lambda sid, uid: repo.get_first_pass_snapshot(sid, user_id=uid),
        get_symbol_row=lambda jid, sid: repo.get_first_pass_symbol(jid, sid),
        list_downstream=list_downstream,
        resolve_evidence_path=lambda p: Path(p),
        apply=False,
    )
    plan = ValuationRepairPlanDocument.from_dict(dry["plan"])
    applied = execute_valuation_repair(
        job_id=seeded["job_id"],
        plan=plan,
        expected_snapshot_id=seeded["snap_id"],
        get_job=lambda jid: repo.get_first_pass_job(jid),
        get_snapshot=lambda sid, uid: repo.get_first_pass_snapshot(sid, user_id=uid),
        get_symbol_row=lambda jid, sid: repo.get_first_pass_symbol(jid, sid),
        list_downstream=list_downstream,
        resolve_evidence_path=lambda p: Path(p),
        apply_atomic=repo.apply_first_pass_institutional_repair,
        apply=True,
    )
    assert applied["applied"] is True
    new_id = applied["snapshotId"]
    assert SessionLocal is not None
    with SessionLocal() as session:
        job = session.get(TwResearchFirstPassJob, seeded["job_id"])
        assert job is not None
        assert job.active_snapshot_id == new_id
        assert any("valuation_evidence_repair" in str(n) for n in (job.notes_json or []))
        old = session.get(TwResearchFirstPassSnapshot, seeded["snap_id"])
        assert old is not None
        new = session.get(TwResearchFirstPassSnapshot, new_id)
        assert new is not None
        assert new.content_digest == applied["newContentDigest"]
        records = {r["stockId"]: r for r in new.payload_json["records"]}
        for stock_id, expected_pb, expected_yld in (
            (seeded["stock_a"], 29.01, 0.24),
            (seeded["stock_b"], 6.28, 0.0),
        ):
            symbol = session.execute(
                select(TwResearchFirstPassSymbolResult).where(
                    TwResearchFirstPassSymbolResult.job_id == seeded["job_id"],
                    TwResearchFirstPassSymbolResult.stock_id == stock_id,
                )
            ).scalar_one()
            assert symbol.status == "ok"
            assert symbol.payload_json == records[stock_id]
            assert symbol.payload_json["fields"][PB_FIELD]["value"]["pbRatio"] == pytest.approx(
                expected_pb
            )
            assert symbol.payload_json["fields"][YIELD_FIELD]["value"][
                "dividendYieldPercent"
            ] == pytest.approx(expected_yld)
            # Blank PE preserved on TW:3363
            if stock_id == seeded["stock_b"]:
                assert symbol.payload_json["fields"]["official_pe"]["status"] == "unavailable"
