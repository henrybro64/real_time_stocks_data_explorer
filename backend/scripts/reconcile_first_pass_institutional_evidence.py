#!/usr/bin/env python3
"""Dry-run (default) / apply First-Pass institutional_5d repairs from store (#362).

Dry-run writes a bound plan JSON. Apply requires that plan + expected snapshot id.

Examples (prefer the backend pod; plan path must be cwd-relative or under
tempfile.gettempdir() — on macOS that is not /tmp):
  python -m scripts.reconcile_first_pass_institutional_evidence \\
    --job-id fpj_xxx --plan-out ./plan.json \\
    --target TW:1303@2026-12-03@TWSE

  python -m scripts.reconcile_first_pass_institutional_evidence \\
    --job-id fpj_xxx --apply --plan ./plan.json \\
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

from app.repositories.taiwan_market_daily_repository import (
    taiwan_institutional_daily_repository,
)
from app.repositories.tw_research_repository import tw_research_repository
from app.services.tw_research.institutional_evidence import StoreInstitutionalShares
from app.services.tw_research.institutional_evidence_repair import (
    InstitutionalRepairError,
    InstitutionalRepairTarget,
    RepairPlanDocument,
    execute_institutional_repair,
)


def _is_under_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _resolve_cli_json_path(raw: str, *, must_exist: bool = False) -> Path:
    """Resolve ``--plan`` / ``--plan-out`` paths; reject traversal outside cwd/temp.

    Operator CLI only: paths must be ``.json`` under the process cwd or the
    system temp directory (``tempfile.gettempdir()``; on macOS this is not
    ``/tmp``). Prefer running from the backend pod.
    """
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


def _parse_target(raw: str) -> InstitutionalRepairTarget:
    parts = raw.strip().split("@")
    if len(parts) not in {2, 3}:
        raise argparse.ArgumentTypeError(
            f"expected STOCK_ID@YYYY-MM-DD[@MARKET], got {raw!r}"
        )
    stock_id, trade_date = parts[0], parts[1]
    market = parts[2] if len(parts) == 3 else None
    try:
        date.fromisoformat(trade_date)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date in {raw!r}") from exc
    return InstitutionalRepairTarget(
        stock_id=stock_id.strip().upper(),
        date=trade_date,
        market=market,
    )


def _store_row_to_shares(row: Any) -> StoreInstitutionalShares:
    return StoreInstitutionalShares(
        date=row.date.isoformat() if hasattr(row.date, "isoformat") else str(row.date),
        symbol=str(row.symbol),
        name=str(row.name or ""),
        foreign_net_shares=int(row.foreign_net_shares),
        investment_trust_net_shares=int(row.investment_trust_net_shares),
        dealer_net_shares=int(row.dealer_net_shares),
        total_net_shares=int(row.total_net_shares),
        dealer_self_net_shares=row.dealer_self_net_shares,
        dealer_hedge_net_shares=row.dealer_hedge_net_shares,
    )


def _load_store_day(market: str, symbol: str, trade_date: str) -> StoreInstitutionalShares | None:
    row = taiwan_institutional_daily_repository.get_day(
        market=market,
        symbol=symbol,
        trade_date=date.fromisoformat(trade_date),
    )
    if row is None:
        return None
    return _store_row_to_shares(row)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    parser.add_argument(
        "--target",
        action="append",
        type=_parse_target,
        default=[],
        help="STOCK_ID@YYYY-MM-DD[@TWSE|TPEx]; repeatable (dry-run)",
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
    elif not args.target:
        print("Dry-run requires at least one --target", file=sys.stderr)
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
        plan_doc = RepairPlanDocument.from_dict(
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
        report = execute_institutional_repair(
            job_id=args.job_id,
            targets=list(args.target) if not args.apply else None,
            plan=plan_doc,
            expected_snapshot_id=args.expected_snapshot_id,
            get_job=lambda job_id: repo.get_first_pass_job(job_id),
            get_snapshot=lambda snapshot_id, user_id: repo.get_first_pass_snapshot(
                snapshot_id, user_id=user_id
            ),
            get_symbol_row=lambda job_id, stock_id: repo.get_first_pass_symbol(
                job_id, stock_id
            ),
            load_store_day=_load_store_day,
            list_downstream=list_downstream,
            apply_atomic=repo.apply_first_pass_institutional_repair,
            apply=bool(args.apply),
            acknowledge_supersession=bool(args.acknowledge_supersession),
        )
    except InstitutionalRepairError as exc:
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
