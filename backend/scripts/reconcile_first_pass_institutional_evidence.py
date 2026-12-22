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
import sys
from datetime import date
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
from scripts._repair_cli import (
    add_plan_arguments,
    downstream_lister,
    emit_report,
    print_error_report,
    read_plan_json,
    refuse_incomplete_apply,
    resolve_plan_paths,
)
# Re-exported: the #362 tests import _resolve_cli_json_path from this module.
from scripts._repair_cli import resolve_cli_json_path as _resolve_cli_json_path  # noqa: F401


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
    add_plan_arguments(parser)
    args = parser.parse_args(argv)

    if args.apply:
        if refuse_incomplete_apply(args):
            return 2
    elif not args.target:
        print("Dry-run requires at least one --target", file=sys.stderr)
        return 2

    repo = tw_research_repository
    try:
        plan_path, plan_out_path = resolve_plan_paths(args)
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"Refusing plan path: {exc}", file=sys.stderr)
        return 2
    plan_doc = (
        RepairPlanDocument.from_dict(read_plan_json(plan_path)) if plan_path is not None else None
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
            list_downstream=downstream_lister(repo),
            apply_atomic=repo.apply_first_pass_institutional_repair,
            apply=bool(args.apply),
            acknowledge_supersession=bool(args.acknowledge_supersession),
        )
    except InstitutionalRepairError as exc:
        return print_error_report(exc)
    return emit_report(report, plan_out_path)


if __name__ == "__main__":
    raise SystemExit(main())
