#!/usr/bin/env python3
"""Dry-run (default) / apply First-Pass official_pb / yield repairs from TPEx JSON (#362).

Operator supplies dated captured TPEx peQryDate JSON files (SHA-256 verified).
No live fetch. Prefer the backend pod; plan/evidence paths must be cwd-relative
or under tempfile.gettempdir() (on macOS that is not /tmp).

Examples:
  python -m scripts.reconcile_first_pass_valuation_evidence \\
    --job-id fpj_xxx --plan-out ./val-plan.json \\
    --evidence PATH@SHA256@YYYY-MM-DD \\
    --target TW:3081@2026-11-18@SHA256

  python -m scripts.reconcile_first_pass_valuation_evidence \\
    --job-id fpj_xxx --apply --plan ./val-plan.json \\
    --expected-snapshot-id fps_xxx --acknowledge-supersession --i-understand
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from app.repositories.tw_research_repository import tw_research_repository
from app.services.tw_research.institutional_evidence_repair import InstitutionalRepairError
from app.services.tw_research.valuation_evidence_repair import (
    ValuationEvidenceRef,
    ValuationRepairPlanDocument,
    ValuationRepairTarget,
    execute_valuation_repair,
)


def _is_under_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _resolve_cli_json_path(raw: str, *, must_exist: bool = False) -> Path:
    text = str(raw or "").strip()
    if not text or "\x00" in text:
        raise ValueError("invalid_plan_path")
    candidate = Path(text).expanduser()
    if any(part == ".." for part in candidate.parts):
        raise ValueError("path_traversal_rejected")
    resolved = candidate.resolve(strict=False)
    if resolved.suffix.lower() != ".json":
        raise ValueError("plan_path_must_end_with_json")
    allowed_roots = (Path.cwd().resolve(), Path(tempfile.gettempdir()).resolve())
    if not any(_is_under_root(resolved, root) for root in allowed_roots):
        raise ValueError("plan_path_outside_allowed_roots")
    if must_exist and not resolved.is_file():
        raise FileNotFoundError(resolved)
    return resolved


def _resolve_evidence_path(raw: str) -> Path:
    text = str(raw or "").strip()
    if not text or "\x00" in text:
        raise ValueError("invalid_evidence_path")
    candidate = Path(text).expanduser()
    if any(part == ".." for part in candidate.parts):
        raise ValueError("path_traversal_rejected")
    resolved = candidate.resolve(strict=False)
    if resolved.suffix.lower() != ".json":
        raise ValueError("evidence_path_must_end_with_json")
    allowed_roots = (Path.cwd().resolve(), Path(tempfile.gettempdir()).resolve())
    if not any(_is_under_root(resolved, root) for root in allowed_roots):
        raise ValueError("evidence_path_outside_allowed_roots")
    return resolved


def _parse_evidence(raw: str) -> ValuationEvidenceRef:
    parts = raw.strip().split("@")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"expected PATH@SHA256@YYYY-MM-DD, got {raw!r}"
        )
    path_text, sha256, evidence_date = parts
    try:
        date.fromisoformat(evidence_date)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date in {raw!r}") from exc
    if len(sha256) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in sha256):
        raise argparse.ArgumentTypeError(f"invalid sha256 in {raw!r}")
    return ValuationEvidenceRef(
        path=path_text,
        sha256=sha256.lower(),
        evidence_date=evidence_date,
        board="TPEx",
    )


def _parse_target(raw: str) -> ValuationRepairTarget:
    parts = raw.strip().split("@")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"expected STOCK_ID@YYYY-MM-DD@SHA256, got {raw!r}"
        )
    stock_id, evidence_date, sha256 = parts
    try:
        date.fromisoformat(evidence_date)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date in {raw!r}") from exc
    if len(sha256) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in sha256):
        raise argparse.ArgumentTypeError(f"invalid sha256 in {raw!r}")
    return ValuationRepairTarget(
        stock_id=stock_id.strip().upper(),
        evidence_date=evidence_date,
        evidence_sha256=sha256.lower(),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    parser.add_argument(
        "--evidence",
        action="append",
        type=_parse_evidence,
        default=[],
        help="PATH@SHA256@YYYY-MM-DD; repeatable (dry-run)",
    )
    parser.add_argument(
        "--target",
        action="append",
        type=_parse_target,
        default=[],
        help="STOCK_ID@YYYY-MM-DD@SHA256; repeatable (dry-run)",
    )
    parser.add_argument("--plan-out", help="Write dry-run plan JSON to this path")
    parser.add_argument("--plan", help="Bound plan JSON from a prior dry-run (required with --apply)")
    parser.add_argument("--expected-snapshot-id", help="Required with --apply")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply bound plan (default: dry-run)",
    )
    parser.add_argument(
        "--acknowledge-supersession",
        action="store_true",
        help="Required when candidate sets / runs / exports still reference the old snapshot",
    )
    parser.add_argument(
        "--i-understand",
        action="store_true",
        help="Required with --apply; acknowledges production write risk",
    )
    args = parser.parse_args(argv)

    if args.apply:
        if not args.i_understand:
            print("Refusing --apply without --i-understand", file=sys.stderr)
            return 2
        if not args.plan:
            print("Refusing --apply without --plan", file=sys.stderr)
            return 2
        if not args.expected_snapshot_id:
            print("Refusing --apply without --expected-snapshot-id", file=sys.stderr)
            return 2
    else:
        if not args.target:
            print("Dry-run requires at least one --target", file=sys.stderr)
            return 2
        if not args.evidence:
            print("Dry-run requires at least one --evidence", file=sys.stderr)
            return 2

    repo = tw_research_repository
    plan_doc = None
    plan_path: Path | None = None
    plan_out_path: Path | None = None
    try:
        if args.plan:
            plan_path = _resolve_cli_json_path(args.plan, must_exist=True)
        if args.plan_out:
            plan_out_path = _resolve_cli_json_path(args.plan_out, must_exist=False)
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"Refusing plan path: {exc}", file=sys.stderr)
        return 2

    if plan_path is not None:
        plan_doc = ValuationRepairPlanDocument.from_dict(
            json.loads(plan_path.read_text(encoding="utf-8"))
        )

    def list_downstream(user_id: str, snapshot_id: str, digest: str) -> dict[str, Any]:
        return repo.list_first_pass_snapshot_dependents(
            user_id=user_id,
            snapshot_id=snapshot_id,
            content_digest=digest,
        )

    report: dict[str, Any]
    try:
        report = execute_valuation_repair(
            job_id=args.job_id,
            targets=list(args.target) if not args.apply else None,
            evidence_refs=list(args.evidence) if not args.apply else None,
            plan=plan_doc,
            expected_snapshot_id=args.expected_snapshot_id,
            get_job=lambda job_id: repo.get_first_pass_job(job_id),
            get_snapshot=lambda snapshot_id, user_id: repo.get_first_pass_snapshot(
                snapshot_id, user_id=user_id
            ),
            get_symbol_row=lambda job_id, stock_id: repo.get_first_pass_symbol(
                job_id, stock_id
            ),
            list_downstream=list_downstream,
            resolve_evidence_path=_resolve_evidence_path,
            apply_atomic=repo.apply_first_pass_institutional_repair,
            apply=bool(args.apply),
            acknowledge_supersession=bool(args.acknowledge_supersession),
        )
    except InstitutionalRepairError as exc:
        # ValuationRepairError is a subclass; also catch job_not_found /
        # job_not_completed / active_lease raised by assert_job_safe_for_repair.
        report = dict(exc.report or {"error": {"code": exc.code, "detail": exc.detail}})
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
        return 1

    if plan_out_path is not None and report.get("plan"):
        plan_out_path.parent.mkdir(parents=True, exist_ok=True)
        plan_out_path.write_text(
            json.dumps(report["plan"], indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
