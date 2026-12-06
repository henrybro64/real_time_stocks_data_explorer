"""First-Pass institutional_5d evidence helpers (#362 reconciliation).

Source rows in ``taiwan_institutional_daily`` are share counts. First-Pass
payloads store lots via ``net_shares_to_lots`` (symbol-aware). These helpers
compare and patch session points without inventing market data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, MutableMapping, Sequence

from app.services.taiwan_market_data import net_shares_to_lots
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


def lots_for_shares(shares: object, *, symbol: str) -> float | None:
    return net_shares_to_lots(shares, symbol=symbol)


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
    share_by_lot_key = {
        "foreignNetLots": None if store_row is None else store_row.foreign_net_shares,
        "trustNetLots": None if store_row is None else store_row.investment_trust_net_shares,
        "dealerNetLots": None if store_row is None else store_row.dealer_net_shares,
        "totalNetLots": None if store_row is None else store_row.total_net_shares,
    }
    diffs: list[InstitutionalSessionDiff] = []
    for key in lot_keys:
        if key not in REPAIRABLE_LOT_KEYS:
            raise ValueError(f"unsupported_institutional_lot_key:{key}")
        fp_lots = None if point is None else point.get(key)
        if isinstance(fp_lots, (int, float)):
            fp_lots = float(fp_lots)
        elif fp_lots is not None:
            fp_lots = None
        expected_lots = None if expected is None else expected.get(key)
        if isinstance(expected_lots, (int, float)):
            expected_lots = float(expected_lots)
        diffs.append(
            InstitutionalSessionDiff(
                stock_id=stock_id,
                symbol=symbol,
                date=date,
                field=key,
                first_pass_lots=fp_lots,
                store_shares=share_by_lot_key.get(key),
                expected_lots=expected_lots,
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


def guard_unexpected_old_lots(
    *,
    point: Mapping[str, Any] | None,
    expected_old: Mapping[str, float | None],
) -> list[str]:
    """Return mismatch reasons when First-Pass lots are not the expected before-state."""
    problems: list[str] = []
    if point is None:
        return ["first_pass_session_missing"]
    for key, expected in expected_old.items():
        actual = point.get(key)
        if expected is None:
            if actual is not None:
                problems.append(f"{key}:expected_null_got_{actual}")
            continue
        if actual is None:
            problems.append(f"{key}:expected_{expected}_got_null")
            continue
        try:
            if float(actual) != float(expected):
                problems.append(f"{key}:expected_{expected}_got_{actual}")
        except (TypeError, ValueError):
            problems.append(f"{key}:non_numeric_actual_{actual!r}")
    return problems


def parse_force_refetch_fields(raw: object) -> set[str]:
    if not isinstance(raw, (list, tuple, set)):
        return set()
    return {str(item).strip() for item in raw if str(item).strip()}


def strip_force_refetch_marker(
    prior_fields: MutableMapping[str, Any] | Mapping[str, Any],
) -> set[str]:
    """Extract collector-only force-refetch marker without treating it as provenance."""
    if not isinstance(prior_fields, MutableMapping):
        raw = prior_fields.get("_forceRefetchFields") if isinstance(prior_fields, Mapping) else None
        return parse_force_refetch_fields(raw)
    raw = prior_fields.pop("_forceRefetchFields", None)
    return parse_force_refetch_fields(raw)


def diffs_as_dicts(diffs: Iterable[InstitutionalSessionDiff]) -> list[dict[str, Any]]:
    return [
        {
            "stockId": item.stock_id,
            "symbol": item.symbol,
            "date": item.date,
            "field": item.field,
            "firstPassLots": item.first_pass_lots,
            "storeShares": item.store_shares,
            "expectedLots": item.expected_lots,
            "differs": item.differs,
        }
        for item in diffs
    ]
