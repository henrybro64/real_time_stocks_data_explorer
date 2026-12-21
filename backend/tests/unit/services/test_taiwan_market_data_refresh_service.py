from __future__ import annotations

from dataclasses import replace

import pytest
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.repositories.taiwan_market_daily_repository import (
    DailyUpsertStats,
)
from app.services.http_client import HttpFetchError
from app.jobs.health import get_background_jobs_health, reset_job_health_for_tests
from app.services.job_leader_lock import clear_daily_job_markers_for_tests
from app.services.taiwan_daily_finality import latest_trading_day_on_or_before
from app.services.taiwan_market_data_refresh_service import (
    DatasetDayResult,
    TaiwanMarketDataRefreshService,
    TaiwanMarketDataRefreshSummary,
)


@pytest.fixture(autouse=True)
def _clear_shared_daily_marker() -> None:
    clear_daily_job_markers_for_tests()
    yield
    clear_daily_job_markers_for_tests()


class FakeInstitutionalRepo:
    def __init__(self) -> None:
        self.available = True
        self.calls: list[tuple[str, str, int]] = []
        self.fetched_at: list[datetime | None] = []
        self.final_days: set[tuple[str, date]] | None = None

    def is_available(self) -> bool:
        return self.available

    def upsert_records(self, *, market, source, records, fetched_at=None):
        self.calls.append((market, source, len(records)))
        self.fetched_at.append(fetched_at)
        return DailyUpsertStats(inserted=len(records), updated=0)

    def has_final_rows(self, *, market, trade_date):
        return self.final_days is None or (market, trade_date) in self.final_days


class FakeMarginRepo(FakeInstitutionalRepo):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[object] = []

    def upsert_records(self, *, market, source, records, fetched_at=None):
        self.records = list(records)
        return super().upsert_records(
            market=market, source=source, records=records, fetched_at=fetched_at
        )


def _twse_institutional_payload(symbol: str = "2330") -> dict:
    return {
        "date": "20260709",
        "fields": [
            "證券代號",
            "證券名稱",
            "外陸資買賣超股數(不含外資自營商)",
            "投信買賣超股數",
            "自營商買賣超股數",
            "自營商買賣超股數(自行買賣)",
            "自營商買賣超股數(避險)",
        ],
        "data": [
            [symbol, "台積電", "1,000", "200", "50", "20", "30"],
        ],
    }


def _tpex_institutional_payload(symbol: str = "6488") -> dict:
    fields = [
        "代號",
        "名稱",
        "買進股數",
        "賣出股數",
        "買賣超股數",
        "買進股數",
        "賣出股數",
        "買賣超股數",
        "買進股數",
        "賣出股數",
        "買賣超股數",
        "買進股數",
        "賣出股數",
        "買賣超股數",
        "買進股數",
        "賣出股數",
        "買賣超股數",
        "買進股數",
        "賣出股數",
        "買賣超股數",
        "買進股數",
        "賣出股數",
        "買賣超股數",
        "三大法人買賣超股數合計",
    ]
    row = [
        symbol,
        "環球晶",
        "0",
        "0",
        "1,000",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "2,000",
        "0",
        "0",
        "100",
        "0",
        "0",
        "200",
        "0",
        "0",
        "300",
        "3,300",
    ]
    return {
        "date": "2026/07/09",
        "tables": [{"date": "115/07/09", "fields": fields, "data": [row]}],
    }


def _no_data_payload() -> dict:
    return {"stat": "很抱歉，沒有符合條件的資料!"}


def _twse_margin_payload() -> dict:
    return {
        "date": "20260709",
        "fields": ["placeholder"],
        "data": [
            [
                "2330",
                "台積電",
                "0",
                "0",
                "0",
                "31,000",
                "31,339",
                "0",
                "0",
                "0",
                "0",
                "0",
                "0",
                "0",
                "0",
                "",
            ]
        ],
    }


def _twse_borrowed_payload() -> dict:
    return {
        "date": "20260709",
        "fields": ["placeholder"],
        "data": [
            [
                "2330",
                "台積電",
                "0",
                "0",
                "0",
                "0",
                "0",
                "0",
                "12,204,000",
                "0",
                "0",
                "0",
                "12,345,000",
                "0",
                " ",
            ]
        ],
    }


