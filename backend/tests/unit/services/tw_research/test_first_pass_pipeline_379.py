"""Run-level First-Pass pipeline + tick history read APIs (#379)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db.models import (
    TaiwanInstitutionalDaily,
    TaiwanInstitutionalDailyRevision,
    TwFundamentalRawFetch,
    TwMonthlyRevenueObservation,
)
from app.main import app
from app.services.tw_research.first_pass_pipeline import build_source_datasets_stage
from app.services.tw_research.research_run import research_run_store
from tests.unit.services.tw_research.pipeline_fixtures_379 import (
    add_job,
    add_snapshot,
    add_symbol,
    field,
    install_repos,
    symbol_payload,
)

client = TestClient(app)
UNIVERSE_73 = [f"TW:{1000 + index}" for index in range(73)]


def setup_function() -> None:
    research_run_store.clear_for_tests()
    research_run_store.set_first_pass_job_lookup_for_tests(
        lambda job_id, user_id="default-user": {
            "job_id": job_id,
            "user_id": user_id,
            "status": "pending",
            "deletion_state": None,
            "archived_at": None,
        }
    )


def teardown_function() -> None:
    research_run_store.disable_test_memory()


@pytest.fixture(autouse=True)
def _no_holidays(monkeypatch):
    monkeypatch.setattr("app.services.market_clock._tw_market_holidays", lambda year: frozenset())


def _drain_settings(monkeypatch, *, enabled: bool) -> None:
    for name, value in (
        ("tw_research_first_pass_drain_enabled", enabled),
        ("tw_research_first_pass_drain_user_id", "default-user"),
        ("tw_research_first_pass_drain_token", "unit-test-drain-token"),
    ):
        monkeypatch.setattr(f"app.services.tw_research.research_run.settings.{name}", value)


def _run_for(job_id: str, **overrides) -> None:
    research_run_store.begin_phase1("default-user", trading_day="2026-12-19")
    research_run_store.attach_first_pass_job("default-user", first_pass_job_id=job_id)
    if overrides:
        with research_run_store._lock:  # noqa: SLF001 — test-only phase fixture
            locked = research_run_store._require_locked("default-user")
            for key, value in overrides.items():
                setattr(locked, key, value)
            research_run_store._persist_locked(locked)


def _stages(body: dict) -> dict[str, dict]:
    assert [stage["key"] for stage in body["stages"]] == [
        "preflight",
        "source_datasets",
        "stock_collection",
        "quality_gate",
        "analyst_gate",
    ]
    return {stage["key"]: stage for stage in body["stages"]}


def _pipeline(job_id: str) -> dict:
    response = client.get(f"/api/tw-research/first-pass/jobs/{job_id}/pipeline")
    assert response.status_code == 200, response.text
    return response.json()


def test_zero_of_73_executor_unavailable(monkeypatch, tmp_path) -> None:
    factory, _repo, _pipeline_repo = install_repos(monkeypatch, tmp_path)
    _drain_settings(monkeypatch, enabled=False)
    add_job(factory, job_id="fpj_zero", stock_ids=UNIVERSE_73, status="pending")
    _run_for("fpj_zero")

    body = _pipeline("fpj_zero")
    stages = _stages(body)
    assert body["executionStatus"]["state"] == "executor_unavailable"
    assert body["executionStatus"]["schedulingReadiness"] == "unknown"
    assert stages["preflight"]["state"] == "blocked"
    assert stages["preflight"]["evidence"]["universeDigest"] == "digest-fpj_zero"
    assert stages["preflight"]["evidence"]["universeSize"] == 73
    assert stages["stock_collection"]["state"] == "blocked"
    assert stages["stock_collection"]["evidence"]["processedCount"] == 0
    assert stages["stock_collection"]["evidence"]["pendingCount"] == 73
    assert stages["stock_collection"]["finishedAt"] is None
    assert stages["quality_gate"]["state"] == "waiting"
    assert stages["analyst_gate"]["state"] == "blocked"
    assert stages["analyst_gate"]["reason"] == "first_pass_not_finalized"
    assert body["dataQuality"]["state"] == "waiting"
    for stage in body["stages"]:
        assert stage["startedAt"] is None


def test_mid_run_mixed_fixture(monkeypatch, tmp_path) -> None:
    factory, _repo, _pipeline_repo = install_repos(monkeypatch, tmp_path)
    _drain_settings(monkeypatch, enabled=True)
    add_job(
        factory,
        job_id="fpj_mid",
        stock_ids=UNIVERSE_73,
        status="running",
        reserve_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    for index in range(10):
        add_symbol(
            factory,
            job_id="fpj_mid",
            stock_id=UNIVERSE_73[index],
            status="ok",
            payload=symbol_payload(UNIVERSE_73[index], fields={"official_pe": field("official_pe")}),
        )
    for index in (10, 11):
        add_symbol(
            factory,
            job_id="fpj_mid",
            stock_id=UNIVERSE_73[index],
            status="partial",
            payload=symbol_payload(
                UNIVERSE_73[index],
                fields={
                    "official_pe": field(
                        "official_pe",
                        status="unavailable",
                        value=None,
                        source_as_of=None,
                        reason="official_pe_symbol_not_in_snapshot",
                    )
                },
                exchange="TPEx",
            ),
        )
    add_symbol(
        factory,
        job_id="fpj_mid",
        stock_id=UNIVERSE_73[12],
        status="failed",
        payload=symbol_payload(
            UNIVERSE_73[12],
            fields={},
            error="rate_limited: https://user:secret@example.test/x?token=abc",
        ),
    )
    _run_for("fpj_mid")
    # SQLite drops tzinfo; PostgreSQL returns aware timestamps for reserve_expires_at.
    from app.services.tw_research.first_pass_job import first_pass_job_service

    real_get_job = first_pass_job_service.get_job

    def aware_get_job(job_id, *, user_id):
        job = dict(real_get_job(job_id, user_id=user_id))
        job["reserve_expires_at"] = f"{job['reserve_expires_at']}+00:00"
        return job

    monkeypatch.setattr(first_pass_job_service, "get_job", aware_get_job)

    body = _pipeline("fpj_mid")
    stages = _stages(body)
    assert body["executionStatus"]["state"] == "actively_collecting"
    collection = stages["stock_collection"]
    assert collection["state"] == "running"
    assert collection["evidence"]["counts"]["ok"] == 10
    assert collection["evidence"]["processedCount"] == 13
    assert collection["evidence"]["pendingCount"] == 60
    assert collection["evidence"]["lastProgressAt"] is not None
    quality = stages["quality_gate"]
    assert quality["state"] == "running"
    assert quality["evidence"]["coverage"]["attempted"] == 13
    assert quality["evidence"]["topReasons"]["partial"] == [
        {"reason": "official_pe:official_pe_symbol_not_in_snapshot", "symbolCount": 2}
    ]
    failed_reason = quality["evidence"]["topReasons"]["failed"][0]["reason"]
    assert "secret" not in failed_reason
    assert "abc" not in failed_reason
    assert quality["evidence"]["sourceAsOfDistribution"] == [
        {"sourceAsOf": "2026-12-19", "fieldCount": 10}
    ]
    assert quality["evidence"]["fieldsMissingSourceAsOf"] == 2
    datasets = stages["source_datasets"]["evidence"]
    assert datasets["boards"] == ["TWSE", "TPEx"]
    assert datasets["boardsSource"] == "symbol_exchanges"


def test_completed_with_partials_keeps_quality_separate(monkeypatch, tmp_path) -> None:
    factory, _repo, _pipeline_repo = install_repos(monkeypatch, tmp_path)
    _drain_settings(monkeypatch, enabled=True)
    ids = ["TW:2330", "TW:2317", "TW:2454"]
    add_job(
        factory,
        job_id="fpj_done",
        stock_ids=ids,
        status="completed",
        quality_status="complete_attempted",
        active_snapshot_id="fps_done",
    )
    records = []
    for stock_id, status in zip(ids, ("ok", "ok", "partial"), strict=True):
        payload = symbol_payload(
            stock_id,
            fields={
                "official_pe": field(
                    "official_pe",
                    status=status if status == "ok" else "unavailable",
                    value=None if status != "ok" else 12.5,
                    reason=None if status == "ok" else "official_pe_no_recent_snapshot",
                )
            },
        )
        add_symbol(factory, job_id="fpj_done", stock_id=stock_id, status=status, payload=payload)
        records.append(payload)
    add_snapshot(factory, snapshot_id="fps_done", job_id="fpj_done", records=records)
    _run_for("fpj_done")

    body = _pipeline("fpj_done")
    stages = _stages(body)
    assert body["executionStatus"]["state"] == "completed"
    assert stages["stock_collection"]["state"] == "success"
    assert stages["stock_collection"]["finishedAt"].startswith("2026-12-21T03:00:00")
    assert stages["quality_gate"]["state"] == "partial"
    assert stages["quality_gate"]["evidence"]["qualityStatus"] == "complete_attempted"
    assert body["dataQuality"] == {"state": "partial", "qualityStatus": "complete_attempted"}
    assert "Execution completed does not imply all evidence is complete." in body["notes"]


def test_awaiting_analyst_gate(monkeypatch, tmp_path) -> None:
    factory, _repo, _pipeline_repo = install_repos(monkeypatch, tmp_path)
    _drain_settings(monkeypatch, enabled=True)
    add_job(factory, job_id="fpj_gate", stock_ids=["TW:2330"], status="completed",
            active_snapshot_id="fps_gate")
    payload = symbol_payload("TW:2330", fields={"official_pe": field("official_pe")})
    add_symbol(factory, job_id="fpj_gate", stock_id="TW:2330", status="ok", payload=payload)
    add_snapshot(factory, snapshot_id="fps_gate", job_id="fpj_gate", records=[payload])
    _run_for(
        "fpj_gate",
        phase="awaiting_analyst_candidate_selection",
        status="gated",
        first_pass_snapshot_id="fps_gate",
        gates={
            "candidateSelection": "awaiting_analyst",
            "reportDecision": "blocked_until_phase2",
            "notionPublication": "external_only_never_auto",
        },
    )

    body = _pipeline("fpj_gate")
    stages = _stages(body)
    assert body["executionStatus"]["state"] == "awaiting_analyst_candidate_selection"
    assert stages["stock_collection"]["state"] == "success"
    assert stages["quality_gate"]["state"] == "success"
    analyst = stages["analyst_gate"]
    assert analyst["state"] == "waiting"
    assert analyst["reason"] == "awaiting_analyst_candidate_selection"
    assert analyst["evidence"]["phase2AutoStart"] is False
    assert analyst["evidence"]["firstPassSnapshotId"] == "fps_gate"


def test_pe_day_files_reported_unknown_not_persisted(monkeypatch, tmp_path) -> None:
    factory, _repo, _pipeline_repo = install_repos(monkeypatch, tmp_path)
    _drain_settings(monkeypatch, enabled=True)
    add_job(factory, job_id="fpj_pe", stock_ids=["TW:2330"], status="pending")
    _run_for("fpj_pe")

    stage = _stages(_pipeline("fpj_pe"))["source_datasets"]
    pe = [item for item in stage["evidence"]["datasets"] if item["dataset"] == "official_pe_day_files"]
    assert {item["market"] for item in pe} == {"TWSE", "TPEx"}
    for item in pe:
        assert item["state"] == "unknown"
        assert item["reason"] == "not_persisted"
        assert item["persisted"] is False
    assert stage["evidence"]["notPersisted"] == ["official_pe_day_files"]
    assert stage["startedAt"] is None
    assert stage["finishedAt"] is None


def _institutional(session, *, symbol: str, day: date, fetched_at: datetime | None) -> int:
    row = TaiwanInstitutionalDaily(
        market="TWSE", symbol=symbol, date=day, name=symbol, source="twse",
        foreign_net_shares=1, investment_trust_net_shares=2, dealer_net_shares=3,
        total_net_shares=6, source_fetched_at=fetched_at,
    )
    session.add(row)
    session.flush()
    return int(row.id)


def test_source_datasets_use_final_days_only(monkeypatch, tmp_path) -> None:
    factory, _repo, pipeline_repo = install_repos(monkeypatch, tmp_path)
    final_day = date(2026, 12, 17)
    preliminary_day = date(2026, 12, 18)
    with factory() as session:
        # Fetched Fri 09:00 Taipei, after Thursday's cutoff → final.
        final_id = _institutional(
            session, symbol="2330", day=final_day,
            fetched_at=datetime(2026, 12, 18, 1, 0, tzinfo=UTC),
        )
        _institutional(
            session, symbol="2317", day=final_day,
            fetched_at=datetime(2026, 12, 18, 1, 0, tzinfo=UTC),
        )
        # Fetched Fri 21:00 Taipei, before Monday 08:00 cutoff → not final.
        _institutional(
            session, symbol="2330", day=preliminary_day,
            fetched_at=datetime(2026, 12, 18, 13, 0, tzinfo=UTC),
        )
        session.add(
            TaiwanInstitutionalDailyRevision(
                daily_row_id=final_id, market="TWSE", symbol="2330", date=final_day,
                source="twse", changed_at=datetime(2026, 12, 18, 1, 0, tzinfo=UTC),
                old_value_hash="a", new_value_hash="b", old_values_json={},
                new_values_json={}, previous_source_fetched_at=None,
                new_source_fetched_at=datetime(2026, 12, 18, 1, 0, tzinfo=UTC),
                was_final_before_change=False,
            )
        )
        raw = TwFundamentalRawFetch(
            source="mops", dataset="monthly_revenue", board="TWSE",
            endpoint_url="https://example.test/revenue", request_method="GET",
            request_headers_json={}, fetched_at=datetime(2026, 12, 10, tzinfo=UTC),
            parser_version="p1", validation_status="accepted", validation_errors_json=[],
        )
        session.add(raw)
        session.flush()
        for period in ("202610", "202611"):
            session.add(
                TwMonthlyRevenueObservation(
                    stock_id="TW:2330", board="TWSE", company_code="2330",
                    period_yyyymm=period, basis="consolidated", missing_fields_json={},
                    value_hash=period, raw_fetch_id=raw.id,
                    first_seen_at=datetime(2026, 12, 10, tzinfo=UTC),
                    last_seen_at=datetime(2026, 12, 10, tzinfo=UTC),
                )
            )
        session.commit()

    summary = pipeline_repo.daily_dataset_summary(dataset="institutional", market="TWSE")
    assert summary == {"latestFinalDay": "2026-12-17", "finalRowCount": 2, "revisionCount": 1}

    stage = build_source_datasets_stage(
        pipeline_repo,
        boards=["TWSE"],
        boards_source="symbol_exchanges",
        now=datetime(2026, 12, 18, 2, 0, tzinfo=UTC),
    )
    by_key = {(item["dataset"], item["market"]): item for item in stage["evidence"]["datasets"]}
    institutional = by_key[("institutional", "TWSE")]
    assert institutional["latestFinalDay"] == "2026-12-17"
    assert institutional["expectedLatestFinalDay"] == "2026-12-17"
    assert institutional["state"] == "success"
    assert by_key[("margin_short", "TWSE")]["state"] == "unknown"
    assert by_key[("margin_short", "TWSE")]["reason"] == "no_final_rows"
    revenue = by_key[("official_monthly_revenue", "TWSE")]
    assert revenue["latestPeriod"] == "202611"
    assert revenue["rowCount"] == 1
    assert ("institutional", "TPEx") not in by_key
    # Margin has no final rows → the persisted aggregate is unknown, never success.
    assert stage["state"] == "unknown"


def test_historical_job_is_not_attributed_to_current_run(monkeypatch, tmp_path) -> None:
    factory, _repo, _pipeline_repo = install_repos(monkeypatch, tmp_path)
    _drain_settings(monkeypatch, enabled=True)
    add_job(factory, job_id="fpj_old", stock_ids=["TW:2330"], status="partial")
    add_job(factory, job_id="fpj_new", stock_ids=["TW:2330"], status="running")
    _run_for("fpj_new")

    body = _pipeline("fpj_old")
    stages = _stages(body)
    assert body["isCurrentResearchRun"] is False
    assert body["executionStatus"] is None
    assert body["researchRunId"] is None
    assert stages["stock_collection"]["state"] == "success"
    assert stages["analyst_gate"]["state"] == "unknown"
    assert stages["analyst_gate"]["reason"] == "not_current_research_run"


def test_pipeline_and_ticks_are_owner_scoped(monkeypatch, tmp_path) -> None:
    factory, _repo, pipeline_repo = install_repos(monkeypatch, tmp_path)
    add_job(factory, job_id="fpj_foreign", user_id="someone-else", stock_ids=["TW:2330"])
    for path in ("pipeline", "ticks"):
        response = client.get(f"/api/tw-research/first-pass/jobs/fpj_foreign/{path}")
        assert response.status_code == 404
    assert pipeline_repo.list_batch_events("fpj_foreign") == []


def test_ticks_newest_first_with_limit(monkeypatch, tmp_path) -> None:
    factory, _repo, pipeline_repo = install_repos(monkeypatch, tmp_path)
    add_job(factory, job_id="fpj_ticks", stock_ids=["TW:2330"])
    now = datetime(2026, 12, 22, 1, 0, tzinfo=UTC)
    for index in range(3):
        pipeline_repo.record_batch_event(
            {
                "job_id": "fpj_ticks", "trigger": "cronjob_token", "started_at": now,
                "finished_at": now, "outcome": f"tick_{index}", "batch_ids": ["TW:2330"],
                "ok_count": 1, "budget_stopped": False, "lease_generation": index,
            }
        )
    response = client.get("/api/tw-research/first-pass/jobs/fpj_ticks/ticks", params={"limit": 2})
    assert response.status_code == 200
    body = response.json()
    assert body["retentionPerJob"] == 500
    assert [tick["outcome"] for tick in body["ticks"]] == ["tick_2", "tick_1"]
    assert body["ticks"][0]["counts"] == {"ok": 1, "partial": 0, "failed": 0}
    assert body["ticks"][0]["leaseGeneration"] == 2

    too_many = client.get("/api/tw-research/first-pass/jobs/fpj_ticks/ticks", params={"limit": 201})
    assert too_many.status_code == 422
