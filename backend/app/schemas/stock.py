from pydantic import BaseModel

from app.models.stock import StockRecord


class StockResponse(BaseModel):
    id: str
    market: str
    symbol: str
    name: str
    exchange: str
    currency: str
    timezone: str
    nameEn: str | None = None
    nameZhTw: str | None = None


def stock_to_response(stock: StockRecord) -> StockResponse:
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