def _empty_close_payload() -> dict:
    return {
        "date": "20260709",
        "fields": [
            "證券代號",
            "證券名稱",
            "前日借券餘額(1)股",
            "本日異動股借券(2)",
            "本日異動股還券(3)",
            "本日借券餘額股(4)=(1)+(2)-(3)",
            "本日收盤價(5)單位：元",
            "借券餘額市值單位：元(6)=(4)*(5)",
            "市場別",
        ],
        "data": [],
    }


def _service(
    *,
    institutional_repo=None,
    margin_repo=None,
    now: datetime | None = None,
    twse_institutional=None,
    tpex_institutional=None,
    twse_margin=None,
    twse_borrowed=None,
    twse_close=None,
    tpex_margin=None,
    tpex_borrowed=None,
) -> TaiwanMarketDataRefreshService:
    fixed_now = now or datetime(2026, 7, 10, 12, 0, tzinfo=UTC)
    return TaiwanMarketDataRefreshService(
        institutional_repository=institutional_repo or FakeInstitutionalRepo(),
        margin_short_repository=margin_repo or FakeMarginRepo(),
        now_provider=lambda: fixed_now,
        twse_institutional_fetcher=twse_institutional
        or (lambda _d: _twse_institutional_payload()),
        tpex_institutional_fetcher=tpex_institutional
        or (lambda _d: _tpex_institutional_payload()),
        twse_margin_fetcher=twse_margin or (lambda _d: _twse_margin_payload()),
        twse_borrowed_short_fetcher=twse_borrowed
        or (lambda _d: _twse_borrowed_payload()),
        twse_close_fetcher=twse_close or (lambda _d: _empty_close_payload()),
        tpex_margin_fetcher=tpex_margin or (lambda _d: _no_data_payload()),
        tpex_borrowed_short_fetcher=tpex_borrowed or (lambda _d: _no_data_payload()),
    )


def test_refresh_skips_no_data_days_and_continues() -> None:
    institutional_repo = FakeInstitutionalRepo()
    requested_dates: list[date] = []

    def twse_institutional(current_date: date):
        requested_dates.append(current_date)
        if current_date == date(2026, 7, 9):
            return _no_data_payload()
        return _twse_institutional_payload()

    service = _service(
        institutional_repo=institutional_repo,
        twse_institutional=twse_institutional,
        tpex_institutional=lambda _d: _no_data_payload(),
        twse_margin=lambda _d: _no_data_payload(),
        twse_borrowed=lambda _d: _no_data_payload(),
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )

    summary = service.refresh(days=2, trigger="test", include_margin_short=False)

    assert summary.error_count == 0
    assert any(
        item.market == "TWSE"
        and item.requested_date == "2026-07-09"
        and item.skipped_no_data
        for item in summary.results
    )
    assert institutional_repo.calls
    assert requested_dates[0] == date(2026, 7, 10)


def test_refresh_continues_when_one_source_fails() -> None:
    institutional_repo = FakeInstitutionalRepo()

    def failing_twse(_current_date: date):
        raise HttpFetchError("twse down")

    service = _service(
        institutional_repo=institutional_repo,
        twse_institutional=failing_twse,
        tpex_institutional=lambda _d: _tpex_institutional_payload(),
        twse_margin=lambda _d: _no_data_payload(),
        twse_borrowed=lambda _d: _no_data_payload(),
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )

    summary = service.refresh(days=1, trigger="test", include_margin_short=False)

    assert any(
        item.market == "TWSE" and item.dataset == "institutional" and item.error
        for item in summary.results
    )
    assert any(
        item.market == "TPEx"
        and item.dataset == "institutional"
        and item.rows_fetched > 0
        for item in summary.results
    )
    assert summary.error_count >= 1
    assert any(market == "TPEx" for market, _source, _count in institutional_repo.calls)


def test_refresh_respects_requested_day_window() -> None:
    seen: list[date] = []

    def track(current_date: date):
        seen.append(current_date)
        return _no_data_payload()

    service = _service(
        twse_institutional=track,
        tpex_institutional=track,
        twse_margin=lambda _d: _no_data_payload(),
        twse_borrowed=lambda _d: _no_data_payload(),
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )
    summary = service.refresh(days=3, trigger="window-test")

    assert summary.days == 3
    assert len(sorted(set(seen))) == 3


