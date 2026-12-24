import { describe, expect, it, vi } from "vitest";

import type { TranslationKey } from "../../app/i18n";
import {
  CATALOG_NAMES_BATCH_SIZE,
  canonicalCatalogId,
  catalogDisplayName,
  catalogLookupIds,
  catalogNamesFrom,
  fetchCatalogNamesBatched,
  resolveStockName,
  stockNameLabel,
  themeDisplayLabel,
  themeLabelsFrom,
  themeOptionLabel,
} from "./membershipDisplay";
import { twResearchMessages } from "./twResearchI18n";

function makeT(language: "en" | "zh-TW") {
  const messages = twResearchMessages(language) as Record<string, string>;
  return (key: TranslationKey, params?: Record<string, string | number>) => {
    let text = messages[key] ?? key;
    for (const [name, value] of Object.entries(params ?? {})) {
      text = text.replaceAll(`{${name}}`, String(value));
    }
    return text;
  };
}

const zhT = makeT("zh-TW");
const enT = makeT("en");

const ASE = {
  id: "TW:3711",
  name: "日月光投控",
  nameZhTw: "日月光投控",
  nameEn: "ASE Technology Holding",
};

const ready = catalogNamesFrom(
  { stocks: [ASE as never], missingIds: ["TW:9999"] },
  { loading: false, failed: false },
);

describe("catalog ids", () => {
  it("normalizes, de-duplicates and sorts ids, dropping shapes the API would reject", () => {
    expect(canonicalCatalogId(" tw:3711 ")).toBe("TW:3711");
    expect(canonicalCatalogId("3711")).toBeNull();
    expect(
      catalogLookupIds([
        ["TW:6239", "tw:3711", "", "bad id"],
        ["TW:3711", null, undefined, "US:brk-b"],
      ]),
    ).toEqual(["TW:3711", "TW:6239", "US:BRK-B"]);
  });
});

describe("stock names", () => {
  it("prefers the locale's catalog name and never invents one", () => {
    expect(catalogDisplayName(ASE as never, "zh-TW")).toBe("日月光投控");
    expect(catalogDisplayName(ASE as never, "en")).toBe("ASE Technology Holding");
    expect(catalogDisplayName({ id: "TW:1", name: "", nameEn: "", nameZhTw: "" } as never, "en")).toBe("");
    expect(catalogDisplayName(undefined, "zh-TW")).toBe("");
  });

  it("uses the catalog name over a stale ledger name", () => {
    const resolved = resolveStockName("TW:3711", ready, "zh-TW", { name: "舊名稱", nameStatus: "ok" });
    expect(resolved).toEqual({ state: "catalog", name: "日月光投控" });
    expect(stockNameLabel("TW:3711", resolved, zhT)).toBe("日月光投控 (3711)");
  });

  it("falls back to a verified ledger name only when the catalog has none", () => {
    expect(resolveStockName("TW:9999", ready, "zh-TW", { name: "某公司", nameStatus: "ok" })).toEqual({
      state: "fallback",
      name: "某公司",
    });
    expect(
      resolveStockName("TW:9999", ready, "zh-TW", { name: "某公司", nameStatus: "unavailable" }).state,
    ).toBe("missing");
  });

  it("keeps loading, catalog error and genuinely missing distinguishable", () => {
    const loading = catalogNamesFrom(undefined, { loading: true, failed: false });
    const failed = catalogNamesFrom(undefined, { loading: false, failed: true });

    const labels = [
      stockNameLabel("TW:3711", resolveStockName("TW:3711", loading, "zh-TW"), zhT),
      stockNameLabel("TW:3711", resolveStockName("TW:3711", failed, "zh-TW"), zhT),
      stockNameLabel("TW:9999", resolveStockName("TW:9999", ready, "zh-TW"), zhT),
    ];
    expect(labels).toEqual(["名稱載入中… (3711)", "名稱暫時無法載入 (3711)", "名稱不可用 (9999)"]);
    expect(new Set(labels).size).toBe(3);
    expect(stockNameLabel("TW:9999", resolveStockName("TW:9999", ready, "en"), enT)).toBe(
      "Name unavailable (9999)",
    );
  });

  it("does not flash a ledger name while the catalog is still loading", () => {
    const loading = catalogNamesFrom(undefined, { loading: true, failed: false });
    expect(resolveStockName("TW:3711", loading, "zh-TW", { name: "舊名稱" }).state).toBe("loading");
  });

  it("keeps known names while a refetch for a newly added id is in flight", () => {
    const refetching = catalogNamesFrom(
      { stocks: [ASE as never], missingIds: ["TW:9999"] },
      { loading: true, failed: false },
    );
    expect(resolveStockName("TW:3711", refetching, "zh-TW").state).toBe("catalog");
    expect(resolveStockName("TW:9999", refetching, "zh-TW").state).toBe("missing");
    expect(resolveStockName("TW:6239", refetching, "zh-TW").state).toBe("loading");
  });

  it("treats ids the catalog cannot look up as missing, not loading", () => {
    const loading = catalogNamesFrom(undefined, { loading: true, failed: false });
    expect(resolveStockName("3711", loading, "zh-TW").state).toBe("missing");
  });
});

