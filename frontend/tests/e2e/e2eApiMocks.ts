import type { Page, Route } from "@playwright/test";

import { MARKET_INDEX_CATALOG } from "../../../packages/shared-contracts/marketIndexCatalog";
import {
  handleRealizedTradeRoute,
  type RealizedTradeRow,
} from "./realizedTradeRouteMocks";
import {
  E2E_TW_STOCK_SEARCH_RESULT,
  E2E_US_STOCK_SEARCH_RESULT,
  TPEX_STOCK_ID,
  TW_STOCK_ID,
  US_STOCK_ID,
} from "./helpers";

export const E2E_TW_QUOTE = {
  id: TW_STOCK_ID,
  lastPrice: 950,
  change: 5,
  changePercent: 0.53,
  previousClose: 945,
  open: 946,
  high: 952,
  low: 944,
  volume: 1_000_000,
  timestamp: "2026-05-11T09:00:00+08:00",
  isMarketOpen: true,
};

export const E2E_US_QUOTE = {
  id: US_STOCK_ID,
  lastPrice: 190.5,
  change: 2.25,
  changePercent: 1.2,
  previousClose: 188.25,
  open: 188.8,
  high: 191.2,
  low: 187.9,
  volume: 45_000_000,
  timestamp: "2026-05-10T16:00:00-04:00",
  isMarketOpen: false,
};

export const E2E_US_QUOTE_RESPONSE = {
  stock: E2E_US_STOCK_SEARCH_RESULT,
  quote: E2E_US_QUOTE,
};

export const E2E_TPEX_STOCK = {
  id: TPEX_STOCK_ID,
  market: "TW",
  symbol: "6488",
  name: "環球晶",
  nameEn: "GlobalWafers",
  nameZhTw: "環球晶",
  exchange: "TPEx",
  currency: "TWD",
  timezone: "Asia/Taipei",
} as const;

export const E2E_TPEX_QUOTE = {
  id: TPEX_STOCK_ID,
  lastPrice: 950,
  change: -65,
  changePercent: -6.4,
  previousClose: 1015,
  open: 1015,
  high: 1040,
  low: 936,
  volume: 4_452_000,
  timestamp: "2026-05-11T09:00:00+08:00",
  isMarketOpen: true,
};

export const E2E_TW_QUOTE_RESPONSE = {
  stock: E2E_TW_STOCK_SEARCH_RESULT,
  quote: E2E_TW_QUOTE,
};

export const E2E_TPEX_QUOTE_RESPONSE = {
  stock: E2E_TPEX_STOCK,
  quote: E2E_TPEX_QUOTE,
};

const E2E_MARKETS = [
  {
    market: "TW",
    label: "台灣市場",
    timezone: "Asia/Taipei",
    isOpen: true,
    localTime: "2026-05-11T10:00:00+08:00",
    withinHourBeforeOpen: false,
  },
  {
    market: "US",
    label: "U.S. Market",
    timezone: "America/New_York",
    isOpen: false,
    localTime: "2026-05-10T22:00:00-04:00",
    withinHourBeforeOpen: false,
  },
] as const;

const E2E_MARKET_INDEX_QUOTES: Record<
  string,
  {
    value: number;
    change: number;
    changePercent: number;
    timestamp: string;
    isMarketOpen: boolean;
  }
> = {
  "TWSE:TAIEX": {
    value: 21950.32,
    change: 85.44,
    changePercent: 0.39,
    timestamp: "2026-05-11T09:00:00+08:00",
    isMarketOpen: true,
  },
  "^DJI": {
    value: 39210.17,
    change: -102.12,
    changePercent: -0.26,
    timestamp: "2026-05-10T16:00:00-04:00",
    isMarketOpen: false,
  },
  "^NDQ": {
    value: 16980.4,
    change: 44.11,
    changePercent: 0.26,
    timestamp: "2026-05-10T16:00:00-04:00",
    isMarketOpen: false,
  },
  "^SPX": {
    value: 5322.55,
    change: 9.87,
    changePercent: 0.19,
    timestamp: "2026-05-10T16:00:00-04:00",
    isMarketOpen: false,
  },
  "^SOX": {
    value: 5488.12,
    change: 21.4,
    changePercent: 0.39,
    timestamp: "2026-05-10T16:00:00-04:00",
    isMarketOpen: false,
  },
  "^VIX": {
    value: 18.42,
    change: -0.63,
    changePercent: -3.31,
    timestamp: "2026-05-10T16:00:00-04:00",
    isMarketOpen: false,
  },
  "BTC-USD": {
    value: 67123.45,
    change: 812.34,
    changePercent: 1.23,
    timestamp: "2026-05-11T02:00:00Z",
    isMarketOpen: true,
  },
  "ETH-USD": {
    value: 3456.78,
    change: -34.56,
    changePercent: -0.99,
    timestamp: "2026-05-11T02:00:00Z",
    isMarketOpen: true,
  },
  "GC=F": {
    value: 2450.75,
    change: 12.3,
    changePercent: 0.5,
    timestamp: "2026-05-10T17:00:00-04:00",
    isMarketOpen: false,
  },
};

const E2E_MARKET_INDICES = MARKET_INDEX_CATALOG.map((entry) => {
  const quote = E2E_MARKET_INDEX_QUOTES[entry.id];
  if (!quote) {
    throw new Error(`Missing E2E quote fixture for market index ${entry.id}`);
  }
  return {
    id: entry.id,
    market: entry.market,
    label: entry.label,
    ...quote,
    status: "ok" as const,
    unavailableReason: null,
  };
});

function buildRankingsResponse(url: URL) {
  const market = (url.searchParams.get("market") ?? "TW") as "TW" | "US";
  const rankingType = url.searchParams.get("type") ?? "volume";
  const twBoard = url.searchParams.get("twBoard") ?? "TWSE";
  const universe = url.searchParams.get("universe");

  if (market === "US" && (rankingType === "net_buy" || rankingType === "net_sell")) {
    return {
      market: "US",
      rankingType,
      items: [],
      timestamp: "2026-05-11T02:00:00Z",
      source: "Unsupported in this free-only app",
      sourceType: "unsupported",
      isMarketOpen: false,
      dataFreshnessLabel: "Unsupported in this free-only app.",
      warningMessage: null,
      unsupportedReason: "US institutional net-buy/net-sell is not available in this free-only app.",
      usRankingsScope: null,
    };
  }

  if (market === "US") {
    return {
      market: "US",
      rankingType,
      items: [
        {
          rank: 1,
          stock: {
            id: "US:AAPL",
            market: "US",
            symbol: "AAPL",
            name: "Apple Inc.",
            exchange: "NASDAQ",
            currency: "USD",
            timezone: "America/New_York",
            nameEn: "Apple Inc.",
          },
          lastPrice: 210.5,
          changePercent: 1.2,
          volume: 1000000,
          volumeDeltaPercent: null,
          netBuySellShares: null,
          timestamp: "2026-05-10T16:00:00-04:00",
        },
      ],
      timestamp: "2026-05-10T20:00:00Z",
      source: "Quote rankings from the app's free best-effort quote providers.",
      sourceType: "cache",
      isMarketOpen: false,
      dataFreshnessLabel: "Market is closed. Showing latest available free snapshot.",
      warningMessage: "Free unofficial quote source; data may be delayed or unavailable.",
      unsupportedReason: null,
      usRankingsScope: universe === "NASDAQ100" ? "nasdaq100" : "djia",
      universe: universe === "NASDAQ100" ? "NASDAQ100" : "DJIA",
    };
  }

  if (rankingType === "net_buy" || rankingType === "net_sell") {
    const isTpex = twBoard === "TPEx";
    return {
      market: "TW",
      rankingType,
      twBoard,
      items: [
        {
          rank: 1,
          stock: isTpex
            ? {
                ...E2E_TW_STOCK_SEARCH_RESULT,
                id: "TW:6488",
                symbol: "6488",
                name: "環球晶",
                nameEn: "GlobalWafers",
                exchange: "TPEx",
              }
            : E2E_TW_STOCK_SEARCH_RESULT,
          lastPrice: isTpex ? 480 : E2E_TW_QUOTE.lastPrice,
          changePercent: isTpex ? 1.4 : E2E_TW_QUOTE.changePercent,
          volume: isTpex ? 654321 : E2E_TW_QUOTE.volume,
          volumeDeltaPercent: null,
          netBuySellShares: rankingType === "net_buy" ? 500000 : -300000,
          timestamp: "2026-05-10T18:00:00+08:00",
        },
      ],
      timestamp: "2026-05-10T10:00:00Z",
      source: isTpex ? "TPEx institutional daily data" : "TWSE T86 daily institutional data",
      sourceType: "free-public",
      isMarketOpen: true,
      dataFreshnessLabel: isTpex
        ? "TPEx daily institutional ranking sorted by highest 三大法人買賣超股數."
        : "TW daily institutional ranking sorted by highest 三大法人買賣超股數.",
      warningMessage: isTpex
        ? "上櫃（TPEx）三大法人買賣超為日資料，非盤中即時資料。"
        : "台股三大法人買賣超為日資料，非盤中即時資料。",
      unsupportedReason: null,
      usRankingsScope: null,
    };
  }

  return {
    market: "TW",
    rankingType,
    twBoard,
    items: [
      {
        rank: 1,
        stock: E2E_TW_STOCK_SEARCH_RESULT,
        lastPrice: E2E_TW_QUOTE.lastPrice,
        changePercent: E2E_TW_QUOTE.changePercent,
        volume: E2E_TW_QUOTE.volume,
        volumeDeltaPercent: null,
        netBuySellShares: null,
        timestamp: E2E_TW_QUOTE.timestamp,
      },
    ],
    timestamp: "2026-05-11T01:00:00Z",
    source: "Quote rankings from the app's free best-effort quote providers.",
    sourceType: "cache",
    isMarketOpen: true,
    dataFreshnessLabel: "Showing the latest saved 30-minute free snapshot for this market window.",
    warningMessage: "Free unofficial quote source; data may be delayed or unavailable.",
    unsupportedReason: null,
    usRankingsScope: null,
  };
}

type PortfolioPositionRow = {
  id: number;
  stockId: string;
  quantity: number;
  averageCost: number;
  currentPrice: number | null;
  costBasis: number;
  currency: string;
  notes: string | null;
  stock: typeof E2E_TW_STOCK_SEARCH_RESULT;
  quote: typeof E2E_TW_QUOTE;
  marketValue: number;
  unrealizedPl: number;
  unrealizedPlPercent: number;
};