def test_refresh_upserts_margin_short_when_payloads_present() -> None:
    margin_repo = FakeMarginRepo()
    service = _service(
        margin_repo=margin_repo,
        twse_institutional=lambda _d: _no_data_payload(),
        tpex_institutional=lambda _d: _no_data_payload(),
        twse_margin=lambda _d: _twse_margin_payload(),
        twse_borrowed=lambda _d: _twse_borrowed_payload(),
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )

    summary = service.refresh(days=1, trigger="margin-test")
    twse_margin_results = [
        item
        for item in summary.results
        if item.dataset == "margin_short" and item.market == "TWSE"
    ]
    assert twse_margin_results
    assert twse_margin_results[0].rows_fetched >= 1
    assert margin_repo.calls
    assert margin_repo.calls[0][0] == "TWSE"


def test_refresh_upserts_partial_margin_short_when_borrowed_http_fails() -> None:
    margin_repo = FakeMarginRepo()

    def failing_borrowed(_current_date: date):
        raise HttpFetchError("borrowed-short down")

    service = _service(
        margin_repo=margin_repo,
        twse_institutional=lambda _d: _no_data_payload(),
        tpex_institutional=lambda _d: _no_data_payload(),
        twse_margin=lambda _d: _twse_margin_payload(),
        twse_borrowed=failing_borrowed,
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )

    summary = service.refresh(days=1, trigger="partial-http")
    twse_margin_results = [
        item
        for item in summary.results
        if item.dataset == "margin_short" and item.market == "TWSE"
    ]

    assert twse_margin_results
    assert twse_margin_results[0].error is None
    assert twse_margin_results[0].rows_fetched >= 1
    assert margin_repo.records
    assert margin_repo.records[0].margin_balance_lots == 31_339.0
    assert margin_repo.records[0].borrowed_short_balance_lots is None


def test_refresh_marks_schema_error_instead_of_silent_zero_row_upsert() -> None:
    margin_repo = FakeMarginRepo()
    bad_payload = {
        "stat": "OK",
        "date": "20260709",
        "message": "unexpected envelope without stock tables",
    }

    service = _service(
        margin_repo=margin_repo,
        twse_institutional=lambda _d: _no_data_payload(),
        tpex_institutional=lambda _d: _no_data_payload(),
        twse_margin=lambda _d: bad_payload,
        twse_borrowed=lambda _d: bad_payload,
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )

    summary = service.refresh(days=1, trigger="schema-fail")
    twse_margin_results = [
        item
        for item in summary.results
        if item.dataset == "margin_short" and item.market == "TWSE"
    ]

    assert twse_margin_results
    assert twse_margin_results[0].error is not None
    assert "interpreted" in twse_margin_results[0].error or twse_margin_results[0].error == "schema_error"
    assert not margin_repo.calls


def test_refresh_upserts_tpex_margin_short_when_payloads_present() -> None:
    margin_repo = FakeMarginRepo()
    tpex_margin = {
        "date": "20260709",
        "tables": [
            {
                "date": "115/07/09",
                "fields": [
                    "代號",
                    "名稱",
                    "前資餘額(張)",
                    "資買",
                    "資賣",
                    "現償",
                    "資餘額",
                    "資屬證金",
                    "資使用率(%)",
                    "資限額",
                    "前券餘額(張)",
                    "券賣",
                    "券買",
                    "券償",
                    "券餘額",
                    "券屬證金",
                    "券使用率(%)",
                    "券限額",
                    "資券相抵(張)",
                    "備註",
                ],
                "data": [
                    [
                        "6488",
                        "環球晶",
                        "10,000",
                        "0",
                        "0",
                        "0",
                        "10,200",
                        "0",
                        "0.1",
                        "100,000",
                        "5",
                        "0",
                        "0",
                        "0",
                        "4",
                        "0",
                        "0.0",
                        "100,000",
                        "0",
                        "",
                    ]
                ],
            }
        ],
    }
    tpex_borrowed = {
        "date": "20260709",
        "tables": [
            {
                "date": "115/07/09",
                "fields": ["placeholder"] * 15,
                "data": [
                    [
                        "6488",
                        "環球晶",
                        "5,000",
                        "0",
                        "0",
                        "0",
                        "4,000",
                        "0",
                        "2,000,000",
                        "0",
                        "0",
                        "0",
                        "2,100,000",
                        "0",
                        "",
                    ]
                ],
            }
        ],
    }
    service = _service(
        margin_repo=margin_repo,
        twse_institutional=lambda _d: _no_data_payload(),
        tpex_institutional=lambda _d: _no_data_payload(),
        twse_margin=lambda _d: _no_data_payload(),
        twse_borrowed=lambda _d: _no_data_payload(),
        tpex_margin=lambda _d: tpex_margin,
        tpex_borrowed=lambda _d: tpex_borrowed,
    )

    summary = service.refresh(days=1, trigger="tpex-margin-test")
    tpex_results = [
        item
        for item in summary.results
        if item.dataset == "margin_short" and item.market == "TPEx"
    ]
    assert tpex_results
    assert tpex_results[0].rows_fetched >= 1
    assert any(market == "TPEx" for market, _source, _count in margin_repo.calls)


