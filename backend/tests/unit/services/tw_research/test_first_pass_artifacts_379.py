"""Per-stock First-Pass JSON artifacts: live + immutable snapshot (#379)."""

from __future__ import annotations

import hashlib
import json

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.db.models import TwResearchFirstPassSymbolResult
from app.main import app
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
_SCHEMA_KEYS = {
    "schemaVersion",
    "mutability",
    "runId",
    "jobId",
    "snapshotId",
    "stockId",
    "stockName",
    "nameStatus",
    "universeDigest",
    "status",
    "fields",
    "providerDiagnostics",
    "attempts",
    "contentSha256",
    "artifactGeneratedAt",
}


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


def _payload() -> dict:
    return symbol_payload(
        "TW:2330",
        fields={
            "official_pe": field("official_pe", value=18.25),
            "official_pb": field(
                "official_pb",
                status="unavailable",
                value=None,
                source_as_of=None,
                reason="official_pb_not_present",
            ),
        },
        error="timeout: https://bot:hunter2@api.example.test/v1?token=s3cr3t&page=2",
        extra={
            "revalidationAttempts": 1,
            "revalidatedAt": "2026-12-20T03:00:00+00:00",
            "revalidationOutcome": "partial",
            "providerDiagnostics": {
                "providers": {
                    "twse": {"requests": 3, "timeouts": 1, "authorization": "Bearer x"}
                },
                "capturedAt": "2026-12-20T01:00:01+00:00",
                "lastHttp": {
                    "classification": "timeout",
                    "statusCode": None,
                    "retryAfterSeconds": None,
                    "url": "https://api.example.test/v1?api_key=leak",
                },
                "requestHeaders": {"Authorization": "Bearer leak"},
            },
        },
    )


def _seed(monkeypatch, tmp_path):
    factory, _repo, _pipeline_repo = install_repos(monkeypatch, tmp_path)
    add_job(
        factory,
        job_id="fpj_art",
        stock_ids=["TW:2330"],
        status="completed",
        active_snapshot_id="fps_art",
    )
    payload = _payload()
    add_symbol(factory, job_id="fpj_art", stock_id="TW:2330", status="partial", payload=payload)
    add_snapshot(factory, snapshot_id="fps_art", job_id="fpj_art", records=[payload])
    return factory, payload


def _expected_hash(body: dict) -> str:
    canonical = {k: v for k, v in body.items() if k not in {"contentSha256", "artifactGeneratedAt"}}
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def test_live_artifact_schema_values_headers_and_hash(monkeypatch, tmp_path) -> None:
    _factory, payload = _seed(monkeypatch, tmp_path)
    url = "/api/tw-research/first-pass/jobs/fpj_art/stocks/TW:2330/artifact"

    first = client.get(url)
    second = client.get(url)
    assert first.status_code == 200, first.text
    assert first.headers["content-type"] == "application/json"
    assert (
        first.headers["content-disposition"]
        == "attachment; filename=TW-2330-first-pass-fpj_art.json"
    )
    body = first.json()
    assert _SCHEMA_KEYS <= set(body)
    assert body["schemaVersion"] == "tw-first-pass-stock-artifact-v1"
    assert body["mutability"] == "live"
    assert body["rowUpdatedAt"].startswith("2026-12-20T02:00:00")
    assert body["jobId"] == "fpj_art"
    assert body["snapshotId"] is None
    assert body["activeSnapshotId"] == "fps_art"
    assert body["stockId"] == "TW:2330"
    assert body["stockName"] == "台積電"
    assert body["universeDigest"] == "digest-fpj_art"
    assert body["status"] == "partial"
    assert body["statusSource"] == "symbol_row"
    # Fields are exactly the stored payload; missing stays null, never 0.
    assert body["fields"] == payload["fields"]
    assert body["fields"]["official_pb"]["value"] is None
    assert body["attempts"] == {
        "attemptCount": 1,
        "collectionAttempts": 1,
        "failureClass": None,
        "retryExhausted": False,
        "nextRetryAt": None,
        "revalidationAttempts": 1,
        "revalidatedAt": "2026-12-20T03:00:00+00:00",
        "revalidationOutcome": "partial",
    }
    # Hash: canonical, excludes artifactGeneratedAt, stable across calls.
    assert body["contentSha256"] == _expected_hash(body)
    assert second.json()["contentSha256"] == body["contentSha256"]
    # Deterministic serialization: identical bytes apart from the generated timestamp.
    strip = lambda text: json.loads(text) | {"artifactGeneratedAt": None}  # noqa: E731
    assert strip(first.text) == strip(second.text)
    assert first.text.index('"activeSnapshotId"') < first.text.index('"artifactGeneratedAt"')


