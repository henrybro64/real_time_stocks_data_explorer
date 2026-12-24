import type {
  AlertEvent,
  AlertRule,
  AlertRuleCreate,
  AlertRuleUpdate,
  HistoryResponse,
  RankingResponse,
  RankingsHistoryDatesResponse,
  RankingType,
  RankingUniverse,
  KeyStatistics,
  MarketIndex,
  MarketStatus,
  FxRate,
  CommodityQuote,
  NewsItem,
  AiProviderPreference,
  ApiKeyStatus,
  PortfolioAsset,
  PortfolioAnalysisResponse,
  PortfolioAssetCreate,
  PortfolioHistoryResponse,
  PortfolioAssetSummary,
  PortfolioPosition,
  PortfolioPositionCreate,
  PortfolioPositionUpdate,
  PortfolioSummary,
  QuoteResponse,
  StockAnalysisResponse,
  TaiwanInstitutionalInvestorsResponse,
  TaiwanMarginShortResponse,
  TaiwanOwnershipConcentrationResponse,
  TaiwanProfitabilityResponse,
  TWStockInsights,
  USStockInsights,
  WatchlistResponse,
} from "@shared/api";
import type { ChartLayout, TimeRange } from "@shared/quote";
import type { Stock } from "@shared/stock";

type ApiErrorKind =
  | "auth"
  | "permission"
  | "unavailable"
  | "validation"
  | "not_found"
  | "unknown";

export class ApiError extends Error {
  readonly detail: string | null;
  readonly kind: ApiErrorKind;
  readonly requestId: string | null;
  readonly status: number | null;
  readonly retryAfterSeconds: number | null;
  /** Parsed JSON body when present (e.g. 410 tombstone payloads). */
  readonly body: unknown | null;

  constructor(
    message: string,
    options: {
      status?: number | null;
      detail?: string | null;
      kind: ApiErrorKind;
      requestId?: string | null;
      retryAfterSeconds?: number | null;
      body?: unknown | null;
    },
  ) {
    super(message);
    this.name = "ApiError";
    this.status = options.status ?? null;
    this.detail = options.detail ?? null;
    this.kind = options.kind;
    this.requestId = options.requestId ?? null;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
    this.body = options.body ?? null;
  }
}

/**
 * API environment (Next.js):
 *
 * - **Same-origin (recommended):** leave `NEXT_PUBLIC_API_BASE_URL` unset or empty.
 *   The browser calls `/api/...` on the current origin; Next.js rewrites proxy to the backend
 *   (see `BACKEND_PROXY_URL` in `next.config.mjs`).
 *
 * - **Direct backend (e.g. debugging):** set `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000`
 *   and ensure `CORS_ORIGINS` on the backend includes your UI origin.
 */
const rawBase = process.env.NEXT_PUBLIC_API_BASE_URL;
const API_BASE_URL =
  rawBase === undefined || rawBase === ""
    ? ""
    : rawBase.replace(/\/$/, "");

const API_PREFIX = (process.env.NEXT_PUBLIC_API_PREFIX ?? "/api").replace(/\/$/, "") || "/api";

function buildPath(path: string): string {
  if (!path.startsWith("/")) {
    throw new Error(`API path must start with '/': ${path}`);
  }
  return `${API_PREFIX}${path}`;
}

/** Full URL for HTTP(S) requests (relative when same-origin). */
export function apiUrl(path: string): string {
  const p = buildPath(path);
  if (API_BASE_URL === "") {
    return p;
  }
  return `${API_BASE_URL}${p}`;
}

const defaultFetchInit: RequestInit = {
  credentials: "include",
};

function classifyApiErrorKind(status: number | null, detail: string | null, message: string): ApiErrorKind {
  const text = `${detail ?? ""} ${message}`.toLowerCase();

  if (status === 401 || text.includes("not authenticated") || text.includes("invalid username or password")) {
    return "auth";
  }
  if (
    status === 403 ||
    text.includes("forbidden") ||
    text.includes("permission") ||
    text.includes("denied access")
  ) {
    return "permission";
  }
  if (
    status === 429 ||
    status === 502 ||
    status === 503 ||
    status === 504 ||
    text.includes("failed to fetch") ||
    text.includes("load failed") ||
    text.includes("failed to load") ||
    text.includes("networkerror") ||
    text.includes("network request failed") ||
    text.includes("timeout") ||
    text.includes("timed out") ||
    text.includes("temporarily unavailable") ||
    text.includes("provider unavailable") ||
    text.includes("rate-limited") ||
    text.includes("could not be interpreted")
  ) {
    return "unavailable";
  }
  if (status === 400 || status === 409 || status === 422) {
    return "validation";
  }
  if (status === 404) {
    return "not_found";
  }
  return "unknown";
}