def test_refresh_continues_when_optional_close_fetch_fails() -> None:
    margin_repo = FakeMarginRepo()

    def failing_close(_current_date: date):
        raise HttpFetchError("close feed down")

    service = _service(
        margin_repo=margin_repo,
        twse_institutional=lambda _d: _no_data_payload(),
        tpex_institutional=lambda _d: _no_data_payload(),
        twse_margin=lambda _d: _twse_margin_payload(),
        twse_borrowed=lambda _d: _twse_borrowed_payload(),
        twse_close=failing_close,
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )

    summary = service.refresh(days=1, trigger="close-optional")
    twse_ok = [
        item
        for item in summary.results
        if item.dataset == "margin_short"
        and item.market == "TWSE"
        and item.rows_fetched > 0
        and item.error is None
    ]
    assert twse_ok
    assert margin_repo.calls


def test_refresh_continues_when_upsert_raises() -> None:
    class FailingInstitutionalRepo(FakeInstitutionalRepo):
        def upsert_records(self, *, market, source, records, fetched_at=None):
            raise RuntimeError("upsert boom")

    institutional_repo = FailingInstitutionalRepo()
    service = _service(
        institutional_repo=institutional_repo,
        twse_institutional=lambda _d: _twse_institutional_payload(),
        tpex_institutional=lambda _d: _tpex_institutional_payload(),
        twse_margin=lambda _d: _no_data_payload(),
        twse_borrowed=lambda _d: _no_data_payload(),
        tpex_margin=lambda _d: _no_data_payload(),
        tpex_borrowed=lambda _d: _no_data_payload(),
    )

    summary = service.refresh(days=1, trigger="upsert-fail", include_margin_short=False)
    assert summary.error_count >= 1
    assert all(
        item.error is not None
        for item in summary.results
        if item.dataset == "institutional"
    )


def test_refresh_reports_database_unavailable() -> None:
    institutional_repo = FakeInstitutionalRepo()
    institutional_repo.available = False
    service = _service(
        institutional_repo=institutional_repo,
        twse_institutional=lambda _d: _twse_institutional_payload(),
        tpex_institutional=lambda _d: _tpex_institutional_payload(),
    )
    summary = service.refresh(days=1, trigger="db-down", include_margin_short=False)
    assert all(item.error == "database_unavailable" for item in summary.results)
    assert institutional_repo.calls == []


def test_sampler_skips_when_database_unavailable() -> None:
    institutional_repo = FakeInstitutionalRepo()
    institutional_repo.available = False
    service = TaiwanMarketDataRefreshService(
        institutional_repository=institutional_repo,
        margin_short_repository=FakeMarginRepo(),
    )
    service.start_background_sampler(60, recent_days=7)
    assert service._thread is None


