"""PostgreSQL atomic First-Pass institutional repair (#362).

Requires disposable DATABASE_URL + ALLOW_DESTRUCTIVE_DB_TESTS (integration conftest).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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


pytestmark = pytest.mark.integration


def _ensure_user(user_id: str) -> None:
    assert SessionLocal is not None
    with SessionLocal() as session:
        if session.get(User, user_id) is None:
            session.add(User(id=user_id, username=user_id, password_hash=None))
            session.commit()


def _seed_job_with_snapshot(*, lease_active: bool = False) -> dict[str, str]:
    assert SessionLocal is not None
    user_id = f"u-repair-{uuid4().hex[:8]}"
    job_id = f"fpj-repair-{uuid4().hex[:8]}"
    snap_id = f"fps-repair-{uuid4().hex[:8]}"
    stock_id = "TW:1303"
    _ensure_user(user_id)
    now = datetime.now(timezone.utc)
    record = {
        "stockId": stock_id,
        "market": "TWSE",
        "exchange": "TWSE",
        "fields": {
            "institutional_5d": {
                "status": "ok",
                "captured_at": "2026-12-03T00:00:00+00:00",
                "value": [
                    {
                        "date": "2026-12-03",
                        "foreignNetLots": 1.0,
                        "trustNetLots": 1.0,
                        "dealerNetLots": 2.0,
                        "totalNetLots": 2.0,
                    }
                ],
            }
        },
    }
    digest = "a" * 64
    with SessionLocal() as session:
        session.add(
            TwResearchFirstPassSnapshot(
                snapshot_id=snap_id,
                user_id=user_id,
                universe_version="uv1",
                first_pass_version="first-pass-v1",
                content_digest=digest,
                payload_json={"records": [record]},
                stock_ids_json=[stock_id],
                created_at=now,
            )
        )
        session.add(
            TwResearchFirstPassJob(
                job_id=job_id,
                user_id=user_id,
                universe_version="uv1",
                universe_digest="b" * 64,
                membership_version=1,
                first_pass_version="first-pass-v1",
                stock_ids_json=[stock_id],
                selector_json={},
                status="completed",
                quality_status="complete_attempted",
                cursor=1,
                reserve_cursor=1,
                reserve_expires_at=(now + timedelta(minutes=10)) if lease_active else None,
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
                stock_id=stock_id,
                status="ok",
                payload_json=record,
                lease_generation=1,
                updated_at=now,
            )
        )
        session.commit()
        symbol = session.execute(
            select(TwResearchFirstPassSymbolResult).where(
                TwResearchFirstPassSymbolResult.job_id == job_id,
                TwResearchFirstPassSymbolResult.stock_id == stock_id,
            )
        ).scalar_one()
        updated_at = symbol.updated_at.isoformat()
    return {
        "user_id": user_id,
        "job_id": job_id,
        "snap_id": snap_id,
        "stock_id": stock_id,
        "updated_at": updated_at,
        "digest": digest,
    }


def test_atomic_repair_refuses_active_lease() -> None:
    seeded = _seed_job_with_snapshot(lease_active=True)
    with pytest.raises(ValueError, match="active_lease"):
        tw_research_repository.apply_first_pass_institutional_repair(
            job_id=seeded["job_id"],
            expected_active_snapshot_id=seeded["snap_id"],
            repair_id="repair_test",
            symbol_updates=[
                {
                    "stock_id": seeded["stock_id"],
                    "status": "ok",
                    "payload": {"patched": True},
                    "expected_updated_at": seeded["updated_at"],
                }
            ],
            new_snapshot_id=f"fps-new-{uuid4().hex[:8]}",
            new_content_digest="c" * 64,
            new_snapshot_payload={"records": []},
            job_note="test",
        )


def test_atomic_repair_updated_at_conflict_and_rollback() -> None:
    seeded = _seed_job_with_snapshot(lease_active=False)
    with pytest.raises(ValueError, match="updated_at_conflict"):
        tw_research_repository.apply_first_pass_institutional_repair(
            job_id=seeded["job_id"],
            expected_active_snapshot_id=seeded["snap_id"],
            repair_id="repair_test",
            symbol_updates=[
                {
                    "stock_id": seeded["stock_id"],
                    "status": "ok",
                    "payload": {"patched": True},
                    "expected_updated_at": "1999-01-01T00:00:00+00:00",
                }
            ],
            new_snapshot_id=f"fps-new-{uuid4().hex[:8]}",
            new_content_digest="c" * 64,
            new_snapshot_payload={"records": [{"x": 1}]},
            job_note="test",
        )
    assert SessionLocal is not None
    with SessionLocal() as session:
        job = session.get(TwResearchFirstPassJob, seeded["job_id"])
        assert job is not None
        assert job.active_snapshot_id == seeded["snap_id"]
        symbol = session.execute(
            select(TwResearchFirstPassSymbolResult).where(
                TwResearchFirstPassSymbolResult.job_id == seeded["job_id"]
            )
        ).scalar_one()
        assert symbol.payload_json.get("patched") is not True


def test_atomic_repair_cas_previous_snapshot_and_success() -> None:
    seeded = _seed_job_with_snapshot(lease_active=False)
    with pytest.raises(ValueError, match="active_snapshot_cas_mismatch"):
        tw_research_repository.apply_first_pass_institutional_repair(
            job_id=seeded["job_id"],
            expected_active_snapshot_id="fps-wrong",
            repair_id="repair_test",
            symbol_updates=[
                {
                    "stock_id": seeded["stock_id"],
                    "status": "ok",
                    "payload": {"patched": True},
                    "expected_updated_at": seeded["updated_at"],
                }
            ],
            new_snapshot_id=f"fps-new-{uuid4().hex[:8]}",
            new_content_digest="c" * 64,
            new_snapshot_payload={"records": []},
            job_note="test",
        )

    new_id = f"fps-new-{uuid4().hex[:8]}"
    new_digest = "d" * 64
    result = tw_research_repository.apply_first_pass_institutional_repair(
        job_id=seeded["job_id"],
        expected_active_snapshot_id=seeded["snap_id"],
        repair_id="repair_ok",
        symbol_updates=[
            {
                "stock_id": seeded["stock_id"],
                "status": "ok",
                "payload": {"stockId": seeded["stock_id"], "repaired": True},
                "expected_updated_at": seeded["updated_at"],
            }
        ],
        new_snapshot_id=new_id,
        new_content_digest=new_digest,
        new_snapshot_payload={
            "records": [{"stockId": seeded["stock_id"]}],
            "supersedes": {"snapshotId": seeded["snap_id"]},
            "notes": ["Not a Notion report list."],
            "budgetStopped": False,
            "releasedUnstarted": [],
            "durationMs": 0,
            "leaseLost": False,
        },
        job_note=f"institutional_evidence_repair:repair_ok:{seeded['snap_id']}->{new_id}",
    )
    assert result["idempotent"] is False
    assert result["snapshot_id"] == new_id
    assert SessionLocal is not None
    with SessionLocal() as session:
        job = session.get(TwResearchFirstPassJob, seeded["job_id"])
        assert job is not None
        assert job.active_snapshot_id == new_id
        assert any("institutional_evidence_repair" in str(n) for n in (job.notes_json or []))
        old = session.get(TwResearchFirstPassSnapshot, seeded["snap_id"])
        assert old is not None  # prior snapshot retained
        new = session.get(TwResearchFirstPassSnapshot, new_id)
        assert new is not None
        assert new.content_digest == new_digest
