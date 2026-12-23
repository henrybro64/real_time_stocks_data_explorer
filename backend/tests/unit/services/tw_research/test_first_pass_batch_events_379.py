"""Append-only drain tick history written by the First-Pass drain (#379)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services.tw_research.first_pass_drain import drain_authorized_first_pass
from app.services.tw_research.research_run import research_run_store
from tests.unit.services.tw_research.pipeline_fixtures_379 import add_job, install_repos


def setup_function() -> None:
    research_run_store.clear_for_tests()
    research_run_store.set_first_pass_job_lookup_for_tests(
        lambda job_id, user_id="owner": {
            "job_id": job_id,
            "user_id": user_id,
            "status": "pending",
            "deletion_state": None,
            "archived_at": None,
        }
    )


def teardown_function() -> None:
    research_run_store.disable_test_memory()


def _enable_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (
        ("tw_research_first_pass_drain_enabled", True),
        ("tw_research_first_pass_drain_user_id", "owner"),
        ("tw_research_first_pass_drain_token", "unit-test-drain-token"),
    ):
        monkeypatch.setattr(f"app.services.tw_research.research_run.settings.{name}", value)


def _batch(job_id: str, *, ids: list[str], counts: dict[str, int], generation: int,
           cursor: int, status: str = "running", providers: dict | None = None,
           budget_stopped: bool = False, released: int = 0) -> dict:
    result = {
        "job": {
            "status": status,
            "job_id": job_id,
            "cursor": cursor,
            "reserve_cursor": cursor,
            "lease_generation": generation,
        },
        "batchIds": ids,
        "processed": sum(counts.values()),
        "leaseHeld": False,
        "alreadyComplete": False,
        "waitingForRetry": False,
        "budgetStopped": budget_stopped,
        "releasedUnstarted": released,
        "durationMs": 1000,
        "batchCounts": counts,
    }
    if providers is not None:
        result["providerBatchSummary"] = {"outcome": "ok", "providers": providers}
    return result


def _arm(monkeypatch, tmp_path, job_id: str):
    factory, _repo, pipeline_repo = install_repos(monkeypatch, tmp_path)
    add_job(factory, job_id=job_id, user_id="owner", stock_ids=["TW:2330", "TW:2317", "TW:2454"])
    _enable_drain(monkeypatch)
    research_run_store.begin_phase1("owner", trading_day="2026-12-19")
    research_run_store.attach_first_pass_job("owner", first_pass_job_id=job_id)
    return pipeline_repo


def test_one_event_per_tick_with_counts_generation_and_trigger(monkeypatch, tmp_path) -> None:
    pipeline_repo = _arm(monkeypatch, tmp_path, "fpj_ev")
    batches = iter(
        [
            _batch(
                "fpj_ev",
                ids=["TW:2330", "TW:2317"],
                counts={"ok": 1, "partial": 1, "failed": 0},
                generation=4,
                cursor=2,
                providers={"twse": {"requests": 4, "timeouts": 1, "rate_limited": 2}},
            ),
            _batch(
                "fpj_ev",
                ids=["TW:2454"],
                counts={"ok": 0, "partial": 0, "failed": 1},
                generation=5,
                cursor=3,
                providers={"twse": {"requests": 2, "timeouts": 0, "rate_limited": 1}},
                budget_stopped=True,
                released=1,
            ),
        ]
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        lambda job_id, **_kwargs: next(batches),
    )

    result = drain_authorized_first_pass(
        user_id="owner", enabled=True, max_batches=2, batch_size=5, trigger="cronjob_token"
    )

    assert result.outcome == "max_batches_reached"
    events = pipeline_repo.list_batch_events("fpj_ev")
    assert len(events) == 1
    event = events[0]
    assert event["trigger"] == "cronjob_token"
    assert event["outcome"] == "max_batches_reached"
    assert event["researchRunId"] == result.research_run_id
    assert event["leaseGeneration"] == 5
    assert event["batchCount"] == 2
    assert event["batchIds"] == ["TW:2330", "TW:2317", "TW:2454"]
    assert event["counts"] == {"ok": 1, "partial": 1, "failed": 1}
    assert event["budgetStopped"] is True
    assert event["releasedUnstarted"] == 1
    assert event["cursorAfter"] == 3
    assert event["reserveCursorAfter"] == 3
    assert event["providerDiagnostics"] == {
        "twse": {"requests": 6, "timeouts": 1, "rate_limited": 3}
    }
    assert event["durationMs"] >= 0
    assert event["startedAt"] <= event["finishedAt"]
    # Response shape is unchanged: the tick row is not part of the drain response.
    assert set(result.as_dict()) >= {"batches", "outcome"}
    assert "providerDiagnostics" not in result.as_dict()

    # A second tick appends a second row, newest first.
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        lambda job_id, **_kwargs: {
            "job": {"status": "running", "job_id": job_id},
            "batchIds": [],
            "processed": 0,
            "leaseHeld": True,
        },
    )
    second = drain_authorized_first_pass(user_id="owner", enabled=True, max_batches=1)
    assert second.outcome == "lease_held"
    events = pipeline_repo.list_batch_events("fpj_ev")
    assert [item["outcome"] for item in events] == ["lease_held", "max_batches_reached"]
    assert events[0]["trigger"] == "unspecified"
    # No batch reported provider counters → NULL, never invented zeros.
    assert events[0]["providerDiagnostics"] is None


def test_history_write_failure_does_not_fail_the_drain(monkeypatch, tmp_path, caplog) -> None:
    pipeline_repo = _arm(monkeypatch, tmp_path, "fpj_fail")
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        lambda job_id, **_kwargs: _batch(
            job_id, ids=["TW:2330"], counts={"ok": 1, "partial": 0, "failed": 0},
            generation=2, cursor=1,
        ),
    )

    def boom(_event, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(pipeline_repo, "record_batch_event", boom)
    with caplog.at_level(logging.WARNING, logger="app.services.tw_research.first_pass_drain"):
        result = drain_authorized_first_pass(
            user_id="owner", enabled=True, max_batches=1, trigger="cronjob_token"
        )

    assert result.outcome == "max_batches_reached"
    assert result.batches_run == 1
    assert result.symbols_processed == 1
    warnings = [
        record for record in caplog.records
        if getattr(record, "event", None) == "first_pass.batch_event.write_failed"
    ]
    assert len(warnings) == 1
    assert warnings[0].job_id == "fpj_fail"
    assert warnings[0].error_type == "RuntimeError"
    assert "db down" not in warnings[0].getMessage()


def test_retention_keeps_newest_rows_per_job(monkeypatch, tmp_path) -> None:
    factory, _repo, pipeline_repo = install_repos(monkeypatch, tmp_path)
    add_job(factory, job_id="fpj_keep", stock_ids=["TW:2330"])
    add_job(factory, job_id="fpj_other", stock_ids=["TW:2330"])
    now = datetime(2026, 12, 22, 1, 0, tzinfo=UTC)

    def row(job_id: str, outcome: str) -> dict:
        return {
            "job_id": job_id, "trigger": "cronjob_token", "started_at": now,
            "finished_at": now, "outcome": outcome, "batch_count": 0, "batch_ids": [],
            "ok_count": 0, "partial_count": 0, "failed_count": 0, "budget_stopped": False,
            "released_unstarted": 0, "duration_ms": 0,
        }

    pipeline_repo.record_batch_event(row("fpj_other", "other"), keep=3)
    for index in range(6):
        pipeline_repo.record_batch_event(row("fpj_keep", f"tick_{index}"), keep=3)

    kept = pipeline_repo.list_batch_events("fpj_keep", limit=200)
    assert [item["outcome"] for item in kept] == ["tick_5", "tick_4", "tick_3"]
    # Pruning is per job.
    assert len(pipeline_repo.list_batch_events("fpj_other")) == 1


def test_default_retention_is_500(monkeypatch, tmp_path) -> None:
    from app.repositories.tw_research_pipeline_repository import BATCH_EVENT_RETENTION_PER_JOB

    assert BATCH_EVENT_RETENTION_PER_JOB == 500
    factory, _repo, pipeline_repo = install_repos(monkeypatch, tmp_path)
    add_job(factory, job_id="fpj_500", stock_ids=["TW:2330"])
    now = datetime(2026, 12, 22, 1, 0, tzinfo=UTC)
    for index in range(503):
        pipeline_repo.record_batch_event(
            {
                "job_id": "fpj_500", "trigger": "cronjob_token", "started_at": now,
                "finished_at": now, "outcome": f"t{index}", "batch_ids": [],
                "budget_stopped": False,
            }
        )
    with factory() as session:
        from sqlalchemy import func, select

        from app.db.models import TwResearchFirstPassBatchEvent

        total = session.execute(select(func.count(TwResearchFirstPassBatchEvent.id))).scalar_one()
    assert total == 500
    newest = pipeline_repo.list_batch_events("fpj_500", limit=1)
    assert newest[0]["outcome"] == "t502"


def test_unknown_trigger_is_recorded_as_unspecified() -> None:
    from app.services.tw_research.first_pass_drain import (
        FirstPassDrainResult,
        build_batch_event_row,
    )

    now = datetime(2026, 12, 22, 1, 0, tzinfo=UTC)
    row = build_batch_event_row(
        result=FirstPassDrainResult(outcome="paused", user_id="owner", job_id="fpj"),
        trigger="something-else",
        started_at=now,
        finished_at=now,
        provider_totals=None,
    )
    assert row["trigger"] == "unspecified"
    assert row["batch_count"] == 0
    assert row["lease_generation"] is None
    assert row["cursor_after"] is None


def test_drain_route_records_cronjob_token_trigger(monkeypatch) -> None:
    from app.services.tw_research.first_pass_drain import FirstPassDrainResult

    monkeypatch.setattr(settings, "tw_research_first_pass_drain_token", "real-drain-token-abc123")
    monkeypatch.setattr(settings, "tw_research_first_pass_drain_user_id", "owner-1")
    monkeypatch.setattr(settings, "tw_research_first_pass_drain_enabled", True)
    captured: dict = {}

    def fake_drain(**kwargs):
        captured.update(kwargs)
        return FirstPassDrainResult(outcome="dry_run_ready", user_id="owner-1", dry_run=True)

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.drain_authorized_first_pass", fake_drain
    )
    response = TestClient(app).post(
        "/api/tw-research/first-pass/drain",
        json={"dryRun": True},
        headers={"X-Tw-Research-First-Pass-Drain-Token": "real-drain-token-abc123"},
    )
    assert response.status_code == 200
    assert captured["trigger"] == "cronjob_token"


def test_raising_drain_loop_records_one_error_event_and_propagates(monkeypatch, tmp_path) -> None:
    pipeline_repo = _arm(monkeypatch, tmp_path, "fpj_err")
    calls = {"n": 0}

    def _run_batch(job_id: str, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return _batch(
                job_id,
                ids=["TW:2330"],
                counts={"ok": 1, "partial": 0, "failed": 0},
                generation=2,
                cursor=1,
                providers={"twse": {"requests": 3, "timeouts": 0, "rate_limited": 0}},
            )
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        _run_batch,
    )

    with pytest.raises(RuntimeError, match="boom"):
        drain_authorized_first_pass(
            user_id="owner", enabled=True, max_batches=2, batch_size=5, trigger="cronjob_token"
        )

    events = pipeline_repo.list_batch_events("fpj_err")
    assert len(events) == 1
    event = events[0]
    assert event["outcome"] == "error:RuntimeError"
    assert event["trigger"] == "cronjob_token"
    assert event["batchCount"] == 0
    assert event["batchIds"] == []
    assert event["providerDiagnostics"] == {
        "twse": {"requests": 3, "timeouts": 0, "rate_limited": 0}
    }
    assert event["startedAt"] <= event["finishedAt"]

    # Recording failure on the error path must never mask the original exception.
    monkeypatch.setattr(
        pipeline_repo,
        "record_batch_event",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("db down")),
    )
    calls["n"] = 1
    with pytest.raises(RuntimeError, match="boom"):
        drain_authorized_first_pass(
            user_id="owner", enabled=True, max_batches=1, batch_size=5, trigger="cronjob_token"
        )