def test_sampler_skips_before_finality_cutoff(monkeypatch) -> None:
    calls: list[str] = []
    reset_job_health_for_tests()
    _stub_tw_holidays(monkeypatch)
    early = datetime(2026, 7, 9, 23, 30, tzinfo=UTC)  # Fri 07:30 Asia/Taipei
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: early,
    )
    monkeypatch.setattr(
        service,
        "refresh_recent",
        lambda **kwargs: calls.append(kwargs["trigger"]),
    )

    wait_state = {"entered": False}

    def fake_wait(timeout=None):
        if timeout == 0:
            if wait_state["entered"]:
                return True
            wait_state["entered"] = True
            return False
        return True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert early.astimezone(ZoneInfo("Asia/Taipei")).hour < 8
    assert calls == []
    assert (
        get_background_jobs_health()
        .get("taiwan-market-data-refresh", {})
        .get("last_success_at")
        is None
    )


def _stored_summary(*, local_day: date, rows: int = 1) -> TaiwanMarketDataRefreshSummary:
    text = local_day.isoformat()
    results = tuple(
        DatasetDayResult(
            dataset=dataset,
            market=market,
            requested_date=text,
            resolved_date=text,
            rows_fetched=rows,
            rows_inserted=rows,
            rows_updated=0,
            skipped_no_data=False,
        )
        for dataset in ("institutional", "margin_short")
        for market in ("TWSE", "TPEx")
    )
    return TaiwanMarketDataRefreshSummary(
        trigger="scheduler",
        days=7,
        started_at="2026-07-10T12:00:00+00:00",
        finished_at="2026-07-10T12:00:01+00:00",
        results=results,
    )


def test_trading_day_stored_requires_resolved_rows_from_every_feed(monkeypatch) -> None:
    friday = date(2026, 7, 10)
    _stub_tw_holidays(monkeypatch)
    complete = _stored_summary(local_day=friday)
    assert TaiwanMarketDataRefreshService._current_trading_day_stored(complete, friday)

    stale_rows = list(complete.results)
    stale_rows[0] = replace(stale_rows[0], resolved_date="2026-07-09")
    stale = replace(complete, results=tuple(stale_rows))
    assert TaiwanMarketDataRefreshService._current_trading_day_stored(stale, friday) is False

    partial = replace(complete, results=complete.results[:1])
    assert TaiwanMarketDataRefreshService._current_trading_day_stored(partial, friday) is False

    failed_rows = list(complete.results)
    failed_rows[-1] = replace(failed_rows[-1], error="timeout")
    failed = replace(complete, results=tuple(failed_rows))
    assert TaiwanMarketDataRefreshService._current_trading_day_stored(failed, friday) is False


def test_latest_trading_day_skips_weekend_and_weekday_holiday(monkeypatch) -> None:
    friday = date(2026, 7, 10)
    _stub_tw_holidays(monkeypatch, frozenset({date(2026, 7, 13)}))

    assert latest_trading_day_on_or_before(friday) == friday
    assert latest_trading_day_on_or_before(date(2026, 7, 11)) == friday
    assert latest_trading_day_on_or_before(date(2026, 7, 13)) == friday


def _stub_tw_holidays(monkeypatch, holidays: frozenset[date] = frozenset()) -> None:
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: holidays if year == 2026 else frozenset(),
    )


def test_sampler_runs_after_finality_cutoff_and_targets_previous_trading_day(
    monkeypatch,
) -> None:
    calls: list[str] = []
    reset_job_health_for_tests()
    _stub_tw_holidays(monkeypatch)
    late = datetime(2026, 7, 10, 1, 0, tzinfo=UTC)  # Fri 09:00 Asia/Taipei
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: late,
    )

    def fake_refresh(**kwargs):
        calls.append(kwargs["trigger"])
        # Friday is not final until Saturday 08:00; Thursday is the target.
        return _stored_summary(local_day=date(2026, 7, 9))

    monkeypatch.setattr(service, "refresh_recent", fake_refresh)

    wait_state = {"entered": False}

    def fake_wait(timeout=None):
        if timeout == 0:
            if wait_state["entered"]:
                return True
            wait_state["entered"] = True
            return False
        return True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert calls == ["scheduler"]
    assert service._last_scheduler_local_date == date(2026, 7, 10)
    assert get_background_jobs_health()["taiwan-market-data-refresh"]["last_success_at"] is not None