/** Bounded React Query retries for stock-detail TW profitability (and similar). */
const STOCK_DETAIL_QUERY_MAX_RETRIES = 2;
const STOCK_DETAIL_RETRY_DELAY_MS = 1_000;

/**
 * Retry only transient upstream/network failures. Never retry validation,
 * auth, permission, or not-found — those will not fix themselves (#230).
 */
export function shouldRetryStockDetailQuery(failureCount: number, error: unknown): boolean {
  if (isAbortError(error)) {
    return false;
  }
  const apiError = error instanceof ApiError ? error : toApiError(error);
  if (
    apiError.kind === "validation" ||
    apiError.kind === "auth" ||
    apiError.kind === "permission" ||
    apiError.kind === "not_found" ||
    apiError.status === 400 ||
    apiError.status === 422 ||
    apiError.status === 401 ||
    apiError.status === 403 ||
    apiError.status === 404
  ) {
    return false;
  }
  if (
    apiError.status === 429 ||
    apiError.status === 502 ||
    apiError.status === 503 ||
    apiError.status === 504 ||
    apiError.kind === "unavailable" ||
    // Status-less browser network failures (e.g. Safari "Load failed" TypeError).
    apiError.status == null
  ) {
    return failureCount < STOCK_DETAIL_QUERY_MAX_RETRIES;
  }
  return false;
}

/** Honor Retry-After on 429; otherwise use a short bounded backoff (#230). */
export function stockDetailRetryDelayMs(failureCount: number, error?: unknown): number {
  if (
    error instanceof ApiError &&
    error.retryAfterSeconds != null &&
    error.retryAfterSeconds > 0
  ) {
    return Math.max(error.retryAfterSeconds * 1000, STOCK_DETAIL_RETRY_DELAY_MS);
  }
  return STOCK_DETAIL_RETRY_DELAY_MS * Math.max(1, failureCount + 1);
}

/** FastAPI error bodies: `detail` as string, validation array, or object. */
async function failedRequestPayload(
  response: Response,
): Promise<{ detail: string | null; body: unknown | null }> {
  try {
    const payload = (await response.json()) as { detail?: unknown };
    const detailRaw = payload.detail;
    let detail: string | null = null;
    if (typeof detailRaw === "string") {
      detail = detailRaw;
    } else if (detailRaw != null) {
      detail = JSON.stringify(detailRaw);
    }
    return { detail, body: payload };
  } catch {
    /* ignore non-JSON body */
  }
  return { detail: null, body: null };
}

/** Parse HTTP Retry-After (delay-seconds or HTTP-date) into whole seconds. */
export function parseRetryAfterSeconds(header: string | null): number | null {
  if (header == null) {
    return null;
  }
  const trimmed = header.trim();
  if (trimmed === "") {
    return null;
  }
  const asSeconds = Number.parseInt(trimmed, 10);
  if (Number.isFinite(asSeconds) && String(asSeconds) === trimmed && asSeconds >= 0) {
    return asSeconds;
  }
  const asDateMs = Date.parse(trimmed);
  if (Number.isFinite(asDateMs)) {
    return Math.max(0, Math.ceil((asDateMs - Date.now()) / 1000));
  }
  return null;
}

function headerValue(response: Response, name: string): string | null {
  if (typeof response.headers?.get !== "function") return null;
  return response.headers.get(name);
}

/** Keep correlation ids. Drop anything that could be a credential or cookie. */
function safeRequestId(value: string | null): string | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (!/^[A-Za-z0-9_-]{8,64}$/.test(trimmed)) return null;
  return trimmed;
}

