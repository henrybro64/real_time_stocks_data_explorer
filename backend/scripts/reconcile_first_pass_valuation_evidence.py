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
from scripts._repair_cli import (
    add_plan_arguments,
    downstream_lister,
    emit_report,
    is_under_root,
    print_error_report,
    read_plan_json,
    refuse_incomplete_apply,
    resolve_plan_paths,
)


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
    if not any(is_under_root(resolved, root) for root in allowed_roots):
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
    add_plan_arguments(parser)
    args = parser.parse_args(argv)

    if args.apply:
        if refuse_incomplete_apply(args):
            return 2
    else:
        if not args.target:
            print("Dry-run requires at least one --target", file=sys.stderr)
            return 2
        if not args.evidence:
            print("Dry-run requires at least one --evidence", file=sys.stderr)
            return 2

    repo = tw_research_repository
    try:
        plan_path, plan_out_path = resolve_plan_paths(args)
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"Refusing plan path: {exc}", file=sys.stderr)
        return 2
    plan_doc = (
        ValuationRepairPlanDocument.from_dict(read_plan_json(plan_path))
        if plan_path is not None
        else None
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
            list_downstream=downstream_lister(repo),
            resolve_evidence_path=_resolve_evidence_path,
            apply_atomic=repo.apply_first_pass_institutional_repair,
            apply=bool(args.apply),
            acknowledge_supersession=bool(args.acknowledge_supersession),
        )
    except InstitutionalRepairError as exc:
        # ValuationRepairError is a subclass; also catch job_not_found /
        # job_not_completed / active_lease raised by assert_job_safe_for_repair.
        return print_error_report(exc)
    return emit_report(report, plan_out_path)


if __name__ == "__main__":
    raise SystemExit(main())
