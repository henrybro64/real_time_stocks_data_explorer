"""Acceptance coverage for UI-only research execution (#430)."""

from __future__ import annotations

import threading
import time

import pytest

from app.services.tw_research.drain_pacing import (
    SYSTEMIC_FAILURE_PAUSE_AFTER,
    should_start_followup_batch,
)
from app.services.tw_research.first_pass_drain import drain_authorized_first_pass
from app.services.tw_research.first_pass_job import FirstPassJobError
from app.services.tw_research.research_run import research_run_store
from tests.unit.services.tw_research.test_phase2_drain_361 import (
    _approved_phase2_run,
    _enable,
    _fake_scan,
    _Rec,
)


def setup_function() -> None:
    research_run_store.clear_for_tests()
    research_run_store.set_first_pass_job_lookup_for_tests(
        lambda job_id, user_id="owner": {
            "job_id": job_id,
            "user_id": user_id,
            "status": "running",
            "deletion_state": None,
            "archived_at": None,
            "active_snapshot_id": None,
        }
    )


def teardown_function() -> None:
    research_run_store._repository = None
    research_run_store.disable_test_memory()


def _enable_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    for mod in (
        "app.services.tw_research.research_run.settings",
        "app.services.tw_research.first_pass_drain.settings",
    ):
        monkeypatch.setattr(f"{mod}.tw_research_first_pass_drain_enabled", True)
        monkeypatch.setattr(f"{mod}.tw_research_first_pass_drain_user_id", "owner")
        monkeypatch.setattr(
            f"{mod}.tw_research_first_pass_drain_token", "unit-test-drain-token"
        )


def test_followup_batch_stops_before_job_wall_clock() -> None:
    assert should_start_followup_batch(
        batches_started=0, elapsed_seconds=0, batch_budget_seconds=60
    )
    assert should_start_followup_batch(
        batches_started=1, elapsed_seconds=30, batch_budget_seconds=60
    )
    assert not should_start_followup_batch(
        batches_started=1, elapsed_seconds=31, batch_budget_seconds=60
    )


def test_idle_tick_does_no_upstream_work(monkeypatch) -> None:
    _enable_drain(monkeypatch)
    calls = {"batch": 0, "scan": 0}

    def boom_batch(*_args, **_kwargs):
        calls["batch"] += 1
        raise AssertionError("idle tick must not run a first-pass batch")

    def boom_scan(*_args, **_kwargs):
        calls["scan"] += 1
        raise AssertionError("idle tick must not run a technical batch")

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        boom_batch,
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.run_batch",
        boom_scan,
    )
    missing = drain_authorized_first_pass(user_id="owner", enabled=True, dry_run=False)
    assert missing.outcome == "skipped_no_research_run"
    assert calls == {"batch": 0, "scan": 0}

    research_run_store.begin_phase1("owner", trading_day="2024-06-27")
    research_run_store.attach_first_pass_job("owner", first_pass_job_id="fpj_idle")
    research_run_store.set_first_pass_drain_enabled("owner", enabled=False)
    paused = drain_authorized_first_pass(user_id="owner", enabled=True, dry_run=False)
    assert paused.outcome in {"skipped_not_authorized", "skipped_phase2_paused"}
    assert calls == {"batch": 0, "scan": 0}


def test_active_phase1_run_drains_to_candidate_gate(monkeypatch) -> None:
    _enable_drain(monkeypatch)
    research_run_store.begin_phase1("owner", trading_day="2024-06-27")
    research_run_store.attach_first_pass_job("owner", first_pass_job_id="fpj_p1")
    processed = {"n": 0}

    def fake_run_batch(job_id, *, user_id, batch_size=5, **_kwargs):
        take = min(int(batch_size), 15 - processed["n"])
        processed["n"] += take
        done = processed["n"] >= 15
        return {
            "job": {
                "status": "completed" if done else "running",
                "job_id": job_id,
                "active_snapshot_id": "fps_1" if done else None,
                "cursor": processed["n"],
                "reserve_cursor": processed["n"],
            },
            "batchIds": [f"TW:{2300 + i}" for i in range(take)],
            "processed": take,
            "leaseHeld": False,
            "alreadyComplete": False,
            "waitingForRetry": False,
        }

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        fake_run_batch,
    )
    monkeypatch.setattr(
        research_run_store,
        "_load_first_pass_job",
        lambda _user, _job: {
            "status": "completed" if processed["n"] >= 15 else "running",
            "active_snapshot_id": "fps_1" if processed["n"] >= 15 else None,
        },
    )

    outcomes = []
    for _ in range(8):
        result = drain_authorized_first_pass(
            user_id="owner",
            enabled=True,
            max_batches=3,
            batch_size=5,
        )
        outcomes.append(result.outcome)
        if result.phase == "awaiting_analyst_candidate_selection":
            break
    run = research_run_store.get("owner")
    assert run is not None
    assert run.phase == "awaiting_analyst_candidate_selection"
    assert processed["n"] == 15
    assert "job_completed" in outcomes or outcomes[-1] == "past_phase1_gate"