async function failedRequestError(response: Response): Promise<ApiError> {
  const { detail, body } = await failedRequestPayload(response);
  const message = detail ? `Request failed: ${response.status} - ${detail}` : `Request failed: ${response.status}`;
  const retryAfterHeader = headerValue(response, "Retry-After");
  return new ApiError(message, {
    status: response.status,
    detail,
    kind: classifyApiErrorKind(response.status, detail, message),
    requestId: safeRequestId(headerValue(response, "X-Request-ID")),
    retryAfterSeconds: parseRetryAfterSeconds(retryAfterHeader),
    body,
  });
}

/**
 * Extract a structured conflict/error ``reason`` from an ApiError.
 *
 * Real HTTP failures stringify object ``detail`` into ``ApiError.detail`` and
 * keep the original payload on ``ApiError.body`` (see ``failedRequestPayload``).
 * Prefer ``body.detail.reason``; fall back to parsing a JSON-stringified detail.
 */
export function apiErrorDetailReason(error: unknown): string | null {
  const api = error instanceof ApiError ? error : toApiError(error);
  const body = api.body;
  if (body && typeof body === "object" && !Array.isArray(body)) {
    const fromBody = reasonFromDetailValue(
      (body as { detail?: unknown }).detail,
    );
    if (fromBody) return fromBody;
  }
  return reasonFromDetailValue(api.detail);
}

function reasonFromDetailValue(value: unknown): string | null {
  if (value == null) return null;
  if (typeof value === "object" && !Array.isArray(value)) {
    const reason = (value as { reason?: unknown }).reason;
    if (typeof reason === "string" && reason.trim()) {
      return reason.trim();
    }
    return null;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) {
      return null;
    }
    try {
      return reasonFromDetailValue(JSON.parse(trimmed) as unknown);
    } catch {
      return null;
    }
  }
  return null;
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) {
    return error;
  }
  // fetch() network failures are typically TypeError; Safari often uses "Load failed".
  if (error instanceof TypeError) {
    return new ApiError(error.message, {
      status: null,
      detail: error.message,
      kind: "unavailable",
    });
  }
  if (error instanceof Error) {
    return new ApiError(error.message, {
      status: null,
      detail: error.message,
      kind: classifyApiErrorKind(null, error.message, error.message),
    });
  }
  return new ApiError("Unknown request failure", {
    status: null,
    detail: null,
    kind: "unknown",
  });
}

function mergeRequestInit(init?: RequestInit): RequestInit {
  return {
    ...defaultFetchInit,
    ...init,
    headers: {
      ...(defaultFetchInit.headers ?? {}),
      ...(init?.headers ?? {}),
    },
  };
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && (error.name === "AbortError" || error.name === "TimeoutError");
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  try {
    const response = await fetch(apiUrl(path), mergeRequestInit(init));
    if (!response.ok) {
      throw await failedRequestError(response);
    }
    return response;
  } catch (error) {
    if (isAbortError(error)) {
      throw error;
    }
    throw toApiError(error);
  }
}

export async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init);
  return (await response.json()) as T;
}

