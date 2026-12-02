from datetime import datetime
from threading import Lock
from zoneinfo import ZoneInfo

import pytest

from app.models.quote import CandleRecord
from app.services import key_stats_service
from app.services.quote_service import quote_service
from tests.support import quote_record, stock_record


def _patch_common(monkeypatch, stock, quote, *, finnhub_enrich=None) -> None:
    monkeypatch.setattr(quote_service, "get_stock", lambda stock_id: stock)
    monkeypatch.setattr(quote_service, "get_quote", lambda stock_id: quote)
    monkeypatch.setattr(key_stats_service, "_us_from_yahoo", lambda current_stock, base: dict(base))
    monkeypatch.setattr(key_stats_service, "_tw_from_candles", lambda current_stock, base: dict(base))
    monkeypatch.setattr(
        key_stats_service,
        "_finnhub_enrich",
        finnhub_enrich or (lambda payload, current_stock: dict(payload)),
    )


def test_get_key_statistics_uses_twse_official_daily_pe(monkeypatch) -> None:
    stock = stock_record(
        "TW:2330",
        market="TW",
        symbol="2330",
        name="台積電",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:2330",
        last_price=945.0,
        change=5.0,
        change_percent=0.53,
        previous_close=940.0,
        timestamp="2026-07-03T13:30:00+08:00",
        is_market_open=False,
        open_price=942.0,
        high=948.0,
        low=938.0,
        volume=123_456,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_twse_daily_pe_snapshot",
        lambda target_day: (
            {"2330": {"peRatio": 32.87, "peStatus": None, "priceUsed": 2445.0}},
            "2026-07-03",
        ),
    )

    payload = key_stats_service.get_key_statistics("TW:2330")

    assert payload is not None
    assert payload["peRatio"] == 32.87
    assert payload["peTtm"] == 32.87
    assert payload["peRatioType"] == "official_daily"
    assert payload["peRatioSource"] == "TWSE official daily P/E"
    assert payload["priceUsed"] == 2445.0
    assert payload["priceAsOf"] == "2026-07-03"
    assert payload["valuationAsOf"] == "2026-07-03"
    assert payload["valuationWarning"] is None


def test_get_key_statistics_uses_tpex_official_daily_pe(monkeypatch) -> None:
    stock = stock_record(
        "TW:3293",
        market="TW",
        symbol="3293",
        name="鈊象",
        exchange="TPEx",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:3293",
        last_price=796.0,
        change=3.0,
        change_percent=0.38,
        previous_close=793.0,
        timestamp="2026-07-03T13:30:00+08:00",
        is_market_open=False,
        open_price=790.0,
        high=800.0,
        low=788.0,
        volume=20_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_tpex_daily_pe_snapshot",
        lambda target_day: (
            {"3293": {"peRatio": 19.74, "peStatus": None, "priceUsed": None}},
            "2026-07-03",
        ),
    )

    payload = key_stats_service.get_key_statistics("TW:3293")

    assert payload is not None
    assert payload["peRatio"] == 19.74
    assert payload["peTtm"] == 19.74
    assert payload["peRatioType"] == "official_daily"
    assert payload["peRatioSource"] == "TPEx official daily P/E"
    assert payload["priceUsed"] is None
    assert payload["valuationAsOf"] == "2026-07-03"
    assert payload["valuationWarning"] is None


def test_get_key_statistics_uses_provider_supplied_us_trailing_pe(monkeypatch) -> None:
    stock = stock_record(
        "US:AAPL",
        market="US",
        symbol="AAPL",
        name="Apple Inc.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    quote = quote_record(
        "US:AAPL",
        last_price=210.5,
        change=1.5,
        change_percent=0.72,
        previous_close=209.0,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=208.5,
        high=211.2,
        low=207.9,
        volume=75_000_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_load_yfinance_info",
        lambda current_stock: {
            "quoteType": "EQUITY",
            "trailingPE": 29.4,
            "trailingEps": 7.15,
        },
    )

    payload = key_stats_service.get_key_statistics("US:AAPL")

    assert payload is not None
    assert payload["peRatio"] == 29.4
    assert payload["peTtm"] == 29.4
    assert payload["peRatioType"] == "provider_ttm"
    assert payload["peRatioSource"] == "Yahoo Finance trailing P/E"
    assert payload["epsTtm"] == 7.15
    assert payload["valuationAsOf"] == "2026-07-03"
    assert payload["valuationWarning"] is None


