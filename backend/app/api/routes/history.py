from dataclasses import replace
from datetime import datetime, timezone
from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_effective_user_id
from app.core.config import settings
from app.models.quote import CandleRecord
from app.schemas.analysis import (
    ComputedStockAnalysisResponse,
    StockAnalysisCitationResponse,
    StockAnalysisResponse,
    StockAnalysisSearchResultResponse,
)
from app.schemas.quote import (
    CandleResponse,
    ChartLayoutResponse,
    HistoryEnvelope,
    MovingAverageSeriesResponse,
    SmaPointResponse,
)
from app.schemas.stock import stock_to_response
from app.schemas.tw_insights import TWStockInsightsResponse
from app.schemas.us_insights import USStockInsightsResponse
from app.services.history_chart_service import get_history_chart
from app.services.key_stats_service import get_key_statistics
from app.services.moving_average import MovingAverageSeriesRecord, SmaPointRecord
from app.services.news_service import news_service
from app.services.quote_service import quote_service
from app.services.ai_providers import AIProvider
from app.services.stock_analysis_language import normalize_analysis_language
from app.services.stock_analysis_redis_cache import (
    CachedStockAnalysisPayload,
    get_cached_stock_analysis,
    set_cached_stock_analysis,
)
from app.services.stock_analysis_service import (
    StockAnalysisResult,
    apply_cached_news_context,
    stock_analysis_service,
)
from app.services.tw_insights_service import get_tw_stock_insights
from app.services.us_insights_service import get_us_stock_insights
from app.services.user_ai_provider_service import resolve_user_ai_provider


router = APIRouter(
    prefix="/stocks",
    tags=["history"],
    dependencies=[Depends(get_effective_user_id)],
)


@router.get("/sparklines")
def get_watchlist_sparklines(
    ids: str = Query(..., description="Comma-separated stock ids"),
    range_name: str = Query(default="1W", alias="range"),
) -> dict[str, ChartLayoutResponse | None]:
    """Batch sparkline chart layouts for the whole watchlist (#269)."""
    from app.services.chart_layout import build_chart_layout

    stock_ids = [item.strip() for item in ids.split(",") if item.strip()]
    batch = quote_service.get_sparkline_batch(stock_ids, range_name=range_name)
    result: dict[str, ChartLayoutResponse | None] = {}
    for stock_id, candles in batch.items():
        layout = build_chart_layout(candles) if candles else None
        result[stock_id] = ChartLayoutResponse(**layout) if layout else None
    return result


@router.get(
    "/{stock_id}/technical-indicators",
    responses={
        404: {"description": "Stock not found"},
        400: {"description": "Unsupported market for this endpoint"},
    },
)
def get_technical_indicators(stock_id: str) -> dict[str, object]:
    """Daily + completed-monthly MACD/KD for one TW stock Profile (#331).

    Stored-history only; reuses ``tw_research.indicators``. Does not start a
    research scan or upstream month backfill.
    """
    from app.core.endpoint_timing import endpoint_timing
    from app.services.stock_technical_indicators import (
        StockTechnicalIndicatorsError,
        get_stock_technical_indicators,
    )

    with endpoint_timing(
        endpoint="GET /api/stocks/{id}/technical-indicators",
        stock_id=stock_id,
        record_count=1,
        calendar_preload_attempted=True,
    ) as timing:
        try:
            result = get_stock_technical_indicators(stock_id)
        except StockTechnicalIndicatorsError as exc:
            if exc.code == "not_found":
                raise HTTPException(status_code=404, detail=exc.message) from exc
            raise HTTPException(status_code=400, detail=exc.message) from exc
        timing["rows_returned"] = 1
        timing["result"] = result
        return result


@router.get(
    "/{stock_id}/history",
    responses={
        404: {"description": "Stock not found"},
        502: {"description": "Official upstream temporarily unavailable"},
    },
)
def get_history(
    stock_id: str,
    range_name: str = Query(default="1D", alias="range"),
) -> HistoryEnvelope:
    try:
        payload = get_history_chart(stock_id, range_name)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if payload is None:
        raise HTTPException(status_code=404, detail="Stock not found")
    chart_layout = (
        ChartLayoutResponse(**payload.chart_layout) if payload.chart_layout else None
    )
    return HistoryEnvelope(
        stock=stock_to_response(payload.stock),
        range=range_name,
        candles=[_candle_schema(candle) for candle in payload.candles],
        chartLayout=chart_layout,
        movingAverages=_moving_averages_schema(payload.moving_averages),
    )


