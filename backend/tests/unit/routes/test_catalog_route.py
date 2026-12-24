"""Catalog-only stock metadata route (#384)."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import catalog as catalog_route
from app.core.config import settings
from app.models.stock import StockRecord
from app.services.quote_service import quote_service


def _tw_stock(symbol: str, name: str, name_en: str | None = None) -> StockRecord:
    return StockRecord(
        id=f"TW:{symbol}",
        market="TW",
        symbol=symbol,
        name=name,
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
        name_en=name_en,
        name_zh_tw=name,
    )


@pytest.fixture
def catalog_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    known = {
        "TW:3711": _tw_stock("3711", "日月光投控", "ASE Technology"),
        "TW:2330": _tw_stock("2330", "台積電", "TSMC"),
    }
    calls: list[str] = []

    def fake_catalog(stock_id: str) -> StockRecord | None:
        calls.append(stock_id)
        return known.get(stock_id)

    def no_upstream(*_args, **_kwargs):
        raise AssertionError("catalog route must not touch quotes, history or upstream")

    monkeypatch.setattr(quote_service, "get_catalog_stock", fake_catalog)
    for name in ("get_stock", "get_quotes_cache_first", "get_quote_detail", "get_history"):
        if hasattr(quote_service, name):
            monkeypatch.setattr(quote_service, name, no_upstream)
    return calls


def test_returns_catalog_metadata_and_lists_missing_ids(catalog_calls: list[str]) -> None:
    payload = catalog_route.get_catalog_stocks("tw:3711, TW:9999 ,TW:2330,TW:3711")

    assert [stock.id for stock in payload.stocks] == ["TW:3711", "TW:2330"]
    assert payload.stocks[0].nameZhTw == "日月光投控"
    assert payload.stocks[0].nameEn == "ASE Technology"
    assert payload.missingIds == ["TW:9999"]
    # Normalized, deduplicated, one catalog lookup per id and nothing else.
    assert catalog_calls == ["TW:3711", "TW:9999", "TW:2330"]


def test_empty_ids_return_empty_lists(catalog_calls: list[str]) -> None:
    payload = catalog_route.get_catalog_stocks(" , ")

    assert payload.stocks == []
    assert payload.missingIds == []
    assert catalog_calls == []


@pytest.mark.parametrize("ids", ["BAD", "2330", "TW:23", "TW:2330,../etc", "XX:1234"])
def test_rejects_invalid_ids_before_any_lookup(catalog_calls: list[str], ids: str) -> None:
    with pytest.raises(HTTPException) as error:
        catalog_route.get_catalog_stocks(ids)

    assert error.value.status_code == 422
    assert error.value.detail == "Invalid stock id"
    assert catalog_calls == []


def test_caps_batch_size_at_quote_batch_ids_max(
    monkeypatch: pytest.MonkeyPatch, catalog_calls: list[str]
) -> None:
    monkeypatch.setattr(settings, "quote_batch_ids_max", 2)

    with pytest.raises(HTTPException) as error:
        catalog_route.get_catalog_stocks("TW:2330,TW:2317,TW:2454")
    assert error.value.status_code == 422
    assert error.value.detail == "Too many ids; maximum is 2"
    assert catalog_calls == []

    # Duplicates collapse before the cap is applied.
    payload = catalog_route.get_catalog_stocks("TW:2330,TW:2330,TW:3711")
    assert [stock.id for stock in payload.stocks] == ["TW:2330", "TW:3711"]