def test_sampler_retries_same_day_when_trading_day_not_stored(monkeypatch) -> None:
    calls: list[str] = []
    reset_job_health_for_tests()
    _stub_tw_holidays(monkeypatch)
    late = datetime(2026, 7, 10, 12, 0, tzinfo=UTC)
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: late,
    )

    def fake_refresh(**kwargs):
        calls.append(kwargs["trigger"])
        return TaiwanMarketDataRefreshSummary(
            trigger="scheduler",
            days=7,
            started_at="2026-07-10T12:00:00+00:00",
            finished_at="2026-07-10T12:00:01+00:00",
            results=(
                DatasetDayResult(
                    dataset="institutional",
                    market="TWSE",
                    requested_date="2026-07-10",
                    resolved_date=None,
                    rows_fetched=0,
                    rows_inserted=0,
                    rows_updated=0,
                    skipped_no_data=True,
                ),
            ),
        )

    monkeypatch.setattr(service, "refresh_recent", fake_refresh)

    wait_state = {"count": 0}

    def fake_wait(timeout=None):
        if timeout == 0:
            wait_state["count"] += 1
            return wait_state["count"] > 2
        return False if wait_state["count"] <= 2 else True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert calls == ["scheduler", "scheduler"]
    assert service._last_scheduler_local_date is None
    health = get_background_jobs_health().get("taiwan-market-data-refresh", {})
    assert health.get("last_success_at") is None
    assert health.get("last_error_at") is None


def test_sampler_marks_holiday_done_from_latest_final_trading_day(monkeypatch) -> None:
    """A weekday holiday must not poll all day waiting for a date that never trades.

    Monday is a holiday; Friday has been final since Saturday 08:00, so it is
    the latest final day on the holiday.
    """
    calls: list[str] = []
    reset_job_health_for_tests()
    holiday = date(2026, 7, 13)  # Monday
    friday = date(2026, 7, 10)
    _stub_tw_holidays(monkeypatch, frozenset({holiday}))
    late = datetime(2026, 7, 13, 12, 0, tzinfo=UTC)  # 20:00 Asia/Taipei
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: late,
    )

    def fake_refresh(**kwargs):
        calls.append(kwargs["trigger"])
        return _stored_summary(local_day=friday)

    monkeypatch.setattr(service, "refresh_recent", fake_refresh)

    wait_state = {"count": 0}

    def fake_wait(timeout=None):
        if timeout == 0:
            wait_state["count"] += 1
            return wait_state["count"] > 2
        return False if wait_state["count"] <= 2 else True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert calls == ["scheduler"]
    assert service._last_scheduler_local_date == holiday
    assert get_background_jobs_health()["taiwan-market-data-refresh"]["last_success_at"] is not None


def test_sampler_retries_holiday_until_previous_trading_day_is_stored(monkeypatch) -> None:
    calls: list[str] = []
    reset_job_health_for_tests()
    holiday = date(2026, 7, 13)
    _stub_tw_holidays(monkeypatch, frozenset({holiday}))
    late = datetime(2026, 7, 13, 12, 0, tzinfo=UTC)
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: late,
    )

    def fake_refresh(**kwargs):
        calls.append(kwargs["trigger"])
        return TaiwanMarketDataRefreshSummary(
            trigger="scheduler",
            days=7,
            started_at="2026-07-13T12:00:00+00:00",
            finished_at="2026-07-13T12:00:01+00:00",
            results=(
                DatasetDayResult(
                    dataset="institutional",
                    market="TWSE",
                    requested_date=holiday.isoformat(),
                    resolved_date=None,
                    rows_fetched=0,
                    rows_inserted=0,
                    rows_updated=0,
                    skipped_no_data=True,
                ),
            ),
        )

    monkeypatch.setattr(service, "refresh_recent", fake_refresh)

    wait_state = {"count": 0}

    def fake_wait(timeout=None):
        if timeout == 0:
            wait_state["count"] += 1
            return wait_state["count"] > 2
        return False if wait_state["count"] <= 2 else True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert calls == ["scheduler", "scheduler"]
    assert service._last_scheduler_local_date is None
    assert (
        get_background_jobs_health()
        .get("taiwan-market-data-refresh", {})
        .get("last_success_at")
        is None
    )


