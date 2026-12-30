from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from threading import Event, Lock, Thread
from time import perf_counter
from typing import Callable, Literal
from zoneinfo import ZoneInfo

from app.core.diagnostics import elapsed_ms
from app.repositories.taiwan_market_daily_repository import (
    taiwan_institutional_daily_repository,
    taiwan_margin_short_daily_repository,
)
from app.services import tw_exchange_sessions
from app.services.http_client import HttpFetchError
from app.services.taiwan_daily_finality import (
    FinalityStatus,
    check_missed_finality,
    final_after_local_time,
    latest_final_trading_day,
)
from app.services.taiwan_history_scan import (
    candidate_start_date,
    iter_candidate_weekdays,
)
from app.services.taiwan_market_data import is_taiwan_no_data_payload
from app.services.tw_institutional_service import (
    fetch_institutional_market_payload,
    institutional_source_for_market,
    parse_all_institutional_records,
)
from app.services.tw_margin_short_service import (
    SourceStatus,
    _fetch_tpex_borrowed_short_payload,
    _fetch_tpex_margin_payload,
    _fetch_twse_borrowed_short_payload,
    _fetch_twse_close_payload,
    _fetch_twse_margin_payload,
    assess_margin_short_core_payload,
    margin_short_source_for_market,
    parse_all_margin_short_records,
    refresh_error_for_core_statuses,
)

logger = logging.getLogger(__name__)

TWBoard = Literal["TWSE", "TPEx"]
DatasetKind = Literal["institutional", "margin_short"]
_DEFAULT_RECENT_DAYS = 7
_MARKETS: tuple[TWBoard, ...] = ("TWSE", "TPEx")
_REQUIRED_DAY_FEEDS: tuple[tuple[DatasetKind, TWBoard], ...] = tuple(
    (dataset, market)
    for dataset in ("institutional", "margin_short")
    for market in _MARKETS
)

PayloadFetcher = Callable[[date], object]
NowProvider = Callable[[], datetime]


@dataclass(frozen=True)
class DatasetDayResult:
    dataset: DatasetKind
    market: TWBoard
    requested_date: str
    resolved_date: str | None
    rows_fetched: int
    rows_inserted: int
    rows_updated: int
    skipped_no_data: bool
    error: str | None = None


@dataclass(frozen=True)
class TaiwanMarketDataRefreshSummary:
    trigger: str
    days: int
    started_at: str
    finished_at: str
    results: tuple[DatasetDayResult, ...]

    @property
    def rows_upserted(self) -> int:
        return sum(item.rows_inserted + item.rows_updated for item in self.results)

    @property
    def error_count(self) -> int:
        return sum(1 for item in self.results if item.error)