/** `filename` from a Content-Disposition header (RFC 6266 `filename*` preferred). */
export function contentDispositionFilename(header: string | null): string | null {
  if (!header) return null;
  const extended = /filename\*\s*=\s*([^']*)'[^']*'([^;]+)/i.exec(header);
  if (extended) {
    try {
      return decodeURIComponent(extended[2].trim());
    } catch {
      return null;
    }
  }
  const plain = /filename\s*=\s*("([^"]*)"|[^;]+)/i.exec(header);
  if (!plain) return null;
  const value = (plain[2] ?? plain[1]).trim();
  return value || null;
}

export type DownloadedFile = {
  blob: Blob;
  /** Server-provided filename, or null when the header is absent/unreadable. */
  filename: string | null;
};

/** Raw response body for a browser download; same credentials as JSON requests. */
export async function requestDownload(path: string, init?: RequestInit): Promise<DownloadedFile> {
  const response = await request(path, init);
  return {
    blob: await response.blob(),
    filename: contentDispositionFilename(response.headers.get("content-disposition")),
  };
}

export async function requestVoid(path: string, init?: RequestInit): Promise<void> {
  await request(path, init);
}

export async function requestJsonWithBody<T>(
  path: string,
  method: "POST" | "PATCH" | "PUT",
  payload: unknown,
): Promise<T> {
  return requestJson<T>(path, {
    method,
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init);
  if (!response.ok) {
    throw await failedRequestError(response);
  }
  return (await response.json()) as T;
}

export const RANKINGS_REQUEST_TIMEOUT_MS = 20_000;
export const RANKINGS_REQUEST_TIMEOUT_DETAIL = "Rankings request timed out";

function isRankingsRequestTimeoutError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.kind === "unavailable" &&
    error.detail === RANKINGS_REQUEST_TIMEOUT_DETAIL &&
    error.status == null
  );
}

export function shouldRetryRankingsQuery(failureCount: number, error: unknown): boolean {
  if (isRankingsRequestTimeoutError(error) || isAbortError(error)) {
    return false;
  }
  if (error instanceof ApiError) {
    // Definitive client/archive outcomes should not be re-polled.
    if (
      error.kind === "not_found" ||
      error.kind === "validation" ||
      error.status === 404 ||
      error.status === 422
    ) {
      return false;
    }
  }
  return failureCount < 3;
}

/** Bounded retries for Azure SQL AutoPause / cold-start on history dates (#177). */
const HISTORY_DATES_MAX_RETRIES = 4;
const HISTORY_DATES_RETRY_DELAY_MS = 8_000;

export function shouldRetryHistoryDatesQuery(
  failureCount: number,
  error: unknown,
): boolean {
  if (isAbortError(error)) {
    return false;
  }
  if (error instanceof ApiError) {
    // Only transient outages warrant AutoPause wake retries. SQL/app bugs (5xx
    // other than gateway/unavailable) must not burn the retry budget (#181).
    if (
      error.status === 503 ||
      error.status === 504 ||
      error.status === 502
    ) {
      return failureCount < HISTORY_DATES_MAX_RETRIES;
    }
    if (error.status == null && error.kind === "unavailable") {
      return failureCount < HISTORY_DATES_MAX_RETRIES;
    }
    return false;
  }
  return failureCount < HISTORY_DATES_MAX_RETRIES;
}

export function historyDatesRetryDelayMs(failureCount: number, error?: unknown): number {
  // Prefer server Retry-After (archive cooldown / wake hint) when present (#177).
  if (
    error instanceof ApiError
    && error.retryAfterSeconds != null
    && error.retryAfterSeconds > 0
  ) {
    return Math.max(error.retryAfterSeconds * 1000, HISTORY_DATES_RETRY_DELAY_MS);
  }
  // Align with backend cold-start cooldown / wake window.
  return HISTORY_DATES_RETRY_DELAY_MS * Math.max(1, failureCount);
}

async function fetchJsonWithTimeout<T>(
  path: string,
  timeoutMs: number,
  externalSignal?: AbortSignal,
  init?: RequestInit,
): Promise<T> {
  const controller = new AbortController();
  let timedOut = false;
  const timeoutId = setTimeout(() => {
    if (externalSignal?.aborted) {
      return;
    }
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const abortFromCaller = () => {
    controller.abort();
  };
  if (externalSignal?.aborted) {
    controller.abort();
  } else {
    externalSignal?.addEventListener("abort", abortFromCaller, { once: true });
  }
  try {
    return await fetchJson<T>(path, { ...init, signal: controller.signal });
  } catch (error) {
    if (externalSignal?.aborted) {
      if (isAbortError(error)) {
        throw error;
      }
      const cancelled = new Error("The user aborted a request.");
      cancelled.name = "AbortError";
      throw cancelled;
    }
    if (timedOut) {
      throw new ApiError(RANKINGS_REQUEST_TIMEOUT_DETAIL, {
        kind: "unavailable",
        detail: RANKINGS_REQUEST_TIMEOUT_DETAIL,
        status: null,
      });
    }
    if (isAbortError(error)) {
      throw error;
    }
    throw toApiError(error);
  } finally {
    clearTimeout(timeoutId);
    externalSignal?.removeEventListener("abort", abortFromCaller);
  }
}

export function fetchMarkets() {
  return fetchJson<MarketStatus[]>("/markets");
}

export function fetchMarketIndices() {
  return fetchJson<MarketIndex[]>("/markets/indices");
}

export function fetchUsdTwdFxRate() {
  return fetchJson<FxRate>("/markets/fx/usd-twd");
}

export function fetchWtiCrudeOilQuote() {
  return fetchJson<CommodityQuote>("/markets/commodities/wti-crude-oil");
}

export function searchStocks(query: string) {
  return fetchJson<Stock[]>(`/search?q=${encodeURIComponent(query)}`);
}

/** Matches the backend `QUOTE_BATCH_IDS_MAX` default (#272); also caps `/catalog/stocks`. */
const QUOTE_IDS_PER_REQUEST = 100;

export type CatalogStocksResponse = {
  stocks: Stock[];
  missingIds: string[];
};

/** Catalog-only names for display labels (#384); never quotes, history or collection. */
export async function fetchCatalogStocks(ids: string[]): Promise<CatalogStocksResponse> {
  const pages: CatalogStocksResponse[] = [];
  for (let start = 0; start < ids.length; start += QUOTE_IDS_PER_REQUEST) {
    const slice = ids.slice(start, start + QUOTE_IDS_PER_REQUEST);
    pages.push(
      await fetchJson<CatalogStocksResponse>(
        `/catalog/stocks?ids=${encodeURIComponent(slice.join(","))}`,
      ),
    );
  }
  return {
    stocks: pages.flatMap((page) => page.stocks),
    missingIds: pages.flatMap((page) => page.missingIds),
  };
}

export type ThemeLabel = {
  key: string;
  label: string;
  /** Present when `label` is not English (TW research presets). */
  labelEn?: string;
};

export function fetchThemes() {
  return fetchJson<ThemeLabel[]>("/themes");
}

export async function fetchQuotes(ids: string[]) {
  if (ids.length === 0) {
    return [];
  }
  const pages: QuoteResponse[][] = [];
  for (let start = 0; start < ids.length; start += QUOTE_IDS_PER_REQUEST) {
    const slice = ids.slice(start, start + QUOTE_IDS_PER_REQUEST);
    pages.push(
      await fetchJson<QuoteResponse[]>(
        `/quotes?ids=${encodeURIComponent(slice.join(","))}`,
      ),
    );
  }
  return pages.flat();
}

export function fetchQuote(stockId: string) {
  return fetchJson<QuoteResponse>(`/quotes/${encodeURIComponent(stockId)}`);
}

export type RankingQueryScope = RankingUniverse | "all";

export function fetchRankings(
  market: "US" | "TW",
  rankingType: RankingType,
  limit = 50,
  scope?: RankingQueryScope,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({
    market,
    type: rankingType,
    limit: String(limit),
  });
  if (scope === "all") {
    params.set("twBoard", "all");
  } else if (scope === "TWSE" || scope === "TPEx") {
    params.set("twBoard", scope);
    params.set("universe", scope);
  } else if (scope === "DJIA" || scope === "NASDAQ100") {
    params.set("universe", scope);
  }
  return fetchJsonWithTimeout<RankingResponse>(
    `/rankings?${params.toString()}`,
    RANKINGS_REQUEST_TIMEOUT_MS,
    signal,
  );
}

export function fetchRankingsHistoryDates(
  market: "US" | "TW",
  universe: RankingUniverse,
  rankingType: RankingType,
  limit = 5,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({
    market,
    universe,
    type: rankingType,
    limit: String(limit),
  });
  return fetchJsonWithTimeout<RankingsHistoryDatesResponse>(
    `/rankings/history/dates?${params.toString()}`,
    RANKINGS_REQUEST_TIMEOUT_MS,
    signal,
  );
}

export function fetchRankingsHistory(
  market: "US" | "TW",
  rankingType: RankingType,
  tradingDate: string,
  limit = 50,
  scope?: RankingUniverse,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({
    market,
    type: rankingType,
    date: tradingDate,
    limit: String(limit),
  });
  if (scope === "TWSE" || scope === "TPEx") {
    params.set("twBoard", scope);
    params.set("universe", scope);
  } else if (scope === "DJIA" || scope === "NASDAQ100") {
    params.set("universe", scope);
  }
  return fetchJsonWithTimeout<RankingResponse>(
    `/rankings/history?${params.toString()}`,
    RANKINGS_REQUEST_TIMEOUT_MS,
    signal,
  );
}

export function refreshRankings(
  market: "US" | "TW",
  rankingType: RankingType,
  scope: RankingQueryScope,
  limit = 50,
  signal?: AbortSignal,
) {
  return fetchJsonWithTimeout<RankingResponse>(
    "/rankings/refresh",
    RANKINGS_REQUEST_TIMEOUT_MS,
    signal,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        market,
        rankingType,
        universe: scope,
        limit,
      }),
    },
  );
}

