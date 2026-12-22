"""First-Pass institutional_5d evidence helpers (#362 reconciliation).

Source rows in ``taiwan_institutional_daily`` are share counts. First-Pass
payloads store lots via ``net_shares_to_lots`` (symbol-aware). These helpers
compare and patch session points without inventing market data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from app.services.tw_research.enrichment import _institutional_point

INSTITUTIONAL_FIELD = "institutional_5d"
REPAIRABLE_LOT_KEYS = frozenset(
    {"trustNetLots", "totalNetLots", "foreignNetLots", "dealerNetLots"}
)
DEFAULT_REPAIR_LOT_KEYS = ("trustNetLots", "totalNetLots")


@dataclass(frozen=True)
class InstitutionalSessionDiff:
    stock_id: str
    symbol: str
    date: str
    field: str
    first_pass_lots: float | None
    store_shares: int | None
    expected_lots: float | None

    @property
    def differs(self) -> bool:
        if self.expected_lots is None and self.first_pass_lots is None:
            return False
        if self.expected_lots is None or self.first_pass_lots is None:
            return True
        return float(self.first_pass_lots) != float(self.expected_lots)


@dataclass(frozen=True)
class StoreInstitutionalShares:
    """Minimal share-level day row used for conversion/diff (test-friendly)."""

    date: str
    foreign_net_shares: int
    investment_trust_net_shares: int
    dealer_net_shares: int
    total_net_shares: int
    dealer_self_net_shares: int | None = None
    dealer_hedge_net_shares: int | None = None
    symbol: str = ""
    name: str = ""


def institutional_point_from_shares(
    row: StoreInstitutionalShares | Any, *, symbol: str
) -> dict[str, Any]:
    """Convert a share-level day into First-Pass session lots."""
    return _institutional_point(row, symbol)


def _session_list(field_value: object) -> list[dict[str, Any]]:
    if not isinstance(field_value, list):
        return []
    return [dict(item) for item in field_value if isinstance(item, dict)]


def find_session_point(
    field_value: object, *, date: str
) -> dict[str, Any] | None:
    target = str(date).strip()
    for point in _session_list(field_value):
        if str(point.get("date") or "").strip() == target:
            return point
    return None


def _store_shares_by_lot_key(
    store_row: StoreInstitutionalShares | None,
) -> dict[str, int | None]:
    if store_row is None:
        return dict.fromkeys(
            ("foreignNetLots", "trustNetLots", "dealerNetLots", "totalNetLots")
        )
    return {
        "foreignNetLots": store_row.foreign_net_shares,
        "trustNetLots": store_row.investment_trust_net_shares,
        "dealerNetLots": store_row.dealer_net_shares,
        "totalNetLots": store_row.total_net_shares,
    }


def _first_pass_lots(point: dict[str, Any] | None, key: str) -> float | None:
    value = None if point is None else point.get(key)
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _expected_lots(expected: dict[str, Any] | None, key: str) -> Any:
    value = None if expected is None else expected.get(key)
    if isinstance(value, (int, float)):
        return float(value)
    return value


def diff_institutional_session(
    *,
    stock_id: str,
    symbol: str,
    date: str,
    first_pass_field_value: object,
    store_row: StoreInstitutionalShares | None,
    lot_keys: Sequence[str] = DEFAULT_REPAIR_LOT_KEYS,
) -> list[InstitutionalSessionDiff]:
    """Compare selected First-Pass lot fields to store shares for one session date."""
    point = find_session_point(first_pass_field_value, date=date)
    expected = (
        institutional_point_from_shares(store_row, symbol=symbol) if store_row is not None else None
    )
    share_by_lot_key = _store_shares_by_lot_key(store_row)
    diffs: list[InstitutionalSessionDiff] = []
    for key in lot_keys:
        if key not in REPAIRABLE_LOT_KEYS:
            raise ValueError(f"unsupported_institutional_lot_key:{key}")
        diffs.append(
            InstitutionalSessionDiff(
                stock_id=stock_id,
                symbol=symbol,
                date=date,
                field=key,
                first_pass_lots=_first_pass_lots(point, key),
                store_shares=share_by_lot_key.get(key),
                expected_lots=_expected_lots(expected, key),
            )
        )
    return diffs


def apply_institutional_session_patch(
    field_value: object,
    *,
    date: str,
    lot_updates: Mapping[str, float | None],
) -> list[dict[str, Any]]:
    """Return a new institutional_5d value list with one session's lots patched.

    Unrelated sessions and lot keys are preserved. Missing session dates raise.
    """
    points = _session_list(field_value)
    target = str(date).strip()
    found = False
    patched: list[dict[str, Any]] = []
    for point in points:
        if str(point.get("date") or "").strip() != target:
            patched.append(point)
            continue
        found = True
        updated = dict(point)
        for key, value in lot_updates.items():
            if key not in REPAIRABLE_LOT_KEYS:
                raise ValueError(f"unsupported_institutional_lot_key:{key}")
            updated[key] = value
        patched.append(updated)
    if not found:
        raise KeyError(f"institutional_session_not_found:{target}")
    return patched


def normalize_taiwan_board(value: object) -> str | None:
    """Normalize TWSE/TPEx board labels; return None when ambiguous/unknown."""
    text = str(value or "").strip()
    if not text:
        return None
    upper = text.upper()
    if upper == "TWSE":
        return "TWSE"
    if upper == "TPEX":
        return "TPEx"
    return None


def resolve_market_from_payload(
    payload: Mapping[str, Any], *, fallback: str | None = None
) -> str:
    """Prefer exchange when catalog market is ``TW``; normalize case-insensitively."""
    if fallback:
        normalized = normalize_taiwan_board(fallback)
        if normalized is None:
            raise ValueError(f"invalid_market:{fallback}")
        return normalized
    market = payload.get("market")
    exchange = payload.get("exchange")
    market_norm = normalize_taiwan_board(market)
    exchange_norm = normalize_taiwan_board(exchange)
    if str(market or "").strip().upper() == "TW":
        if exchange_norm is not None:
            return exchange_norm
        raise ValueError("market_required:ambiguous_TW_market")
    if market_norm is not None:
        return market_norm
    if exchange_norm is not None:
        return exchange_norm
    raise ValueError("market_required")