def test_get_key_statistics_calculates_us_pe_from_latest_price_and_eps(monkeypatch) -> None:
    stock = stock_record(
        "US:MSFT",
        market="US",
        symbol="MSFT",
        name="Microsoft Corporation",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    quote = quote_record(
        "US:MSFT",
        last_price=125.0,
        change=2.0,
        change_percent=1.63,
        previous_close=123.0,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=122.5,
        high=126.0,
        low=121.8,
        volume=30_000_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_load_yfinance_info",
        lambda current_stock: {
            "quoteType": "EQUITY",
            "trailingEps": 5.0,
        },
    )

    payload = key_stats_service.get_key_statistics("US:MSFT")

    assert payload is not None
    assert payload["peRatio"] == 25.0
    assert payload["peTtm"] == 25.0
    assert payload["peRatioType"] == "calculated_ttm"
    assert payload["peRatioSource"] == "Calculated from latest price and EPS TTM"
    assert payload["priceUsed"] == 125.0
    assert payload["priceAsOf"] == "2026-07-03"
    assert payload["epsTtm"] == 5.0
    assert payload["valuationWarning"] is None


def test_get_key_statistics_returns_warning_for_bad_us_eps(monkeypatch) -> None:
    stock = stock_record(
        "US:TSLA",
        market="US",
        symbol="TSLA",
        name="Tesla, Inc.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    quote = quote_record(
        "US:TSLA",
        last_price=180.0,
        change=-1.0,
        change_percent=-0.55,
        previous_close=181.0,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=182.0,
        high=183.5,
        low=179.1,
        volume=40_000_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_load_yfinance_info",
        lambda current_stock: {
            "quoteType": "EQUITY",
            "trailingEps": 0,
        },
    )

    payload = key_stats_service.get_key_statistics("US:TSLA")

    assert payload is not None
    assert payload["peRatio"] is None
    assert payload["peTtm"] is None
    assert payload["valuationWarning"] == "P/E could not be calculated because EPS TTM was missing or non-positive."


def test_get_key_statistics_rejects_etf_valuation(monkeypatch) -> None:
    stock = stock_record(
        "US:VTI",
        market="US",
        symbol="VTI",
        name="Vanguard Total Stock Market ETF",
        exchange="NYSEARCA",
        currency="USD",
        timezone="America/New_York",
    )
    quote = quote_record(
        "US:VTI",
        last_price=300.0,
        change=0.5,
        change_percent=0.17,
        previous_close=299.5,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=299.0,
        high=301.0,
        low=298.4,
        volume=5_000_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_load_yfinance_info",
        lambda current_stock: {
            "quoteType": "ETF",
            "trailingPE": 18.0,
            "trailingEps": 12.0,
        },
    )

    payload = key_stats_service.get_key_statistics("US:VTI")

    assert payload is not None
    assert payload["peRatio"] is None
    assert payload["peTtm"] is None
    assert payload["valuationWarning"] == "P/E is not reported for ETF or fund instruments."


def test_get_key_statistics_reports_malformed_official_pe(monkeypatch) -> None:
    stock = stock_record(
        "TW:2330",
        market="TW",
        symbol="2330",
        name="台積電",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:2330",
        last_price=945.0,
        change=5.0,
        change_percent=0.53,
        previous_close=940.0,
        timestamp="2026-07-03T13:30:00+08:00",
        is_market_open=False,
        open_price=942.0,
        high=948.0,
        low=938.0,
        volume=123_456,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_twse_daily_pe_snapshot",
        lambda target_day: (
            {"2330": {"peRatio": None, "peStatus": "malformed", "priceUsed": None}},
            "2026-07-03",
        ),
    )

    payload = key_stats_service.get_key_statistics("TW:2330")

    assert payload is not None
    assert payload["peRatio"] is None
    assert payload["peTtm"] is None
    assert payload["valuationAsOf"] == "2026-07-03"
    assert payload["valuationWarning"] == "TWSE official daily P/E returned a malformed P/E value."


def test_get_key_statistics_uses_finnhub_provider_trailing_pe(monkeypatch) -> None:
    stock = stock_record(
        "US:AAPL",
        market="US",
        symbol="AAPL",
        name="Apple Inc.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    quote = quote_record(
        "US:AAPL",
        last_price=210.5,
        change=1.5,
        change_percent=0.72,
        previous_close=209.0,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=208.5,
        high=211.2,
        low=207.9,
        volume=75_000_000,
    )

    def finnhub_enrich(payload, current_stock):
        enriched = dict(payload)
        enriched["peTtm"] = 31.5
        enriched["epsTtm"] = 6.8
        return enriched

    def yfinance_should_not_load(_current_stock):
        raise AssertionError("yfinance should not load when Finnhub P/E is available")

    _patch_common(monkeypatch, stock, quote, finnhub_enrich=finnhub_enrich)
    monkeypatch.setattr(key_stats_service, "_load_yfinance_info", yfinance_should_not_load)

    payload = key_stats_service.get_key_statistics("US:AAPL")

    assert payload is not None
    assert payload["peRatio"] == 31.5
    assert payload["peTtm"] == 31.5
    assert payload["peRatioType"] == "provider_ttm"
    assert payload["peRatioSource"] == "Finnhub stock metric"
    assert payload["epsTtm"] == 6.8
    assert payload["valuationWarning"] is None


def test_get_key_statistics_returns_warning_for_negative_us_eps(monkeypatch) -> None:
    stock = stock_record(
        "US:XYZ",
        market="US",
        symbol="XYZ",
        name="Example Corp.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    quote = quote_record(
        "US:XYZ",
        last_price=12.0,
        change=-0.5,
        change_percent=-4.0,
        previous_close=12.5,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=12.4,
        high=12.6,
        low=11.8,
        volume=1_000_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_load_yfinance_info",
        lambda current_stock: {
            "quoteType": "EQUITY",
            "trailingEps": -2.5,
        },
    )

    payload = key_stats_service.get_key_statistics("US:XYZ")

    assert payload is not None
    assert payload["peRatio"] is None
    assert payload["peTtm"] is None
    assert payload["epsTtm"] == -2.5
    assert payload["valuationWarning"] == "P/E could not be calculated because EPS TTM was missing or non-positive."


def test_get_key_statistics_rejects_tw_etf_valuation(monkeypatch) -> None:
    stock = stock_record(
        "TW:0050",
        market="TW",
        symbol="0050",
        name="元大台灣50",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:0050",
        last_price=180.0,
        change=1.0,
        change_percent=0.56,
        previous_close=179.0,
        timestamp="2026-07-03T13:30:00+08:00",
        is_market_open=False,
        open_price=179.5,
        high=181.0,
        low=178.5,
        volume=50_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_twse_daily_pe_snapshot",
        lambda target_day: (
            {"0050": {"peRatio": None, "peStatus": "missing", "priceUsed": None}},
            "2026-07-03",
        ),
    )

    payload = key_stats_service.get_key_statistics("TW:0050")

    assert payload is not None
    assert payload["peRatio"] is None
    assert payload["peTtm"] is None
    assert payload["valuationAsOf"] == "2026-07-03"
    assert payload["valuationWarning"] == "P/E is not reported for ETF or fund instruments."


def test_tw_from_candles_tolerates_history_outages(monkeypatch) -> None:
    stock = stock_record(
        "TW:6488",
        market="TW",
        symbol="6488",
        name="環球晶",
        exchange="TPEx",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:6488",
        last_price=950.0,
        change=5.0,
        change_percent=0.53,
        previous_close=945.0,
        timestamp="2026-07-03T13:30:00+08:00",
        is_market_open=False,
        open_price=946.0,
        high=955.0,
        low=940.0,
        volume=1_000_000,
    )
    monkeypatch.setattr(quote_service, "get_stock", lambda stock_id: stock)
    monkeypatch.setattr(quote_service, "get_quote", lambda stock_id: quote)

    def failing_history(stock_id: str, range_name: str):
        raise RuntimeError(
            "Taiwan daily history temporarily unavailable for TW:6488 (TPEx)"
        )

    monkeypatch.setattr(quote_service, "get_history", failing_history)
    monkeypatch.setattr(
        key_stats_service,
        "_finnhub_enrich",
        lambda payload, current_stock: dict(payload),
    )
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_tpex_daily_pe_snapshot",
        lambda target_day: (
            {"6488": {"peRatio": 12.5, "peStatus": None, "priceUsed": 950.0}},
            "2026-07-03",
        ),
    )

    payload = key_stats_service.get_key_statistics("TW:6488")

    assert payload is not None
    assert payload["open"] == pytest.approx(946.0)
    assert payload["volume"] == 1_000_000
    assert payload["fiftyTwoWeekLow"] is None
    assert payload["avgVolume10d"] is None
    assert payload["peRatio"] == pytest.approx(12.5)


def test_tw_from_candles_excludes_a_forming_session_from_volume_and_range(monkeypatch) -> None:
    stock = stock_record(
        "TW:2330",
        market="TW",
        symbol="2330",
        name="台積電",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    completed = [
        CandleRecord(
            time=f"2026-06-{day:02d}T13:30:00+08:00",
            open=100,
            high=101,
            low=99,
            close=100,
            volume=100,
        )
        for day in range(1, 11)
    ]
    forming = CandleRecord(
        time="2026-07-13T13:30:00+08:00",
        open=100,
        high=999,
        low=90,
        close=100,
        volume=5_000,
    )
    monkeypatch.setattr(
        quote_service,
        "get_history",
        lambda stock_id, range_name, limit=None: (stock, completed + [forming]),
    )
    monkeypatch.setattr(
        "app.services.moving_average.market_local_time",
        lambda market, current=None: datetime(2026, 7, 13, 11, 0, tzinfo=ZoneInfo("Asia/Taipei")),
    )

    payload = key_stats_service._tw_from_candles(stock, {})

    assert payload["avgVolume10d"] == 100
    assert payload["fiftyTwoWeekHigh"] == 101
    assert payload["fiftyTwoWeekLow"] == 99


@pytest.mark.parametrize(
    ("raw_value", "expected_pe", "expected_status"),
    [
        ("18.42", 18.42, None),
        ("1,234.56", 1234.56, None),
        ("--", None, "missing"),
        ("N/A", None, "missing"),
        ("", None, "missing"),
        ("not-a-number", None, "malformed"),
    ],
)
def test_parse_official_pe_value_handles_localized_numeric_fields(
    raw_value: str,
    expected_pe: float | None,
    expected_status: str | None,
) -> None:
    pe_ratio, pe_status = key_stats_service._parse_official_pe_value(raw_value)

    assert pe_ratio == expected_pe
    assert pe_status == expected_status


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("1,234.50", 1234.5),
        ("--", None),
        ("N/A", None),
    ],
)
def test_parse_number_handles_official_field_markers(raw_value: str, expected: float | None) -> None:
    assert key_stats_service._parse_number(raw_value) == expected


