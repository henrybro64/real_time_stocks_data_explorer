"""Reconcile must keep an approved candidate gate for the same snapshot (#411)."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_effective_user_id
from app.main import app
from app.repositories.tw_research_repository import tw_research_repository
from app.services.tw_research.research_run import ResearchRun, ResearchRunStore

USER = "u411"
SNAPSHOT = "fp_same"


class _DurableRepo:
    """Stores the run as a payload so responses and stored rows can diverge."""

    def __init__(self, run: ResearchRun) -> None:
        self.row: dict[str, Any] = run.as_persist_payload()
        self.upserts = 0

    def is_available(self) -> bool:
        return True

    def get_research_run(self, user_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self.row) if user_id == USER else None

    def upsert_research_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.upserts += 1
        self.row = {**copy.deepcopy(payload), "revision": int(payload["revision"]) + 1}
        return copy.deepcopy(self.row)


@pytest.fixture
def job(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {
        "status": "completed",
        "active_snapshot_id": SNAPSHOT,
        "universe_size": 10,
        "processed_count": 10,
    }
    monkeypatch.setattr(tw_research_repository, "is_available", lambda: False)
    monkeypatch.setattr(
        tw_research_repository,
        "get_first_pass_job",
        lambda job_id, user_id=None: dict(state),
    )
    monkeypatch.setattr(
        tw_research_repository, "count_first_pass_symbols", lambda job_id: None
    )
    return state


def _gated_run(**overrides: Any) -> ResearchRun:
    run = ResearchRun(
        research_run_id="rr_411",
        user_id=USER,
        phase="awaiting_analyst_candidate_selection",
        status="gated",
        first_pass_job_id="fpj_411",
        first_pass_snapshot_id=SNAPSHOT,
        candidate_set_id="cs_411",
        candidate_set_version=5,
        gates={"candidateSelection": "approved"},
        dimensions={
            "firstPassProgress": {
                "status": "completed",
                "processed": 10,
                "total": 10,
                "okCount": 0,
                "partialCount": 0,
                "failedCount": 0,
                "nextRetryAt": None,
                "lastError": None,
                "lastErrorClass": None,
                "updatedAt": None,
            },
            "fundamentals": "complete_or_partial",
        },
        revision=3,
    )
    for key, value in overrides.items():
        setattr(run, key, value)
    return run


def test_approved_gate_kept_on_repeated_reconcile_same_snapshot(job) -> None:
    repo = _DurableRepo(_gated_run())
    store = ResearchRunStore(repository=repo)

    for _ in range(3):
        run = store.reconcile(USER)
        assert run is not None
        assert run.gates["candidateSelection"] == "approved"
        assert run.candidate_set_id == "cs_411"
        assert run.candidate_set_version == 5
    assert repo.row["gates"]["candidateSelection"] == "approved"


def test_approved_gate_survives_persisting_progress_change(job) -> None:
    repo = _DurableRepo(_gated_run())
    store = ResearchRunStore(repository=repo)

    job["processed_count"] = 9
    job["updated_at"] = "2026-12-25T08:00:00+00:00"
    run = store.reconcile(USER)

    assert repo.upserts == 1
    assert run is not None
    assert run.gates["candidateSelection"] == "approved"
    assert repo.row["gates"]["candidateSelection"] == "approved"
    assert repo.row["candidate_set_id"] == "cs_411"
    assert repo.row["candidate_set_version"] == 5

    again = store.reconcile(USER)
    assert again is not None
    assert again.gates["candidateSelection"] == "approved"
    assert repo.row["gates"]["candidateSelection"] == "approved"


def test_superseded_snapshot_clears_approval_with_note(job) -> None:
    repo = _DurableRepo(_gated_run())
    store = ResearchRunStore(repository=repo)

    job["active_snapshot_id"] = "fp_new"
    run = store.reconcile(USER)

    assert run is not None
    assert run.first_pass_snapshot_id == "fp_new"
    assert run.gates["candidateSelection"] == "awaiting_analyst"
    assert run.candidate_set_id is None
    assert run.candidate_set_version is None
    assert any(
        note.startswith("candidate_selection_cleared_snapshot_superseded:cs_411 v5")
        for note in run.notes
    )
    assert "first_pass_snapshot_superseded:fp_same->fp_new" in run.notes
    assert repo.row["gates"]["candidateSelection"] == "awaiting_analyst"
    assert repo.row["candidate_set_id"] is None
    assert repo.row["candidate_set_version"] is None


def test_no_decision_becomes_awaiting_analyst_and_is_persisted(job) -> None:
    repo = _DurableRepo(
        _gated_run(
            phase="phase1_first_pass",
            status="running",
            first_pass_snapshot_id=None,
            candidate_set_id=None,
            candidate_set_version=None,
            gates={"candidateSelection": "pending"},
        )
    )
    store = ResearchRunStore(repository=repo)

    run = store.reconcile(USER)

    assert run is not None
    assert run.phase == "awaiting_analyst_candidate_selection"
    assert run.gates["candidateSelection"] == "awaiting_analyst"
    assert repo.row["gates"]["candidateSelection"] == "awaiting_analyst"


def test_gate_only_change_is_persisted(job) -> None:
    """A stored ``pending`` gate on an already-gated run must be written back."""
    repo = _DurableRepo(
        _gated_run(
            candidate_set_id=None,
            candidate_set_version=None,
            gates={"candidateSelection": "pending"},
        )
    )
    store = ResearchRunStore(repository=repo)

    run = store.reconcile(USER)

    assert repo.upserts == 1
    assert run is not None
    assert run.gates["candidateSelection"] == "awaiting_analyst"
    assert repo.row["gates"]["candidateSelection"] == "awaiting_analyst"


def test_get_current_returns_approved_for_same_snapshot(job, monkeypatch) -> None:
    repo = _DurableRepo(_gated_run())
    store = ResearchRunStore(repository=repo)
    monkeypatch.setattr("app.api.routes.tw_research.research_run_store", store)
    app.dependency_overrides[get_effective_user_id] = lambda: USER
    try:
        client = TestClient(app)
        for _ in range(2):
            response = client.get("/api/tw-research/research-runs/current")
            assert response.status_code == 200
            body = response.json()["researchRun"]
            assert body["gates"]["candidateSelection"] == "approved"
            assert body["candidateSetId"] == "cs_411"
            assert body["candidateSetVersion"] == 5
    finally:
        app.dependency_overrides.pop(get_effective_user_id, None)
    assert repo.row["gates"]["candidateSelection"] == "approved"
