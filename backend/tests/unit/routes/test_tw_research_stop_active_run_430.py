"""Stop route rejects a research run that is no longer active (#430)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.services.tw_research.research_run import research_run_store

client = TestClient(app)


class _CompletedJobRepo:
    def get_first_pass_job(self, job_id: str, *, user_id: str):
        return {
            "job_id": job_id,
            "user_id": user_id,
            "status": "completed",
            "deletion_state": None,
            "archived_at": None,
            "active_snapshot_id": "fps_done",
        }


def setup_function() -> None:
    research_run_store.clear_for_tests()
    research_run_store._repository = _CompletedJobRepo()


def teardown_function() -> None:
    research_run_store._repository = None
    research_run_store.disable_test_memory()


def test_stop_awaiting_candidate_selection_returns_409_without_cancel(
    monkeypatch,
) -> None:
    research_run_store.begin_phase1("default-user", trading_day="2024-06-27")
    research_run_store.attach_first_pass_job(
        "default-user", first_pass_job_id="fpj_done"
    )
    reconciled = research_run_store.reconcile("default-user")
    assert reconciled is not None
    assert reconciled.phase == "awaiting_analyst_candidate_selection"
    assert reconciled.first_pass_job_id == "fpj_done"

    calls = {"cancel_job": 0}

    def cancel_job(job_id: str, *, user_id: str):
        calls["cancel_job"] += 1
        raise AssertionError(f"cancel_job must not run for {job_id}/{user_id}")

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_job.first_pass_job_service.cancel_job",
        cancel_job,
    )

    response = client.post("/api/tw-research/research-runs/stop")
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "error": "research_run_stop_conflict",
        "reason": "research_stop_requires_active_run",
    }
    assert calls["cancel_job"] == 0
    current = research_run_store.get("default-user")
    assert current is not None
    assert current.phase == "awaiting_analyst_candidate_selection"
    assert current.status != "cancelled"