def test_get_key_statistics_ignores_non_finite_yfinance_values(monkeypatch) -> None:
    stock = stock_record(
        "US:XYZ",
        market="US",
        symbol="XYZ",
        name="Example Corp.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    quote = quote_record(
        "US:XYZ",
        last_price=12.0,
        change=-0.5,
        change_percent=-4.0,
        previous_close=12.5,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=12.4,
        high=12.6,
        low=11.8,
        volume=1_000_000,
    )
    _patch_common(monkeypatch, stock, quote)
    monkeypatch.setattr(
        key_stats_service,
        "_load_yfinance_info",
        lambda current_stock: {
            "quoteType": "EQUITY",
            "trailingPE": float("nan"),
            "trailingEps": float("nan"),
        },
    )

    payload = key_stats_service.get_key_statistics("US:XYZ")

    assert payload is not None
    assert payload["peRatio"] is None
    assert payload["peTtm"] is None
    assert payload["epsTtm"] is None
    assert payload["valuationWarning"] == "P/E could not be calculated because EPS TTM was missing or non-positive."


@pytest.mark.parametrize("raw_value", [float("nan"), float("inf"), float("-inf")])
def test_parse_number_rejects_non_finite_numeric_values(raw_value: float) -> None:
    assert key_stats_service._parse_number(raw_value) is None


@pytest.fixture
def _clear_yfinance_info_cache():
    key_stats_service._yfinance_info_cache.clear()
    yield
    key_stats_service._yfinance_info_cache.clear()