@router.get("/{stock_id}/key-statistics")
def get_stock_key_statistics(stock_id: str) -> dict[str, object]:
    data = get_key_statistics(stock_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Stock not found")
    return data


@router.get(
    "/{stock_id}/analysis",
    response_model=StockAnalysisResponse,
    responses={
        400: {"description": "Unsupported analysis language or AI provider"},
        404: {"description": "Stock not found"},
    },
)
def get_stock_analysis(
    stock_id: str,
    provider: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    language: str | None = Query(
        default=None,
        description=(
            "AI narrative language: en or zh-TW. "
            "Defaults to zh-TW when omitted (matches the app default)."
        ),
    ),
    user_id: str = Depends(get_effective_user_id),
) -> StockAnalysisResponse:
    try:
        normalized_language = normalize_analysis_language(language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    provider_override: AIProvider | None = None
    try:
        provider_override = resolve_user_ai_provider(user_id, provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    bucket = _stock_analysis_cache_bucket(provider_override)

    try:
        if refresh:
            result = _refresh_stock_analysis(
                stock_id,
                user_id,
                provider_override,
                bucket,
                normalized_language,
            )
        else:
            result = _read_stock_analysis(
                stock_id,
                user_id,
                provider_override,
                bucket,
                normalized_language,
            )
    except ValueError as exc:
        if str(exc) == "Stock not found":
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _stock_analysis_schema(result)


def _reserve_server_ai_budget(
    user_id: str,
    provider_override: AIProvider | None,
) -> bool:
    # Reserve a server-key slot before the provider call (#273).
    from app.services.user_quota_service import server_ai_provider_configured

    spend_server_key = provider_override is None and server_ai_provider_configured()
    if spend_server_key:
        from app.api.http_quota import raise_quota_http
        from app.services.rate_limit_service import RateLimitExceededError
        from app.services.user_quota_service import consume_server_ai_budget

        try:
            # Reserve before the provider so overlapping refreshes cannot
            # all pass a non-consuming check (#273).
            consume_server_ai_budget(user_id)
        except RateLimitExceededError as exc:
            raise_quota_http(exc)
    return spend_server_key


def _refresh_stock_analysis(
    stock_id: str,
    user_id: str,
    provider_override: AIProvider | None,
    bucket: str,
    normalized_language: str,
) -> StockAnalysisResult:
    spend_server_key = _reserve_server_ai_budget(user_id, provider_override)
    try:
        result = stock_analysis_service.analyze_stock(
            stock_id,
            provider_override=provider_override,
            run_ai=True,
            language=normalized_language,
            include_news=True,
        )
    except Exception:
        if spend_server_key:
            from app.services.user_quota_service import refund_server_ai_budget

            refund_server_ai_budget(user_id)
        raise
    if spend_server_key and not result.ai_analysis:
        from app.services.user_quota_service import refund_server_ai_budget

        refund_server_ai_budget(user_id)
    if result.ai_analysis:
        now = datetime.now(timezone.utc)
        set_cached_stock_analysis(
            user_id,
            stock_id,
            bucket,
            normalized_language,
            analyzed_at=now,
            ai_provider=result.ai_provider,
            ai_model=result.ai_model,
            ai_analysis=result.ai_analysis,
            citations=result.citations,
            search_results=result.search_results,
            recent_news_context=result.computed_data.recent_news_context,
        )
        result = cast(StockAnalysisResult, replace(result, analyzed_at=now))
    return result


def _read_stock_analysis(
    stock_id: str,
    user_id: str,
    provider_override: AIProvider | None,
    bucket: str,
    normalized_language: str,
) -> StockAnalysisResult:
    # Do not fetch live news on cache reads — that would mix a cached
    # narrative with newer headlines. News is restored from the cache
    # snapshot when a narrative exists.
    result = stock_analysis_service.analyze_stock(
        stock_id,
        provider_override=provider_override,
        run_ai=False,
        language=normalized_language,
        include_news=False,
    )
    cached = get_cached_stock_analysis(
        user_id,
        stock_id,
        bucket,
        normalized_language,
    )
    if cached is not None:
        result = _merge_cached_ai_into_result(result, cached)
    return result


@router.get("/{stock_id}/news")
def get_stock_news(stock_id: str) -> list[dict[str, str]]:
    stock = quote_service.get_stock(stock_id)
    if stock is None:
        raise HTTPException(status_code=404, detail="Stock not found")
    return [
        {
            "title": item.title,
            "url": item.url,
            "source": item.source,
            "publishedAt": item.published_at,
        }
        for item in news_service.get_recent_news(stock)
    ]


@router.get("/{stock_id}/tw-insights", response_model=TWStockInsightsResponse)
def get_tw_insights(stock_id: str) -> TWStockInsightsResponse:
    stock = quote_service.get_stock(stock_id)
    if stock is None:
        raise HTTPException(status_code=404, detail="Stock not found")
    if stock.market != "TW":
        raise HTTPException(
            status_code=404,
            detail="Taiwan insights are only available for TW stocks",
        )
    return TWStockInsightsResponse(**get_tw_stock_insights(stock))


@router.get("/{stock_id}/us-insights", response_model=USStockInsightsResponse)
def get_us_insights(stock_id: str) -> USStockInsightsResponse:
    stock = quote_service.get_stock(stock_id)
    if stock is None:
        raise HTTPException(status_code=404, detail="Stock not found")
    if stock.market != "US":
        raise HTTPException(
            status_code=404,
            detail="U.S. insights are only available for US stocks",
        )
    return USStockInsightsResponse(**get_us_stock_insights(stock))


def _candle_schema(candle: CandleRecord) -> CandleResponse:
    return CandleResponse(
        time=candle.time,
        open=candle.open,
        high=candle.high,
        low=candle.low,
        close=candle.close,
        volume=candle.volume,
    )


def _sma_point_schema(point: SmaPointRecord) -> SmaPointResponse:
    return SmaPointResponse(
        time=point.time,
        value=point.value,
        direction=point.direction,
    )


def _moving_averages_schema(
    series: MovingAverageSeriesRecord | None,
) -> MovingAverageSeriesResponse | None:
    if series is None:
        return None
    return MovingAverageSeriesResponse(
        sma10=[_sma_point_schema(point) for point in series.sma10],
        sma20=[_sma_point_schema(point) for point in series.sma20],
        sma60=[_sma_point_schema(point) for point in series.sma60],
    )


def _stock_analysis_cache_bucket(provider_override: AIProvider | None) -> str:
    if provider_override is not None:
        name = getattr(provider_override, "provider_name", "unknown")
        model = getattr(provider_override, "model_name", None) or ""
        return f"{name}:{model}"
    ap = (settings.ai_provider or "none").strip().lower()
    am = (settings.ai_model or "none").strip().lower()
    return f"env:{ap}:{am}"


def _merge_cached_ai_into_result(
    base: StockAnalysisResult,
    cached: CachedStockAnalysisPayload,
) -> StockAnalysisResult:
    return cast(
        StockAnalysisResult,
        replace(
            base,
            computed_data=apply_cached_news_context(
                base.computed_data,
                cached.recent_news_context,
            ),
            ai_provider=cached.ai_provider,
            ai_model=cached.ai_model,
            ai_analysis=cached.ai_analysis,
            citations=cached.citations,
            search_results=cached.search_results,
            analyzed_at=cached.analyzed_at,
        ),
    )


def _stock_analysis_analyzed_at_iso(result: StockAnalysisResult) -> str | None:
    value = result.analyzed_at
    if value is None:
        return None
    dt = value.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _stock_analysis_schema(result: StockAnalysisResult) -> StockAnalysisResponse:
    return StockAnalysisResponse(
        stockId=result.stock_id,
        ticker=result.ticker,
        language=result.language,
        computedData=ComputedStockAnalysisResponse(
            ticker=result.computed_data.ticker,
            companyName=result.computed_data.company_name,
            currency=result.computed_data.currency,
            sector=result.computed_data.sector,
            industry=result.computed_data.industry,
            marketCap=result.computed_data.market_cap,
            trailingPe=result.computed_data.trailing_pe,
            forwardPe=result.computed_data.forward_pe,
            currentPrice=result.computed_data.current_price,
            return1mPercent=result.computed_data.return_1m_percent,
            return3mPercent=result.computed_data.return_3m_percent,
            return6mPercent=result.computed_data.return_6m_percent,
            return1yPercent=result.computed_data.return_1y_percent,
            sma50=result.computed_data.sma_50,
            sma200=result.computed_data.sma_200,
            priceVsSma50Percent=result.computed_data.price_vs_sma_50_percent,
            priceVsSma200Percent=result.computed_data.price_vs_sma_200_percent,
            rsi14=result.computed_data.rsi_14,
            volatility30dAnnualized=result.computed_data.volatility_30d_annualized,
            maxDrawdown1yPercent=result.computed_data.max_drawdown_1y_percent,
            averageVolume30d=result.computed_data.average_volume_30d,
            technicalAnalysis=result.computed_data.technical_analysis,
            institutionalAnalysis=result.computed_data.institutional_analysis,
            fundamentalOutlook=result.computed_data.fundamental_outlook,
            recentNewsContext=result.computed_data.recent_news_context,
        ),
        aiProvider=result.ai_provider,
        aiModel=result.ai_model,
        aiAnalysis=result.ai_analysis,
        analyzedAt=_stock_analysis_analyzed_at_iso(result),
        citations=[
            StockAnalysisCitationResponse(
                url=item.url,
                title=item.title,
                source=item.source,
                publishedAt=item.published_at,
            )
            for item in result.citations
        ],
        searchResults=[
            StockAnalysisSearchResultResponse(
                title=item.title,
                url=item.url,
                source=item.source,
            )
            for item in result.search_results
        ],
        warnings=list(result.warnings),
        errors=list(result.errors),
    )
