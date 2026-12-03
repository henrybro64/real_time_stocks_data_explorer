"""Bounded catalog-only stock metadata (no quotes / history / upstream)."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_effective_user_id
from app.core.config import settings
from app.models.stock import StockRecord
from app.schemas.stock import StockResponse
from app.services.quote_service import quote_service

# Same id shape as quote batch — catalog lookup only, never Yahoo (#384).
_CATALOG_ID_RE = re.compile(
    r"^(?:US:[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z][A-Z0-9]?)?|TW:\d{4,6})$"
)


router = APIRouter(
    prefix="/catalog",
    tags=["catalog"],
    dependencies=[Depends(get_effective_user_id)],
)


@router.get("/stocks")
def get_catalog_stocks(ids: str = Query(...)) -> dict[str, object]:
    """Return catalog metadata for requested ids without fetching quotes.

    Missing catalog rows are listed in ``missingIds`` instead of inventing names.
    """
    raw_ids = [item.strip() for item in ids.split(",") if item.strip()]
    if not raw_ids:
        return {"stocks": [], "missingIds": []}
    try:
        stock_ids = _normalize_catalog_ids(raw_ids)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid stock id") from exc
    max_ids = int(settings.quote_batch_ids_max)
    if len(stock_ids) > max_ids:
        raise HTTPException(
            status_code=422,
            detail=f"Too many ids; maximum is {max_ids}",
        )

    stocks: list[StockResponse] = []
    missing: list[str] = []
    for stock_id in stock_ids:
        record = quote_service.get_catalog_stock(stock_id)
        if record is None:
            missing.append(stock_id)
            continue
        stocks.append(_stock_schema(record))
    return {"stocks": stocks, "missingIds": missing}


def _normalize_catalog_ids(raw_ids: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_ids:
        token = raw.strip().upper()
        if not _CATALOG_ID_RE.fullmatch(token):
            raise ValueError(token)
        if token in seen:
            continue
        seen.add(token)
        normalized.append(token)
    return normalized


def _stock_schema(stock: StockRecord) -> StockResponse:
    return StockResponse(
        id=stock.id,
        market=stock.market,
        symbol=stock.symbol,
        name=stock.name,
        exchange=stock.exchange,
        currency=stock.currency,
        timezone=stock.timezone,
        nameEn=stock.name_en,
        nameZhTw=stock.name_zh_tw,
    )
