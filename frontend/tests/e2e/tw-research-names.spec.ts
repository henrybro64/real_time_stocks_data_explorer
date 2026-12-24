import type { Page, Request } from "@playwright/test";

import {
  setE2eAuthenticatedUser,
  setE2eResearchDisplayData,
  setE2eTwResearchFirstPass,
  type E2eTwResearchFirstPassFixture,
} from "./e2eApiMocks";
import { expect, test } from "./setup";

/**
 * #384 — stock names from the catalog and readable industry labels (mocked API).
 * Production symptom: 「名稱不可用」 in Step 1 / Step 4 and `tw-packaging-testing` in the selector.
 */

const MEMBERSHIP = {
  userId: "names-user",
  version: 3,
  themeKeys: [],
  disabledThemeKeys: ["tw-petrochemical"],
  sectorAdditions: {},
  sectorRemovals: {},
  resolvedStockIds: ["TW:3711", "TW:6239", "TW:3374", "TW:2454"],
  sectorMembership: {
    "tw-packaging-testing": ["TW:3711", "TW:6239", "TW:3374"],
    "tw-petrochemical": ["TW:1301"],
    "my-watch-sector": ["TW:2454"],
  },
  updatedAt: "2026-12-24T08:00:00+00:00",
  durable: true,
};

/** Results stage with a technical scan whose ledger is partial, stale and partly unrelated. */
function resultsFixture(): E2eTwResearchFirstPassFixture {
  return {
    researchRun: {
      researchRunId: "rr_names",
      userId: "names-user",
      phase: "complete_evidence_ready",
      status: "evidence_ready",
      technicalScanId: "scan_names",
      gates: { candidateSelection: "approved" },
    },
    phase2Execution: { state: "completed", technicalScanId: "scan_names" },
    jobs: [
      {
        jobId: "fpj_names",
        status: "completed",
        qualityStatus: "complete_attempted",
        activeSnapshotId: "fps_names",
      },
    ],
    progress: null,
    candidateSet: {
      candidateSetId: "cs_names",
      version: 2,
      firstPassSnapshotId: "fps_names",
      firstPassDigest: "a".repeat(64),
      stockIds: ["TW:2330", "TW:3711"],
    },
    technicalScan: {
      scanId: "scan_names",
      tradingDay: "2026-12-23",
      status: "verified_ready",
      stageOrder: "monthly_first",
      cursor: 4,
      universeSize: 4,
      processedCount: 4,
      remainingCount: 0,
      stockIds: ["TW:2330", "TW:3711", "TW:1301", "TW:8888"],
      monthlyFailWatchlistIds: ["TW:1301"],
      ledger: [
        { stock_id: "TW:2330", stage: "A", theme_keys: ["tw-ic-design"] },
        {
          stock_id: "TW:3711",
          stock_name: "舊名稱",
          name_status: "ok",
          stage: "A",
          theme_keys: ["tw-packaging-testing"],
        },
        { stock_id: "TW:1301", name_status: "unavailable", stage: "B", theme_keys: ["tw-petrochemical"] },
        // Not in the catalog and not in membership: the ledger name is the only source.
        { stock_id: "TW:8888", stock_name: "舊公司", name_status: "ok", stage: "B", theme_keys: [] },
      ],
    },
    technicalResults: {
      technicalScanId: "scan_names",
      scanStatus: "verified_ready",
      candidates: [
        { stockId: "TW:2330", overallStageResult: "pass" },
        { stockId: "TW:3711", name: "舊名稱", overallStageResult: "fail" },
      ],
    },
  };
}

function scopeOnlyFixture(): E2eTwResearchFirstPassFixture {
  return { researchRun: null, jobs: [], progress: null, candidateSet: null, technicalScan: null };
}

/** Requests that would collect data, run analysis or fetch market data. */
function isCollectionOrMarketRequest(request: Request) {
  const { pathname } = new URL(request.url());
  if (pathname.startsWith("/api/quotes") || /\/history$/.test(pathname)) return true;
  if (!pathname.startsWith("/api/tw-research")) return false;
  return request.method() !== "GET";
}

async function openResearch(
  page: Page,
  fixture: E2eTwResearchFirstPassFixture,
  options: { language?: "zh-TW" | "en" } = {},
) {
  setE2eAuthenticatedUser(page, { id: "names-user", username: "names-user" });
  setE2eTwResearchFirstPass(page, fixture);
  setE2eResearchDisplayData(page, { membership: structuredClone(MEMBERSHIP) });
  await page.addInitScript((lang) => {
    window.localStorage.setItem("stock-ticker-language", lang);
  }, options.language ?? "zh-TW");
  await page.goto("/research/tw");
  await expect(page.getByTestId("tw-research-sector-members")).toBeVisible();
}

const member = (page: Page, stockId: string) =>
  page.getByTestId(`tw-research-sector-member-${stockId}`);

async function sectorOptionTexts(page: Page) {
  return page
    .locator("#tw-research-sector-select option")
    .evaluateAll((options) => options.map((option) => option.textContent));
}