class TaiwanMarketDataRefreshService:
    def __init__(
        self,
        *,
        institutional_repository=taiwan_institutional_daily_repository,
        margin_short_repository=taiwan_margin_short_daily_repository,
        now_provider: NowProvider | None = None,
        twse_institutional_fetcher: PayloadFetcher | None = None,
        tpex_institutional_fetcher: PayloadFetcher | None = None,
        twse_margin_fetcher: PayloadFetcher | None = None,
        twse_borrowed_short_fetcher: PayloadFetcher | None = None,
        twse_close_fetcher: PayloadFetcher | None = None,
        tpex_margin_fetcher: PayloadFetcher | None = None,
        tpex_borrowed_short_fetcher: PayloadFetcher | None = None,
    ) -> None:
        self._institutional_repository = institutional_repository
        self._margin_short_repository = margin_short_repository
        self._now_provider = now_provider or (lambda: datetime.now(UTC))
        self._twse_institutional_fetcher = (
            twse_institutional_fetcher
            or (lambda current_date: fetch_institutional_market_payload("TWSE", current_date))
        )
        self._tpex_institutional_fetcher = (
            tpex_institutional_fetcher
            or (lambda current_date: fetch_institutional_market_payload("TPEx", current_date))
        )
        self._twse_margin_fetcher = twse_margin_fetcher or _fetch_twse_margin_payload
        self._twse_borrowed_short_fetcher = (
            twse_borrowed_short_fetcher or _fetch_twse_borrowed_short_payload
        )
        self._twse_close_fetcher = twse_close_fetcher or _fetch_twse_close_payload
        self._tpex_margin_fetcher = tpex_margin_fetcher or _fetch_tpex_margin_payload
        self._tpex_borrowed_short_fetcher = (
            tpex_borrowed_short_fetcher or _fetch_tpex_borrowed_short_payload
        )
        self._lock = Lock()
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._last_scheduler_local_date: date | None = None
        self.last_finality_status: tuple[FinalityStatus, ...] = ()

    @staticmethod
    def _day_result(
        *,
        dataset: DatasetKind,
        market: TWBoard,
        current_date: date,
        resolved_date: str | None = None,
        rows_fetched: int = 0,
        rows_inserted: int = 0,
        rows_updated: int = 0,
        skipped_no_data: bool = False,
        error: str | None = None,
    ) -> DatasetDayResult:
        return DatasetDayResult(
            dataset=dataset,
            market=market,
            requested_date=current_date.isoformat(),
            resolved_date=resolved_date,
            rows_fetched=rows_fetched,
            rows_inserted=rows_inserted,
            rows_updated=rows_updated,
            skipped_no_data=skipped_no_data,
            error=error,
        )

    def start_background_sampler(
        self,
        poll_seconds: int,
        *,
        recent_days: int,
    ) -> None:
        if (
            not self._institutional_repository.is_available()
            or not self._margin_short_repository.is_available()
        ):
            logger.info(
                "Taiwan market data refresh sampler skipped because the database is unavailable",
                extra={
                    "event": "taiwan_market_data.sampler.skipped",
                    "reason": "database_unavailable",
                },
            )
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = Thread(
                target=self._run_sampler,
                args=(poll_seconds, recent_days),
                name="taiwan-market-data-refresh",
                daemon=True,
            )
            self._thread.start()
            logger.info(
                "Taiwan market data refresh sampler started",
                extra={
                    "event": "taiwan_market_data.sampler.started",
                    "poll_seconds": poll_seconds,
                    "final_after_local": final_after_local_time().strftime("%H:%M"),
                    "recent_days": recent_days,
                },
            )

    def stop_background_sampler(self) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
        self._thread = None

    def refresh(
        self,
        *,
        days: int,
        trigger: str,
        include_institutional: bool = True,
        include_margin_short: bool = True,
        must_include_date: date | None = None,
    ) -> TaiwanMarketDataRefreshSummary:
        started = self._now_provider()
        started_at_perf = perf_counter()
        requested_days = max(days, 1)
        start_date = candidate_start_date(started)
        window_days = max(requested_days * 2, requested_days + 14)
        if must_include_date is not None and must_include_date <= start_date:
            window_days = max(window_days, (start_date - must_include_date).days + 1)
        results: list[DatasetDayResult] = []

        logger.info(
            "Taiwan market data refresh started",
            extra={
                "event": "taiwan_market_data.refresh.started",
                "trigger": trigger,
                "days": requested_days,
                "start_date": start_date.isoformat(),
                "include_institutional": include_institutional,
                "include_margin_short": include_margin_short,
            },
        )

        for current_date in iter_candidate_weekdays(start_date, window_days):
            if include_institutional:
                for market in _MARKETS:
                    results.append(self._refresh_institutional_day(market, current_date))
            if include_margin_short:
                for market in _MARKETS:
                    results.append(self._refresh_margin_short_day(market, current_date))
            # Stop once we have covered enough weekday probes for the requested history
            # AND reached any explicit finality target (e.g. after a long holiday closure).
            weekday_count = sum(
                1
                for offset in range((start_date - current_date).days + 1)
                if (start_date - timedelta(days=offset)).weekday() < 5
            )
            covered_target = must_include_date is None or current_date <= must_include_date
            if weekday_count >= requested_days and covered_target:
                break

        finished = self._now_provider()
        summary = TaiwanMarketDataRefreshSummary(
            trigger=trigger,
            days=requested_days,
            started_at=started.astimezone(UTC).isoformat(),
            finished_at=finished.astimezone(UTC).isoformat(),
            results=tuple(results),
        )
        logger.info(
            "Taiwan market data refresh completed",
            extra={
                "event": "taiwan_market_data.refresh.completed",
                "trigger": trigger,
                "days": requested_days,
                "day_results": len(summary.results),
                "rows_upserted": summary.rows_upserted,
                "error_count": summary.error_count,
                "duration_ms": elapsed_ms(started_at_perf),
            },
        )
        return summary

    def refresh_recent(
        self,
        *,
        trigger: str,
        recent_days: int = _DEFAULT_RECENT_DAYS,
        must_include_date: date | None = None,
    ) -> TaiwanMarketDataRefreshSummary:
        return self.refresh(
            days=max(recent_days, 1),
            trigger=trigger,
            must_include_date=must_include_date,
        )

    def _refresh_institutional_day(self, market: TWBoard, current_date: date) -> DatasetDayResult:
        if not self._institutional_repository.is_available():
            return self._day_result(
                dataset="institutional",
                market=market,
                current_date=current_date,
                error="database_unavailable",
            )

        fetcher = (
            self._tpex_institutional_fetcher
            if market == "TPEx"
            else self._twse_institutional_fetcher
        )
        fetched_at = self._now_provider()
        try:
            payload = fetcher(current_date)
        except HttpFetchError as exc:
            logger.warning(
                "Institutional refresh fetch failed",
                extra={
                    "event": "taiwan_market_data.institutional.fetch_error",
                    "market": market,
                    "requested_date": current_date.isoformat(),
                    "error": str(exc),
                },
            )
            return self._day_result(
                dataset="institutional",
                market=market,
                current_date=current_date,
                error=str(exc),
            )

        if is_taiwan_no_data_payload(payload):
            return self._day_result(
                dataset="institutional",
                market=market,
                current_date=current_date,
                skipped_no_data=True,
            )

        try:
            records = parse_all_institutional_records(
                payload,
                market=market,
                current_date=current_date,
            )
            source = institutional_source_for_market(market)
            stats = self._institutional_repository.upsert_records(
                market=market,
                source=source,
                records=records,
                fetched_at=fetched_at,
            )
        except Exception as exc:  # noqa: BLE001 - continue job on single-day failure
            logger.exception(
                "Institutional refresh upsert failed",
                extra={
                    "event": "taiwan_market_data.institutional.upsert_error",
                    "market": market,
                    "requested_date": current_date.isoformat(),
                },
            )
            return self._day_result(
                dataset="institutional",
                market=market,
                current_date=current_date,
                error=str(exc),
            )

        return self._day_result(
            dataset="institutional",
            market=market,
            current_date=current_date,
            resolved_date=records[0].date if records else None,
            rows_fetched=len(records),
            rows_inserted=stats.inserted,
            rows_updated=stats.updated,
        )

    def _fetch_optional_core_payload(
        self,
        fetcher: PayloadFetcher,
        current_date: date,
        *,
        market: TWBoard,
        source_type: str,
        payload_kind: Literal["twse", "tpex"],
    ) -> tuple[object | None, str | None, SourceStatus]:
        """Return ``(usable_payload, error_message, status)`` for one core feed."""
        try:
            payload = fetcher(current_date)
        except HttpFetchError as exc:
            status, _usable = assess_margin_short_core_payload(
                None,
                payload_kind=payload_kind,
                error=exc,
            )
            logger.warning(
                "Margin-short refresh core fetch failed",
                extra={
                    "event": "taiwan_market_data.margin_short.fetch_error",
                    "market": market,
                    "requested_date": current_date.isoformat(),
                    "source_type": source_type,
                    "http_status_code": getattr(exc, "status_code", None),
                    "content_type": getattr(exc, "content_type", None),
                    "response_classification": getattr(exc, "classification", None)
                    or status,
                    "error": str(exc),
                },
            )
            return None, str(exc), status

        status, usable = assess_margin_short_core_payload(
            payload,
            payload_kind=payload_kind,
        )
        if status == "schema_error":
            logger.warning(
                "Margin-short refresh core payload schema error",
                extra={
                    "event": "taiwan_market_data.margin_short.schema_error",
                    "market": market,
                    "requested_date": current_date.isoformat(),
                    "source_type": source_type,
                    "response_classification": "unexpected-schema",
                },
            )
            return None, "schema_error", status
        if status == "no_data":
            return None, None, status
        return usable, None, status

    def _refresh_margin_short_day(self, market: TWBoard, current_date: date) -> DatasetDayResult:
        if not self._margin_short_repository.is_available():
            return self._day_result(
                dataset="margin_short",
                market=market,
                current_date=current_date,
                error="database_unavailable",
            )

        # Fetch core sources independently so one HTTP outage still allows partial
        # rows from the successful feed (matches live TaiwanMarginShortService).
        payload_kind: Literal["twse", "tpex"]
        if market == "TPEx":
            margin_fetcher = self._tpex_margin_fetcher
            borrowed_fetcher = self._tpex_borrowed_short_fetcher
            payload_kind = "tpex"
        else:
            margin_fetcher = self._twse_margin_fetcher
            borrowed_fetcher = self._twse_borrowed_short_fetcher
            payload_kind = "twse"

        fetched_at = self._now_provider()
        margin_payload, margin_error, margin_status = self._fetch_optional_core_payload(
            margin_fetcher,
            current_date,
            market=market,
            source_type="margin",
            payload_kind=payload_kind,
        )
        borrowed_payload, borrowed_error, borrowed_status = self._fetch_optional_core_payload(
            borrowed_fetcher,
            current_date,
            market=market,
            source_type="borrowed-short",
            payload_kind=payload_kind,
        )
        if margin_payload is None and borrowed_payload is None:
            soft_empty_error = refresh_error_for_core_statuses(margin_status, borrowed_status)
            if soft_empty_error is None:
                return self._day_result(
                    dataset="margin_short",
                    market=market,
                    current_date=current_date,
                    skipped_no_data=True,
                )
            error = margin_error or borrowed_error or soft_empty_error
            return self._day_result(
                dataset="margin_short",
                market=market,
                current_date=current_date,
                error=error,
            )

        # Close supplement is optional (matches live read path); never abort core upsert.
        close_payload: object | None
        try:
            close_payload = self._twse_close_fetcher(current_date)
        except HttpFetchError as exc:
            logger.warning(
                "Margin-short close supplement fetch failed; continuing without close",
                extra={
                    "event": "taiwan_market_data.margin_short.close_fetch_error",
                    "market": market,
                    "requested_date": current_date.isoformat(),
                    "http_status_code": getattr(exc, "status_code", None),
                    "content_type": getattr(exc, "content_type", None),
                    "response_classification": getattr(exc, "classification", None),
                    "error": str(exc),
                },
            )
            close_payload = None

        try:
            records = parse_all_margin_short_records(
                market=market,
                current_date=current_date,
                margin_payload=margin_payload,
                borrowed_payload=borrowed_payload,
                close_payload=close_payload,
            )
            source = margin_short_source_for_market(market)
            stats = self._margin_short_repository.upsert_records(
                market=market,
                source=source,
                records=records,
                fetched_at=fetched_at,
            )
        except Exception as exc:  # noqa: BLE001 - continue job on single-day failure
            logger.exception(
                "Margin-short refresh upsert failed",
                extra={
                    "event": "taiwan_market_data.margin_short.upsert_error",
                    "market": market,
                    "requested_date": current_date.isoformat(),
                },
            )
            return self._day_result(
                dataset="margin_short",
                market=market,
                current_date=current_date,
                error=str(exc),
            )

        return self._day_result(
            dataset="margin_short",
            market=market,
            current_date=current_date,
            resolved_date=records[0].date if records else None,
            rows_fetched=len(records),
            rows_inserted=stats.inserted,
            rows_updated=stats.updated,
        )

    def check_finality(self, now: datetime) -> list[FinalityStatus]:
        """Warn when the latest alertable trading day is not final for every feed (#396)."""
        repositories = {
            "institutional": self._institutional_repository,
            "margin_short": self._margin_short_repository,
        }
        tw_exchange_sessions.ensure_recent(now)
        statuses = check_missed_finality(
            now,
            has_final_rows=lambda dataset, market, trade_date: repositories[
                dataset
            ].has_final_rows(market=market, trade_date=trade_date),
            feeds=_REQUIRED_DAY_FEEDS,
        )
        self.last_finality_status = tuple(statuses)
        return statuses

    def _run_sampler(self, poll_seconds: int, recent_days: int) -> None:
        from app.core.config import settings
        from app.jobs.health import JOB_TICK_INCOMPLETE, run_guarded_tick
        from app.services.job_leader_lock import (
            daily_job_already_ran,
            next_tick_wait_seconds,
            release_job_leadership,
            remember_daily_job,
            run_leader_tick,
            try_acquire_job_leadership,
        )

        timezone_name = settings.taiwan_market_data_timezone or "Asia/Taipei"
        local_tz = ZoneInfo(timezone_name)
        while not self._stop_event.wait(0):
            def _tick() -> object:
                token = try_acquire_job_leadership(
                    "taiwan-market-data-refresh",
                    ttl_seconds=max(120, int(poll_seconds)),
                )
                if token is None:
                    return JOB_TICK_INCOMPLETE
                now = self._now_provider()
                try:
                    return _leader_tick(token, now)
                finally:
                    self.check_finality(self._now_provider())

            def _leader_tick(token: str, now: datetime) -> object:
                try:
                    local_now = now.astimezone(local_tz)
                    local_day = local_now.date()
                    # Rows fetched before the cutoff are not final (#396), so the
                    # daily run waits for it instead of a fixed publish hour.
                    final_after = final_after_local_time()
                    if local_now.time() < final_after:
                        logger.info(
                            "Taiwan market data refresh skipped before finality cutoff",
                            extra={
                                "event": "taiwan_market_data.scheduler.skipped_before_cutoff",
                                "local_time": local_now.strftime("%H:%M"),
                                "final_after_local": final_after.strftime("%H:%M"),
                                "timezone": timezone_name,
                            },
                        )
                        return JOB_TICK_INCOMPLETE
                    if (
                        self._last_scheduler_local_date == local_day
                        or daily_job_already_ran(
                            "taiwan-market-data-refresh",
                            local_day.isoformat(),
                        )
                    ):
                        logger.info(
                            "Taiwan market data refresh skipped; already ran today",
                            extra={
                                "event": "taiwan_market_data.scheduler.skipped_already_ran",
                                "local_date": local_day.isoformat(),
                                "timezone": timezone_name,
                            },
                        )
                        return JOB_TICK_INCOMPLETE
                    tw_exchange_sessions.ensure_recent(now)
                    target_day = latest_final_trading_day(now)
                    summary = self.refresh_recent(
                        trigger="scheduler",
                        recent_days=recent_days,
                        must_include_date=target_day,
                    )
                    if self._current_trading_day_stored(summary, target_day):
                        self._last_scheduler_local_date = local_day
                        remember_daily_job(
                            "taiwan-market-data-refresh",
                            local_day.isoformat(),
                        )
                        return None
                    logger.info(
                        "Taiwan market data refresh will retry; trading-day data not stored yet",
                        extra={
                            "event": "taiwan_market_data.scheduler.retry_same_day",
                            "local_date": local_day.isoformat(),
                            "target_trading_day": target_day.isoformat(),
                            "timezone": timezone_name,
                            "rows_upserted": summary.rows_upserted,
                            "error_count": summary.error_count,
                        },
                    )
                    release_job_leadership("taiwan-market-data-refresh", token)
                    return JOB_TICK_INCOMPLETE
                except Exception:
                    release_job_leadership("taiwan-market-data-refresh", token)
                    raise

            run_guarded_tick(
                "taiwan-market-data-refresh",
                event="taiwan_market_data.scheduler.failed",
                tick=lambda: run_leader_tick("taiwan-market-data-refresh", _tick),
            )
            # Only a leadership skip retries soon. "Before finality cutoff" and
            # "already ran today" are incomplete too, but keep the normal poll (#292).
            if self._stop_event.wait(
                next_tick_wait_seconds("taiwan-market-data-refresh", poll_seconds)
            ):
                return

    @staticmethod
    def _feed_stored_for_date(result: DatasetDayResult, target_text: str) -> bool:
        """True when this feed persisted rows whose session date is ``target_text``."""
        return (
            result.error is None
            and result.resolved_date == target_text
            and (result.rows_inserted + result.rows_updated) > 0
        )

    @staticmethod
    def _current_trading_day_stored(
        summary: TaiwanMarketDataRefreshSummary,
        target_day: date,
    ) -> bool:
        """True when every required feed persisted ``target_day`` (#266).

        The scheduler passes the latest FINAL trading day (#396); the run fetched
        it after the cutoff, so stored rows for it are final.
        """
        target_text = target_day.isoformat()
        for dataset, market in _REQUIRED_DAY_FEEDS:
            matched = next(
                (
                    result
                    for result in summary.results
                    if result.dataset == dataset
                    and result.market == market
                    and result.requested_date == target_text
                ),
                None,
            )
            if matched is None or not TaiwanMarketDataRefreshService._feed_stored_for_date(
                matched,
                target_text,
            ):
                return False
        return True


taiwan_market_data_refresh_service = TaiwanMarketDataRefreshService()
