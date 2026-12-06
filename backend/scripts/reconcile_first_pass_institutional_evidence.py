#!/usr/bin/env python3
"""Dry-run (default) / apply First-Pass institutional_5d repairs from store (#362).

Examples:
  python -m scripts.reconcile_first_pass_institutional_evidence \\
    --job-id fpj_xxx --target TW:1303@2026-12-03 --target TW:2379@2026-12-03

  # Apply only after reviewing dry-run diffs (requires --apply AND --i-understand):
  python -m scripts.reconcile_first_pass_institutional_evidence \\
    --job-id fpj_xxx --target TW:1303@2026-12-03 --apply --i-understand

Does not enable CronJobs, reopen research runs, or call upstream APIs.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from typing import Any

from app.repositories.taiwan_market_daily_repository import (
    taiwan_institutional_daily_repository,
)
from app.repositories.tw_research_repository import tw_research_repository
from app.services.tw_research.institutional_evidence import StoreInstitutionalShares
from app.services.tw_research.institutional_evidence_repair import (
    InstitutionalRepairTarget,
    execute_institutional_repair,
)


def _parse_target(raw: str) -> InstitutionalRepairTarget:
    # TW:1303@2026-12-03 or TW:1303@2026-12-03@TWSE
    parts = raw.strip().split("@")
    if len(parts) not in {2, 3}:
        raise argparse.ArgumentTypeError(
            f"expected STOCK_ID@YYYY-MM-DD[@MARKET], got {raw!r}"
        )
    stock_id, trade_date = parts[0], parts[1]
    market = parts[2] if len(parts) == 3 else None
    date.fromisoformat(trade_date)  # validate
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
        required=True,
        type=_parse_target,
        help="STOCK_ID@YYYY-MM-DD[@TWSE|TPEx]; repeatable",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write repairs + supersede snapshot (default: dry-run)",
    )
    parser.add_argument(
        "--i-understand",
        action="store_true",
        help="Required with --apply; acknowledges production write risk",
    )
    args = parser.parse_args(argv)

    if args.apply and not args.i_understand:
        print("Refusing --apply without --i-understand", file=sys.stderr)
        return 2

    repo = tw_research_repository

    def get_job(job_id: str) -> dict[str, Any] | None:
        return repo.get_first_pass_job(job_id)

    def get_symbol_row(job_id: str, stock_id: str) -> dict[str, Any] | None:
        return repo.get_first_pass_symbol(job_id, stock_id)

    def update_symbol_payload(**kwargs: Any) -> bool:
        return repo.update_first_pass_symbol_payload_for_repair(**kwargs)

    report = execute_institutional_repair(
        job_id=args.job_id,
        targets=list(args.target),
        get_job=get_job,
        get_symbol_row=get_symbol_row,
        load_store_day=_load_store_day,
        update_symbol_payload=update_symbol_payload,
        list_snapshot_payloads=repo.list_first_pass_snapshot_payloads,
        save_snapshot=repo.save_first_pass_snapshot,
        set_job_snapshot=repo.set_first_pass_job_snapshot,
        apply=bool(args.apply),
    )
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