def test_approved_candidates_drain_phase2_to_results(monkeypatch) -> None:
    _enable(monkeypatch)
    _approved_phase2_run()
    state = {"cursor": 0, "remaining": 6, "status": "queued"}
    ids = tuple(f"TW:{2330 + i}" for i in range(6))

    def current_scan(scan_id: str):
        records = {stock_id: _Rec() for stock_id in ids[: state["cursor"]]}
        return _fake_scan(
            scan_id=scan_id,
            user_id="owner",
            status=state["status"],
            cursor=state["cursor"],
            remaining=state["remaining"],
            stock_ids=ids,
            records=records,
        )

    def fake_run_batch(scan_id, *, batch_size=5, **_kwargs):
        take = min(int(batch_size), state["remaining"])
        state["cursor"] += take
        state["remaining"] -= take
        state["status"] = "completed_processing" if state["remaining"] <= 0 else "running"
        return current_scan(scan_id)

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.get_scan",
        lambda scan_id: current_scan(scan_id),
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.run_batch",
        fake_run_batch,
    )
    monkeypatch.setattr(
        research_run_store,
        "reconcile",
        lambda user_id: research_run_store.get(user_id),
    )

    last = None
    for _ in range(6):
        last = drain_authorized_first_pass(
            user_id="owner",
            enabled=True,
            max_batches=3,
            batch_size=2,
        )
        if last.already_complete or last.outcome in {
            "phase2_ran_and_completed",
            "phase2_already_complete",
        }:
            break
    assert last is not None
    assert state["remaining"] == 0
    assert last.already_complete or last.outcome in {
        "phase2_ran_and_completed",
        "phase2_already_complete",
    }


def test_concurrent_ticks_do_not_overlap(monkeypatch) -> None:
    _enable_drain(monkeypatch)
    research_run_store.begin_phase1("owner", trading_day="2024-06-27")
    research_run_store.attach_first_pass_job("owner", first_pass_job_id="fpj_conc")
    guard = threading.Lock()
    active = {"n": 0, "max": 0}

    def fake_run_batch(job_id, *, user_id, batch_size=5, **_kwargs):
        with guard:
            if active["n"]:
                return {
                    "job": {"status": "running", "job_id": job_id},
                    "batchIds": [],
                    "processed": 0,
                    "leaseHeld": True,
                    "alreadyComplete": False,
                    "waitingForRetry": False,
                }
            active["n"] = 1
            active["max"] = max(active["max"], active["n"])
        time.sleep(0.15)
        with guard:
            active["n"] = 0
        return {
            "job": {"status": "running", "job_id": job_id, "cursor": 5},
            "batchIds": ["TW:2330"],
            "processed": 1,
            "leaseHeld": False,
            "alreadyComplete": False,
            "waitingForRetry": False,
        }

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        fake_run_batch,
    )
    results: list = []

    def tick() -> None:
        results.append(
            drain_authorized_first_pass(
                user_id="owner", enabled=True, max_batches=1, batch_size=5
            )
        )

    threads = [threading.Thread(target=tick) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert active["max"] == 1
    outcomes = {item.outcome for item in results}
    assert "lease_held" in outcomes
    assert any(item.symbols_processed > 0 for item in results)


def test_repeated_systemic_failures_auto_pause(monkeypatch) -> None:
    _enable_drain(monkeypatch)
    research_run_store.begin_phase1("owner", trading_day="2024-06-27")
    research_run_store.attach_first_pass_job("owner", first_pass_job_id="fpj_fail")

    def boom(*_args, **_kwargs):
        raise FirstPassJobError("provider exploded", operation="run_batch")

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        boom,
    )
    last = None
    for _ in range(SYSTEMIC_FAILURE_PAUSE_AFTER):
        last = drain_authorized_first_pass(user_id="owner", enabled=True, max_batches=1)
        assert last.outcome == "failed_batch"
    run = research_run_store.get("owner")
    assert run is not None
    assert run.schedule_enabled is False
    meta = dict((run.dimensions or {}).get("firstPassDrain") or {})
    assert meta.get("autoPaused") is True
    assert last is not None
    assert "auto_paused_repeated_failures" in last.notes
    idle = drain_authorized_first_pass(user_id="owner", enabled=True, max_batches=1)
    assert idle.outcome in {"skipped_not_authorized", "skipped_phase2_paused"}
    rearmed = research_run_store.maybe_rearm_first_pass_drain_on_start("owner")
    meta = dict((rearmed.dimensions or {}).get("firstPassDrain") or {})
    assert rearmed.schedule_enabled is True
    assert meta.get("autoPaused") is False
    assert int(meta.get("consecutiveSystemicFailures") or 0) == 0


