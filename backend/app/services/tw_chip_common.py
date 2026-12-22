"""Helpers shared by the Taiwan institutional and margin/short chip services."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from app.services.taiwan_market_data import parse_taiwan_number


def parse_share_int(value: object) -> int | None:
    numeric = parse_taiwan_number(value)
    if numeric is None:
        return None
    return int(numeric)


def row_at(row: Sequence[object], index: int) -> object | None:
    if index < 0 or index >= len(row):
        return None
    return row[index]


def read_path_window_days() -> int:
    """Freshness + live probe window; aligned with the #97 recent refresh window."""
    from app.core.config import settings

    return max(settings.taiwan_market_data_refresh_recent_days, 1)


def utc_now() -> datetime:
    return datetime.now(UTC)
