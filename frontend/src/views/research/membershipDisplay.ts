/**
 * Display names for research stocks and industries (#384).
 *
 * Stock names come from the stock catalog (one batched, catalog-only request),
 * independent of any technical scan. Scan/ledger names are only a fallback when
 * the catalog has no entry, so a stale ledger name never overrides the catalog.
 * Industry labels come from the theme definitions; stable keys are kept for saving.
 */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import type { Stock } from "@shared/stock";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import {
  fetchCatalogStocks,
  fetchThemes,
  type CatalogStocksResponse,
  type ThemeLabel,
} from "../../services/api/client";
import { formatTwStockLabel } from "./twResearchFormat";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

/** Same id shape the backend accepts; anything else is never sent. */
const CATALOG_ID_RE = /^(?:US:[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z][A-Z0-9]?)?|TW:\d{4,6})$/;

export function canonicalCatalogId(stockId: string): string | null {
  const token = String(stockId ?? "").trim().toUpperCase();
  return CATALOG_ID_RE.test(token) ? token : null;
}

/** Sorted, de-duplicated catalog ids for one batched lookup. */
export function catalogLookupIds(groups: Iterable<Iterable<unknown>>): string[] {
  const ids = new Set<string>();
  for (const group of groups) {
    for (const raw of group) {
      if (typeof raw !== "string") continue;
      const id = canonicalCatalogId(raw);
      if (id) ids.add(id);
    }
  }
  return [...ids].sort((a, b) => a.localeCompare(b));
}

type CatalogStockName = Pick<Stock, "id" | "name" | "nameEn" | "nameZhTw">;

export type CatalogNames = {
  byId: ReadonlyMap<string, CatalogStockName>;
  missingIds: ReadonlySet<string>;
  /** A request is in flight; ids without an answer yet are still loading. */
  loading: boolean;
  /** The last catalog request failed. */
  failed: boolean;
};

export function catalogNamesFrom(
  data: CatalogStocksResponse | undefined,
  status: { loading: boolean; failed: boolean },
): CatalogNames {
  const byId = new Map<string, CatalogStockName>();
  for (const stock of data?.stocks ?? []) {
    byId.set(String(stock.id).toUpperCase(), stock);
  }
  return {
    byId,
    missingIds: new Set((data?.missingIds ?? []).map((id) => String(id).toUpperCase())),
    loading: status.loading,
    failed: status.failed,
  };
}

/** Locale-appropriate catalog name; empty when the catalog has none. */
export function catalogDisplayName(
  stock: CatalogStockName | null | undefined,
  language: AppLanguage,
): string {
  if (!stock) return "";
  const zh = (stock.nameZhTw ?? "").trim();
  const en = (stock.nameEn ?? "").trim();
  const name = (stock.name ?? "").trim();
  return language === "en" ? en || name || zh : zh || name || en;
}

export type StockNameState = "catalog" | "fallback" | "loading" | "error" | "missing";

export type StockNameResolution = { state: StockNameState; name: string | null };

/** Name carried by a scan ledger / evidence row, used only when the catalog has none. */
export type FallbackStockName = { name?: unknown; nameStatus?: unknown };

function verifiedFallbackName(fallback: FallbackStockName | undefined): string | null {
  const name = typeof fallback?.name === "string" ? fallback.name.trim() : "";
  return name && fallback?.nameStatus !== "unavailable" ? name : null;
}

export function resolveStockName(
  stockId: string,
  catalog: CatalogNames,
  language: AppLanguage,
  fallback?: FallbackStockName,
): StockNameResolution {
  const id = canonicalCatalogId(stockId);
  const catalogName = id ? catalogDisplayName(catalog.byId.get(id), language) : "";
  if (catalogName) return { state: "catalog", name: catalogName };
  const answered = id !== null && (catalog.byId.has(id) || catalog.missingIds.has(id));
  // Show loading rather than flashing a ledger name the catalog may replace.
  if (id && !answered && catalog.loading) return { state: "loading", name: null };
  const fallbackName = verifiedFallbackName(fallback);
  if (fallbackName) return { state: "fallback", name: fallbackName };
  if (id && !answered && catalog.failed) return { state: "error", name: null };
  return { state: "missing", name: null };
}

