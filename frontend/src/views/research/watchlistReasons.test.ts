import { describe, expect, it } from "vitest";

import type { TranslationKey } from "../../app/i18n";
import { normalizeTwStockId, normalizeTwStockIds } from "./twStockIds";
import {
  WATCHLIST_SELECTED_WAITING,
  buildWatchlistReasonById,
  watchlistReasonCodes,
  watchlistReasonLabel,
} from "./TwResearchPage";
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

const FROZEN = ["TW:2303", "TW:2330", "TW:2454", "TW:3711"];

/** One label per watchlist row, the same way the page renders them. */
function rowLabels(reasons: Map<string, string>, t: (key: TranslationKey) => string) {
  return [...reasons.keys()].map((id) => [id, watchlistReasonLabel(reasons.get(id), t)] as const);
}

describe("stock id normalization (#408 boundary)", () => {
  it("maps bare numeric codes to TW: ids and leaves canonical ids alone", () => {
    expect(normalizeTwStockId("2303")).toBe("TW:2303");
    expect(normalizeTwStockId(" tw:2330 ")).toBe("TW:2330");
    expect(normalizeTwStockId("")).toBe("");
  });

  it("de-duplicates across formats and keeps first-seen order", () => {
    expect(normalizeTwStockIds(["2303", "TW:2303", "2330", "", "tw:2330"])).toEqual([
      "TW:2303",
      "TW:2330",
    ]);
  });
});

describe("buildWatchlistReasonById: selected stocks (#408)", () => {
  it("treats a bare typed id (2303) and the canonical frozen id (TW:2303) as the same stock", () => {
    const reasons = buildWatchlistReasonById({
      frozenStockIds: FROZEN,
      selectedStockIds: ["2303", "2330"],
    });

    expect(reasons.get("TW:2303")).toBe(WATCHLIST_SELECTED_WAITING);
    expect(reasons.get("TW:2330")).toBe(WATCHLIST_SELECTED_WAITING);
    expect(reasons.get("TW:2454")).toBe("first_pass_not_selected_for_technical");
    expect(reasons.get("TW:3711")).toBe("first_pass_not_selected_for_technical");
    // No duplicate row for the bare spelling.
    expect([...reasons.keys()].filter((id) => id.endsWith("2303"))).toEqual(["TW:2303"]);
  });

  it("canonical selected ids give the same result as bare ids", () => {
    const bare = buildWatchlistReasonById({ frozenStockIds: FROZEN, selectedStockIds: ["2303", "2330"] });
    const canonical = buildWatchlistReasonById({
      frozenStockIds: FROZEN,
      selectedStockIds: ["TW:2303", "TW:2330"],
    });
    expect([...canonical.entries()]).toEqual([...bare.entries()]);
  });

  it("selected stocks the displayed scan already analysed get no waiting status", () => {
    const reasons = buildWatchlistReasonById({
      frozenStockIds: FROZEN,
      selectedStockIds: ["2303", "2330"],
      analysedStockIds: ["TW:2330"],
    });

    expect(reasons.get("TW:2303")).toBe(WATCHLIST_SELECTED_WAITING);
    expect(reasons.has("TW:2330")).toBe(false);
  });

  it("a selected stock that is not in the frozen list still appears as waiting", () => {
    const reasons = buildWatchlistReasonById({ frozenStockIds: [], selectedStockIds: ["2303"] });
    expect(reasons.get("TW:2303")).toBe(WATCHLIST_SELECTED_WAITING);
  });

  it("keeps scan reasons for stocks that were analysed", () => {
    const reasons = buildWatchlistReasonById({
      frozenStockIds: FROZEN,
      monthlyFailWatchlistIds: ["TW:3711"],
      selectedStockIds: ["2330"],
      analysedStockIds: ["TW:3711"],
    });
    expect(watchlistReasonCodes(reasons.get("TW:3711"))).toContain("monthly_fail_watchlist");
    expect(reasons.get("TW:3711")).not.toContain(WATCHLIST_SELECTED_WAITING);
  });

  it("the count of waiting rows always equals the rows that show that status", () => {
    const reasons = buildWatchlistReasonById({
      frozenStockIds: FROZEN,
      selectedStockIds: ["2303", "TW:2330"],
      analysedStockIds: [],
    });
    const waitingRows = [...reasons.keys()].filter((id) =>
      watchlistReasonCodes(reasons.get(id)).includes(WATCHLIST_SELECTED_WAITING),
    );
    const notSelectedRows = [...reasons.keys()].filter((id) =>
      watchlistReasonCodes(reasons.get(id)).includes("first_pass_not_selected_for_technical"),
    );
    expect(waitingRows).toHaveLength(2);
    expect(notSelectedRows).toHaveLength(2);
    expect(waitingRows.length + notSelectedRows.length).toBe(reasons.size);
  });
});

describe("watchlist reason labels (#408)", () => {
  it("shows plain zh-TW labels and never a raw reason code in the reason column", () => {
    const reasons = buildWatchlistReasonById({
      frozenStockIds: FROZEN,
      selectedStockIds: ["2303"],
      monthlyFailWatchlistIds: ["TW:2454"],
      selectionReasons: { "TW:3711": "fundamental watch" },
    });
    const t = makeT("zh-TW");
    for (const [, label] of rowLabels(reasons, t)) {
      expect(label).not.toMatch(/[a-z]+_[a-z_]+/);
    }
    expect(Object.fromEntries(rowLabels(reasons, t))).toMatchObject({
      "TW:2303": "已選入，等待技術分析",
      "TW:2330": "未選入技術計算",
      "TW:2454": "月線未通過，保留在觀察清單、未選入技術計算",
      "TW:3711": "基本面值得觀察，尚未選入",
    });
  });

  it("shows plain English labels after a locale switch", () => {
    const reasons = buildWatchlistReasonById({ frozenStockIds: FROZEN, selectedStockIds: ["2303"] });
    const t = makeT("en");
    expect(watchlistReasonLabel(reasons.get("TW:2303"), t)).toBe(
      "Selected – waiting for technical analysis",
    );
    expect(watchlistReasonLabel(reasons.get("TW:2330"), t)).toBe(
      "Not selected for technical analysis",
    );
  });

  it("joins several reasons with the localized joiner and maps unknown codes to a generic label", () => {
    const t = makeT("zh-TW");
    expect(watchlistReasonLabel("monthly_fail_watchlist+daily_waiting_or_not_run", t)).toBe(
      "月線未通過，保留在觀察清單、日線待執行或未執行",
    );
    expect(watchlistReasonLabel("some_new_code", t)).toBe("其他原因（見技術細節）");
    expect(watchlistReasonLabel(undefined, t)).toBe("—");
  });
});