def test_sampler_on_saturday_morning_targets_friday(monkeypatch) -> None:
    calls: list[str] = []
    reset_job_health_for_tests()
    _stub_tw_holidays(monkeypatch)
    saturday_morning = datetime(2026, 7, 11, 0, 15, tzinfo=UTC)  # Sat 08:15 Taipei
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: saturday_morning,
    )
    monkeypatch.setattr(
        service,
        "refresh_recent",
        lambda **kwargs: calls.append(kwargs["trigger"])
        or _stored_summary(local_day=date(2026, 7, 10)),
    )

    wait_state = {"entered": False}

    def fake_wait(timeout=None):
        if timeout == 0:
            if wait_state["entered"]:
                return True
            wait_state["entered"] = True
            return False
        return True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert calls == ["scheduler"]
    assert service._last_scheduler_local_date == date(2026, 7, 11)


def test_sampler_on_saturday_retries_when_only_thursday_is_stored(monkeypatch) -> None:
    calls: list[str] = []
    reset_job_health_for_tests()
    _stub_tw_holidays(monkeypatch)
    saturday_morning = datetime(2026, 7, 11, 0, 15, tzinfo=UTC)  # Sat 08:15 Taipei
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: saturday_morning,
    )

    def fake_refresh(**kwargs):
        calls.append(kwargs["trigger"])
        return _stored_summary(local_day=date(2026, 7, 9))

    monkeypatch.setattr(service, "refresh_recent", fake_refresh)

    wait_state = {"count": 0}

    def fake_wait(timeout=None):
        if timeout == 0:
            wait_state["count"] += 1
            return wait_state["count"] > 2
        return False if wait_state["count"] <= 2 else True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert calls == ["scheduler", "scheduler"]
    assert service._last_scheduler_local_date is None


def test_refresh_extends_window_to_include_finality_target_after_long_holiday(
    monkeypatch,
) -> None:
    """A holiday closure longer than recent_days must still probe the finality target."""
    # Closure: Mon Jul 13 .. Fri Jul 17 (5 weekdays), recent_days=3.
    # On Mon Jul 20 08:30 Taipei, target_day is Fri Jul 10 (6 weekdays back).
    holidays = frozenset({date(2026, 7, d) for d in range(13, 18)})
    _stub_tw_holidays(monkeypatch, holidays)
    probed: list[date] = []
    reopening = datetime(2026, 7, 20, 0, 30, tzinfo=UTC)  # Mon 08:30 Taipei

    def _inst_fetcher(day: date):
        probed.append(day)
        return {"stat": "OK", "date": day.strftime("%Y%m%d"), "data": []}

    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: reopening,
        twse_institutional_fetcher=_inst_fetcher,
        tpex_institutional_fetcher=lambda _d: {"tables": []},
        twse_margin_fetcher=lambda _d: {"tables": []},
        twse_borrowed_short_fetcher=lambda _d: {"data": []},
        twse_close_fetcher=lambda _d: {"tables": []},
        tpex_margin_fetcher=lambda _d: {"tables": []},
        tpex_borrowed_short_fetcher=lambda _d: {"aaData": []},
    )

    service.refresh_recent(
        trigger="scheduler",
        recent_days=3,
        must_include_date=date(2026, 7, 10),
    )

    assert date(2026, 7, 10) in probed


def test_refresh_stamps_each_upsert_with_fetch_time() -> None:
    fixed_now = datetime(2026, 7, 10, 1, 0, tzinfo=UTC)
    institutional_repo = FakeInstitutionalRepo()
    margin_repo = FakeMarginRepo()
    service = _service(
        institutional_repo=institutional_repo,
        margin_repo=margin_repo,
        now=fixed_now,
    )

    service.refresh(days=1, trigger="fetched-at")

    assert institutional_repo.fetched_at
    assert margin_repo.fetched_at
    assert set(institutional_repo.fetched_at) == {fixed_now}
    assert set(margin_repo.fetched_at) == {fixed_now}