def test_artifact_output_has_no_credentials(monkeypatch, tmp_path) -> None:
    _seed(monkeypatch, tmp_path)
    for url in (
        "/api/tw-research/first-pass/jobs/fpj_art/stocks/TW:2330/artifact",
        "/api/tw-research/first-pass/snapshots/fps_art/stocks/TW:2330/artifact",
    ):
        response = client.get(url)
        assert response.status_code == 200
        text = response.text
        for secret in ("hunter2", "s3cr3t", "leak", "Bearer", "authorization", "requestHeaders"):
            assert secret not in text
        body = response.json()
        assert body["providerDiagnostics"] == {
            "providers": {"twse": {"requests": 3, "timeouts": 1}},
            "capturedAt": "2026-12-20T01:00:01+00:00",
            "lastHttp": {"classification": "timeout", "statusCode": None, "retryAfterSeconds": None},
        }
        assert body["error"] == "timeout: https://***@api.example.test/v1?token=***&page=2"


def test_snapshot_artifact_is_immutable(monkeypatch, tmp_path) -> None:
    factory, payload = _seed(monkeypatch, tmp_path)
    url = "/api/tw-research/first-pass/snapshots/fps_art/stocks/TW:2330/artifact"

    before = client.get(url)
    assert before.status_code == 200, before.text
    assert (
        before.headers["content-disposition"]
        == "attachment; filename=TW-2330-first-pass-fps_art.json"
    )
    assert before.headers["content-type"] == "application/json"
    body = before.json()
    assert body["mutability"] == "immutable"
    assert body["snapshotId"] == "fps_art"
    assert body["jobId"] == "fpj_art"
    assert body["universeDigest"] == "digest-fpj_art"
    assert body["runId"] is None
    assert body["status"] is None
    assert body["statusSource"] == "not_recorded_in_snapshot"
    assert body["fields"] == payload["fields"]
    assert body["contentSha256"] == _expected_hash(body)

    # Retries rewrite the live row; the snapshot artifact must not change.
    mutated = dict(payload)
    mutated["fields"] = {"official_pe": field("official_pe", value=99.0)}
    with factory() as session:
        session.execute(
            update(TwResearchFirstPassSymbolResult)
            .where(TwResearchFirstPassSymbolResult.job_id == "fpj_art")
            .values(payload_json=mutated, status="ok")
        )
        session.commit()
    research_run_store.begin_phase1("default-user", trading_day="2026-12-19")

    after = client.get(url)
    assert after.json()["contentSha256"] == body["contentSha256"]
    assert after.json()["fields"] == payload["fields"]
    live = client.get("/api/tw-research/first-pass/jobs/fpj_art/stocks/TW:2330/artifact").json()
    assert live["fields"]["official_pe"]["value"] == 99.0
    assert live["contentSha256"] != body["contentSha256"]

    bare_code = client.get("/api/tw-research/first-pass/snapshots/fps_art/stocks/2330/artifact")
    assert bare_code.status_code == 200
    assert bare_code.json()["contentSha256"] == body["contentSha256"]


def test_live_artifact_reports_current_run_id(monkeypatch, tmp_path) -> None:
    _seed(monkeypatch, tmp_path)
    research_run_store.begin_phase1("default-user", trading_day="2026-12-19")
    run = research_run_store.attach_first_pass_job("default-user", first_pass_job_id="fpj_art")
    body = client.get("/api/tw-research/first-pass/jobs/fpj_art/stocks/TW:2330/artifact").json()
    assert body["runId"] == run.research_run_id


def test_artifacts_are_owner_scoped_and_404_for_missing(monkeypatch, tmp_path) -> None:
    factory, payload = _seed(monkeypatch, tmp_path)
    add_job(factory, job_id="fpj_foreign", user_id="someone-else", stock_ids=["TW:2330"])
    add_symbol(factory, job_id="fpj_foreign", stock_id="TW:2330", status="ok", payload=payload)
    add_snapshot(
        factory, snapshot_id="fps_foreign", user_id="someone-else", job_id="fpj_foreign",
        records=[payload],
    )
    for url in (
        "/api/tw-research/first-pass/jobs/fpj_foreign/stocks/TW:2330/artifact",
        "/api/tw-research/first-pass/snapshots/fps_foreign/stocks/TW:2330/artifact",
        "/api/tw-research/first-pass/jobs/fpj_art/stocks/TW:9999/artifact",
        "/api/tw-research/first-pass/snapshots/fps_art/stocks/TW:9999/artifact",
    ):
        response = client.get(url)
        assert response.status_code == 404, url
        assert "hunter2" not in response.text
