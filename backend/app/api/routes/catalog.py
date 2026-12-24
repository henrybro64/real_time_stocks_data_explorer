"""Catalog-only stock metadata for display labels (#384).

Never fetches quotes, history or per-symbol upstream data; unknown ids are
reported in ``missingIds`` instead of inventing names.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import get_effective_user_id
from app.api.routes.quotes import normalize_quote_ids
from app.core.config import settings
from app.schemas.stock import StockResponse, stock_to_response
from app.services.quote_service import quote_service


class CatalogStocksResponse(BaseModel):
    stocks: list[StockResponse]
    missingIds: list[str]


router = APIRouter(
    prefix="/catalog",
    tags=["catalog"],
    dependencies=[Depends(get_effective_user_id)],
)


@router.get(
    "/stocks",
    response_model=CatalogStocksResponse,
    responses={422: {"description": "Invalid stock id or too many ids"}},
)
def get_catalog_stocks(ids: str = Query(...)) -> CatalogStocksResponse:
    raw_ids = [item.strip() for item in ids.split(",") if item.strip()]
    try:
        stock_ids = list(dict.fromkeys(normalize_quote_ids(raw_ids)))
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
        else:
            stocks.append(stock_to_response(record))
    return CatalogStocksResponse(stocks=stocks, missingIds=missing)