def test_missed_finality_warning_fires_when_day_not_final_by_alert_time(
    monkeypatch, caplog
) -> None:
    _stub_tw_holidays(monkeypatch)
    monday = date(2026, 7, 13)
    institutional_repo = FakeInstitutionalRepo()
    margin_repo = FakeMarginRepo()
    # Monday's institutional rows are final; margin rows were never refetched.
    institutional_repo.final_days = {("TWSE", monday), ("TPEx", monday)}
    margin_repo.final_days = set()
    service = TaiwanMarketDataRefreshService(
        institutional_repository=institutional_repo,
        margin_short_repository=margin_repo,
    )

    caplog.set_level("WARNING", logger="app.services.taiwan_daily_finality")
    before_alert = service.check_finality(datetime(2026, 7, 14, 0, 30, tzinfo=UTC))  # 08:30
    assert {status.trade_date for status in before_alert} == {"2026-07-10"}
    assert all(status.final is False for status in before_alert if status.dataset == "margin_short")

    caplog.clear()
    statuses = service.check_finality(datetime(2026, 7, 14, 1, 0, tzinfo=UTC))  # Tue 09:00
    by_feed = {(status.dataset, status.market): status for status in statuses}
    assert {status.trade_date for status in statuses} == {"2026-07-13"}
    assert by_feed[("institutional", "TWSE")].final is True
    assert by_feed[("margin_short", "TWSE")].final is False
    assert by_feed[("margin_short", "TPEx")].final is False
    missed = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "taiwan_market_data.finality.missed"
    ]
    assert {(record.dataset, record.market) for record in missed} == {
        ("margin_short", "TWSE"),
        ("margin_short", "TPEx"),
    }
    assert all(record.trade_date == "2026-07-13" for record in missed)
    assert service.last_finality_status == tuple(statuses)


def test_missed_finality_check_failure_is_reported_not_silent(monkeypatch, caplog) -> None:
    _stub_tw_holidays(monkeypatch)

    class BrokenRepo(FakeInstitutionalRepo):
        def has_final_rows(self, *, market, trade_date):
            raise RuntimeError("db down")

    service = TaiwanMarketDataRefreshService(
        institutional_repository=BrokenRepo(),
        margin_short_repository=FakeMarginRepo(),
    )
    caplog.set_level("WARNING", logger="app.services.taiwan_daily_finality")
    statuses = service.check_finality(datetime(2026, 7, 14, 1, 0, tzinfo=UTC))

    broken = [status for status in statuses if status.dataset == "institutional"]
    assert broken and all(not status.final and status.error == "RuntimeError" for status in broken)
    assert any(
        getattr(record, "event", None) == "taiwan_market_data.finality.missed"
        for record in caplog.records
    )


def test_sampler_tick_runs_missed_finality_check(monkeypatch) -> None:
    _stub_tw_holidays(monkeypatch)
    reset_job_health_for_tests()
    margin_repo = FakeMarginRepo()
    margin_repo.final_days = set()
    early = datetime(2026, 7, 14, 1, 0, tzinfo=UTC)  # Tue 09:00 Taipei
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=margin_repo,
        now_provider=lambda: early,
    )
    monkeypatch.setattr(
        service,
        "refresh_recent",
        lambda **kwargs: _stored_summary(local_day=date(2026, 7, 13)),
    )
    wait_state = {"entered": False}

    def fake_wait(timeout=None):
        if timeout == 0:
            if wait_state["entered"]:
                return True
            wait_state["entered"] = True
            return False
        return True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert service.last_finality_status
    assert {
        status.market for status in service.last_finality_status
        if status.dataset == "margin_short" and not status.final
    } == {"TWSE", "TPEx"}


def test_sampler_skips_second_run_same_local_day(monkeypatch) -> None:
    calls: list[str] = []
    late = datetime(2026, 7, 10, 12, 0, tzinfo=UTC)
    service = TaiwanMarketDataRefreshService(
        institutional_repository=FakeInstitutionalRepo(),
        margin_short_repository=FakeMarginRepo(),
        now_provider=lambda: late,
    )
    service._last_scheduler_local_date = date(2026, 7, 10)
    monkeypatch.setattr(
        service,
        "refresh_recent",
        lambda **kwargs: calls.append(kwargs["trigger"]),
    )

    wait_state = {"entered": False}

    def fake_wait(timeout=None):
        if timeout == 0:
            if wait_state["entered"]:
                return True
            wait_state["entered"] = True
            return False
        return True

    monkeypatch.setattr(service._stop_event, "wait", fake_wait)
    service._run_sampler(poll_seconds=1, recent_days=7)

    assert calls == []
