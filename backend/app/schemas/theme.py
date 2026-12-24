from pydantic import BaseModel

from app.schemas.stock import StockResponse


class ThemeResponse(BaseModel):
    key: str
    label: str


class ThemeListItemResponse(ThemeResponse):
    labelEn: str | None = None


class ThemeStocksResponse(BaseModel):
    theme: ThemeResponse
    stocks: list[StockResponse]