export function fetchHistory(stockId: string, range: TimeRange) {
  return fetchJson<HistoryResponse>(
    `/stocks/${encodeURIComponent(stockId)}/history?range=${range}`,
  );
}

/** One request for watchlist card sparklines regardless of list size (#269). */
export function fetchWatchlistSparklines(ids: string[], range: TimeRange = "1W") {
  if (ids.length === 0) {
    return Promise.resolve({} as Record<string, ChartLayout | null>);
  }
  return fetchJson<Record<string, ChartLayout | null>>(
    `/stocks/sparklines?ids=${encodeURIComponent(ids.join(","))}&range=${range}`,
  );
}

export function fetchKeyStatistics(stockId: string) {
  return fetchJson<KeyStatistics>(`/stocks/${encodeURIComponent(stockId)}/key-statistics`);
}

export type TechnicalIndicatorSnapshot = {
  timeframe: "daily" | "monthly";
  asOf?: string | null;
  as_of?: string | null;
  lastBarDate?: string | null;
  dif?: number | null;
  signal?: number | null;
  osc?: number | null;
  k?: number | null;
  d?: number | null;
  macdDif?: number | null;
  macdSignal?: number | null;
  macdHistogram?: number | null;
  kdK?: number | null;
  kdD?: number | null;
  passStatus?: string | null;
  pass_status?: string | null;
  quality: string;
  unavailableReason?: string | null;
  coverage?: { ok?: boolean; reason?: string | null } | null;
  missingUpstreamMonths?: boolean;
  barCount?: number;
};

