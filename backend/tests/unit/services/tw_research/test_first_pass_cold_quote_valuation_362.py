"""First-Pass cold-quote TW valuation path (#362)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.services import http_client, key_stats_service
from app.services.quote_service import quote_service
from app.services.tw_research.first_pass import collect_first_pass_batch
from tests.support import stock_record
from tests.unit.services.test_key_stats_service import _twse_bwibbu_payload
from tests.unit.services.tw_research.test_first_pass_budget_circuit_348_349 import (
    _base_collectors,
)


def test_first_pass_default_key_stats_cold_quote_uses_official_twse_pe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default ``_default_key_stats`` → ``get_valuation_statistics`` with no quote."""
    stock = stock_record(
        "TW:6202",
        market="TW",
        symbol="6202",
        name="6202",
        name_zh_tw="6202",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    collectors = _base_collectors()
    collectors.pop("key_stats_loader", None)
    collectors["stock_loader"] = lambda _sid: stock

    monkeypatch.setattr(quote_service, "get_stock", lambda _sid: stock)
    monkeypatch.setattr(quote_service, "get_quote", lambda _sid: None)

    fixed_now = datetime(2026, 11, 29, 16, 30, tzinfo=ZoneInfo("UTC"))

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001
            if tz is None:
                return fixed_now.replace(tzinfo=None)
            return fixed_now.astimezone(tz)

    monkeypatch.setattr(key_stats_service, "datetime", _FrozenDateTime)

    publication = "20261128"
    key_stats_service.clear_official_pe_snapshot_cache()

    def fake_fetch_json(url, **_kwargs):
        del url
        return _twse_bwibbu_payload(symbol="6202", publication_yyyymmdd=publication)

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)
    try:
        result = collect_first_pass_batch(
            ["TW:6202"],
            time_budget_seconds=900,
            symbol_deadline_seconds=None,
            **collectors,
        )
        assert len(result.records) == 1
        fields = result.records[0].fields
        pe = fields["official_pe"]
        assert pe.status == "ok"
        assert pe.source == "TWSE official daily P/E"
        assert pe.source_as_of == "2026-11-28"
        assert fields["official_pb"].status == "ok"
        assert fields["official_dividend_yield"].status == "ok"
    finally:
        key_stats_service.clear_official_pe_snapshot_cache()
