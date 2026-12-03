import pytest
from fastapi import HTTPException

from app.api.routes.catalog import get_catalog_stocks
from app.models.stock import StockRecord
from app.services.quote_service import quote_service


def test_catalog_stocks_returns_metadata_without_quotes(monkeypatch: pytest.MonkeyPatch) -> None:
    stock = StockRecord(
        id="TW:3711",
        market="TW",
        symbol="3711",
        name="日月光投控",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
        name_en="ASEH",
        name_zh_tw="日月光投控",
    )
    calls: list[str] = []

    def fake_catalog(stock_id: str):
        calls.append(stock_id)
        if stock_id == "TW:3711":
            return stock
        return None

    monkeypatch.setattr(quote_service, "get_catalog_stock", fake_catalog)
    monkeypatch.setattr(quote_service, "get_quotes_cache_first", lambda *_a, **_k: (_ for _ in ()).throw(
        AssertionError("catalog route must not fetch quotes")
    ))

    payload = get_catalog_stocks("TW:3711,TW:9999,TW:3711")
    stocks = payload["stocks"]
    assert isinstance(stocks, list)
    assert [row.id for row in stocks] == ["TW:3711"]
    assert stocks[0].nameZhTw == "日月光投控"
    assert payload["missingIds"] == ["TW:9999"]
    assert calls == ["TW:3711", "TW:9999"]


def test_catalog_stocks_rejects_invalid_and_oversized_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(quote_service, "get_catalog_stock", lambda _sid: None)
    with pytest.raises(HTTPException) as invalid:
        get_catalog_stocks("BAD")
    assert invalid.value.status_code == 422

    from app.core.config import settings

    monkeypatch.setattr(settings, "quote_batch_ids_max", 2)
    with pytest.raises(HTTPException) as oversized:
        get_catalog_stocks("TW:2330,TW:2317,TW:2454")
    assert oversized.value.status_code == 422
