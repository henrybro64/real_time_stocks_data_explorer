from fastapi import APIRouter, Depends, Query

from app.api.deps import get_effective_user_id
from app.schemas.stock import StockResponse, stock_to_response
from app.services.search_service import search_service


router = APIRouter(
    prefix="/search",
    tags=["search"],
    dependencies=[Depends(get_effective_user_id)],
)


@router.get("", response_model=list[StockResponse])
def search_stocks(
    q: str = Query(default=""),
    limit: int = Query(default=30, ge=1, le=100),
) -> list[StockResponse]:
    query = q.strip()
    # Empty input would list the whole catalog. One character is a real ticker
    # (F, T, C) and the search is catalog-local, so it does not spend Yahoo (#272).
    if not query:
        return []
    return [stock_to_response(stock) for stock in search_service.search(query)[:limit]]