describe("industry labels", () => {
  const themes = themeLabelsFrom(
    [
      { key: "tw-packaging-testing", label: "封測", labelEn: "Packaging & Testing" },
      { key: "gpu", label: "GPU" },
    ],
    { loading: false, failed: false },
  );

  it("shows theme definition labels per locale and keeps the key for saving", () => {
    expect(themeDisplayLabel("tw-packaging-testing", themes, "zh-TW", zhT)).toBe("封測");
    expect(themeDisplayLabel("tw-packaging-testing", themes, "en", enT)).toBe("Packaging & Testing");
    expect(themeDisplayLabel("gpu", themes, "zh-TW", zhT)).toBe("GPU");
  });

  it("localizes the disabled suffix", () => {
    expect(themeOptionLabel("tw-packaging-testing", themes, "zh-TW", zhT, true)).toBe("封測（已停用）");
    expect(themeOptionLabel("tw-packaging-testing", themes, "en", enT, true)).toBe(
      "Packaging & Testing (disabled)",
    );
    expect(themeOptionLabel("tw-packaging-testing", themes, "en", enT, false)).toBe("Packaging & Testing");
  });

  it("marks unknown keys as custom instead of inventing a label", () => {
    expect(themeDisplayLabel("my-watch-sector", themes, "zh-TW", zhT)).toBe("my-watch-sector（自訂）");
    expect(themeOptionLabel("my-watch-sector", themes, "en", enT, true)).toBe(
      "my-watch-sector (custom) (disabled)",
    );
  });

  it("shows the plain key while definitions are loading or unavailable", () => {
    const failed = themeLabelsFrom(undefined, { loading: false, failed: true });
    const loading = themeLabelsFrom(undefined, { loading: true, failed: false });
    expect(themeDisplayLabel("tw-packaging-testing", failed, "zh-TW", zhT)).toBe("tw-packaging-testing");
    expect(themeDisplayLabel("tw-packaging-testing", loading, "zh-TW", zhT)).toBe("tw-packaging-testing");
  });
});

describe("fetchCatalogNamesBatched", () => {
  it("splits >100 ids into batches of at most 100 and merges stocks and missingIds", async () => {
    const ids = Array.from({ length: 205 }, (_, i) => `TW:${String(1000 + i)}`);
    const fetchBatch = vi.fn(async (batchIds: string[]) => ({
      stocks: batchIds
        .filter((id) => !id.endsWith("9"))
        .map((id) => ({
          id,
          symbol: id.slice(3),
          name: `Stock ${id}`,
          market: "TW" as const,
          currency: "TWD",
          exchange: "TWSE",
          nameZhTw: `公司${id.slice(3)}`,
          nameEn: `Company ${id.slice(3)}`,
        })),
      missingIds: batchIds.filter((id) => id.endsWith("9")),
    }));

    const result = await fetchCatalogNamesBatched(ids, fetchBatch);

    expect(CATALOG_NAMES_BATCH_SIZE).toBe(100);
    expect(fetchBatch).toHaveBeenCalledTimes(3);
    expect(fetchBatch.mock.calls.map(([batch]) => batch.length)).toEqual([100, 100, 5]);
    expect(result.stocks.length + result.missingIds.length).toBe(205);
    expect(result.missingIds).toContain("TW:1009");
    expect(result.missingIds).toContain("TW:1199");
    expect(result.stocks.find((s) => s.id === "TW:1204")?.nameZhTw).toBe("公司1204");
  });
});