export type TechnicalIndicatorsResponse = {
  stockId: string;
  calculationVersion: string;
  daily: TechnicalIndicatorSnapshot;
  monthly: TechnicalIndicatorSnapshot;
  upstreamFetch: boolean;
  notes?: string[];
};

/** Stored-only daily + completed-monthly MACD/KD for TW stock Profile (#331). */
export function fetchTechnicalIndicators(stockId: string) {
  return fetchJson<TechnicalIndicatorsResponse>(
    `/stocks/${encodeURIComponent(stockId)}/technical-indicators`,
  );
}

export function fetchStockNews(stockId: string) {
  return fetchJson<NewsItem[]>(`/stocks/${encodeURIComponent(stockId)}/news`);
}

export function fetchTaiwanInstitutionalInvestors(stockId: string, days = 90) {
  return fetchJson<TaiwanInstitutionalInvestorsResponse>(
    `/stocks/${encodeURIComponent(stockId)}/institutional-investors?days=${days}`,
  );
}

export function fetchTaiwanMarginShort(stockId: string, days = 90) {
  return fetchJson<TaiwanMarginShortResponse>(
    `/stocks/${encodeURIComponent(stockId)}/margin-short?days=${days}`,
  );
}

export function fetchTaiwanOwnershipConcentration(
  stockId: string,
  range: "3M" | "6M" | "1Y" = "1Y",
) {
  return fetchJson<TaiwanOwnershipConcentrationResponse>(
    `/stocks/${encodeURIComponent(stockId)}/tw-ownership-concentration?range=${encodeURIComponent(range)}`,
  );
}

export function fetchTaiwanProfitability(stockId: string, quarters: 8 | 12 | 20 = 12) {
  return fetchJson<TaiwanProfitabilityResponse>(
    `/stocks/${encodeURIComponent(stockId)}/tw-profitability?quarters=${quarters}`,
  );
}

export function fetchTwStockInsights(stockId: string) {
  return fetchJson<TWStockInsights>(`/stocks/${encodeURIComponent(stockId)}/tw-insights`);
}

export function fetchUsStockInsights(stockId: string) {
  return fetchJson<USStockInsights>(`/stocks/${encodeURIComponent(stockId)}/us-insights`);
}

export function fetchStockAnalysis(
  stockId: string,
  options?: { refresh?: boolean; language?: "en" | "zh-TW" },
) {
  const params = new URLSearchParams();
  if (options?.refresh) {
    params.set("refresh", "true");
  }
  if (options?.language) {
    params.set("language", options.language);
  }
  const qs = params.toString();
  const suffix = qs ? `?${qs}` : "";
  return fetchJson<StockAnalysisResponse>(`/stocks/${encodeURIComponent(stockId)}/analysis${suffix}`);
}

