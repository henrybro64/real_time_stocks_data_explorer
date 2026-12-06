"""Characterization: TPEx parser → cold-quote valuation mapping → enrichment (#362).

Acceptance P/B/yield numbers appear only as test expectations, not app constants.
TW:3363 official P/E is genuinely blank; yield 0.0 is valid.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.services import key_stats_service
from app.services.key_stats_service import (
    _apply_tw_official_valuation,
    _parse_tpex_pe_payload,
)
from app.services.tw_research.enrichment import EnrichmentResult, _enrich_valuation
from tests.support import stock_record
from tests.unit.services.test_key_stats_service import _tpex_pe_qry_payload


# Issue #362 acceptance expectations (fixtures only).
ACCEPTANCE_CASES = [
    {
        "stock_id": "TW:3081",
        "symbol": "3081",
        "date": "2026-11-18",
        "yyyymmdd": "20261118",
        "pe": "45.12",
        "pb": 29.01,
        "yield_pct": 0.24,
        "pe_blank": False,
    },
    {
        "stock_id": "TW:3363",
        "symbol": "3363",
        "date": "2026-11-18",
        "yyyymmdd": "20261118",
        "pe": "N/A",
        "pb": 6.28,
        "yield_pct": 0.0,
        "pe_blank": True,
    },
    {
        "stock_id": "TW:4979",
        "symbol": "4979",
        "date": "2026-11-18",
        "yyyymmdd": "20261118",
        "pe": "22.50",
        "pb": 9.79,
        "yield_pct": 0.66,
        "pe_blank": False,
    },
    {
        "stock_id": "TW:6274",
        "symbol": "6274",
        "date": "2026-11-17",
        "yyyymmdd": "20261117",
        "pe": "18.40",
        "pb": 8.41,
        "yield_pct": 0.95,
        "pe_blank": False,
    },
]


def _tpex_stock(symbol: str):
    return stock_record(
        f"TW:{symbol}",
        market="TW",
        symbol=symbol,
        name=symbol,
        exchange="TPEx",
        currency="TWD",
        timezone="Asia/Taipei",
    )


@pytest.mark.parametrize(
    "pe_raw",
    ["N/A", "n/a", "", "-", "--", None],
)
def test_parse_tpex_blank_pe_markers(pe_raw: object) -> None:
    payload = _tpex_pe_qry_payload(
        symbol="3363",
        publication_yyyymmdd="20261118",
        pe="18.50" if pe_raw is None else str(pe_raw),
        pb="6.28",
        dividend_yield="0.00",
    )
    if pe_raw is None:
        payload["tables"][0]["data"][0][2] = None
    parsed = _parse_tpex_pe_payload(payload)
    assert parsed is not None
    rows, pub = parsed
    assert pub == "2026-11-18"
    row = rows["3363"]
    assert row["peRatio"] is None
    assert row["peStatus"] == "missing"
    assert row["pbRatio"] == 6.28
    assert row["dividendYieldPercent"] == 0.0


def test_parse_tpex_missing_pb_yield_stay_none() -> None:
    payload = _tpex_pe_qry_payload(
        symbol="3081",
        publication_yyyymmdd="20261118",
        pe="45.12",
        pb="-",
        dividend_yield="",
    )
    parsed = _parse_tpex_pe_payload(payload)
    assert parsed is not None
    row = parsed[0]["3081"]
    assert row["peRatio"] == 45.12
    assert row["pbRatio"] is None
    assert row["dividendYieldPercent"] is None


@pytest.mark.parametrize("case", ACCEPTANCE_CASES, ids=lambda c: c["stock_id"])
def test_acceptance_cases_through_parser_mapping_enrichment(case: dict[str, Any]) -> None:
    payload = _tpex_pe_qry_payload(
        symbol=case["symbol"],
        publication_yyyymmdd=case["yyyymmdd"],
        pe=case["pe"],
        pb=f"{case['pb']:.2f}",
        dividend_yield=f"{case['yield_pct']:.2f}",
    )
    parsed = _parse_tpex_pe_payload(payload)
    assert parsed is not None
    rows, pub = parsed
    assert pub == case["date"]
    row = rows[case["symbol"]]
    assert row["pbRatio"] == pytest.approx(case["pb"])
    assert row["dividendYieldPercent"] == pytest.approx(case["yield_pct"])
    if case["pe_blank"]:
        assert row["peRatio"] is None
        assert row["peStatus"] == "missing"
    else:
        assert row["peRatio"] == pytest.approx(float(case["pe"]))

    stock = _tpex_stock(case["symbol"])
    key_stats_service.clear_official_pe_snapshot_cache()

    def fake_fetch(_day):  # noqa: ANN001
        return rows, pub

    # Cold-quote mapping: quote_record=None.
    original = key_stats_service._fetch_tpex_daily_pe_snapshot
    key_stats_service._fetch_tpex_daily_pe_snapshot = fake_fetch  # type: ignore[assignment]
    try:
        fixed_now = datetime(2026, 11, 19, 2, 0, tzinfo=ZoneInfo("UTC"))
        mapped, ok = _apply_tw_official_valuation(
            {},
            stock,
            None,
            now=fixed_now,
        )
    finally:
        key_stats_service._fetch_tpex_daily_pe_snapshot = original  # type: ignore[assignment]
        key_stats_service.clear_official_pe_snapshot_cache()

    assert ok is True
    assert mapped.get("valuationAsOf") == case["date"]
    assert mapped.get("pbRatio") == pytest.approx(case["pb"])
    assert mapped.get("pbRatioType") == "official_daily"
    assert mapped.get("dividendYieldPercent") == pytest.approx(case["yield_pct"])
    assert mapped.get("dividendYieldType") == "official_daily"
    if case["pe_blank"]:
        assert mapped.get("peRatio") is None
        assert "did not report a usable P/E" in str(mapped.get("valuationWarning") or "")
    else:
        assert mapped.get("peRatio") == pytest.approx(float(case["pe"]))

    result = EnrichmentResult(stock_id=case["stock_id"], qualified=True)
    _enrich_valuation(
        result,
        case["stock_id"],
        loader=lambda _sid: mapped,
        captured_at="2026-11-19T03:00:00+00:00",
    )
    pe = result.fields["official_pe"]
    pb = result.fields["official_pb"]
    yld = result.fields["official_dividend_yield"]
    assert pe.source_as_of == case["date"]
    assert pb.status == "ok"
    assert pb.value["pbRatio"] == pytest.approx(case["pb"])
    assert pb.value["pbRatioType"] == "official_daily"
    assert pb.source_as_of == case["date"]
    assert yld.status == "ok"
    assert yld.value["dividendYieldPercent"] == pytest.approx(case["yield_pct"])
    assert yld.value["dividendYieldType"] == "official_daily"
    if case["pe_blank"]:
        assert pe.status == "unavailable"
    else:
        assert pe.status == "ok"
        assert pe.value["peRatio"] == pytest.approx(float(case["pe"]))