def test_job_wall_clock_stops_extra_phase1_batches(monkeypatch) -> None:
    _enable_drain(monkeypatch)
    research_run_store.begin_phase1("owner", trading_day="2024-06-27")
    research_run_store.attach_first_pass_job("owner", first_pass_job_id="fpj_clock")
    clock = {"t": 0.0}

    monkeypatch.setattr(
        "app.services.tw_research.drain_pacing.monotonic_now",
        lambda: clock["t"],
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.monotonic_now",
        lambda: clock["t"],
    )

    def fake_run_batch(job_id, *, user_id, batch_size=5, **_kwargs):
        clock["t"] += 70
        return {
            "job": {"status": "running", "job_id": job_id, "cursor": 5},
            "batchIds": ["TW:2330"],
            "processed": 5,
            "leaseHeld": False,
            "alreadyComplete": False,
            "waitingForRetry": False,
        }

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.first_pass_job_service.run_batch",
        fake_run_batch,
    )
    result = drain_authorized_first_pass(
        user_id="owner", enabled=True, max_batches=3, batch_size=5, time_budget_seconds=60
    )
    assert result.batches_run == 1
    assert result.outcome == "job_time_budget_reached"


def test_phase2_budget_cap_blocks_further_batches(monkeypatch) -> None:
    from datetime import datetime

    from app.services.tw_research.constants import PHASE2_MAX_BUDGET_WINDOWS_PER_DAY
    from tests.unit.services.tw_research.test_phase2_drain_361 import TAIPEI

    _enable(monkeypatch)
    _approved_phase2_run()
    day = "2024-06-27"
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain._phase2_now",
        lambda: datetime(2024, 6, 27, 12, 0, tzinfo=TAIPEI),
    )
    research_run_store.ensure_phase2_window_baseline(
        "owner",
        calendar_day=day,
        budget_windows_opened=0,
    )
    resumes = {"n": 0}
    batches = {"n": 0}
    state = _fake_scan(
        scan_id="scan_owned",
        user_id="owner",
        status="budget_exhausted",
        cursor=2,
        remaining=4,
        budget_windows_opened=PHASE2_MAX_BUDGET_WINDOWS_PER_DAY,
        records={"TW:2330": _Rec(rejection_reason="history_budget_exhausted")},
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.get_scan",
        lambda scan_id: state,
    )

    def resume(*_args, **_kwargs):
        resumes["n"] += 1
        return state

    def batch(*_args, **_kwargs):
        batches["n"] += 1
        return state

    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.resume_budget_window",
        resume,
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.run_batch",
        batch,
    )
    result = drain_authorized_first_pass(
        user_id="owner", enabled=True, max_batches=3, batch_size=2
    )
    assert result.outcome == "phase2_budget_cap_reached"
    assert resumes["n"] == 0
    assert batches["n"] == 0


def test_phase2_stop_cancels_attached_scan(monkeypatch) -> None:
    _enable(monkeypatch)
    _approved_phase2_run()
    scan = {
        "scan_id": "scan_owned",
        "user_id": "owner",
        "status": "running",
    }

    class _Repo:
        def get_scan(self, scan_id: str):
            return dict(scan) if scan_id == "scan_owned" else None

    research_run_store._repository = _Repo()

    def cancel_scan(scan_id: str, *, user_id: str):
        assert scan_id == "scan_owned"
        assert user_id == "owner"
        scan["status"] = "cancelled"
        return scan

    monkeypatch.setattr(
        "app.services.tw_research.scan.tw_research_scan_service.cancel_scan",
        cancel_scan,
    )
    monkeypatch.setattr(
        "app.services.tw_research.first_pass_drain.tw_research_scan_service.get_scan",
        lambda scan_id: _fake_scan(
            scan_id=scan_id,
            user_id="owner",
            status=str(scan["status"]),
            cursor=1,
            remaining=3,
        ),
    )
    stopped = research_run_store.stop_active_research("owner")
    assert scan["status"] == "cancelled"
    assert stopped.status == "cancelled"
    reconciled = research_run_store.reconcile("owner")
    assert reconciled is not None
    assert reconciled.status == "cancelled"
    phase2 = dict((reconciled.dimensions or {}).get("phase2Drain") or {})
    assert phase2.get("enabled") is False
    drained = drain_authorized_first_pass(user_id="owner", enabled=True, max_batches=1)
    assert drained.outcome in {
        "skipped_run_status",
        "skipped_phase2_paused",
        "skipped_past_phase1_gate",
    }