def test_load_yfinance_info_uses_ttl_cache_and_refetches_after_expiry(
    monkeypatch,
    _clear_yfinance_info_cache,
) -> None:
    stock = stock_record(
        "US:AAA",
        market="US",
        symbol="AAA",
        name="Alpha Corp.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    call_count = {"count": 0}
    current_time = {"value": 1_000_000.0}

    def fake_fetch(current_stock):  # noqa: ARG001
        call_count["count"] += 1
        return {"quoteType": "EQUITY", "trailingPE": call_count["count"]}

    monkeypatch.setattr(key_stats_service, "_fetch_yfinance_info_uncached", fake_fetch)
    monkeypatch.setattr(key_stats_service.time, "time", lambda: current_time["value"])

    first = key_stats_service._load_yfinance_info(stock)
    second = key_stats_service._load_yfinance_info(stock)
    current_time["value"] += key_stats_service._YFINANCE_INFO_TTL_SECONDS + 1
    third = key_stats_service._load_yfinance_info(stock)

    assert first == {"quoteType": "EQUITY", "trailingPE": 1}
    assert second == first
    assert third == {"quoteType": "EQUITY", "trailingPE": 2}
    assert call_count["count"] == 2


def test_preload_yfinance_info_warms_pending_us_symbols_in_parallel(
    monkeypatch,
    _clear_yfinance_info_cache,
) -> None:
    stocks = [
        stock_record(
            f"US:{symbol}",
            market="US",
            symbol=symbol,
            name=f"{symbol} Inc.",
            exchange="NASDAQ",
            currency="USD",
            timezone="America/New_York",
        )
        for symbol in ("AAA", "BBB", "CCC")
    ]
    fetch_calls: list[str] = []
    calls_lock = Lock()

    def fake_fetch(current_stock):
        with calls_lock:
            fetch_calls.append(current_stock.symbol)
        return {"quoteType": "EQUITY", "trailingPE": 10.0}

    monkeypatch.setattr(key_stats_service, "_fetch_yfinance_info_uncached", fake_fetch)

    key_stats_service.preload_yfinance_info(stocks)

    # Warming runs in parallel, so completion order is not deterministic.
    assert sorted(fetch_calls) == ["AAA", "BBB", "CCC"]
    assert key_stats_service._load_yfinance_info(stocks[0]) == {
        "quoteType": "EQUITY",
        "trailingPE": 10.0,
    }


def test_yfinance_info_cache_evicts_oldest_entries_when_max_size_exceeded(
    monkeypatch,
    _clear_yfinance_info_cache,
) -> None:
    current_time = {"value": 1_000_000.0}
    monkeypatch.setattr(key_stats_service, "_YFINANCE_INFO_MAX_SIZE", 2)
    monkeypatch.setattr(key_stats_service.time, "time", lambda: current_time["value"])

    key_stats_service._write_yfinance_info_cache("AAA", {"trailingPE": 1.0})
    current_time["value"] += 1
    key_stats_service._write_yfinance_info_cache("BBB", {"trailingPE": 2.0})
    current_time["value"] += 1
    key_stats_service._write_yfinance_info_cache("CCC", {"trailingPE": 3.0})

    assert "AAA" not in key_stats_service._yfinance_info_cache
    assert "BBB" in key_stats_service._yfinance_info_cache
    assert "CCC" in key_stats_service._yfinance_info_cache


def test_get_valuation_snapshots_preloads_us_yfinance_once(monkeypatch) -> None:
    us_stock = stock_record(
        "US:AAA",
        market="US",
        symbol="AAA",
        name="Alpha Corp.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    tw_stock = stock_record(
        "TW:2330",
        market="TW",
        symbol="2330",
        name="台積電",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    us_quote = quote_record(
        "US:AAA",
        last_price=10.0,
        change=0.5,
        change_percent=5.0,
        previous_close=9.5,
        timestamp="2026-07-03T16:00:00-04:00",
        is_market_open=False,
        open_price=9.6,
        high=10.2,
        low=9.4,
        volume=1_000_000,
    )
    tw_quote = quote_record(
        "TW:2330",
        last_price=945.0,
        change=5.0,
        change_percent=0.53,
        previous_close=940.0,
        timestamp="2026-07-03T13:30:00+08:00",
        is_market_open=False,
        open_price=942.0,
        high=948.0,
        low=938.0,
        volume=123_456,
    )
    preload_calls: list[list] = []

    def fake_preload(stocks):
        preload_calls.append(list(stocks))

    monkeypatch.setattr(key_stats_service, "preload_yfinance_info", fake_preload)
    monkeypatch.setattr(
        key_stats_service,
        "get_valuation_snapshot",
        lambda stock, quote: {"peRatio": 12.0, "stockId": stock.id},  # noqa: ARG005
    )

    snapshots = key_stats_service.get_valuation_snapshots(
        [(us_stock, us_quote), (tw_stock, tw_quote)]
    )

    assert preload_calls == [[us_stock]]
    assert snapshots["US:AAA"]["peRatio"] == 12.0
    assert snapshots["TW:2330"]["peRatio"] == 12.0


def test_get_key_statistics_returns_empty_quote_fields_on_cold_cache(monkeypatch) -> None:
    """Known stock with no cached quote must not look like 'Stock not found' (#275)."""
    stock = stock_record(
        "US:AAPL",
        market="US",
        symbol="AAPL",
        name="Apple Inc.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
        name_en="Apple Inc.",
    )
    _patch_common(monkeypatch, stock, None)

    payload = key_stats_service.get_key_statistics("US:AAPL")

    assert payload is not None
    assert payload["lastPrice"] is None
    assert payload["previousClose"] is None
    assert payload["volume"] is None


def test_pe_snapshot_does_not_cache_transient_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    from app.services import key_stats_service

    key_stats_service.clear_official_pe_snapshot_cache()
    calls = {"n": 0}

    def fake_fetch(*_a, **_k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise key_stats_service._PeFetchTransient("timeout")
        return {
            "stat": "OK",
            "date": "20240628",
            "fields": ["證券代號", "本益比", "收盤價", "股價淨值比", "殖利率(%)"],
            "data": [["2330", "20", "100", "1.5", "2.0"]],
        }

    monkeypatch.setattr(key_stats_service, "_fetch_official_pe_json", fake_fetch)
    day = date(2024, 6, 28)
    with pytest.raises(key_stats_service._PeFetchTransient):
        key_stats_service._fetch_twse_daily_pe_snapshot(day)
    # Short negative cache: same (board, day) does not re-hit the network.
    with pytest.raises(key_stats_service._PeFetchTransient):
        key_stats_service._fetch_twse_daily_pe_snapshot(day)
    assert calls["n"] == 1
    key_stats_service.clear_official_pe_snapshot_cache()
    second = key_stats_service._fetch_twse_daily_pe_snapshot(day)
    assert second is not None
    assert "2330" in second[0]
    assert calls["n"] == 2
    # Success cache still works after a real fetch.
    assert key_stats_service._fetch_twse_daily_pe_snapshot(day) is not None
    assert calls["n"] == 2
    key_stats_service.clear_official_pe_snapshot_cache()


def test_pe_snapshot_caches_definitive_no_data(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    from app.services import key_stats_service

    key_stats_service.clear_official_pe_snapshot_cache()
    calls = {"n": 0}

    def fake_fetch(*_a, **_k):
        calls["n"] += 1
        return {"stat": "抱歉，查無資料！"}

    monkeypatch.setattr(key_stats_service, "_fetch_official_pe_json", fake_fetch)
    day = date(2024, 1, 1)
    assert key_stats_service._fetch_twse_daily_pe_snapshot(day) is None
    assert key_stats_service._fetch_twse_daily_pe_snapshot(day) is None
    assert calls["n"] == 1
    key_stats_service.clear_official_pe_snapshot_cache()


def test_tpex_pe_snapshot_parses_pb_and_dividend_yield(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live peQryDate fields include 殖利率(%) and 股價淨值比 (#362 Post-D1)."""
    from datetime import date

    from app.services import key_stats_service

    key_stats_service.clear_official_pe_snapshot_cache()

    def fake_fetch(*_a, **_k):
        return {
            "stat": "ok",
            "date": "20240628",
            "tables": [
                {
                    "fields": [
                        "股票代號",
                        "公司名稱",
                        "本益比",
                        "每股股利",
                        "股利年度",
                        "殖利率(%)",
                        "股價淨值比",
                        "財報年/季",
                    ],
                    "data": [["3293", "鈊象", "19.74", "6.5", "113", "3.10", "4.25", "113/1"]],
                }
            ],
        }

    monkeypatch.setattr(key_stats_service, "_fetch_official_pe_json", fake_fetch)
    day = date(2024, 6, 28)
    snapshot = key_stats_service._fetch_tpex_daily_pe_snapshot(day)
    assert snapshot is not None
    row = snapshot[0]["3293"]
    assert row["peRatio"] == 19.74
    assert row["pbRatio"] == 4.25
    assert row["dividendYieldPercent"] == 3.10
    assert row["priceUsed"] is None
    key_stats_service.clear_official_pe_snapshot_cache()


def test_tw_valuation_transient_pe_sets_retryable_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transient PE fetch must not look like official_pe_unavailable (#362)."""
    from app.services import key_stats_service

    stock = stock_record(
        "TW:2330",
        market="TW",
        symbol="2330",
        name="台積電",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:2330",
        last_price=100.0,
        change=0.0,
        change_percent=0.0,
        previous_close=100.0,
        timestamp="2024-06-28T13:30:00+08:00",
        is_market_open=False,
    )

    def boom(_day):
        raise key_stats_service._PeFetchTransient("upstream timed out") from TimeoutError(
            "upstream timed out"
        )

    monkeypatch.setattr(key_stats_service, "_fetch_twse_daily_pe_snapshot", boom)
    out, handled = key_stats_service._apply_tw_official_valuation({}, stock, quote)
    assert handled is True
    assert out.get("peRatio") is None
    warning = str(out.get("valuationWarning") or "")
    assert warning.startswith("transient_timeout:") or "timeout" in warning.lower()
    assert "official_pe_unavailable" not in warning


def test_tw_valuation_blank_pe_cell_is_authoritative_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stock = stock_record(
        "TW:3363",
        market="TW",
        symbol="3363",
        name="测试",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:3363",
        last_price=10.0,
        change=0.0,
        change_percent=0.0,
        previous_close=10.0,
        timestamp="2024-06-28T13:30:00+08:00",
        is_market_open=False,
    )

    def fake_snapshot(_day):
        return (
            {
                "3363": {
                    "peRatio": None,
                    "peStatus": "missing",
                    "priceUsed": 10.0,
                    "pbRatio": 1.2,
                    "dividendYieldPercent": 0.0,
                }
            },
            "2024-06-28",
        )

    monkeypatch.setattr(key_stats_service, "_fetch_twse_daily_pe_snapshot", fake_snapshot)
    out, handled = key_stats_service._apply_tw_official_valuation({}, stock, quote)
    assert handled is True
    assert out.get("peRatio") is None
    assert out.get("pbRatio") == 1.2
    warning = str(out.get("valuationWarning") or "")
    assert "did not report a usable P/E" in warning
    assert "peStatus=missing" in warning


def test_pe_snapshot_deadline_exceeded_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    from app.services import key_stats_service
    from app.services.collector_deadline import CollectorDeadlineExceeded

    key_stats_service.clear_official_pe_snapshot_cache()
    calls = {"n": 0}

    def fake_fetch(*_a, **_k):
        calls["n"] += 1
        raise CollectorDeadlineExceeded("collector_deadline_exceeded")

    monkeypatch.setattr(key_stats_service, "_fetch_official_pe_json", fake_fetch)
    day = date(2024, 6, 28)
    with pytest.raises(CollectorDeadlineExceeded):
        key_stats_service._fetch_twse_daily_pe_snapshot(day)
    with pytest.raises(CollectorDeadlineExceeded):
        key_stats_service._fetch_twse_daily_pe_snapshot(day)
    assert calls["n"] == 2
    key_stats_service.clear_official_pe_snapshot_cache()


def test_rate_limited_pe_stops_weekday_loop_and_neg_caches_board_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5 symbols under mocked 429 → at most 1 request per (board, day)."""
    from collections import Counter
    from datetime import date

    from app.services import key_stats_service
    from app.services.http_client import HttpFetchError

    key_stats_service.clear_official_pe_snapshot_cache()
    day_counts: Counter[str] = Counter()

    def fake_fetch(url, **_kwargs):
        # resource day is embedded in the TWSE query string as YYYYMMDD.
        marker = "date="
        idx = url.find(marker)
        day_key = url[idx + len(marker) : idx + len(marker) + 8] if idx >= 0 else url
        day_counts[day_key] += 1
        raise key_stats_service._PeFetchTransient(
            "rate_limited:HTTP429"
        ) from HttpFetchError(
            "HTTP 429",
            status_code=429,
            classification="rate_limited",
            retry_after_seconds=30,
        )

    monkeypatch.setattr(key_stats_service, "_fetch_official_pe_json", fake_fetch)

    quote = quote_record(
        "TW:2330",
        last_price=100.0,
        change=0.0,
        change_percent=0.0,
        previous_close=100.0,
        timestamp="2024-06-28T13:30:00+08:00",
        is_market_open=False,
    )
    symbols = ["2330", "2317", "2454", "2303", "2881"]
    for sym in symbols:
        stock = stock_record(
            f"TW:{sym}",
            market="TW",
            symbol=sym,
            name=sym,
            exchange="TWSE",
            currency="TWD",
            timezone="Asia/Taipei",
        )
        out, handled = key_stats_service._apply_tw_official_valuation({}, stock, quote)
        assert handled is True
        warning = str(out.get("valuationWarning") or "")
        assert "rate_limited" in warning or "429" in warning or "negative_cache" in warning

    assert day_counts, "expected at least one upstream attempt"
    assert max(day_counts.values()) == 1
    # 429 breaks the weekday loop on the first real miss, so only one day is hit.
    assert len(day_counts) == 1
    key_stats_service.clear_official_pe_snapshot_cache()


def test_all_weekdays_no_data_uses_no_recent_snapshot_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import key_stats_service

    key_stats_service.clear_official_pe_snapshot_cache()
    stock = stock_record(
        "TW:2330",
        market="TW",
        symbol="2330",
        name="台積電",
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )
    quote = quote_record(
        "TW:2330",
        last_price=100.0,
        change=0.0,
        change_percent=0.0,
        previous_close=100.0,
        timestamp="2024-06-28T13:30:00+08:00",
        is_market_open=False,
    )
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_twse_daily_pe_snapshot",
        lambda _day: None,
    )
    out, handled = key_stats_service._apply_tw_official_valuation({}, stock, quote)
    assert handled is True
    assert out.get("valuationWarning") == "official_pe_no_recent_snapshot"
    key_stats_service.clear_official_pe_snapshot_cache()


def test_finnhub_http_timeout_capped_to_remaining_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import key_stats_service
    from app.services.collector_deadline import collector_deadline_scope

    captured: list[float] = []

    class _Resp:
        def read(self):
            return b'{"ok":true}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):  # noqa: ANN001
        del request
        captured.append(float(timeout))
        return _Resp()

    monkeypatch.setattr(key_stats_service, "urlopen", fake_urlopen)
    clock = {"now": 100.0}
    with collector_deadline_scope(100.0 + 3.0, lambda: clock["now"]):
        assert key_stats_service._http_get_json_url("https://finnhub.io/api/v1/x") == {
            "ok": True
        }
    assert captured
    assert captured[0] <= 3.0 + 1e-6


def _twse_stock(symbol: str):
    return stock_record(
        f"TW:{symbol}",
        market="TW",
        symbol=symbol,
        name=symbol,
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )


def _twse_quote():
    return quote_record(
        "TW:2330",
        last_price=100.0,
        change=0.0,
        change_percent=0.0,
        previous_close=100.0,
        timestamp="2024-06-28T13:30:00+08:00",
        is_market_open=False,
    )


def test_real_429_keeps_retry_after_and_never_persists_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real HttpFetchError text embeds the URL; the reason must come from the status."""
    from app.services import http_client
    from app.services.http_client import HttpFetchError

    key_stats_service.clear_official_pe_snapshot_cache()

    def fake_fetch_json(url, **_kwargs):
        raise HttpFetchError(
            f"Retryable HTTP 429 from {url}",
            status_code=429,
            classification="rate_limited",
            retry_after_seconds=30,
        )

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)
    out, handled = key_stats_service._apply_tw_official_valuation(
        {}, _twse_stock("2330"), _twse_quote()
    )
    assert handled is True
    warning = str(out.get("valuationWarning") or "")
    assert warning.startswith("rate_limited:HTTP429:HttpFetchError")
    assert "retry_after=30" in warning
    assert "://" not in warning
    assert "twse.com.tw" not in warning
    key_stats_service.clear_official_pe_snapshot_cache()


def test_negative_cache_hit_for_5xx_stays_retryable_with_one_request_per_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A batch mate served from the negative cache must not become a permanent partial."""
    from collections import Counter

    from app.services import http_client
    from app.services.http_client import HttpFetchError
    from app.services.tw_research.first_pass import (
        classify_field_reason,
        field_reason_is_retryable,
    )

    key_stats_service.clear_official_pe_snapshot_cache()
    calls: Counter[str] = Counter()

    def fake_fetch_json(url, **_kwargs):
        calls[url] += 1
        raise HttpFetchError(
            f"Retryable HTTP 503 from {url}",
            status_code=503,
            classification="http_error",
        )

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)
    warnings = []
    for symbol in ("2330", "2317", "2454"):
        out, handled = key_stats_service._apply_tw_official_valuation(
            {}, _twse_stock(symbol), _twse_quote()
        )
        assert handled is True
        warnings.append(str(out.get("valuationWarning") or ""))

    assert calls, "expected upstream attempts for the first symbol"
    assert max(calls.values()) == 1
    for warning in warnings:
        assert field_reason_is_retryable(warning), warning
        assert classify_field_reason(warning) == "transient"
        assert warning.startswith("transient_http:503")
    assert warnings[1].endswith(":negative_cache")
    key_stats_service.clear_official_pe_snapshot_cache()


def _snapshot_without_symbol(as_of: str = "2024-06-27") -> tuple[dict, str]:
    return (
        {
            "9999": {
                "peRatio": 10.0,
                "peStatus": None,
                "priceUsed": 1.0,
                "pbRatio": 1.0,
                "dividendYieldPercent": 1.0,
            }
        },
        as_of,
    )


def test_transient_then_ok_snapshot_without_symbol_stays_retryable_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Today 503 + older OK file missing the stock → retryable 503 warning (#362)."""
    from datetime import date

    from app.services.http_client import HttpFetchError
    from app.services.tw_research.first_pass import field_reason_is_retryable

    key_stats_service.clear_official_pe_snapshot_cache()
    days = key_stats_service._recent_weekdays(date(2024, 6, 28))
    first, second = days[0], days[1]

    def fake_snapshot(day):
        if day == first:
            raise key_stats_service._PeFetchTransient("HTTP 503") from HttpFetchError(
                "HTTP 503",
                status_code=503,
                classification="http_error",
            )
        if day == second:
            return _snapshot_without_symbol()
        return None

    monkeypatch.setattr(key_stats_service, "_fetch_twse_daily_pe_snapshot", fake_snapshot)
    out, handled = key_stats_service._apply_tw_official_valuation(
        {}, _twse_stock("2330"), _twse_quote()
    )
    assert handled is True
    warning = str(out.get("valuationWarning") or "")
    assert warning.startswith("transient_http:503")
    assert field_reason_is_retryable(warning) is True
    key_stats_service.clear_official_pe_snapshot_cache()


def test_transient_then_ok_snapshot_without_symbol_stays_retryable_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import date

    from app.services.tw_research.first_pass import field_reason_is_retryable

    key_stats_service.clear_official_pe_snapshot_cache()
    days = key_stats_service._recent_weekdays(date(2024, 6, 28))
    first, second = days[0], days[1]

    def fake_snapshot(day):
        if day == first:
            raise key_stats_service._PeFetchTransient(
                "upstream timed out"
            ) from TimeoutError("upstream timed out")
        if day == second:
            return _snapshot_without_symbol()
        return None

    monkeypatch.setattr(key_stats_service, "_fetch_twse_daily_pe_snapshot", fake_snapshot)
    out, handled = key_stats_service._apply_tw_official_valuation(
        {}, _twse_stock("2330"), _twse_quote()
    )
    assert handled is True
    warning = str(out.get("valuationWarning") or "")
    assert warning.startswith("transient_timeout:")
    assert field_reason_is_retryable(warning) is True
    key_stats_service.clear_official_pe_snapshot_cache()


def test_all_ok_snapshots_without_symbol_is_non_retryable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.tw_research.first_pass import field_reason_is_retryable

    key_stats_service.clear_official_pe_snapshot_cache()
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_twse_daily_pe_snapshot",
        lambda _day: _snapshot_without_symbol(),
    )
    out, handled = key_stats_service._apply_tw_official_valuation(
        {}, _twse_stock("2330"), _twse_quote()
    )
    assert handled is True
    warning = str(out.get("valuationWarning") or "")
    assert warning == "official_pe_symbol_not_in_snapshot"
    assert field_reason_is_retryable(warning) is False
    key_stats_service.clear_official_pe_snapshot_cache()


def test_pe_stat_empty_or_missing_is_provider_validation_not_no_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import date

    from app.services import key_stats_service

    key_stats_service.clear_official_pe_snapshot_cache()
    day = date(2024, 6, 28)
    for payload in ({}, {"stat": ""}):
        calls = {"n": 0}

        def fake_fetch(*_a, payload=payload, **_k):
            calls["n"] += 1
            return payload

        monkeypatch.setattr(key_stats_service, "_fetch_official_pe_json", fake_fetch)
        with pytest.raises(key_stats_service._PeFetchTransient) as excinfo:
            key_stats_service._fetch_twse_daily_pe_snapshot(day)
        assert "provider_validation:TWSE_PE_stat_unexpected" in str(excinfo.value)
        assert calls["n"] == 1
        # Neg-cache would block a second call; clear to prove it was not no-data cached.
        key_stats_service.clear_official_pe_snapshot_cache()
        with pytest.raises(key_stats_service._PeFetchTransient):
            key_stats_service._fetch_twse_daily_pe_snapshot(day)
        assert calls["n"] == 2
        key_stats_service.clear_official_pe_snapshot_cache()


def test_pe_stat_busy_or_error_is_provider_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import date

    from app.services import key_stats_service

    key_stats_service.clear_official_pe_snapshot_cache()
    day = date(2024, 6, 28)

    monkeypatch.setattr(
        key_stats_service,
        "_fetch_official_pe_json",
        lambda *_a, **_k: {"stat": "系統忙碌中"},
    )
    with pytest.raises(key_stats_service._PeFetchTransient) as twse_exc:
        key_stats_service._fetch_twse_daily_pe_snapshot(day)
    assert str(twse_exc.value) == "provider_validation:TWSE_PE_stat_unexpected"
    assert "系統忙碌中" not in str(twse_exc.value)
    key_stats_service.clear_official_pe_snapshot_cache()

    monkeypatch.setattr(
        key_stats_service,
        "_fetch_official_pe_json",
        lambda *_a, **_k: {"stat": "error"},
    )
    with pytest.raises(key_stats_service._PeFetchTransient) as tpex_exc:
        key_stats_service._fetch_tpex_daily_pe_snapshot(day)
    assert str(tpex_exc.value) == "provider_validation:TPEx_PE_stat_unexpected"
    key_stats_service.clear_official_pe_snapshot_cache()


def test_twse_ok_with_empty_data_is_provider_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import date

    from app.services import key_stats_service

    key_stats_service.clear_official_pe_snapshot_cache()
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_official_pe_json",
        lambda *_a, **_k: {
            "stat": "OK",
            "fields": ["證券代號", "本益比", "收盤價", "股價淨值比", "殖利率(%)"],
            "data": [],
        },
    )
    with pytest.raises(key_stats_service._PeFetchTransient) as excinfo:
        key_stats_service._fetch_twse_daily_pe_snapshot(date(2024, 6, 28))
    assert str(excinfo.value) == "provider_validation:TWSE_PE_empty_data"
    key_stats_service.clear_official_pe_snapshot_cache()


def _tw_stock(*, stock_id: str, symbol: str, exchange: str, name: str = "Test Co"):
    return stock_record(
        stock_id,
        market="TW",
        symbol=symbol,
        name=name,
        exchange=exchange,
        currency="TWD",
        timezone="Asia/Taipei",
    )


def _official_row(
    *,
    pe_ratio=18.5,
    pe_status=None,
    price_used=100.0,
    pb_ratio=2.4,
    dividend_yield=1.8,
):
    return {
        "peRatio": pe_ratio,
        "peStatus": pe_status,
        "priceUsed": price_used,
        "pbRatio": pb_ratio,
        "dividendYieldPercent": dividend_yield,
    }


def _freeze_key_stats_now(monkeypatch: pytest.MonkeyPatch, fixed_now: datetime) -> None:
    """Freeze ``key_stats_service.datetime.now`` for Taipei lookback anchoring."""

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001
            if tz is None:
                return fixed_now.replace(tzinfo=None)
            return fixed_now.astimezone(tz)

    monkeypatch.setattr(key_stats_service, "datetime", _FrozenDateTime)


def _pe_url_session_day(url: str) -> str:
    from urllib.parse import parse_qs, urlparse

    raw = (parse_qs(urlparse(url).query).get("date") or [""])[0]
    if "/" in raw:
        year, month, day = raw.split("/")
        return f"{year}-{month}-{day}"
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"


def _twse_bwibbu_payload(
    *,
    symbol: str,
    publication_yyyymmdd: str,
    pe: str = "18.50",
    price: str = "100.00",
    pb: str = "2.40",
    dividend_yield: str = "1.80",
) -> dict:
    return {
        "stat": "OK",
        "date": publication_yyyymmdd,
        "fields": ["證券代號", "本益比", "收盤價", "股價淨值比", "殖利率(%)"],
        "data": [[symbol, pe, price, pb, dividend_yield]],
    }


def _tpex_pe_qry_payload(
    *,
    symbol: str,
    publication_yyyymmdd: str,
    pe: str = "18.50",
    pb: str = "2.40",
    dividend_yield: str = "1.80",
) -> dict:
    return {
        "stat": "ok",
        "date": publication_yyyymmdd,
        "tables": [
            {
                "fields": [
                    "股票代號",
                    "公司名稱",
                    "本益比",
                    "每股股利",
                    "股利年度",
                    "殖利率(%)",
                    "股價淨值比",
                    "財報年/季",
                ],
                "data": [
                    [symbol, "Test Co", pe, "6.5", "113", dividend_yield, pb, "113/1"]
                ],
            }
        ],
    }


@pytest.mark.parametrize(
    ("stock_id", "symbol", "exchange", "fetch_attr", "source_label"),
    [
        ("TW:6202", "6202", "TWSE", "_fetch_twse_daily_pe_snapshot", "TWSE official daily P/E"),
        ("TW:6451", "6451", "TPEx", "_fetch_tpex_daily_pe_snapshot", "TPEx official daily P/E"),
    ],
)
@pytest.mark.parametrize("public_fn_name", ["get_key_statistics", "get_valuation_statistics"])
@pytest.mark.parametrize(
    ("fixed_now", "expected_first_day"),
    [
        # 2026-11-29T16:30Z == Monday 2026-11-30 00:30 Asia/Taipei
        (datetime(2026, 11, 29, 16, 30, tzinfo=ZoneInfo("UTC")), "2026-11-30"),
        # Sunday morning Taipei → first weekday lookback is Friday 2026-11-27
        (datetime(2026, 11, 29, 10, 0, tzinfo=ZoneInfo("Asia/Taipei")), "2026-11-27"),
    ],
)
def test_tw_valuation_without_quote_success_preserves_publication_date(
    monkeypatch,
    stock_id: str,
    symbol: str,
    exchange: str,
    fetch_attr: str,
    source_label: str,
    public_fn_name: str,
    fixed_now: datetime,
    expected_first_day: str,
) -> None:
    """Cold quote cache must still apply official TW valuation (#362)."""
    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    _freeze_key_stats_now(monkeypatch, fixed_now)
    seen_days: list = []

    def fake_snapshot(target_day):
        seen_days.append(target_day)
        return ({symbol: _official_row()}, "2026-11-28")

    monkeypatch.setattr(key_stats_service, fetch_attr, fake_snapshot)

    payload = getattr(key_stats_service, public_fn_name)(stock_id)

    assert payload is not None
    assert payload["peRatio"] == 18.5
    assert payload["peRatioType"] == "official_daily"
    assert payload["peRatioSource"] == source_label
    assert payload["pbRatio"] == 2.4
    assert payload["pbRatioType"] == "official_daily"
    assert payload["dividendYieldPercent"] == 1.8
    assert payload["dividendYieldType"] == "official_daily"
    assert payload["valuationAsOf"] == "2026-11-28"
    assert payload["valuationWarning"] is None
    # Publication date from exchange — not the Taipei lookup anchor.
    assert payload["valuationAsOf"] != expected_first_day
    if public_fn_name == "get_key_statistics":
        assert payload["lastPrice"] is None
        assert payload["volume"] is None
    assert seen_days
    assert seen_days[0].isoformat() == expected_first_day


def test_quote_local_date_uses_taipei_when_quote_missing_across_utc_midnight() -> None:
    stock = _tw_stock(stock_id="TW:8358", symbol="8358", exchange="TPEx")
    # 2026-11-28 16:30 UTC == 2026-11-29 00:30 Asia/Taipei
    fixed_utc = datetime(2026, 11, 28, 16, 30, tzinfo=ZoneInfo("UTC"))
    anchor = key_stats_service._quote_local_date(stock, None, now=fixed_utc)
    assert anchor.isoformat() == "2026-11-29"
    assert fixed_utc.date().isoformat() == "2026-11-28"


@pytest.mark.parametrize("exchange", ["TWSE", "TPEx"])
def test_tw_valuation_without_quote_authoritative_blank_pe(monkeypatch, exchange: str) -> None:
    symbol = "6202" if exchange == "TWSE" else "6451"
    stock_id = f"TW:{symbol}"
    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    fetch_attr = (
        "_fetch_twse_daily_pe_snapshot"
        if exchange == "TWSE"
        else "_fetch_tpex_daily_pe_snapshot"
    )

    def fake_snapshot(_day):
        return (
            {
                symbol: _official_row(
                    pe_ratio=None,
                    pe_status="missing",
                    pb_ratio=1.5,
                    dividend_yield=0.5,
                )
            },
            "2026-11-27",
        )

    monkeypatch.setattr(key_stats_service, fetch_attr, fake_snapshot)

    for fn_name in ("get_key_statistics", "get_valuation_statistics"):
        payload = getattr(key_stats_service, fn_name)(stock_id)
        assert payload is not None
        assert payload["peRatio"] is None
        assert payload["pbRatio"] == 1.5
        assert payload["dividendYieldPercent"] == 0.5
        assert payload["valuationAsOf"] == "2026-11-27"
        assert "did not report a usable P/E" in str(payload["valuationWarning"])


@pytest.mark.parametrize("exchange", ["TWSE", "TPEx"])
def test_tw_valuation_without_quote_transient_failure(monkeypatch, exchange: str) -> None:
    symbol = "8358" if exchange == "TPEx" else "6202"
    stock_id = f"TW:{symbol}"
    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    fetch_attr = (
        "_fetch_twse_daily_pe_snapshot"
        if exchange == "TWSE"
        else "_fetch_tpex_daily_pe_snapshot"
    )

    def boom(_day):
        raise key_stats_service._PeFetchTransient("upstream timed out") from TimeoutError(
            "upstream timed out"
        )

    monkeypatch.setattr(key_stats_service, fetch_attr, boom)

    for fn_name in ("get_key_statistics", "get_valuation_statistics"):
        payload = getattr(key_stats_service, fn_name)(stock_id)
        assert payload is not None
        assert payload["peRatio"] is None
        warning = str(payload.get("valuationWarning") or "")
        assert warning.startswith("transient_timeout:TimeoutError")
        assert "official_pe_unavailable" not in warning


@pytest.mark.parametrize("exchange", ["TWSE", "TPEx"])
def test_tw_valuation_without_quote_definitive_no_data(monkeypatch, exchange: str) -> None:
    symbol = "6202" if exchange == "TWSE" else "6451"
    stock_id = f"TW:{symbol}"
    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    fetch_attr = (
        "_fetch_twse_daily_pe_snapshot"
        if exchange == "TWSE"
        else "_fetch_tpex_daily_pe_snapshot"
    )
    monkeypatch.setattr(key_stats_service, fetch_attr, lambda _day: None)

    for fn_name in ("get_key_statistics", "get_valuation_statistics"):
        payload = getattr(key_stats_service, fn_name)(stock_id)
        assert payload is not None
        assert payload["peRatio"] is None
        assert payload["valuationWarning"] == "official_pe_no_recent_snapshot"
        assert payload["valuationAsOf"] is None


@pytest.mark.parametrize("exchange", ["TWSE", "TPEx"])
def test_tw_valuation_without_quote_symbol_absent(monkeypatch, exchange: str) -> None:
    symbol = "6202" if exchange == "TWSE" else "8358"
    stock_id = f"TW:{symbol}"
    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    fetch_attr = (
        "_fetch_twse_daily_pe_snapshot"
        if exchange == "TWSE"
        else "_fetch_tpex_daily_pe_snapshot"
    )
    monkeypatch.setattr(
        key_stats_service,
        fetch_attr,
        lambda _day: ({"9999": _official_row()}, "2026-11-27"),
    )

    for fn_name in ("get_key_statistics", "get_valuation_statistics"):
        payload = getattr(key_stats_service, fn_name)(stock_id)
        assert payload is not None
        assert payload["peRatio"] is None
        assert payload["valuationWarning"] == "official_pe_symbol_not_in_snapshot"
        assert payload["valuationAsOf"] is None


def test_tw_valuation_without_quote_flows_through_enrichment(monkeypatch) -> None:
    from app.services.tw_research.enrichment import EnrichmentResult, _enrich_valuation

    stock = _tw_stock(stock_id="TW:6202", symbol="6202", exchange="TWSE")
    _patch_common(monkeypatch, stock, None)
    monkeypatch.setattr(
        key_stats_service,
        "_fetch_twse_daily_pe_snapshot",
        lambda _day: (
            {"6202": _official_row(pe_ratio=22.1, pb_ratio=3.3, dividend_yield=2.2)},
            "2026-11-26",
        ),
    )

    stats = key_stats_service.get_valuation_statistics("TW:6202")
    assert stats is not None
    result = EnrichmentResult(stock_id="TW:6202", qualified=True)
    _enrich_valuation(
        result,
        "TW:6202",
        loader=lambda _sid: stats,
        captured_at="2026-11-29T00:00:00Z",
    )
    assert result.fields["official_pe"].status == "ok"
    assert result.fields["official_pe"].source_as_of == "2026-11-26"
    assert result.fields["official_pe"].value["peRatio"] == 22.1
    assert result.fields["official_pb"].status == "ok"
    assert result.fields["official_pb"].value["pbRatio"] == 3.3
    assert result.fields["official_dividend_yield"].status == "ok"
    assert result.fields["official_dividend_yield"].value["dividendYieldPercent"] == 2.2


def test_tw_valuation_without_quote_transient_marks_pb_yield_not_retrieved(
    monkeypatch,
) -> None:
    from app.services.http_client import HttpFetchError
    from app.services.tw_research.enrichment import EnrichmentResult, _enrich_valuation

    stock = _tw_stock(stock_id="TW:8358", symbol="8358", exchange="TPEx")
    _patch_common(monkeypatch, stock, None)

    def boom(_day):
        raise key_stats_service._PeFetchTransient("rate limited") from HttpFetchError(
            "HTTP 429",
            status_code=429,
            classification="rate_limited",
            retry_after_seconds=7,
        )

    monkeypatch.setattr(key_stats_service, "_fetch_tpex_daily_pe_snapshot", boom)
    stats = key_stats_service.get_valuation_statistics("TW:8358")
    assert stats is not None
    result = EnrichmentResult(stock_id="TW:8358", qualified=True)
    _enrich_valuation(
        result,
        "TW:8358",
        loader=lambda _sid: stats,
        captured_at="2026-11-29T00:00:00Z",
    )
    assert result.fields["official_pe"].status == "unavailable"
    assert result.fields["official_pe"].source_as_of is None
    assert str(result.fields["official_pe"].reason).startswith("rate_limited")
    assert result.fields["official_pb"].reason == "official_pb_not_retrieved"
    assert result.fields["official_dividend_yield"].reason == "official_yield_not_retrieved"


@pytest.mark.parametrize(
    ("stock_id", "symbol", "exchange", "source_label"),
    [
        ("TW:6202", "6202", "TWSE", "TWSE official daily P/E"),
        ("TW:6451", "6451", "TPEx", "TPEx official daily P/E"),
    ],
)
@pytest.mark.parametrize("public_fn_name", ["get_key_statistics", "get_valuation_statistics"])
def test_tw_valuation_without_quote_http_seam_success(
    monkeypatch: pytest.MonkeyPatch,
    stock_id: str,
    symbol: str,
    exchange: str,
    source_label: str,
    public_fn_name: str,
) -> None:
    from app.services import http_client

    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    # Monday 00:30 Taipei while UTC is still Sunday.
    _freeze_key_stats_now(
        monkeypatch, datetime(2026, 11, 29, 16, 30, tzinfo=ZoneInfo("UTC"))
    )
    key_stats_service.clear_official_pe_snapshot_cache()
    publication = "20261128"
    calls: list[str] = []

    def fake_fetch_json(url, **_kwargs):
        calls.append(url)
        if exchange == "TWSE":
            return _twse_bwibbu_payload(symbol=symbol, publication_yyyymmdd=publication)
        return _tpex_pe_qry_payload(symbol=symbol, publication_yyyymmdd=publication)

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)
    try:
        payload = getattr(key_stats_service, public_fn_name)(stock_id)
        assert payload is not None
        assert payload["peRatio"] == 18.5
        assert payload["pbRatio"] == 2.4
        assert payload["dividendYieldPercent"] == 1.8
        assert payload["peRatioSource"] == source_label
        assert payload["valuationAsOf"] == "2026-11-28"
        assert payload["valuationAsOf"] != "2026-11-30"
        assert payload["valuationWarning"] is None
        assert calls
        assert _pe_url_session_day(calls[0]) == "2026-11-30"
    finally:
        key_stats_service.clear_official_pe_snapshot_cache()


@pytest.mark.parametrize("exchange", ["TWSE", "TPEx"])
def test_tw_valuation_without_quote_http_seam_rate_limited_negative_cache(
    monkeypatch: pytest.MonkeyPatch,
    exchange: str,
) -> None:
    from app.services import http_client
    from app.services.http_client import HttpFetchError

    symbol = "6202" if exchange == "TWSE" else "6451"
    stock_id = f"TW:{symbol}"
    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    _freeze_key_stats_now(
        monkeypatch, datetime(2026, 11, 30, 10, 0, tzinfo=ZoneInfo("Asia/Taipei"))
    )
    key_stats_service.clear_official_pe_snapshot_cache()
    calls: list[str] = []

    def fake_fetch_json(url, **_kwargs):
        calls.append(url)
        raise HttpFetchError(
            f"Retryable HTTP 429 from {url}",
            status_code=429,
            classification="rate_limited",
            retry_after_seconds=7,
        )

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)
    try:
        first = key_stats_service.get_key_statistics(stock_id)
        assert first is not None
        assert len(calls) == 1
        warning = str(first.get("valuationWarning") or "")
        assert warning.startswith("rate_limited")

        second = key_stats_service.get_key_statistics(stock_id)
        assert second is not None
        assert len(calls) == 1
        second_warning = str(second.get("valuationWarning") or "")
        assert "negative_cache" in second_warning
        assert second_warning.startswith("rate_limited")
    finally:
        key_stats_service.clear_official_pe_snapshot_cache()


def test_tw_valuation_without_quote_http_seam_shared_day_cache_two_symbols(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import http_client

    stocks = {
        "TW:6202": _tw_stock(stock_id="TW:6202", symbol="6202", exchange="TWSE"),
        "TW:2330": _tw_stock(stock_id="TW:2330", symbol="2330", exchange="TWSE"),
    }
    monkeypatch.setattr(quote_service, "get_stock", lambda sid: stocks.get(sid))
    monkeypatch.setattr(quote_service, "get_quote", lambda _sid: None)
    monkeypatch.setattr(key_stats_service, "_tw_from_candles", lambda _s, base: dict(base))
    monkeypatch.setattr(
        key_stats_service, "_finnhub_enrich", lambda payload, _s: dict(payload)
    )
    _freeze_key_stats_now(
        monkeypatch, datetime(2026, 11, 30, 10, 0, tzinfo=ZoneInfo("Asia/Taipei"))
    )
    key_stats_service.clear_official_pe_snapshot_cache()
    calls: list[str] = []

    def fake_fetch_json(url, **_kwargs):
        calls.append(url)
        return {
            "stat": "OK",
            "date": "20261128",
            "fields": ["證券代號", "本益比", "收盤價", "股價淨值比", "殖利率(%)"],
            "data": [
                ["6202", "18.50", "100.00", "2.40", "1.80"],
                ["2330", "22.10", "900.00", "3.30", "2.20"],
            ],
        }

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)
    try:
        first = key_stats_service.get_key_statistics("TW:6202")
        second = key_stats_service.get_key_statistics("TW:2330")
        assert first is not None and second is not None
        assert first["peRatio"] == 18.5
        assert second["peRatio"] == 22.1
        assert len(calls) == 1
    finally:
        key_stats_service.clear_official_pe_snapshot_cache()


@pytest.mark.parametrize("exchange", ["TWSE", "TPEx"])
def test_tw_valuation_without_quote_http_seam_skips_today_no_data(
    monkeypatch: pytest.MonkeyPatch,
    exchange: str,
) -> None:
    from app.services import http_client

    symbol = "6202" if exchange == "TWSE" else "6451"
    stock_id = f"TW:{symbol}"
    stock = _tw_stock(stock_id=stock_id, symbol=symbol, exchange=exchange)
    _patch_common(monkeypatch, stock, None)
    _freeze_key_stats_now(
        monkeypatch, datetime(2026, 11, 30, 10, 0, tzinfo=ZoneInfo("Asia/Taipei"))
    )
    key_stats_service.clear_official_pe_snapshot_cache()
    seen_days: list[str] = []

    def fake_fetch_json(url, **_kwargs):
        day = _pe_url_session_day(url)
        seen_days.append(day)
        if day == "2026-11-30":
            return {"stat": "很抱歉，沒有符合條件的資料!"}
        if exchange == "TWSE":
            return _twse_bwibbu_payload(symbol=symbol, publication_yyyymmdd="20261127")
        return _tpex_pe_qry_payload(symbol=symbol, publication_yyyymmdd="20261127")

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)
    try:
        payload = key_stats_service.get_key_statistics(stock_id)
        assert payload is not None
        assert seen_days[:2] == ["2026-11-30", "2026-11-27"]
        assert payload["valuationAsOf"] == "2026-11-27"
        assert payload["peRatio"] == 18.5
        assert payload["valuationAsOf"] != "2026-11-30"
    finally:
        key_stats_service.clear_official_pe_snapshot_cache()


def test_us_valuation_without_quote_unchanged(monkeypatch) -> None:
    from app.services import http_client

    stock = stock_record(
        "US:AAPL",
        market="US",
        symbol="AAPL",
        name="Apple Inc.",
        exchange="NASDAQ",
        currency="USD",
        timezone="America/New_York",
    )
    _patch_common(monkeypatch, stock, None)
    calls: list[str] = []

    def fake_fetch_json(url, **_kwargs):
        calls.append(url)
        raise AssertionError(f"US cold-quote path must not call fetch_json: {url}")

    monkeypatch.setattr(http_client, "fetch_json", fake_fetch_json)

    assert key_stats_service.get_valuation_statistics("US:AAPL") is None

    payload = key_stats_service.get_key_statistics("US:AAPL")
    assert payload is not None
    assert payload["lastPrice"] is None
    assert payload["peRatio"] is None
    assert payload["peRatioType"] is None
    assert payload["valuationAsOf"] is None
    assert calls == []