const UNRESOLVED_LABEL_KEYS: Record<"loading" | "error" | "missing", TranslationKey> = {
  loading: "research.tw.stockName.loading",
  error: "research.tw.stockName.catalogError",
  missing: "research.tw.nameUnavailable",
};

/** 「台積電 (2330)」, or a distinct loading / error / 「名稱不可用 (2330)」 label. */
export function stockNameLabel(
  stockId: string,
  resolution: StockNameResolution,
  t: Translate,
): string {
  if (resolution.name) return formatTwStockLabel(stockId, resolution.name, "ok");
  const key = UNRESOLVED_LABEL_KEYS[resolution.state as keyof typeof UNRESOLVED_LABEL_KEYS];
  return formatTwStockLabel(stockId, null, "unavailable", t(key));
}

export type ThemeLabels = {
  byKey: ReadonlyMap<string, ThemeLabel>;
  loading: boolean;
  failed: boolean;
};

export function themeLabelsFrom(
  themes: ThemeLabel[] | undefined,
  status: { loading: boolean; failed: boolean },
): ThemeLabels {
  const byKey = new Map<string, ThemeLabel>();
  for (const theme of themes ?? []) {
    const key = String(theme.key ?? "").trim().toLowerCase();
    if (key) byKey.set(key, theme);
  }
  return { byKey, loading: status.loading, failed: status.failed };
}

/**
 * Readable industry label. Unknown keys are shown as-is with a "custom" marker;
 * while definitions are loading or unavailable the key is shown unmarked.
 */
export function themeDisplayLabel(
  themeKey: string,
  themes: ThemeLabels,
  language: AppLanguage,
  t: Translate,
): string {
  const theme = themes.byKey.get(themeKey.trim().toLowerCase());
  if (theme) {
    const label =
      language === "en" ? (theme.labelEn ?? "").trim() || theme.label.trim() : theme.label.trim();
    if (label) return label;
  }
  if (themes.loading || themes.failed) return themeKey;
  return t("research.tw.sector.custom", { key: themeKey });
}

export function themeOptionLabel(
  themeKey: string,
  themes: ThemeLabels,
  language: AppLanguage,
  t: Translate,
  disabled: boolean,
): string {
  const label = themeDisplayLabel(themeKey, themes, language, t);
  return disabled ? `${label}${t("research.tw.sector.disabledSuffix")}` : label;
}

/** Matches backend `settings.quote_batch_ids_max` (default 100). */
export const CATALOG_NAMES_BATCH_SIZE = 100;

export async function fetchCatalogNamesBatched(
  ids: string[],
  fetchBatch: (batchIds: string[]) => Promise<CatalogStocksResponse> = fetchCatalogStocks,
): Promise<CatalogStocksResponse> {
  const stocks: Stock[] = [];
  const missingIds: string[] = [];
  for (let start = 0; start < ids.length; start += CATALOG_NAMES_BATCH_SIZE) {
    const page = await fetchBatch(ids.slice(start, start + CATALOG_NAMES_BATCH_SIZE));
    stocks.push(...page.stocks);
    missingIds.push(...page.missingIds);
  }
  return { stocks, missingIds };
}

export function useCatalogNames(ids: string[]) {
  const query = useQuery({
    queryKey: ["tw-research-catalog-names", ids.join(",")],
    queryFn: () => fetchCatalogNamesBatched(ids),
    enabled: ids.length > 0,
    staleTime: 10 * 60_000,
    retry: false,
    placeholderData: keepPreviousData,
  });
  const names = useMemo(
    () =>
      catalogNamesFrom(query.data, { loading: query.isFetching, failed: query.isError }),
    [query.data, query.isFetching, query.isError],
  );
  return { names, retry: () => void query.refetch() };
}

export function useThemeLabels() {
  const query = useQuery({
    queryKey: ["tw-research-theme-labels"],
    queryFn: fetchThemes,
    staleTime: 60 * 60_000,
    retry: false,
  });
  return useMemo(
    () => themeLabelsFrom(query.data, { loading: query.isPending, failed: query.isError }),
    [query.data, query.isPending, query.isError],
  );
}