type AlertRuleRow = {
  id: number;
  stockId: string;
  stock: typeof E2E_TW_STOCK_SEARCH_RESULT;
  ruleType: "price_above" | "price_below";
  thresholdValue: number;
  enabled: boolean;
  lastConditionMet: boolean;
  lastObservedPrice: number | null;
  lastObservedQuoteTimestamp: string | null;
  lastEvaluatedAt: string | null;
  lastTriggeredAt: string | null;
  createdAt: string;
  updatedAt: string;
};

type AlertEventRow = {
  id: number;
  alertRuleId: number | null;
  stockId: string;
  stock: typeof E2E_TW_STOCK_SEARCH_RESULT;
  ruleType: "price_above" | "price_below";
  thresholdValue: number;
  triggeredAt: string;
  observedPrice: number;
  quoteTimestamp: string | null;
  message: string;
};

type E2eAuthUser = {
  id: string;
  username: string;
};

type E2eAuthStatus = {
  authEnabled: boolean;
  loggedIn: boolean;
  providers: {
    local: boolean;
    google: boolean;
    github: boolean;
    entra?: boolean;
  };
  user: E2eAuthUser | null;
};

/** Same normalization as backend `dedupe_stock_ids` (#408). Undefined when no ids were sent. */
export function canonicalE2eStockIds(raw: unknown): string[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const seen = new Set<string>();
  for (const item of raw) {
    const key = String(item ?? "").trim().toUpperCase();
    if (!key) continue;
    seen.add(!key.startsWith("TW:") && /^\d+$/.test(key) ? `TW:${key}` : key);
  }
  return [...seen];
}

export type E2eTwResearchFirstPassFixture = {
  /** null → GET research-runs/current returns 404 (first-time). */
  researchRun: Record<string, unknown> | null;
  jobs: Array<Record<string, unknown>>;
  progress: Record<string, unknown> | null;
  /** Optional POST /batches response for the active job. */
  batchResult?: Record<string, unknown> | null;
  /** Optional GET .../symbols result (for failed-batch name lookup). */
  symbolsResult?: Record<string, unknown> | null;
  /** Apply `q` / `status` query params to symbolsResult.records (artifact browser). */
  filterSymbols?: boolean;
  /** Optional GET .../pipeline response (#379-B); absent → 404. */
  pipeline?: Record<string, unknown> | null;
  /** Optional GET .../ticks rows (#379-B); absent → 404. */
  ticks?: Array<Record<string, unknown>> | null;
  /** Live per-stock artifacts keyed by stockId (#379-B). */
  liveArtifacts?: Record<string, Record<string, unknown>>;
  /** Snapshot per-stock artifacts keyed by stockId (#379-B). */
  snapshotArtifacts?: Record<string, Record<string, unknown>>;
  /** Optional deletion preview for a first-pass job. */
  deletionPreview?: Record<string, unknown> | null;
  /** Optional DELETE job response (200 deleted or 202 requested). */
  deleteJobResult?: Record<string, unknown> | null;
  /** Optional GET .../deletion status responses (polled in order). */
  deletionStatusQueue?: Array<Record<string, unknown>>;
  /** Optional full-run deletion preview. */
  runDeletionPreview?: Record<string, unknown> | null;
  /** Optional DELETE research-runs/current response. */
  deleteRunResult?: Record<string, unknown> | null;
  /** Optional Phase-2 honesty block returned with research-runs/current (#361). */
  phase2Execution?: Record<string, unknown> | null;
  /** Optional latest candidate set override (#361 Stage-4). */
  candidateSet?: Record<string, unknown> | null;
  /** Optional GET /research-runs/technical-results payload (#361). */
  technicalResults?: Record<string, unknown> | null;
  /** Optional GET /scans/{id} snapshot (#361). */
  technicalScan?: Record<string, unknown> | null;
};

type E2eMockState = {
  authStatus: E2eAuthStatus;
  /** When true, /api/auth/status aborts so the UI shows the unreachable gate (#285). */
  authStatusDown: boolean;
  watchlistIds: string[];
  alertRules: AlertRuleRow[];
  alertEvents: AlertEventRow[];
  nextAlertRuleId: number;
  nextAlertEventId: number;
  portfolioPositions: PortfolioPositionRow[];
  nextPositionId: number;
  realizedTrades: RealizedTradeRow[];
  nextRealizedTradeId: number;
  twResearchFirstPass: E2eTwResearchFirstPassFixture | null;
  /** GET /api/catalog/stocks names (#384); ids not listed are reported missing. */
  catalogStocks: Record<string, E2eCatalogName>;
  /** When true, GET /api/catalog/stocks returns 503. */
  catalogDown: boolean;
  /** GET /api/themes payload; null → 503. */
  themes: Array<{ key: string; label: string; labelEn?: string }> | null;
  /** Editable research membership (GET/PUT); null → the built-in default. */
  twResearchMembership: Record<string, unknown> | null;
  /** Sector members before additions/removals, recorded when membership is set. */
  twResearchMembershipBase: Record<string, string[]>;
};

/** Mirrors the backend: base sector members + additions − removals; disabled sectors resolve to nothing. */
function applyE2eMembershipEdit(
  current: Record<string, unknown>,
  base: Record<string, string[]>,
  edit: Record<string, unknown>,
): Record<string, unknown> {
  const additions = (edit.sectorAdditions ?? {}) as Record<string, string[]>;
  const removals = (edit.sectorRemovals ?? {}) as Record<string, string[]>;
  const disabled = Array.isArray(edit.disabledThemeKeys) ? edit.disabledThemeKeys.map(String) : [];
  const sectorMembership = Object.fromEntries(
    Object.entries(base).map(([key, members]) => {
      const removed = new Set(removals[key] ?? []);
      const merged = [...members, ...(additions[key] ?? []).filter((id) => !members.includes(id))];
      return [key, merged.filter((id) => !removed.has(id))];
    }),
  );
  const resolved = new Set<string>();
  for (const [key, members] of Object.entries(sectorMembership)) {
    if (!disabled.includes(key)) members.forEach((id) => resolved.add(id));
  }
  return {
    ...current,
    version: Number(current.version ?? 0) + 1,
    disabledThemeKeys: disabled,
    sectorAdditions: additions,
    sectorRemovals: removals,
    sectorMembership,
    resolvedStockIds: [...resolved],
    updatedAt: "2026-12-24T08:00:00+00:00",
  };
}

export type E2eCatalogName = { name: string; nameEn?: string; nameZhTw?: string };

/** Subset of the TW research preset themes (backend `preset.py`). */
export const E2E_TW_THEMES = [
  { key: "tw-packaging-testing", label: "封測", labelEn: "Packaging & Testing" },
  { key: "tw-petrochemical", label: "塑化", labelEn: "Plastics & Petrochemicals" },
  { key: "tw-ic-design", label: "IC設計", labelEn: "IC Design" },
  { key: "gpu", label: "GPU" },
];

export const E2E_CATALOG_STOCKS: Record<string, E2eCatalogName> = {
  "TW:2330": { name: "台積電", nameZhTw: "台積電", nameEn: "TSMC" },
  "TW:2454": { name: "聯發科", nameZhTw: "聯發科", nameEn: "MediaTek" },
  "TW:3711": { name: "日月光投控", nameZhTw: "日月光投控", nameEn: "ASE Technology Holding" },
  "TW:6239": { name: "力成", nameZhTw: "力成", nameEn: "Powertech Technology" },
  "TW:1301": { name: "台塑", nameZhTw: "台塑", nameEn: "Formosa Plastics" },
};

const pagesWithApiMocks = new WeakSet<Page>();
const pageStates = new WeakMap<Page, E2eMockState>();

function defaultAuthStatus(): E2eAuthStatus {
  return {
    authEnabled: true,
    loggedIn: true,
    providers: { local: true, google: false, github: false },
    user: { id: "default-user", username: "default-user" },
  };
}

function getState(page: Page): E2eMockState {
  let state = pageStates.get(page);
  if (!state) {
    state = {
      authStatus: defaultAuthStatus(),
      authStatusDown: false,
      watchlistIds: [],
      alertRules: [],
      alertEvents: [],
      nextAlertRuleId: 1,
      nextAlertEventId: 1,
      portfolioPositions: [],
      nextPositionId: 1,
      realizedTrades: [],
      nextRealizedTradeId: 1,
      twResearchFirstPass: null,
      catalogStocks: { ...E2E_CATALOG_STOCKS },
      catalogDown: false,
      themes: [...E2E_TW_THEMES],
      twResearchMembership: null,
      twResearchMembershipBase: {},
    };
    pageStates.set(page, state);
  }
  return state;
}

export function setE2eSignedOut(page: Page) {
  const state = getState(page);
  state.authStatus = {
    authEnabled: true,
    loggedIn: false,
    providers: { local: true, google: false, github: false, entra: true },
    user: null,
  };
  state.authStatusDown = false;
}

export function setE2eAuthenticatedUser(page: Page, user: E2eAuthUser) {
  const state = getState(page);
  state.authStatus = {
    ...defaultAuthStatus(),
    user: { ...user },
  };
  state.authStatusDown = false;
}

/** Stock catalog, theme labels and editable membership for #384 name/label E2E. */
export function setE2eResearchDisplayData(
  page: Page,
  data: {
    catalogStocks?: Record<string, E2eCatalogName>;
    catalogDown?: boolean;
    themes?: Array<{ key: string; label: string; labelEn?: string }> | null;
    membership?: Record<string, unknown> | null;
  },
) {
  const state = getState(page);
  if (data.catalogStocks !== undefined) state.catalogStocks = data.catalogStocks;
  if (data.catalogDown !== undefined) state.catalogDown = data.catalogDown;
  if (data.themes !== undefined) state.themes = data.themes;
  if (data.membership !== undefined) {
    state.twResearchMembership = data.membership;
    state.twResearchMembershipBase = structuredClone(
      (data.membership?.sectorMembership ?? {}) as Record<string, string[]>,
    );
  }
}

/** Override first-pass jobs / progress / run for TW research status E2E (#350/#351). */
export function setE2eTwResearchFirstPass(
  page: Page,
  fixture: E2eTwResearchFirstPassFixture | null,
) {
  const state = getState(page);
  state.twResearchFirstPass = fixture;
}

export function setE2eAuthStatusDown(page: Page, down: boolean) {
  getState(page).authStatusDown = down;
}

function apiPath(url: URL): string {
  const pathname = url.pathname;
  const apiIndex = pathname.indexOf("/api/");
  return apiIndex >= 0 ? pathname.slice(apiIndex) : pathname;
}

