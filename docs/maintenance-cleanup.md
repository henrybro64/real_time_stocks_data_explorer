# Recurring maintenance cleanup

Cadence for [issue #236](https://github.com/henrybro64/real_time_stocks_data_explorer/issues/236): every **6–8 weeks**, or after a cluster of major feature PRs. Each pass should stay small, preserve behavior, and only remove clearly unused or obsolete code/docs.

## Latest pass

| Field | Value |
| --- | --- |
| Date | 2026-12-21 |
| Branches | `maintenance-cleanup-2026-12-dead-code` ([#400](https://github.com/henrybro64/real_time_stocks_data_explorer/pull/400)), `maintenance-cleanup-2026-12-dedup` ([#401](https://github.com/henrybro64/real_time_stocks_data_explorer/pull/401)) |
| Focus | Tier A dead code + unused i18n keys; Tier D behavior-preserving dedup of identical helpers |
| Next suggested trigger | **~2027-02-01**, or sooner if another large feature cluster lands |

### Removed in this pass

Dead code (#400). Each item was confirmed by a repo-wide search, including string and dynamic uses.

| Item | Evidence |
| --- | --- |
| `tw_provider` session-candle helpers, `TwResearchRepository.count_symbol_results` / `count_active_scan_batch_leases` / `fail_first_pass_job`, `ResearchRunStore` phase starters, `persistence.retention_cleanup`, `first_pass.collect_first_pass_for_universe`, institutional lots helpers, and small repository/auth helpers (about 416 backend lines) | No callers, or only test stubs. The stubs were removed and no test cases were deleted |
| Legacy standalone-scan client functions in `frontend/src/services/api/twResearch.ts` and their `vi.fn` mocks | No production callers |
| 15 frontend symbols un-exported; `BACKEND_QUOTE_REFRESHER_OPEN_POLL_MS` merged into `WATCHLIST_QUOTE_REFETCH_INTERVAL_OPEN_MS` | `knip` unused / duplicate export |
| 52 i18n keys | `npm run i18n:unused` (new `frontend/scripts/find-unused-i18n-keys.mjs`): no reference in `src` or tests, no dynamic-prefix match |

Dedup (#401). Every move kept one copy and imported it, with no behavior change:

| Shared helper | Replaced copies |
| --- | --- |
| `schemas/stock.stock_to_response` | 7 identical StockRecord→StockResponse mappers (routes `themes`, `history`, `quotes`, `search`, `portfolio`, `alerts`; `rankings_service`) |
| `schemas/quote.quote_to_response` (existing) | The `_quote_schema` wrappers in `routes/quotes.py` and `routes/portfolio.py` |
| `quote_redis_cache.redis_get` / `redis_setex` | Private copies in `stock_analysis_redis_cache`, `taiwan_signals_redis_cache`, `rankings_external_source`, `tw_price_limit_rankings`; log labels unchanged |
| `services/coerce.py` (`coerce_int`, `coerce_str`, `optional_float`) | Byte-identical copies in `stock_analysis_service`, `stock_analysis_fundamental`, `technical_results`, `tw_ownership_concentration_service`, `tw_profitability_service` |
| `services/tw_chip_common.py`; `taiwan_market_data.default_quote_source` | Identical institutional / margin-short helpers |
| `tw_research/repair_common.py` | Identical institutional / valuation repair helpers |
| `backend/scripts/_repair_cli.py` | Shared path checks, argparse flags, apply guards and report writing in the two `reconcile_first_pass_*_evidence` CLIs |
| Small pairs | `_default_*` loaders (kept in `enrichment`), `_theme_keys_for` (kept in `first_pass`), `candle_date` (kept in `coverage`), `_month_anchor` (kept in `tw_provider`), `yahoo_headers` (kept in `tw_profitability_yahoo`) |

**Kept on purpose:**
- The listed variants that differ (non-identical float coercers; `_source_for_market` / `_response_source`, which bind different per-module source labels).
- `TwResearchRepository.delete_snapshots_older_than`, orphaned by this pass but in repository code that was out of scope. Candidate for the next pass. (`QuoteRefresherService._renew_locks_until`, also orphaned, was removed in #400: the shared lock heartbeat from #274 replaced it.)
- `listQuery` and the recent-scan list error banner, which are intentional and tested.

**Verification (local, 2026-12-21, both branches):**
- `pytest backend/tests/unit`: 2435 passed.
- Integration against `stocks_test`: 205 passed.
- Frontend `vitest`: 702 passed; `tsc --noEmit` and `npm run build` passed.
- `vulture --min-confidence 60`: 592 → 566 findings.
- `knip`: unused exports and types went from 30 to 8, all in e2e fixtures.

**Follow-up proposal (PR 3, not implemented):** remove the legacy standalone-scan endpoints and the #330 scheduler path, and resolve the unused AI-provider and Entra logout settings. `TW_CHIP_*_READY` turned out to be wired (`chip_evidence.publication_ready_time` reads the setting through `getattr`, which a name search misses); the proposal is to add a test for the settings path. See [#400](https://github.com/henrybro64/real_time_stocks_data_explorer/pull/400).

### Previous pass (2026-10-07)

Removed the unused TWSE/TPEx text-fetch path, `any_settle_window_open`, `ArchiveCaptureTarget`, `RankingsExternalSource._read_cache`, the TDCC row parser, `trim_moving_averages`, three test-only wrappers, and unused frontend `formatDateOnly` / quote-warming re-exports. Verification: unit pytest 1330 passed; frontend 425 passed; `tsc` and build passed; integration skipped without `DATABASE_URL`.

### Previous pass (2026-09-26)

Removed module wrappers `fetch_twse_text` / `fetch_tpex_text`, `TimedOperation`, an unused archive session-factory override, `StockThemeService.get_themes_for_stock`, and unused frontend price-tone / watchlist helpers. Verification: unit pytest 1211 passed; targeted frontend tests 79 passed.

### Previous pass (#236, 2026-09-17)

Removed unused `updatePortfolioAsset` / `fetchAiInsight` wrappers and dead `SearchResult` / `QuotesResponse` aliases. Synced ownership, profitability, and key-price-level docs.

**Verification (local, 2026-09-17):** unit pytest passed; integration skipped without `DATABASE_URL`; frontend **382** tests and `npm run build` passed.


## Intentionally kept (look unused in UI)

These remain part of the public backend/API surface even though the current UI does not call them:

| Surface | Why keep |
| --- | --- |
| `PATCH /api/portfolio/assets/{id}` (+ `PortfolioAssetUpdate` contracts) | Live update API; assets UI is create/delete-only today |
| `GET /api/ai/insights/{stock_id}` (+ `AiInsightResponse` contracts) | Live insight endpoint; stock detail uses `/analysis` instead |
| Shared-contract response subtypes used only as nested fields | Compose imported response types; not dead |
| `oauth_identities` table / `OAuthIdentity` model | Used by Entra External ID (#240); keep |
| `/api/stream` WebSocket | Unused by the frontend (it polls), but documented in product scope as a cache-first push API for other clients |
| Test seams: `ready_trading_date`, `get_rankings_archive_engine`, `get_cached_quote`, `*_for_tests` resets | Production uses the underlying logic; these keep that logic directly testable |
| `RankingsArchiveService.preview_retention_purge` | Documented operator-shell tool (#188), not called by the app by design |
| `allure`, `allure-playwright`, `allure-vitest` dev dependencies | `knip` reports them unused, but Vitest/Playwright reporter config and the CI Allure job load them |

Do not delete these without a separate, justified API-removal change.

## PR checklist (each cleanup)

- What was removed / merged / shortened, with evidence it was unused or obsolete
- Questionable items kept and why (see table above when still accurate)
- Tests / builds / checks run
- Follow-ups deferred
- Update **Next suggested trigger** in this file