test("Step 1 and Step 4 names come from the catalog; ledger names are only a fallback; nothing is collected", async ({
  page,
}) => {
  const sideEffects: string[] = [];
  const catalogUrls: string[] = [];
  page.on("request", (request) => {
    if (isCollectionOrMarketRequest(request)) sideEffects.push(`${request.method()} ${request.url()}`);
    if (request.url().includes("/api/catalog/stocks")) catalogUrls.push(request.url());
  });
  await openResearch(page, resultsFixture());

  // Step 1: catalog names, genuinely missing stays 「名稱不可用」, readable industry labels.
  await expect(member(page, "TW:3711")).toHaveText("日月光投控 (3711)");
  await expect(member(page, "TW:6239")).toHaveText("力成 (6239)");
  await expect(member(page, "TW:3374")).toHaveText("名稱不可用 (3374)");
  await expect(page.locator("#tw-research-sector-select")).toHaveValue("tw-packaging-testing");
  expect(await sectorOptionTexts(page)).toEqual([
    "封測",
    "塑化（已停用）",
    "my-watch-sector（自訂）",
  ]);

  // Step 4 results table: catalog name wins over the stale row name.
  const results = page.getByTestId("tw-research-technical-results-table");
  await expect(results.locator('[data-stock-id="TW:2330"]')).toContainText("台積電 (2330)");
  await expect(results.locator('[data-stock-id="TW:3711"]')).toContainText("日月光投控 (3711)");
  await expect(results).not.toContainText("舊名稱");
  // Step 4 watchlist: the ledger marked the name unavailable; the catalog knows it.
  await expect(page.getByTestId("tw-research-watchlist-row-TW:1301")).toContainText("台塑 (1301)");

  // Scan ledger (technical details): stale ledger name overridden, unrelated row falls back.
  const stage4 = page.getByTestId("tw-research-flow-stage-4");
  await stage4.locator(":scope > details > summary").first().click();
  await expect(page.getByTestId("tw-research-ledger-name-TW:3711")).toHaveText("日月光投控 (3711)");
  await expect(page.getByTestId("tw-research-ledger-name-TW:8888")).toHaveText("舊公司 (8888)");
  await expect(page.getByTestId("tw-research-ledger-name-TW:1301")).toHaveText("台塑 (1301)");
  const ledgerRow3711 = page.getByTestId("tw-research-ledger-name-TW:3711").locator("xpath=..");
  await expect(ledgerRow3711).toContainText("封測");
  await expect(ledgerRow3711).not.toContainText("tw-packaging-testing");

  await page.waitForLoadState("networkidle");
  expect(sideEffects).toEqual([]);
  expect(catalogUrls.length).toBeGreaterThan(0);
  for (const url of catalogUrls) {
    const ids = new URL(url).searchParams.get("ids")?.split(",") ?? [];
    expect(ids.length).toBeLessThanOrEqual(100);
    expect(ids.every((id) => /^TW:\d{4,6}$/.test(id))).toBe(true);
  }
});

test("English labels and names", async ({ page }) => {
  await openResearch(page, scopeOnlyFixture(), { language: "en" });

  await expect(member(page, "TW:3711")).toHaveText("ASE Technology Holding (3711)");
  await expect(member(page, "TW:3374")).toHaveText("Name unavailable (3374)");
  expect(await sectorOptionTexts(page)).toEqual([
    "Packaging & Testing",
    "Plastics & Petrochemicals (disabled)",
    "my-watch-sector (custom)",
  ]);
});

test("catalog outage is shown as such and recovers; missing names stay 「名稱不可用」", async ({
  page,
}) => {
  setE2eResearchDisplayData(page, { catalogDown: true });
  await openResearch(page, scopeOnlyFixture());

  await expect(member(page, "TW:3711")).toHaveText("名稱暫時無法載入 (3711)");
  const notice = page.getByTestId("tw-research-stock-names-error-step1");
  await expect(notice).toContainText("暫時無法從股票清單載入名稱");

  setE2eResearchDisplayData(page, { catalogDown: false });
  await notice.getByRole("button", { name: "重試" }).click();
  await expect(member(page, "TW:3711")).toHaveText("日月光投控 (3711)");
  await expect(member(page, "TW:3374")).toHaveText("名稱不可用 (3374)");
  await expect(notice).toHaveCount(0);
});

test("membership add, remove and disable survive save and reload with names and labels", async ({
  page,
}) => {
  await openResearch(page, scopeOnlyFixture());
  await expect(member(page, "TW:6239")).toHaveText("力成 (6239)");

  await page.locator("#tw-research-sector-add-stock").fill("TW:2330");
  await page.getByRole("button", { name: "新增股票代號到產業" }).click();
  await member(page, "TW:6239").locator("xpath=..").getByRole("button", { name: "從產業移除" }).click();
  await page.getByRole("button", { name: "停用產業" }).click();
  await expect(page.locator("#tw-research-sector-select option").first()).toHaveText("封測（已停用）");

  await page.getByTestId("tw-research-save-membership").click();
  await expect(member(page, "TW:2330")).toHaveText("台積電 (2330)");
  await expect(member(page, "TW:6239")).toHaveCount(0);

  await page.reload();
  await expect(member(page, "TW:2330")).toHaveText("台積電 (2330)");
  await expect(member(page, "TW:3711")).toHaveText("日月光投控 (3711)");
  await expect(member(page, "TW:6239")).toHaveCount(0);
  await expect(page.locator("#tw-research-sector-select")).toHaveValue("tw-packaging-testing");
  expect(await sectorOptionTexts(page)).toEqual([
    "封測（已停用）",
    "塑化（已停用）",
    "my-watch-sector（自訂）",
  ]);
});
