"""Per-stock First-Pass JSON artifacts (#379).

Artifacts are read-only exports of persisted PostgreSQL evidence:

- snapshot artifacts come from the immutable First-Pass snapshot payload;
- live artifacts come from the mutable per-stock row of a job and are labeled
  ``mutability: "live"`` with the row ``updated_at``.

``contentSha256`` is the sha256 of the canonical JSON (sorted keys, no
whitespace, UTF-8) of the artifact without ``artifactGeneratedAt`` and
``contentSha256``, so it only changes when the evidence changes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

ARTIFACT_SCHEMA_VERSION = "tw-first-pass-stock-artifact-v1"
_HASH_EXCLUDED_KEYS = frozenset({"artifactGeneratedAt", "contentSha256"})

_ATTEMPT_KEYS = (
    "attemptCount",
    "collectionAttempts",
    "failureClass",
    "retryExhausted",
    "nextRetryAt",
    "preservedOkFields",
    "revalidationAttempts",
    "revalidatedAt",
    "revalidationOutcome",
)
_PROVIDER_COUNTER_KEYS = (
    "requests",
    "timeouts",
    "retries",
    "rate_limited",
    "cache_hits",
    "cache_misses",
    "bytes",
)
_LAST_HTTP_KEYS = ("classification", "statusCode", "retryAfterSeconds")

_URL_USERINFO = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s@]+@")
_SENSITIVE_QUERY = re.compile(
    r"(?P<key>[?&](?:access_token|api_key|apikey|auth|key|password|secret|sig|signature|token)=)"
    r"[^&\s#]*",
    re.IGNORECASE,
)
_SAFE_FILENAME_PART = re.compile(r"[^A-Za-z0-9_-]+")


def redact_secrets(value: Any) -> Any:
    """Recursively mask URL credentials and secret-looking query values."""
    if isinstance(value, str):
        masked = _URL_USERINFO.sub(r"\g<scheme>***@", value)
        return _SENSITIVE_QUERY.sub(r"\g<key>***", masked)
    if isinstance(value, Mapping):
        return {str(key): redact_secrets(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item) for item in value]
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_sha256(artifact: Mapping[str, Any]) -> str:
    body = {key: item for key, item in artifact.items() if key not in _HASH_EXCLUDED_KEYS}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def sanitize_provider_diagnostics(raw: Any) -> dict[str, Any] | None:
    """Keep only measured numeric counters and HTTP classification fields."""
    if not isinstance(raw, Mapping):
        return None
    providers: dict[str, dict[str, int]] = {}
    raw_providers = raw.get("providers")
    if isinstance(raw_providers, Mapping):
        for name, counters in raw_providers.items():
            if not isinstance(counters, Mapping):
                continue
            providers[str(name)[:64]] = {
                key: int(counters[key])
                for key in _PROVIDER_COUNTER_KEYS
                if isinstance(counters.get(key), int) and not isinstance(counters.get(key), bool)
            }
    sanitized: dict[str, Any] = {"providers": providers}
    if isinstance(raw.get("capturedAt"), str):
        sanitized["capturedAt"] = raw["capturedAt"]
    last_http = raw.get("lastHttp")
    if isinstance(last_http, Mapping):
        sanitized["lastHttp"] = {key: last_http.get(key) for key in _LAST_HTTP_KEYS}
    return redact_secrets(sanitized)


def find_snapshot_record(
    records: list[Any], stock_id: str
) -> dict[str, Any] | None:
    """Exact ``stockId`` match, else ``TW:<code>`` for a bare code."""
    wanted = {stock_id}
    if ":" not in stock_id:
        wanted.add(f"TW:{stock_id}")
    for record in records:
        if isinstance(record, Mapping) and str(record.get("stockId") or "") in wanted:
            return dict(record)
    return None


def artifact_filename(stock_id: str, artifact_id: str) -> str:
    code = stock_id.split(":", 1)[-1]
    safe_code = _SAFE_FILENAME_PART.sub("", code) or "unknown"
    safe_id = _SAFE_FILENAME_PART.sub("", artifact_id) or "unknown"
    return f"TW-{safe_code}-first-pass-{safe_id}.json"


def build_stock_artifact(
    payload: Mapping[str, Any],
    *,
    stock_id: str,
    status: str | None,
    run_id: str | None,
    job_id: str | None,
    snapshot_id: str | None,
    universe_digest: str | None,
    mutability: str,
    row_updated_at: str | None = None,
    extra: Mapping[str, Any] | None = None,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Versioned artifact; ``fields`` are copied exactly as stored."""
    stock_name = payload.get("stockName")
    fields = payload.get("fields") if isinstance(payload.get("fields"), Mapping) else {}
    attempts = {key: payload[key] for key in _ATTEMPT_KEYS if key in payload}
    artifact: dict[str, Any] = {
        "schemaVersion": ARTIFACT_SCHEMA_VERSION,
        "mutability": mutability,
        "runId": run_id,
        "jobId": job_id,
        "snapshotId": snapshot_id,
        "stockId": str(payload.get("stockId") or stock_id),
        "stockName": stock_name if isinstance(stock_name, str) and stock_name else None,
        "nameStatus": payload.get("nameStatus") or ("ok" if stock_name else "unavailable"),
        "exchange": payload.get("exchange"),
        "market": payload.get("market"),
        "universeDigest": universe_digest,
        "firstPassVersion": payload.get("firstPassVersion"),
        "status": status,
        "error": payload.get("error"),
        "fields": dict(fields),
        "completeness": payload.get("completeness"),
        "providerDiagnostics": sanitize_provider_diagnostics(payload.get("providerDiagnostics")),
        "attempts": attempts,
        "rowUpdatedAt": row_updated_at,
    }
    if extra:
        artifact.update(dict(extra))
    artifact = redact_secrets(artifact)
    artifact["contentSha256"] = content_sha256(artifact)
    artifact["artifactGeneratedAt"] = (generated_at or datetime.now(UTC)).isoformat()
    return artifact
