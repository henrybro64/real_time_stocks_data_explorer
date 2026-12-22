"""Helpers shared by the first-pass institutional and valuation evidence repairs."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence

from app.repositories.tw_research_first_pass_dependents import (
    normalize_downstream_dependents,
)


def stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def records_digest(records: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(stable_json(list(records)).encode("utf-8")).hexdigest()


def downstream_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return stable_json(normalize_downstream_dependents(left)) == stable_json(
        normalize_downstream_dependents(right)
    )


def symbol_from_stock_id(stock_id: str) -> str:
    text = str(stock_id or "").strip().upper()
    if ":" in text:
        return text.split(":", 1)[1]
    return text


def stock_id_of_record(record: Mapping[str, Any]) -> str:
    return str(record.get("stockId") or record.get("stock_id") or "").strip().upper()