export function fetchWatchlist() {
  return fetchJson<WatchlistResponse>("/watchlist");
}

export function fetchAlertRules() {
  return fetchJson<AlertRule[]>("/alerts/rules");
}

export function fetchAlertEvents(limit = 20) {
  return fetchJson<AlertEvent[]>(`/alerts/events?limit=${limit}`);
}

export async function createAlertRule(payload: AlertRuleCreate) {
  return requestJsonWithBody<AlertRule>("/alerts/rules", "POST", payload);
}

export async function updateAlertRule(ruleId: number, payload: AlertRuleUpdate) {
  return requestJsonWithBody<AlertRule>(`/alerts/rules/${ruleId}`, "PATCH", payload);
}

export async function deleteAlertRule(ruleId: number) {
  await requestVoid(`/alerts/rules/${ruleId}`, {
    method: "DELETE",
  });
}

export async function deleteAlertEvents() {
  await requestVoid("/alerts/events", {
    method: "DELETE",
  });
}

export async function addToWatchlist(stockId: string) {
  return requestJsonWithBody<WatchlistResponse>("/watchlist/items", "POST", { id: stockId });
}

export async function removeFromWatchlist(stockId: string) {
  return requestJson<WatchlistResponse>(`/watchlist/items/${encodeURIComponent(stockId)}`, {
    method: "DELETE",
  });
}

export function fetchPortfolioPositions() {
  return fetchJson<PortfolioPosition[]>("/portfolio/positions");
}

export function fetchPortfolioSummary() {
  return fetchJson<PortfolioSummary>("/portfolio/summary");
}

export function fetchPortfolioHoldingsHistory(range: TimeRange) {
  return fetchJson<PortfolioHistoryResponse>(
    `/portfolio/history/holdings?range=${encodeURIComponent(range)}`,
  );
}

export function fetchPortfolioCombinedAssetsHistory(range: TimeRange) {
  return fetchJson<PortfolioHistoryResponse>(
    `/portfolio/history/combined-assets?range=${encodeURIComponent(range)}`,
  );
}

export async function addPortfolioPosition(payload: PortfolioPositionCreate) {
  return requestJsonWithBody<PortfolioPosition>("/portfolio/positions", "POST", payload);
}

export async function updatePortfolioPosition(positionId: number, payload: PortfolioPositionUpdate) {
  return requestJsonWithBody<PortfolioPosition>(
    `/portfolio/positions/${positionId}`,
    "PATCH",
    payload,
  );
}

export async function deletePortfolioPosition(positionId: number) {
  await requestVoid(`/portfolio/positions/${positionId}`, {
    method: "DELETE",
  });
}

export async function analyzePortfolio() {
  return requestJson<PortfolioAnalysisResponse>("/portfolio/analysis", {
    method: "POST",
  });
}

export function fetchPortfolioAssets() {
  return fetchJson<PortfolioAsset[]>("/portfolio/assets");
}

export function fetchPortfolioAssetSummary() {
  return fetchJson<PortfolioAssetSummary>("/portfolio/assets/summary");
}

export async function addPortfolioAsset(payload: PortfolioAssetCreate) {
  return requestJsonWithBody<PortfolioAsset>("/portfolio/assets", "POST", payload);
}

export async function deletePortfolioAsset(assetId: number) {
  await requestVoid(`/portfolio/assets/${assetId}`, {
    method: "DELETE",
  });
}

export function fetchAiProviderPreference() {
  return fetchJson<AiProviderPreference>("/ai/preferences");
}

export async function saveAiProviderPreference(provider: "openai" | "perplexity") {
  return requestJsonWithBody<AiProviderPreference>("/ai/preferences", "PUT", {
    preferredProvider: provider,
  });
}

export function fetchApiKeyStatus(provider: "openai" | "perplexity") {
  return fetchJson<ApiKeyStatus>(`/ai/keys/${provider}`);
}

export async function saveApiKey(provider: "openai" | "perplexity", apiKey: string) {
  return requestJson<ApiKeyStatus>(`/ai/keys/${provider}`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ apiKey }),
  });
}
