from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_effective_user_id
from app.schemas.stock import stock_to_response
from app.schemas.theme import ThemeListItemResponse, ThemeResponse, ThemeStocksResponse
from app.services.stock_theme_service import ThemeStockGroup, ThemeDefinition, stock_theme_service


router = APIRouter(
    prefix="/themes",
    tags=["themes"],
    dependencies=[Depends(get_effective_user_id)],
)


# ``labelEn`` is omitted for themes whose ``label`` is already English.
@router.get("", response_model=list[ThemeListItemResponse], response_model_exclude_none=True)
def list_themes() -> list[ThemeListItemResponse]:
    return [
        ThemeListItemResponse(key=theme.key, label=theme.label, labelEn=theme.label_en)
        for theme in stock_theme_service.list_themes()
    ]


@router.get("/{theme_key}/stocks", response_model=ThemeStocksResponse)
def get_theme_stocks(theme_key: str) -> ThemeStocksResponse:
    try:
        group = stock_theme_service.get_stocks_for_theme(theme_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ThemeStocksResponse(
        theme=_theme_schema(group.theme),
        stocks=[stock_to_response(stock) for stock in group.stocks],
    )


def _theme_schema(theme: ThemeDefinition) -> ThemeResponse:
    return ThemeResponse(
        key=theme.key,
        label=theme.label,
    )