function decodeStockIdFromPath(path: string, prefix: string): string | null {
  if (!path.startsWith(prefix)) {
    return null;
  }
  return decodeURIComponent(path.slice(prefix.length));
}

function stockIdFromStocksPath(path: string): string | null {
  const match = path.match(/^\/api\/stocks\/([^/]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}

function buildPortfolioPosition(
  state: E2eMockState,
  payload: {
    stockId: string;
    quantity: number;
    averageCost: number;
    currency: string;
    notes?: string | null;
  },
): PortfolioPositionRow {
  const marketValue = payload.quantity * E2E_TW_QUOTE.lastPrice;
  const costBasis = payload.quantity * payload.averageCost;
  const unrealizedPl = marketValue - costBasis;
  const unrealizedPlPercent =
    costBasis === 0 ? 0 : Number(((unrealizedPl / costBasis) * 100).toFixed(2));

  return {
    id: state.nextPositionId++,
    stockId: payload.stockId,
    quantity: payload.quantity,
    averageCost: payload.averageCost,
    currentPrice: E2E_TW_QUOTE.lastPrice,
    costBasis,
    currency: payload.currency,
    notes: payload.notes ?? null,
    stock: E2E_TW_STOCK_SEARCH_RESULT,
    quote: E2E_TW_QUOTE,
    marketValue,
    unrealizedPl,
    unrealizedPlPercent,
  };
}

function buildPortfolioSummary(positions: PortfolioPositionRow[]) {
  const usdTotal = positions
    .filter((position) => position.currency === "USD")
    .reduce((sum, position) => sum + position.marketValue, 0);
  const twdTotal = positions
    .filter((position) => position.currency === "TWD")
    .reduce((sum, position) => sum + position.marketValue, 0);
  const usdCostBasis = positions
    .filter((position) => position.currency === "USD")
    .reduce((sum, position) => sum + position.quantity * position.averageCost, 0);
  const twdCostBasis = positions
    .filter((position) => position.currency === "TWD")
    .reduce((sum, position) => sum + position.quantity * position.averageCost, 0);
  const combinedCostUsd = Number((usdCostBasis + twdCostBasis / 32).toFixed(2));
  const combinedCostTwd = Number((twdCostBasis + usdCostBasis * 32).toFixed(2));
  const combinedGainUsd = Number(
    ((usdTotal - usdCostBasis) + (twdTotal - twdCostBasis) / 32).toFixed(2),
  );
  const combinedGainTwd = Number(
    ((twdTotal - twdCostBasis) + (usdTotal - usdCostBasis) * 32).toFixed(2),
  );
  const combinedGainPercent =
    combinedCostUsd === 0 ? 0 : Number(((combinedGainUsd / combinedCostUsd) * 100).toFixed(2));

  return {
    totalUsd: usdTotal,
    totalTwd: twdTotal,
    combinedUsd: Number((usdTotal + twdTotal / 32).toFixed(2)),
    combinedTwd: Number((twdTotal + usdTotal * 32).toFixed(2)),
    totalCostUsd: usdCostBasis,
    totalCostTwd: twdCostBasis,
    combinedCostUsd,
    combinedCostTwd,
    combinedGainUsd,
    combinedGainTwd,
    combinedGainPercent,
    usdTwdRate: 32,
    fxTimestamp: "2026-05-11T01:00:00Z",
    fxStatus: "ok",
    incomplete: false,
    missingQuoteStockIds: [],
    positions: positions.map((position) => ({
      stockId: position.stockId,
      symbol: position.stock.symbol,
      currency: position.currency,
      quantity: position.quantity,
      lastPrice: position.quote.lastPrice,
      marketValue: position.marketValue,
      allocationPercent:
        twdTotal === 0 ? 0 : Number(((position.marketValue / twdTotal) * 100).toFixed(2)),
      timestamp: position.quote.timestamp,
    })),
    skippedStockIds: [],
  };
}

const E2E_TW_INSIGHTS = {
  revenue: {
    status: "ok",
    reason: null,
    source: "official_monthly_revenue:TWSE",
    reportingPeriod: "2026-10",
    reportGeneratedDate: "2026-11-17",
    retrievedAt: "2026-11-27T10:14:11Z",
    lastUpdated: "2026-11-27T10:14:11Z",
    latestRevenueK: 1_000,
    latestMomPercent: 1.2,
    latestYoyPercent: 3.4,
    stale: false,
    points: [{ month: "2026/10", revenueK: 1_000, momPercent: 1.2, yoyPercent: 3.4 }],
  },
  peer: {
    sector: "Semiconductors",
    asOf: "2026-05-11",
    companyCount: 10,
    metrics: [],
    compareUrl: null,
    topMovers: [],
  },
  dividends: {
    status: "unavailable",
    reason: "official_dividend_history_not_collected",
    source: null,
    avgCashYield2Y: null,
    years: [],
  },
};

const E2E_TW_INSTITUTIONAL = {
  stockId: TW_STOCK_ID,
  symbol: "2330",
  market: "TWSE",
  latestDate: "2026-07-06",
  summary: {
    foreignNetLots: 12345,
    investmentTrustNetLots: 1200,
    dealerNetLots: -800,
    totalNetLots: 12745,
  },
  history: [
    {
      date: "2026-07-04",
      foreignNetLots: 500,
      investmentTrustNetLots: 100,
      dealerNetLots: -50,
      totalNetLots: 550,
    },
    {
      date: "2026-07-05",
      foreignNetLots: -200,
      investmentTrustNetLots: 300,
      dealerNetLots: 100,
      totalNetLots: 200,
    },
    {
      date: "2026-07-06",
      foreignNetLots: 12345,
      investmentTrustNetLots: 1200,
      dealerNetLots: -800,
      totalNetLots: 12745,
    },
  ],
  sharesPerLot: 1000,
  source: "TWSE T86 daily institutional data",
};

const E2E_TW_MARGIN_SHORT = {
  stockId: "TW:2330",
  symbol: "2330",
  market: "TWSE",
  latestDate: "2026-07-06",
  summary: {
    marginBalanceLots: 31339,
    shortMarginBalanceLots: 0,
    borrowedShortBalanceLots: 12345,
    borrowedShortBalanceChangeLots: 141,
    borrowedShortBalanceChangeAmount10k: 2609,
  },
  history: [
    {
      date: "2026-07-04",
      closePrice: 181,
      marginBalanceLots: 31000,
      shortMarginBalanceLots: 200,
      borrowedShortBalanceLots: 12100,
      borrowedShortBalanceChangeLots: -20,
      borrowedShortBalanceChangeAmount10k: -362,
    },
    {
      date: "2026-07-05",
      closePrice: 183,
      marginBalanceLots: 31220,
      shortMarginBalanceLots: 120,
      borrowedShortBalanceLots: 12204,
      borrowedShortBalanceChangeLots: 104,
      borrowedShortBalanceChangeAmount10k: 1903,
    },
    {
      date: "2026-07-06",
      closePrice: 185,
      marginBalanceLots: 31339,
      shortMarginBalanceLots: 0,
      borrowedShortBalanceLots: 12345,
      borrowedShortBalanceChangeLots: 141,
      borrowedShortBalanceChangeAmount10k: 2609,
    },
  ],
  sharesPerLot: 1000,
  source: "TWSE official margin and borrowed-short daily data",
};

function movingAverageDirection(index: number, positiveStart: boolean) {
  if (index === 0) {
    return positiveStart ? "up" : "down";
  }
  if (index % 2 === 0) {
    return positiveStart ? "up" : "down";
  }
  return positiveStart ? "down" : "up";
}

function buildMovingAveragesForCandles(
  candles: Array<{ time: string; close: number }>,
  range: string,
) {
  if (range === "1D" || range === "1W") {
    return null;
  }
  return {
    sma10: candles.map((candle, index) => ({
      time: candle.time,
      value: Number((candle.close - 1.1).toFixed(2)),
      direction: movingAverageDirection(index, true),
    })),
    sma20: candles.map((candle, index) => ({
      time: candle.time,
      value: Number((candle.close - 2.2).toFixed(2)),
      direction: movingAverageDirection(index, false),
    })),
    sma60: candles.map((candle, index) => ({
      time: candle.time,
      value: Number((candle.close - 5.5).toFixed(2)),
      direction: index === 0 ? null : "flat",
    })),
  };
}

const E2E_US_HISTORY_RESPONSE = {
  stock: E2E_US_STOCK_SEARCH_RESULT,
  range: "1D",
  candles: [
    {
      time: "2026-05-10T10:00:00-04:00",
      open: 188,
      high: 189.5,
      low: 187.5,
      close: 189,
      volume: 10_000_000,
    },
    {
      time: "2026-05-10T11:00:00-04:00",
      open: 189,
      high: 191,
      low: 188.8,
      close: 190.5,
      volume: 12_000_000,
    },
  ],
  chartLayout: {
    minY: 187.5,
    maxY: 191,
    points: [
      { x: 0, y: 70 },
      { x: 100, y: 20 },
    ],
    pointsPolyline: "0,70 100,20",
    trendUp: true,
    firstClose: 189,
    lastClose: 190.5,
    yAxisTicks: [187.5, 189.25, 191],
    xAxisTickIndices: [0, 1],
  },
  movingAverages: null,
};

const E2E_HISTORY_RESPONSE = {
  stock: E2E_TW_STOCK_SEARCH_RESULT,
  range: "1D",
  candles: [
    {
      time: "2026-05-11T09:00:00+08:00",
      open: 940,
      high: 952,
      low: 938,
      close: 950,
      volume: 1_000_000,
    },
  ],
  chartLayout: {
    minY: 938,
    maxY: 952,
    points: [
      { x: 0, y: 100 },
      { x: 100, y: 0 },
    ],
    pointsPolyline: "0,100 100,0",
    trendUp: true,
    firstClose: 940,
    lastClose: 950,
    yAxisTicks: [938, 945, 952],
    xAxisTickIndices: [0],
  },
  movingAverages: null,
};

const E2E_TPEX_HISTORY_RESPONSE = {
  stock: E2E_TPEX_STOCK,
  range: "1D",
  candles: [
    {
      time: "2026-05-05T13:30:00+08:00",
      open: 980,
      high: 1000,
      low: 970,
      close: 990,
      volume: 3_000_000,
    },
    {
      time: "2026-05-06T13:30:00+08:00",
      open: 990,
      high: 1010,
      low: 985,
      close: 1005,
      volume: 3_200_000,
    },
    {
      time: "2026-05-11T13:30:00+08:00",
      open: 1015,
      high: 1040,
      low: 936,
      close: 950,
      volume: 4_452_000,
    },
  ],
  chartLayout: {
    minY: 936,
    maxY: 1040,
    points: [
      { x: 0, y: 70 },
      { x: 50, y: 40 },
      { x: 100, y: 80 },
    ],
    pointsPolyline: "0,70 50,40 100,80",
    trendUp: false,
    firstClose: 990,
    lastClose: 950,
    yAxisTicks: [936, 988, 1040],
    xAxisTickIndices: [0, 1, 2],
  },
  movingAverages: null,
};

function buildTpexHistoryForRange(range: string) {
  const candleCountByRange: Record<string, number> = {
    "1D": 1,
    "1W": 3,
    "1M": 5,
    "3M": 7,
    "6M": 9,
    "1Y": 11,
  };
  const count = candleCountByRange[range] ?? 3;
  const base = E2E_TPEX_HISTORY_RESPONSE.candles;
  const candles = Array.from({ length: count }, (_, index) => {
    const template = base[index % base.length];
    const day = String(5 + index).padStart(2, "0");
    return {
      ...template,
      time: `2026-05-${day}T13:30:00+08:00`,
      close: 900 + index * 10,
    };
  });
  const closes = candles.map((candle) => candle.close);
  const minY = Math.min(...candles.map((candle) => candle.low));
  const maxY = Math.max(...candles.map((candle) => candle.high));
  const movingAverages = buildMovingAveragesForCandles(candles, range);
  const smaValues =
    movingAverages == null
      ? []
      : [...movingAverages.sma10, ...movingAverages.sma20, ...movingAverages.sma60]
          .map((point) => point.value)
          .filter((value): value is number => value != null);
  const scaledMinY = smaValues.length > 0 ? Math.min(minY, ...smaValues) : minY;
  const scaledMaxY = smaValues.length > 0 ? Math.max(maxY, ...smaValues) : maxY;
  return {
    ...E2E_TPEX_HISTORY_RESPONSE,
    range,
    candles,
    movingAverages,
    chartLayout: {
      ...E2E_TPEX_HISTORY_RESPONSE.chartLayout,
      minY: scaledMinY,
      maxY: scaledMaxY,
      firstClose: closes.at(0),
      lastClose: closes.at(-1),
      points: candles.map((_, index) => ({
        x: candles.length === 1 ? 50 : (index / Math.max(candles.length - 1, 1)) * 100,
        y: 50,
      })),
      pointsPolyline: candles
        .map((_, index) => {
          const x = candles.length === 1 ? 50 : (index / Math.max(candles.length - 1, 1)) * 100;
          return `${x},50`;
        })
        .join(" "),
      xAxisTickIndices: candles.map((_, index) => index),
    },
  };
}

const E2E_PORTFOLIO_HISTORY = {
  range: "1M",
  metric: "market_value",
  usd: { points: [] },
  twd: {
    points: [{ timestamp: "2026-05-11T01:00:00Z", value: 950 }],
  },
};

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

function conditionMet(ruleType: "price_above" | "price_below", thresholdValue: number) {
  return ruleType === "price_above"
    ? E2E_TW_QUOTE.lastPrice > thresholdValue
    : E2E_TW_QUOTE.lastPrice < thresholdValue;
}

function buildAlertMessage(ruleType: "price_above" | "price_below", thresholdValue: number) {
  const comparator = ruleType === "price_above" ? "rose above" : "fell below";
  return `${E2E_TW_STOCK_SEARCH_RESULT.symbol} ${comparator} ${thresholdValue.toFixed(2)} (observed ${E2E_TW_QUOTE.lastPrice.toFixed(2)}).`;
}

function evaluateEnabledAlertRule(
  state: E2eMockState,
  rule: AlertRuleRow,
): AlertRuleRow {
  const timestamp = E2E_TW_QUOTE.timestamp;
  const met = conditionMet(rule.ruleType, rule.thresholdValue);
  const evaluated: AlertRuleRow = {
    ...rule,
    lastObservedPrice: E2E_TW_QUOTE.lastPrice,
    lastObservedQuoteTimestamp: timestamp,
    lastEvaluatedAt: timestamp,
    updatedAt: timestamp,
  };

  if (met && !rule.lastConditionMet) {
    state.alertEvents.unshift({
      id: state.nextAlertEventId++,
      alertRuleId: rule.id,
      stockId: rule.stockId,
      stock: E2E_TW_STOCK_SEARCH_RESULT,
      ruleType: rule.ruleType,
      thresholdValue: rule.thresholdValue,
      triggeredAt: timestamp,
      observedPrice: E2E_TW_QUOTE.lastPrice,
      quoteTimestamp: timestamp,
      message: buildAlertMessage(rule.ruleType, rule.thresholdValue),
    });
    return {
      ...evaluated,
      lastConditionMet: true,
      lastTriggeredAt: timestamp,
    };
  }

  if (!met && rule.lastConditionMet) {
    return {
      ...evaluated,
      lastConditionMet: false,
    };
  }

  return evaluated;
}

function evaluateEnabledAlertRules(state: E2eMockState): void {
  state.alertRules = state.alertRules.map((rule) =>
    rule.enabled ? evaluateEnabledAlertRule(state, rule) : rule,
  );
}

function applyAlertRulePatch(
  state: E2eMockState,
  current: AlertRuleRow,
  payload: {
    stockId?: string;
    ruleType?: "price_above" | "price_below";
    thresholdValue?: number;
    enabled?: boolean;
  },
): AlertRuleRow {
  const stockId = payload.stockId ?? current.stockId;
  const ruleType = payload.ruleType ?? current.ruleType;
  const thresholdValue = payload.thresholdValue ?? current.thresholdValue;
  const enabled = payload.enabled ?? current.enabled;
  const definitionChanged =
    stockId !== current.stockId ||
    ruleType !== current.ruleType ||
    thresholdValue !== current.thresholdValue ||
    enabled !== current.enabled;
  const timestamp = E2E_TW_QUOTE.timestamp;

  let updated: AlertRuleRow = {
    ...current,
    stockId,
    stock: E2E_TW_STOCK_SEARCH_RESULT,
    ruleType,
    thresholdValue,
    enabled,
    lastConditionMet: definitionChanged ? false : current.lastConditionMet,
    updatedAt: timestamp,
  };

  if (!updated.enabled) {
    return updated;
  }

  return evaluateEnabledAlertRule(state, updated);
}

/** Deterministic verified snapshot used by the browser handoff spec (#322). */
export const E2E_TW_RESEARCH_HANDOFF = {
  snapshotId: "e2e-snapshot",
  contentDigest: "c".repeat(64),
  schemaVersion: "2026-11-09.1",
  qualityStatus: "verified_ready",
  tradingDay: "2024-06-28",
  universeVersion: "explicit:1:e2e",
  chunkDigest: "d".repeat(64),
} as const;

export async function installE2eApiMocks(page: Page): Promise<void> {
  if (pagesWithApiMocks.has(page)) {
    return;
  }
  pagesWithApiMocks.add(page);

  await page.route(/\/api\//, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = apiPath(url);
    const state = getState(page);

    if (path.startsWith("/api/search")) {
      const query = (url.searchParams.get("q") ?? "").trim();
      if (!query) {
        await fulfillJson(route, []);
        return;
      }
      const normalized = query.toLowerCase();
      const matchesTaiwanTsmc =
        normalized.includes("2330") ||
        normalized.includes("tsmc") ||
        normalized.includes("台積");
      await fulfillJson(route, matchesTaiwanTsmc ? [E2E_TW_STOCK_SEARCH_RESULT] : []);
      return;
    }

    if (path === "/api/auth/status" && request.method() === "GET") {
      if (state.authStatusDown) {
        await route.abort("failed");
        return;
      }
      await fulfillJson(route, state.authStatus);
      return;
    }

    // Taiwan research Agent handoff (#322): browser-readable verified JSON only.
    // These GETs return the fixture. They do not call quote, history, or stock routes.
    if (path === "/api/tw-research/exports/latest/manifest" && request.method() === "GET") {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      await fulfillJson(route, {
        manifest: {
          snapshotId: E2E_TW_RESEARCH_HANDOFF.snapshotId,
          contentDigest: E2E_TW_RESEARCH_HANDOFF.contentDigest,
          schemaVersion: E2E_TW_RESEARCH_HANDOFF.schemaVersion,
          qualityStatus: E2E_TW_RESEARCH_HANDOFF.qualityStatus,
          tradingDay: E2E_TW_RESEARCH_HANDOFF.tradingDay,
          universeVersion: E2E_TW_RESEARCH_HANDOFF.universeVersion,
          chunkDigests: { "0": E2E_TW_RESEARCH_HANDOFF.chunkDigest },
          chunkIds: ["0"],
          notes: ["E2E fixture; Stock Ticker never writes Notion."],
        },
      });
      return;
    }
    if (
      path.startsWith("/api/tw-research/exports/snapshots/") &&
      path.endsWith("/chunk") &&
      request.method() === "GET"
    ) {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      await fulfillJson(route, {
        chunk: {
          chunkIndex: 0,
          kind: "ledger",
          checksumSha256: E2E_TW_RESEARCH_HANDOFF.chunkDigest,
          tradingDay: E2E_TW_RESEARCH_HANDOFF.tradingDay,
          rows: [{ stockId: "TW:2330", stage: "B", readiness: "verified_ready" }],
        },
      });
      return;
    }
    if (path === "/api/tw-research/contract" && request.method() === "GET") {
      await fulfillJson(route, {
        contractVersion: "e2e",
        notes: ["E2E stub"],
      });
      return;
    }
    if (path === "/api/tw-research/research-runs/current" && request.method() === "GET") {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      if (state.twResearchFirstPass) {
        if (state.twResearchFirstPass.researchRun === null) {
          await fulfillJson(route, { detail: "research_run_not_found" }, 404);
          return;
        }
        await fulfillJson(route, {
          researchRun: state.twResearchFirstPass.researchRun,
          phase2Execution: state.twResearchFirstPass.phase2Execution ?? null,
          execution: (state.twResearchFirstPass.researchRun as { execution?: unknown })
            .execution ?? null,
        });
        return;
      }
      await fulfillJson(route, {
        researchRun: {
          researchRunId: "rr_e2e",
          userId: "e2e",
          phase: "awaiting_analyst_report_decision",
          status: "evidence_ready",
          scheduleEnabled: false,
          durable: true,
          cronjobRemainsSuspended: true,
          notNotionPublisher: true,
          gates: {
            candidateSelection: "approved",
            reportDecision: "awaiting_analyst",
            notionPublication: "external_only_never_auto",
          },
        },
      });
      return;
    }
    if (path === "/api/tw-research/report-evidence/example-zh-tw" && request.method() === "GET") {
      await fulfillJson(route, {
        exampleOnly: true,
        disclaimer: "本文件為測試用範例，不是即時投資建議",
        title: "台灣研究證據摘要（範例）",
      });
      return;
    }
    if (path === "/api/tw-research/report-evidence" && request.method() === "POST") {
      await fulfillJson(route, {
        evidence: {
          reportEvidenceVersion: "report-evidence-v1",
          ownership: {
            stockTickerWritesNotion: false,
            stockTickerRanksFinalPicks: false,
          },
          analystDecisionSlots: { entryZone: "not_established" },
          summary: { noTopNPadding: true, zeroQualifyingIsValid: true },
        },
      });
      return;
    }
    if (path === "/api/tw-research/membership" && state.twResearchMembership) {
      if (request.method() === "PUT") {
        state.twResearchMembership = applyE2eMembershipEdit(
          state.twResearchMembership,
          state.twResearchMembershipBase,
          (request.postDataJSON() ?? {}) as Record<string, unknown>,
        );
      }
      if (request.method() === "GET" || request.method() === "PUT") {
        await fulfillJson(route, { membership: state.twResearchMembership });
        return;
      }
    }
    if (path === "/api/tw-research/membership" && request.method() === "GET") {
      await fulfillJson(route, {
        membership: {
          userId: "e2e",
          version: 0,
          themeKeys: [],
          resolvedStockIds: ["TW:2330"],
          sectorMembership: { "tw-semiconductor": ["TW:2330"] },
          updatedAt: "2024-06-28T00:00:00+00:00",
          durable: true,
          notNotionReportList: true,
        },
      });
      return;
    }
    if (path === "/api/tw-research/candidate-sets/latest" && request.method() === "GET") {
      if (state.twResearchFirstPass?.candidateSet) {
        await fulfillJson(route, { candidateSet: state.twResearchFirstPass.candidateSet });
        return;
      }
      await fulfillJson(route, {
        candidateSet: {
          candidateSetId: "cs_e2e",
          version: 1,
          firstPassSnapshotId: "e2e-fps",
          firstPassDigest: "e2e-digest",
          stockIds: ["TW:2330"],
          origin: "manual",
        },
      });
      return;
    }
    if (
      path.startsWith("/api/tw-research/candidate-sets/") &&
      path !== "/api/tw-research/candidate-sets/latest" &&
      path !== "/api/tw-research/candidate-sets/technical-scan" &&
      request.method() === "GET"
    ) {
      const candidateSetId = decodeURIComponent(
        path.slice("/api/tw-research/candidate-sets/".length),
      );
      const version = Number(url.searchParams.get("version"));
      const latest = state.twResearchFirstPass?.candidateSet;
      if (
        latest &&
        String(latest.candidateSetId ?? "") === candidateSetId &&
        Number(latest.version) === version
      ) {
        await fulfillJson(route, { candidateSet: latest });
        return;
      }
      const provenance = state.twResearchFirstPass?.technicalScan?.candidateProvenance as
        | {
            candidateSetId?: unknown;
            candidateSetVersion?: unknown;
            firstPassSnapshotId?: unknown;
            firstPassDigest?: unknown;
            approvedStockIds?: unknown;
          }
        | undefined;
      if (
        provenance &&
        String(provenance.candidateSetId ?? "") === candidateSetId &&
        Number(provenance.candidateSetVersion) === version
      ) {
        await fulfillJson(route, {
          candidateSet: {
            candidateSetId,
            version,
            firstPassSnapshotId: provenance.firstPassSnapshotId,
            firstPassDigest: provenance.firstPassDigest,
            stockIds: Array.isArray(provenance.approvedStockIds)
              ? provenance.approvedStockIds
              : [],
            origin: "manual",
          },
        });
        return;
      }
      await fulfillJson(route, { detail: "candidate_set_not_found" }, 404);
      return;
    }
    if (path === "/api/tw-research/candidate-sets" && request.method() === "POST") {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      const body = request.postDataJSON() as Record<string, unknown>;
      const next = {
        candidateSetId: "cs_e2e_approved",
        version: Number(state.twResearchFirstPass?.candidateSet?.version ?? 1) + 1,
        firstPassSnapshotId:
          body.firstPassSnapshotId ??
          state.twResearchFirstPass?.candidateSet?.firstPassSnapshotId ??
          "e2e-fps",
        firstPassDigest:
          body.firstPassDigest ??
          state.twResearchFirstPass?.candidateSet?.firstPassDigest ??
          "e2e-digest",
        // Mirror backend dedupe_stock_ids: bare codes become TW:<digits> (#408).
        stockIds: canonicalE2eStockIds(body.stockIds) ?? ["TW:2330"],
        origin: "manual",
      };
      if (state.twResearchFirstPass) {
        state.twResearchFirstPass.candidateSet = next;
        if (state.twResearchFirstPass.researchRun) {
          state.twResearchFirstPass.researchRun = {
            ...state.twResearchFirstPass.researchRun,
            gates: {
              ...((state.twResearchFirstPass.researchRun.gates as object) ?? {}),
              candidateSelection: "approved",
            },
            candidateSetId: next.candidateSetId,
            candidateSetVersion: next.version,
          };
          state.twResearchFirstPass.phase2Execution = {
            state: "awaiting_technical_start",
          };
        }
      }
      await fulfillJson(route, { candidateSet: next });
      return;
    }
    if (
      path === "/api/tw-research/candidate-sets/technical-scan" &&
      request.method() === "POST"
    ) {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      const scan = state.twResearchFirstPass?.technicalScan ?? {
        scanId: "scan_e2e_stage4",
        tradingDay: "2024-06-28",
        universeVersion: "explicit:1",
        status: "queued",
        cursor: 0,
        universeSize: 1,
        processedCount: 0,
        remainingCount: 1,
        targetCount: 10,
        dayPassCount: 0,
        notes: [],
        ledger: [],
        stockIds: ["TW:2330"],
      };
      if (state.twResearchFirstPass) {
        state.twResearchFirstPass.technicalScan = scan;
        if (state.twResearchFirstPass.researchRun) {
          state.twResearchFirstPass.researchRun = {
            ...state.twResearchFirstPass.researchRun,
            phase: "phase2_technical",
            status: "running",
            technicalScanId: scan.scanId,
          };
        }
        state.twResearchFirstPass.phase2Execution = {
          state: "actively_analyzing",
          technicalScanId: scan.scanId,
        };
        state.twResearchFirstPass.technicalResults = state.twResearchFirstPass
          .technicalResults ?? {
          technicalScanId: String(scan.scanId),
          scanStatus: "running",
          calculationVersion: "macd12-26-9_kd9-3-3_monthly_first_v1",
          priceBasis: "unadjusted_close",
          analyzedCount: 0,
          insufficientHistoryCount: 0,
          candidates: [
            {
              stockId: "TW:2330",
              name: "台積電",
              overallStageResult: "pending",
              monthly: null,
              daily: null,
            },
          ],
          phase2Execution: { state: "actively_analyzing" },
        };
      }
      await fulfillJson(route, { scan });
      return;
    }
    if (
      path === "/api/tw-research/research-runs/technical-results" &&
      request.method() === "GET"
    ) {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      if (state.twResearchFirstPass?.technicalResults) {
        await fulfillJson(route, state.twResearchFirstPass.technicalResults);
        return;
      }
      await fulfillJson(route, { detail: "technical_scan_not_found" }, 404);
      return;
    }
    if (
      path === "/api/tw-research/research-runs/start" &&
      request.method() === "POST"
    ) {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      const run = state.twResearchFirstPass?.researchRun ?? {
        researchRunId: "rr_e2e_started",
        userId: "e2e",
        phase: "phase1_first_pass",
        status: "running",
        firstPassJobId: "fpj_e2e",
        scheduleEnabled: true,
        execution: { state: "actively_collecting" },
      };
      if (state.twResearchFirstPass) {
        state.twResearchFirstPass.researchRun = {
          ...run,
          phase: "phase1_first_pass",
          status: "running",
          scheduleEnabled: true,
        };
      }
      await fulfillJson(route, {
        researchRun: state.twResearchFirstPass?.researchRun ?? run,
        execution: { state: "actively_collecting" },
        phase2Execution: null,
      });
      return;
    }
    if (
      path === "/api/tw-research/research-runs/stop" &&
      request.method() === "POST"
    ) {
      if (!state.authStatus.loggedIn) {
        await fulfillJson(route, { detail: "Not authenticated" }, 401);
        return;
      }
      const current = state.twResearchFirstPass?.researchRun;
      if (!current) {
        await fulfillJson(route, { detail: "research_run_not_found" }, 404);
        return;
      }
      const stopped = {
        ...current,
        status: "cancelled",
        scheduleEnabled: false,
      };
      if (state.twResearchFirstPass) {
        state.twResearchFirstPass.researchRun = stopped;
        if (state.twResearchFirstPass.technicalScan) {
          state.twResearchFirstPass.technicalScan = {
            ...state.twResearchFirstPass.technicalScan,
            status: "cancelled",
          };
        }
        state.twResearchFirstPass.phase2Execution = {
          ...(state.twResearchFirstPass.phase2Execution ?? {}),
          state: "cancelled",
        };
      }
      await fulfillJson(route, { researchRun: stopped });
      return;
    }
    if (path === "/api/tw-research/first-pass/jobs" && request.method() === "GET") {
      if (state.twResearchFirstPass) {
        await fulfillJson(route, { jobs: state.twResearchFirstPass.jobs });
        return;
      }
      await fulfillJson(route, {
        jobs: [
          {
            jobId: "fpj_e2e",
            status: "completed",
            qualityStatus: "complete_attempted",
            activeSnapshotId: "e2e-fps",
            universeSize: 1,
            createdAt: "2026-11-13T02:00:00Z",
          },
        ],
      });
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+\/progress$/) &&
      request.method() === "GET"
    ) {
      if (state.twResearchFirstPass?.progress) {
        await fulfillJson(route, { progress: state.twResearchFirstPass.progress });
        return;
      }
      if (state.twResearchFirstPass) {
        await fulfillJson(route, { detail: "first_pass_progress_not_found" }, 404);
        return;
      }
      // Default mock job is fpj_e2e — never fall through to a live backend.
      await fulfillJson(route, {
        progress: {
          jobId: "fpj_e2e",
          status: "completed",
          qualityStatus: "complete_attempted",
          universeSize: 1,
          cursor: 1,
          processedCount: 1,
          pendingCount: 0,
          okCount: 1,
          leaseActive: false,
        },
      });
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+\/batches$/) &&
      request.method() === "POST"
    ) {
      if (state.twResearchFirstPass?.batchResult) {
        await fulfillJson(route, { job: state.twResearchFirstPass.batchResult });
        return;
      }
      await route.continue();
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+\/symbols$/) &&
      request.method() === "GET"
    ) {
      if (state.twResearchFirstPass?.symbolsResult) {
        const result = state.twResearchFirstPass.symbolsResult;
        if (state.twResearchFirstPass.filterSymbols) {
          const q = (url.searchParams.get("q") ?? "").trim().toLowerCase();
          const status = url.searchParams.get("status") ?? "";
          const records = ((result.records ?? []) as Array<Record<string, unknown>>).filter(
            (record) =>
              (!status || record.status === status) &&
              (!q ||
                String(record.stockId ?? "").toLowerCase().includes(q) ||
                String(record.stockName ?? "").toLowerCase().includes(q)),
          );
          await fulfillJson(route, { result: { ...result, records, total: records.length } });
          return;
        }
        await fulfillJson(route, { result });
        return;
      }
      if (state.twResearchFirstPass) {
        await fulfillJson(route, {
          result: {
            jobId: "fpj_e2e",
            records: [],
            total: 0,
            stockIdsFilter: null,
          },
        });
        return;
      }
      await route.continue();
      return;
    }
    const pipelineMatch = path.match(/^\/api\/tw-research\/first-pass\/jobs\/([^/]+)\/pipeline$/);
    if (pipelineMatch && request.method() === "GET") {
      const pipeline = state.twResearchFirstPass?.pipeline;
      if (pipeline) {
        await fulfillJson(route, pipeline);
      } else {
        await fulfillJson(route, { detail: "first_pass_job_not_found" }, 404);
      }
      return;
    }
    const ticksMatch = path.match(/^\/api\/tw-research\/first-pass\/jobs\/([^/]+)\/ticks$/);
    if (ticksMatch && request.method() === "GET") {
      const ticks = state.twResearchFirstPass?.ticks;
      if (!ticks) {
        await fulfillJson(route, { detail: "first_pass_job_not_found" }, 404);
        return;
      }
      const limit = Number(url.searchParams.get("limit") ?? "50");
      const newestFirst = [...ticks].sort((a, b) => Number(b.id) - Number(a.id));
      await fulfillJson(route, {
        jobId: decodeURIComponent(ticksMatch[1]),
        limit,
        retentionPerJob: 500,
        ticks: newestFirst.slice(0, limit),
      });
      return;
    }
    const artifactMatch = path.match(
      /^\/api\/tw-research\/first-pass\/(jobs|snapshots)\/([^/]+)\/stocks\/([^/]+)\/artifact$/,
    );
    if (artifactMatch && request.method() === "GET") {
      const [, kind, owner, encodedStock] = artifactMatch;
      const stockId = decodeURIComponent(encodedStock);
      const artifacts =
        kind === "snapshots"
          ? state.twResearchFirstPass?.snapshotArtifacts
          : state.twResearchFirstPass?.liveArtifacts;
      const artifact = artifacts?.[stockId];
      if (!artifact) {
        await fulfillJson(route, { detail: "first_pass_artifact_not_found" }, 404);
        return;
      }
      const code = stockId.replace(/^TW:/, "");
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: {
          "content-disposition": `attachment; filename=TW-${code}-first-pass-${decodeURIComponent(owner)}.json`,
        },
        body: JSON.stringify(artifact, null, 2),
      });
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+\/deletion-preview$/) &&
      request.method() === "GET"
    ) {
      if (state.twResearchFirstPass?.deletionPreview) {
        await fulfillJson(route, state.twResearchFirstPass.deletionPreview);
        return;
      }
      await fulfillJson(route, {
        previewToken: "e2e-tok",
        closure: { tw_research_first_pass_jobs: 1 },
        retained: [],
        blockers: [],
      });
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+\/deletion$/) &&
      request.method() === "GET"
    ) {
      const queue = state.twResearchFirstPass?.deletionStatusQueue;
      if (queue && queue.length > 0) {
        const next = queue.shift()!;
        const status = next.gone ? 410 : 200;
        await fulfillJson(route, next, status);
        return;
      }
      await fulfillJson(route, { gone: true, outcome: "deleted", counts: {} }, 410);
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+$/) &&
      request.method() === "DELETE"
    ) {
      const result = state.twResearchFirstPass?.deleteJobResult ?? { deleted: true };
      const status = result.deletionState === "requested" ? 202 : 200;
      if (result.deleted && state.twResearchFirstPass) {
        const deletedJobId = path.split("/").pop() ?? "";
        state.twResearchFirstPass.jobs = state.twResearchFirstPass.jobs.filter(
          (job) => String(job.jobId ?? "") !== deletedJobId,
        );
        const run = state.twResearchFirstPass.researchRun;
        if (
          run &&
          typeof run === "object" &&
          String((run as { firstPassJobId?: unknown }).firstPassJobId ?? "") ===
            deletedJobId
        ) {
          (run as { firstPassJobId?: string | null }).firstPassJobId = null;
        }
      }
      await fulfillJson(route, result, status);
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+\/archive$/) &&
      request.method() === "POST"
    ) {
      if (state.twResearchFirstPass) {
        state.twResearchFirstPass.jobs = state.twResearchFirstPass.jobs.map((job) => ({
          ...job,
          archivedAt: "2026-11-14T01:00:00Z",
        }));
        await fulfillJson(route, { job: state.twResearchFirstPass.jobs[0] ?? {} });
        return;
      }
      await fulfillJson(route, { job: {} });
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/first-pass\/jobs\/[^/]+\/unarchive$/) &&
      request.method() === "POST"
    ) {
      if (state.twResearchFirstPass) {
        state.twResearchFirstPass.jobs = state.twResearchFirstPass.jobs.map((job) => ({
          ...job,
          archivedAt: null,
        }));
        await fulfillJson(route, { job: state.twResearchFirstPass.jobs[0] ?? {} });
        return;
      }
      await fulfillJson(route, { job: {} });
      return;
    }
    if (
      path === "/api/tw-research/research-runs/current/deletion-preview" &&
      request.method() === "GET"
    ) {
      await fulfillJson(
        route,
        state.twResearchFirstPass?.runDeletionPreview ?? {
          previewToken: "e2e-run-tok",
          closure: { tw_research_research_runs: 1 },
          retained: [],
          blockers: [],
        },
      );
      return;
    }
    if (
      path === "/api/tw-research/research-runs/current" &&
      request.method() === "DELETE"
    ) {
      const result =
        state.twResearchFirstPass?.deleteRunResult ?? { deleted: true };
      const status = result.deletionState === "requested" ? 202 : 200;
      await fulfillJson(route, result, status);
      return;
    }
    if (
      path.match(/\/api\/tw-research\/first-pass\/snapshots\/[^/]+\/manifest$/) &&
      request.method() === "GET"
    ) {
      // Step 3 reads the approval digest from the manifest automatically (#408).
      await fulfillJson(route, {
        snapshotId: path.split("/")[5],
        contentDigest: "e2e-digest",
      });
      return;
    }
    if (
      path.match(/\/api\/tw-research\/first-pass\/snapshots\/[^/]+$/) &&
      request.method() === "GET"
    ) {
      await fulfillJson(route, {
        snapshotId: "e2e-fps",
        contentDigest: "e2e-digest",
        stockIds: ["TW:2330"],
        payload: { records: [], tradingDay: "2024-06-27" },
      });
      return;
    }
    if (
      path.includes("/api/tw-research/first-pass/snapshots/") &&
      path.endsWith("/chip-evidence") &&
      request.method() === "GET"
    ) {
      await fulfillJson(route, {
        snapshotId: "e2e-fps",
        contentDigest: "e2e-digest",
        offset: 0,
        limit: 25,
        total: 1,
        notBuySignal: true,
        rows: [
          {
            stockId: "TW:2330",
            stockName: "台積電",
            nameStatus: "ok",
            institutional: {
              status: "ok",
              sourceAsOf: "2024-06-24",
              fiveSessionTotalsStatus: "ok",
              fiveSessionTotals: {
                foreignNetLots: 60,
                trustNetLots: 5,
                dealerNetLots: -5,
                totalNetLots: 60,
              },
              sessions: [],
            },
            margin: {
              status: "ok",
              direction: "increase",
              balanceLots: 100,
              balanceDeltaLotsApprox5Sessions: 5,
              utilization: { status: "unavailable" },
            },
            tdcc: {
              status: "ok",
              holdersGe400LotsPercent: 41,
              weeklyChangePercentagePoints: 0.5,
            },
            notBuySignal: true,
          },
        ],
      });
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/scans\/[^/]+\/export\/manifest$/) &&
      request.method() === "GET"
    ) {
      await fulfillJson(route, {
        manifest: {
          scanId: state.twResearchFirstPass?.technicalScan?.scanId ?? "scan_e2e",
          chunkCount: 0,
          chunks: [],
        },
      });
      return;
    }
    if (path === "/api/tw-research/scans" && request.method() === "GET") {
      const scan = state.twResearchFirstPass?.technicalScan;
      await fulfillJson(route, {
        scans: scan
          ? [
              {
                scanId: scan.scanId,
                tradingDay: scan.tradingDay ?? "2024-06-28",
                universeVersion: scan.universeVersion ?? "explicit:1",
                status: scan.status ?? "queued",
                qualityStatus: "processed",
                targetCount: scan.targetCount ?? 10,
                universeSize: scan.universeSize ?? 1,
                cursor: scan.cursor ?? 0,
                remainingCount: scan.remainingCount ?? 1,
                updatedAt: "2024-06-28T00:00:00+00:00",
                workerActivity: "idle",
                selectorMode: "stock_ids",
              },
            ]
          : [],
      });
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/scans\/[^/]+$/) &&
      request.method() === "GET"
    ) {
      if (state.twResearchFirstPass?.technicalScan) {
        await fulfillJson(route, { scan: state.twResearchFirstPass.technicalScan });
        return;
      }
      await fulfillJson(route, { detail: "scan_not_found" }, 404);
      return;
    }
    if (
      path.match(/^\/api\/tw-research\/scans\/[^/]+\/progress$/) &&
      request.method() === "GET"
    ) {
      const scan = state.twResearchFirstPass?.technicalScan;
      if (scan) {
        await fulfillJson(route, {
          progress: {
            scanId: scan.scanId,
            status: scan.status ?? "queued",
            cursor: scan.cursor ?? 0,
            universeSize: scan.universeSize ?? 1,
            processedCount: scan.processedCount ?? 0,
            remainingCount: scan.remainingCount ?? 1,
          },
        });
        return;
      }
      await fulfillJson(route, { detail: "scan_not_found" }, 404);
      return;
    }
    if (
      path.startsWith("/api/stocks/") &&
      path.endsWith("/technical-indicators") &&
      request.method() === "GET"
    ) {
      await fulfillJson(route, {
        stockId: "TW:2330",
        market: "TW",
        upstreamFetch: false,
        calculationVersion: "e2e",
        daily: {
          quality: "ok",
          timeframe: "daily",
          asOf: "2024-06-27",
          macdDif: 1.2,
          macdSignal: 0.8,
          macdHistogram: 0.4,
          kdK: 55,
          kdD: 52,
          passStatus: "pass",
        },
        monthly: {
          quality: "ok",
          timeframe: "monthly",
          asOf: "2024-05-31",
          macdDif: 2.1,
          macdSignal: 1.5,
          macdHistogram: 0.6,
          kdK: 60,
          kdD: 58,
          passStatus: "pass",
        },
      });
      return;
    }
    if (path === "/api/themes" && request.method() === "GET") {
      if (state.themes) {
        await fulfillJson(route, state.themes);
      } else {
        await fulfillJson(route, { detail: "themes_unavailable" }, 503);
      }
      return;
    }

    if (path === "/api/catalog/stocks" && request.method() === "GET") {
      if (state.catalogDown) {
        await fulfillJson(route, { detail: "catalog_unavailable" }, 503);
        return;
      }
      const ids = (url.searchParams.get("ids") ?? "")
        .split(",")
        .map((id) => id.trim().toUpperCase())
        .filter(Boolean);
      const stocks = ids
        .filter((id) => state.catalogStocks[id])
        .map((id) => ({
          id,
          market: id.split(":")[0],
          symbol: id.split(":")[1],
          exchange: "TWSE",
          currency: "TWD",
          timezone: "Asia/Taipei",
          ...state.catalogStocks[id],
        }));
      await fulfillJson(route, {
        stocks,
        missingIds: ids.filter((id) => !state.catalogStocks[id]),
      });
      return;
    }

    if (path === "/api/markets" && request.method() === "GET") {
      await fulfillJson(route, E2E_MARKETS);
      return;
    }

    if (path === "/api/markets/indices" && request.method() === "GET") {
      await fulfillJson(route, E2E_MARKET_INDICES);
      return;
    }

    if (path === "/api/rankings/refresh" && request.method() === "POST") {
      const payload = (request.postDataJSON() ?? {}) as {
        market?: string;
        rankingType?: string;
        universe?: string;
      };
      const refreshUrl = new URL("https://e2e.test/api/rankings");
      refreshUrl.searchParams.set("market", payload.market ?? "TW");
      refreshUrl.searchParams.set("type", payload.rankingType ?? "volume");
      if (payload.universe === "TWSE" || payload.universe === "TPEx") {
        refreshUrl.searchParams.set("twBoard", payload.universe);
      }
      if (payload.universe) {
        refreshUrl.searchParams.set("universe", payload.universe);
      }
      await fulfillJson(route, {
        ...buildRankingsResponse(refreshUrl),
        sourceType: "free-unofficial",
      });
      return;
    }

    if (path === "/api/rankings/history/dates" && request.method() === "GET") {
      const market = (url.searchParams.get("market") ?? "TW") as "TW" | "US";
      const universe = (url.searchParams.get("universe") ??
        (market === "US" ? "DJIA" : "TWSE")) as "TWSE" | "TPEx" | "DJIA" | "NASDAQ100";
      await fulfillJson(route, {
        market,
        universe,
        dates: ["2026-08-20", "2026-08-19", "2026-08-18", "2026-08-17", "2026-08-14"],
      });
      return;
    }

    if (path === "/api/rankings/history" && request.method() === "GET") {
      const tradingDate = url.searchParams.get("date") ?? "2026-08-20";
      await fulfillJson(route, {
        ...buildRankingsResponse(url),
        tradingDate,
        captureScope: "end_of_day",
        isMarketOpen: false,
        dataFreshnessLabel: `Archived end-of-day rankings for ${tradingDate}.`,
      });
      return;
    }

    if (path.startsWith("/api/rankings") && request.method() === "GET") {
      await fulfillJson(route, buildRankingsResponse(url));
      return;
    }

    if (path === "/api/watchlist" && request.method() === "GET") {
      await fulfillJson(route, { ids: [...state.watchlistIds] });
      return;
    }

    if (path === "/api/alerts/rules" && request.method() === "GET") {
      evaluateEnabledAlertRules(state);
      await fulfillJson(route, [...state.alertRules]);
      return;
    }

    if (path === "/api/alerts/events" && request.method() === "GET") {
      evaluateEnabledAlertRules(state);
      const limit = Number(url.searchParams.get("limit") ?? state.alertEvents.length);
      await fulfillJson(route, state.alertEvents.slice(0, Number.isFinite(limit) ? limit : state.alertEvents.length));
      return;
    }

    if (path === "/api/alerts/events" && request.method() === "DELETE") {
      state.alertEvents = [];
      await route.fulfill({ status: 204, body: "" });
      return;
    }

    if (await handleRealizedTradeRoute(route, path, url, state, fulfillJson)) {
      return;
    }

    if (path === "/api/alerts/rules" && request.method() === "POST") {
      const payload = request.postDataJSON() as {
        stockId?: string;
        ruleType?: "price_above" | "price_below";
        thresholdValue?: number;
        enabled?: boolean;
      };
      const ruleType = payload.ruleType ?? "price_above";
      const thresholdValue = payload.thresholdValue ?? E2E_TW_QUOTE.lastPrice;
      const enabled = payload.enabled ?? true;
      const isMet = enabled && conditionMet(ruleType, thresholdValue);
      const timestamp = E2E_TW_QUOTE.timestamp;
      const created: AlertRuleRow = {
        id: state.nextAlertRuleId++,
        stockId: payload.stockId ?? TW_STOCK_ID,
        stock: E2E_TW_STOCK_SEARCH_RESULT,
        ruleType,
        thresholdValue,
        enabled,
        lastConditionMet: isMet,
        lastObservedPrice: enabled ? E2E_TW_QUOTE.lastPrice : null,
        lastObservedQuoteTimestamp: enabled ? timestamp : null,
        lastEvaluatedAt: enabled ? timestamp : null,
        lastTriggeredAt: isMet ? timestamp : null,
        createdAt: timestamp,
        updatedAt: timestamp,
      };
      state.alertRules.push(created);
      if (isMet) {
        state.alertEvents.unshift({
          id: state.nextAlertEventId++,
          alertRuleId: created.id,
          stockId: created.stockId,
          stock: E2E_TW_STOCK_SEARCH_RESULT,
          ruleType,
          thresholdValue,
          triggeredAt: timestamp,
          observedPrice: E2E_TW_QUOTE.lastPrice,
          quoteTimestamp: timestamp,
          message: buildAlertMessage(ruleType, thresholdValue),
        });
      }
      await fulfillJson(route, created);
      return;
    }

    if (path === "/api/watchlist/items" && request.method() === "POST") {
      const payload = request.postDataJSON() as { id?: string };
      const stockId = payload.id ?? TW_STOCK_ID;
      if (!state.watchlistIds.includes(stockId)) {
        state.watchlistIds.push(stockId);
      }
      await fulfillJson(route, { ids: [...state.watchlistIds] });
      return;
    }

    const watchlistDeleteId = decodeStockIdFromPath(path, "/api/watchlist/items/");
    if (watchlistDeleteId && request.method() === "DELETE") {
      state.watchlistIds = state.watchlistIds.filter((id) => id !== watchlistDeleteId);
      await fulfillJson(route, { ids: [...state.watchlistIds] });
      return;
    }

    const alertRuleId = path.match(/^\/api\/alerts\/rules\/(\d+)$/);
    if (alertRuleId) {
      const ruleId = Number(alertRuleId[1]);
      const index = state.alertRules.findIndex((row) => row.id === ruleId);
      if (index < 0) {
        await fulfillJson(route, { detail: `Alert rule not found: ${ruleId}` }, 404);
        return;
      }

      if (request.method() === "PATCH") {
        const payload = request.postDataJSON() as {
          stockId?: string;
          ruleType?: "price_above" | "price_below";
          thresholdValue?: number;
          enabled?: boolean;
        };
        const updated = applyAlertRulePatch(state, state.alertRules[index], payload);
        state.alertRules[index] = updated;
        await fulfillJson(route, updated);
        return;
      }

      if (request.method() === "DELETE") {
        state.alertRules.splice(index, 1);
        await route.fulfill({ status: 204, body: "" });
        return;
      }
    }

    if (path === "/api/portfolio/positions" && request.method() === "GET") {
      await fulfillJson(route, [...state.portfolioPositions]);
      return;
    }

    if (path === "/api/portfolio/positions" && request.method() === "POST") {
      const payload = request.postDataJSON() as {
        stockId: string;
        quantity: number;
        averageCost: number;
        currency: string;
        notes?: string | null;
      };
      const existing = state.portfolioPositions.find((row) => row.stockId === payload.stockId);
      if (existing) {
        await fulfillJson(route, existing);
        return;
      }
      const created = buildPortfolioPosition(state, payload);
      state.portfolioPositions.push(created);
      await fulfillJson(route, created);
      return;
    }

    const portfolioPositionId = path.match(/^\/api\/portfolio\/positions\/(\d+)$/);
    if (portfolioPositionId) {
      const positionId = Number(portfolioPositionId[1]);
      const index = state.portfolioPositions.findIndex((row) => row.id === positionId);
      if (index < 0) {
        await fulfillJson(route, { detail: "Position not found." }, 404);
        return;
      }

      if (request.method() === "PATCH") {
        const payload = request.postDataJSON() as {
          quantity?: number;
          averageCost?: number;
          currency?: string;
          notes?: string | null;
        };
        const current = state.portfolioPositions[index];
        const quantity = payload.quantity ?? current.quantity;
        const averageCost = payload.averageCost ?? current.averageCost;
        const marketValue = quantity * E2E_TW_QUOTE.lastPrice;
        const costBasis = quantity * averageCost;
        const unrealizedPl = marketValue - costBasis;
        const unrealizedPlPercent =
          costBasis === 0 ? 0 : Number(((unrealizedPl / costBasis) * 100).toFixed(2));
        const updated: PortfolioPositionRow = {
          ...current,
          quantity,
          averageCost,
          currentPrice: E2E_TW_QUOTE.lastPrice,
          costBasis,
          currency: payload.currency ?? current.currency,
          notes: payload.notes ?? current.notes,
          marketValue,
          unrealizedPl,
          unrealizedPlPercent,
        };
        state.portfolioPositions[index] = updated;
        await fulfillJson(route, updated);
        return;
      }

      if (request.method() === "DELETE") {
        state.portfolioPositions.splice(index, 1);
        await route.fulfill({ status: 204, body: "" });
        return;
      }
    }

    if (path === "/api/portfolio/summary" && request.method() === "GET") {
      await fulfillJson(route, buildPortfolioSummary(state.portfolioPositions));
      return;
    }

    if (path.startsWith("/api/portfolio/history/") && request.method() === "GET") {
      await fulfillJson(route, E2E_PORTFOLIO_HISTORY);
      return;
    }

    if (path === "/api/markets/fx/usd-twd" && request.method() === "GET") {
      await fulfillJson(route, {
        pair: "USD/TWD",
        rate: 32,
        timestamp: "2026-05-11T01:00:00Z",
        change: 0.05,
        changePercent: 0.16,
        source: "Yahoo Finance",
        status: "ok",
      });
      return;
    }

    if (path === "/api/markets/commodities/wti-crude-oil" && request.method() === "GET") {
      await fulfillJson(route, {
        symbol: "CL=F",
        name: "WTI Crude Oil",
        price: 68.45,
        currency: "USD",
        unit: "barrel",
        change: -0.74,
        changePercent: -1.07,
        timestamp: "2026-05-11T01:05:00Z",
        source: "Yahoo Finance",
        isMarketOpen: false,
        status: "ok",
      });
      return;
    }

    if (path.startsWith("/api/quotes/") && request.method() === "GET") {
      const stockId = decodeStockIdFromPath(path, "/api/quotes/");
      if (stockId === TW_STOCK_ID) {
        await fulfillJson(route, E2E_TW_QUOTE_RESPONSE);
        return;
      }
      if (stockId === TPEX_STOCK_ID) {
        await fulfillJson(route, E2E_TPEX_QUOTE_RESPONSE);
        return;
      }
      if (stockId === US_STOCK_ID) {
        await fulfillJson(route, E2E_US_QUOTE_RESPONSE);
        return;
      }
    }

    if (path.startsWith("/api/quotes") && request.method() === "GET") {
      const ids = new Set(
        (url.searchParams.get("ids") ?? "")
          .split(",")
          .map((id) => id.trim())
          .filter(Boolean),
      );
      const items = [
        ...(ids.has(TW_STOCK_ID) ? [E2E_TW_QUOTE_RESPONSE] : []),
        ...(ids.has(TPEX_STOCK_ID) ? [E2E_TPEX_QUOTE_RESPONSE] : []),
        ...(ids.has(US_STOCK_ID) ? [E2E_US_QUOTE_RESPONSE] : []),
      ];
      await fulfillJson(route, items);
      return;
    }

    const stockId = stockIdFromStocksPath(path);
    if (stockId === TPEX_STOCK_ID) {
      if (path.endsWith("/history") && request.method() === "GET") {
        const range = url.searchParams.get("range") ?? "1D";
        await fulfillJson(route, buildTpexHistoryForRange(range));
        return;
      }
      if (path.endsWith("/key-statistics") && request.method() === "GET") {
        await fulfillJson(route, {
          open: E2E_TPEX_QUOTE.open,
          previousClose: E2E_TPEX_QUOTE.previousClose,
          volume: E2E_TPEX_QUOTE.volume,
          lastPrice: E2E_TPEX_QUOTE.lastPrice,
          dayLow: E2E_TPEX_QUOTE.low,
          dayHigh: E2E_TPEX_QUOTE.high,
          fiftyTwoWeekLow: 700,
          fiftyTwoWeekHigh: 1200,
          fiftyTwoWeekLowDate: "2025-05-11",
          fiftyTwoWeekHighDate: "2026-05-11",
          avgVolume10d: 3_000_000,
          marketCap: "400B",
          sharesOutstanding: "430M",
          beta: 1.2,
          peRatio: 18,
          peRatioType: "official_daily",
          peRatioSource: "TPEx official daily P/E",
          priceUsed: E2E_TPEX_QUOTE.lastPrice,
          priceAsOf: "2026-07-01",
          peTtm: 18,
          epsTtm: 52,
          epsAsOf: null,
          valuationAsOf: "2026-07-01",
          valuationWarning: null,
          dividendQuarterly: 2,
          dividendYieldPercent: 1.1,
          exDividendDate: "2026-06-01",
          dividendPayDate: "2026-07-01",
          nextEarningsDate: "2026-07-15",
          dayRangeMarkerPercent: 40,
          week52RangeMarkerPercent: 50,
        });
        return;
      }
      if (path.endsWith("/news") && request.method() === "GET") {
        await fulfillJson(route, []);
        return;
      }
      if (path.endsWith("/institutional-investors") && request.method() === "GET") {
        await fulfillJson(route, { ...E2E_TW_INSTITUTIONAL, stockId: TPEX_STOCK_ID, symbol: "6488", market: "TPEx" });
        return;
      }
      if (path.endsWith("/margin-short") && request.method() === "GET") {
        await fulfillJson(route, { ...E2E_TW_MARGIN_SHORT, stockId: TPEX_STOCK_ID, symbol: "6488", market: "TPEx" });
        return;
      }
      if (path.endsWith("/tw-insights") && request.method() === "GET") {
        await fulfillJson(route, E2E_TW_INSIGHTS);
        return;
      }
    }

    if (stockId === TW_STOCK_ID) {
      if (path.endsWith("/history") && request.method() === "GET") {
        const range = url.searchParams.get("range") ?? "1D";
        await fulfillJson(route, {
          ...E2E_HISTORY_RESPONSE,
          range,
          movingAverages: buildMovingAveragesForCandles(E2E_HISTORY_RESPONSE.candles, range),
        });
        return;
      }
      if (path.endsWith("/key-statistics") && request.method() === "GET") {
        await fulfillJson(route, {
          open: E2E_TW_QUOTE.open,
          previousClose: E2E_TW_QUOTE.previousClose,
          volume: E2E_TW_QUOTE.volume,
          lastPrice: E2E_TW_QUOTE.lastPrice,
          dayLow: E2E_TW_QUOTE.low,
          dayHigh: E2E_TW_QUOTE.high,
          fiftyTwoWeekLow: 500,
          fiftyTwoWeekHigh: 1100,
          fiftyTwoWeekLowDate: "2025-05-11",
          fiftyTwoWeekHighDate: "2026-05-11",
          avgVolume10d: 900_000,
          marketCap: "1000B",
          sharesOutstanding: "26B",
          beta: 1.1,
          peRatio: 20,
          peRatioType: "official_daily",
          peRatioSource: "TWSE official daily P/E",
          priceUsed: E2E_TW_QUOTE.lastPrice,
          priceAsOf: "2026-07-01",
          peTtm: 20,
          epsTtm: 40,
          epsAsOf: null,
          valuationAsOf: "2026-07-01",
          valuationWarning: null,
          dividendQuarterly: 3,
          dividendYieldPercent: 1.5,
          exDividendDate: "2026-06-01",
          dividendPayDate: "2026-07-01",
          nextEarningsDate: "2026-07-15",
          dayRangeMarkerPercent: 80,
          week52RangeMarkerPercent: 70,
        });
        return;
      }
      if (path.endsWith("/news") && request.method() === "GET") {
        await fulfillJson(route, []);
        return;
      }
      if (path.endsWith("/institutional-investors") && request.method() === "GET") {
        await fulfillJson(route, E2E_TW_INSTITUTIONAL);
        return;
      }
      if (path.endsWith("/margin-short") && request.method() === "GET") {
        await fulfillJson(route, E2E_TW_MARGIN_SHORT);
        return;
      }
      if (path.endsWith("/tw-insights") && request.method() === "GET") {
        await fulfillJson(route, E2E_TW_INSIGHTS);
        return;
      }
    }

    if (stockId === US_STOCK_ID) {
      if (path.endsWith("/history") && request.method() === "GET") {
        const range = url.searchParams.get("range") ?? "1D";
        await fulfillJson(route, {
          ...E2E_US_HISTORY_RESPONSE,
          range,
          movingAverages: buildMovingAveragesForCandles(E2E_US_HISTORY_RESPONSE.candles, range),
        });
        return;
      }
      if (path.endsWith("/key-statistics") && request.method() === "GET") {
        await fulfillJson(route, {
          open: E2E_US_QUOTE.open,
          previousClose: E2E_US_QUOTE.previousClose,
          volume: E2E_US_QUOTE.volume,
          lastPrice: E2E_US_QUOTE.lastPrice,
          dayLow: E2E_US_QUOTE.low,
          dayHigh: E2E_US_QUOTE.high,
          fiftyTwoWeekLow: 150,
          fiftyTwoWeekHigh: 220,
          fiftyTwoWeekLowDate: "2025-05-11",
          fiftyTwoWeekHighDate: "2026-05-11",
          avgVolume10d: 40_000_000,
          marketCap: "2900B",
          sharesOutstanding: "15B",
          beta: 1.2,
          peRatio: 28,
          peRatioType: "ttm",
          peRatioSource: "Yahoo Finance",
          priceUsed: E2E_US_QUOTE.lastPrice,
          priceAsOf: "2026-05-10",
          peTtm: 28,
          epsTtm: 6.8,
          epsAsOf: null,
          valuationAsOf: "2026-05-10",
          valuationWarning: null,
          dividendQuarterly: 0.24,
          dividendYieldPercent: 0.5,
          exDividendDate: "2026-05-01",
          dividendPayDate: "2026-05-15",
          nextEarningsDate: "2026-07-30",
          dayRangeMarkerPercent: 70,
          week52RangeMarkerPercent: 55,
        });
        return;
      }
      if (path.endsWith("/news") && request.method() === "GET") {
        await fulfillJson(route, []);
        return;
      }
      if (path.endsWith("/us-insights") && request.method() === "GET") {
        await fulfillJson(route, {
          peer: {
            asOf: "2026-05-10",
            sector: "Technology",
            industry: "Consumer Electronics",
            compareUrl: "https://example.com/peers",
            companySymbol: "AAPL",
            companyRankBy1m: 3,
            companyCount: 12,
            companyReturns: null,
            topMovers: [],
          },
        });
        return;
      }
    }

    await route.continue();
  });
}
