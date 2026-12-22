"""Shared plumbing for the First-Pass evidence repair operator CLIs (#362)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable


def is_under_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def resolve_cli_json_path(raw: str, *, must_exist: bool = False) -> Path:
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
    if not any(is_under_root(resolved, root) for root in allowed_roots):
        raise ValueError("plan_path_outside_allowed_roots")
    if must_exist and not resolved.is_file():
        raise FileNotFoundError(resolved)
    return resolved


def add_plan_arguments(parser: argparse.ArgumentParser) -> None:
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


def refuse_incomplete_apply(args: argparse.Namespace) -> bool:
    """Print the refusal and return True when ``--apply`` lacks a required flag."""
    if not args.i_understand:
        print("Refusing --apply without --i-understand", file=sys.stderr)
        return True
    if not args.plan:
        print("Refusing --apply without --plan", file=sys.stderr)
        return True
    if not args.expected_snapshot_id:
        print("Refusing --apply without --expected-snapshot-id", file=sys.stderr)
        return True
    return False


def resolve_plan_paths(args: argparse.Namespace) -> tuple[Path | None, Path | None]:
    """Return ``(plan_path, plan_out_path)``; raises on a rejected path."""
    plan_path = resolve_cli_json_path(args.plan, must_exist=True) if args.plan else None
    plan_out_path = (
        resolve_cli_json_path(args.plan_out, must_exist=False) if args.plan_out else None
    )
    return plan_path, plan_out_path


def read_plan_json(plan_path: Path) -> Any:
    return json.loads(plan_path.read_text(encoding="utf-8"))


def downstream_lister(repo: Any) -> Callable[[str, str, str], dict[str, Any]]:
    def list_downstream(user_id: str, snapshot_id: str, digest: str) -> dict[str, Any]:
        return repo.list_first_pass_snapshot_dependents(
            user_id=user_id,
            snapshot_id=snapshot_id,
            content_digest=digest,
        )

    return list_downstream


def print_error_report(exc: Any) -> int:
    report = dict(exc.report or {"error": {"code": exc.code, "detail": exc.detail}})
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 1


def emit_report(report: dict[str, Any], plan_out_path: Path | None) -> int:
    if plan_out_path is not None and report.get("plan"):
        plan_out_path.parent.mkdir(parents=True, exist_ok=True)
        plan_out_path.write_text(
            json.dumps(report["plan"], indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 0
