"""First-Pass snapshot dependent listing/normalization for institutional repair (#362)."""

from __future__ import annotations

import json
from typing import Any, Mapping

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    TwResearchCandidateSet,
    TwResearchExportSnapshot,
    TwResearchResearchRun,
)


def normalize_downstream_dependents(downstream: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a copy with dependent lists sorted for order-insensitive compare."""
    payload = dict(downstream or {})
    candidate_sets = [
        dict(item) for item in (payload.get("candidateSets") or []) if isinstance(item, Mapping)
    ]
    research_runs = [
        dict(item) for item in (payload.get("researchRuns") or []) if isinstance(item, Mapping)
    ]
    export_manifests = [
        dict(item) for item in (payload.get("exportManifests") or []) if isinstance(item, Mapping)
    ]
    candidate_sets.sort(
        key=lambda item: (str(item.get("candidateSetId") or ""), int(item.get("version") or 0))
    )
    research_runs.sort(key=lambda item: str(item.get("researchRunId") or ""))
    export_manifests.sort(
        key=lambda item: (str(item.get("snapshotId") or ""), str(item.get("contentDigest") or ""))
    )
    return {
        "candidateSets": candidate_sets,
        "researchRuns": research_runs,
        "exportManifests": export_manifests,
    }


def list_first_pass_snapshot_dependents_in_session(
    session: Session,
    *,
    user_id: str,
    snapshot_id: str,
    content_digest: str,
) -> dict[str, Any]:
    """List snapshot dependents using an already-open session (apply-time check)."""
    candidate_rows = session.execute(
        select(TwResearchCandidateSet)
        .where(
            TwResearchCandidateSet.user_id == user_id,
            or_(
                TwResearchCandidateSet.first_pass_snapshot_id == snapshot_id,
                TwResearchCandidateSet.first_pass_digest == content_digest,
            ),
        )
        .order_by(
            TwResearchCandidateSet.candidate_set_id,
            TwResearchCandidateSet.version,
        )
    ).scalars().all()
    run_rows = session.execute(
        select(TwResearchResearchRun)
        .where(
            TwResearchResearchRun.user_id == user_id,
            TwResearchResearchRun.first_pass_snapshot_id == snapshot_id,
        )
        .order_by(TwResearchResearchRun.research_run_id)
    ).scalars().all()
    export_rows = session.execute(
        select(TwResearchExportSnapshot).where(TwResearchExportSnapshot.user_id == user_id)
    ).scalars().all()
    export_hits: list[dict[str, Any]] = []
    needle_id = str(snapshot_id)
    needle_digest = str(content_digest)
    for row in export_rows:
        blob = json.dumps(
            {
                "manifest": row.manifest_json,
                "contentDigest": row.content_digest,
                "snapshotId": row.snapshot_id,
            },
            default=str,
        )
        if needle_id in blob or needle_digest in blob:
            export_hits.append(
                {
                    "snapshotId": row.snapshot_id,
                    "contentDigest": row.content_digest,
                    "qualityStatus": row.quality_status,
                }
            )
    export_hits.sort(
        key=lambda item: (str(item.get("snapshotId") or ""), str(item.get("contentDigest") or ""))
    )
    return {
        "candidateSets": [
            {
                "candidateSetId": row.candidate_set_id,
                "version": int(row.version),
                "firstPassSnapshotId": row.first_pass_snapshot_id,
                "firstPassDigest": row.first_pass_digest,
            }
            for row in candidate_rows
        ],
        "researchRuns": [
            {
                "researchRunId": row.research_run_id,
                "firstPassSnapshotId": row.first_pass_snapshot_id,
                "phase": row.phase,
                "status": row.status,
            }
            for row in run_rows
        ],
        "exportManifests": export_hits,
    }
