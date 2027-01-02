import type { Page } from "@playwright/test";

import {
  setE2eAuthenticatedUser,
  setE2eTwResearchFirstPass,
  type E2eTwResearchFirstPassFixture,
} from "./e2eApiMocks";
import { expect, test } from "./setup";

/**
 * #411 — after the analyst saves a candidate set, a hard reload must still show
 * the approved gate, so 「開始技術分析」 stays enabled and the 「請先…」 hint is gone.
 */

const USER_ID = "user-411";
const JOB_ID = "fpj_411";
const SNAPSHOT_ID = "fps_411";
const FROZEN_STOCK_IDS = ["TW:2303", "TW:2330", "TW:2454"];

function awaitingFixture(): E2eTwResearchFirstPassFixture {
  return {
    researchRun: {
      researchRunId: "rr_411",
      userId: USER_ID,
      phase: "awaiting_analyst_candidate_selection",
      status: "gated",
      firstPassJobId: JOB_ID,
      firstPassSnapshotId: SNAPSHOT_ID,
      gates: { candidateSelection: "awaiting_analyst" },
      scheduleEnabled: false,
    },
    jobs: [
      {
        jobId: JOB_ID,
        status: "completed",
        qualityStatus: "complete_attempted",
        activeSnapshotId: SNAPSHOT_ID,
        universeSize: FROZEN_STOCK_IDS.length,
      },
    ],
    progress: {
      jobId: JOB_ID,
      status: "completed",
      universeSize: FROZEN_STOCK_IDS.length,
      cursor: FROZEN_STOCK_IDS.length,
      processedCount: FROZEN_STOCK_IDS.length,
      pendingCount: 0,
      okCount: FROZEN_STOCK_IDS.length,
      activeSnapshotId: SNAPSHOT_ID,
    },
    candidateSet: null,
    phase2Execution: null,
    technicalResults: null,
    technicalScan: null,
    symbolsResult: {
      jobId: JOB_ID,
      total: FROZEN_STOCK_IDS.length,
      records: FROZEN_STOCK_IDS.map((stockId) => ({
        stockId,
        displayLabel: stockId.replace("TW:", ""),
        status: "ok",
        sectorThemeKeys: ["tw-semiconductor"],
      })),
    },
  };
}

async function openResearch(page: Page) {
  setE2eAuthenticatedUser(page, { id: USER_ID, username: USER_ID });
  setE2eTwResearchFirstPass(page, awaitingFixture());
  let saved = false;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      new URL(request.url()).pathname === "/api/tw-research/candidate-sets"
    ) {
      saved = true;
    }
  });
  await page.route("**/api/tw-research/candidate-sets/latest", (route) =>
    saved
      ? route.fallback()
      : route.fulfill({
          status: 404,
          contentType: "application/json",
          body: JSON.stringify({ detail: "candidate_set_not_found" }),
        }),
  );
  await page.addInitScript(() => {
    window.localStorage.setItem("stock-ticker-language", "zh-TW");
  });
  await page.goto("/research/tw");
  await expect(page.getByTestId("tw-research-page")).toBeVisible();
}

test.describe("TW research approved candidate gate survives reload (#411)", () => {
  test("start technical analysis from the checklist, then reload keeps the submitted selection", async ({
    page,
  }) => {
    await openResearch(page);

    await expect(page.getByTestId("tw-research-start-technical-from-candidates")).toHaveCount(0);

    for (const stockId of ["TW:2303", "TW:2330"]) {
      const row = page.getByTestId(`tw-research-pick-row-${stockId}`);
      await row.scrollIntoViewIfNeeded();
      await row.locator("label.cds--checkbox-label").click();
    }
    const start = page.getByTestId("tw-research-start-pick-technical");
    await expect(start).toBeEnabled({ timeout: 15_000 });
    const saveResponse = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname === "/api/tw-research/candidate-sets",
    );
    await start.click();
    expect((await saveResponse).ok()).toBe(true);
    await expect(page.getByTestId("tw-research-pick-readonly-note")).toBeVisible({
      timeout: 15_000,
    });

    await page.reload();
    await expect(page.getByTestId("tw-research-page")).toBeVisible();
    await expect(page.getByTestId("tw-research-pick-readonly-note")).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByTestId("tw-research-pick-chip-TW:2303")).toBeVisible();
    await expect(page.getByTestId("tw-research-pick-chip-TW:2330")).toBeVisible();
  });
});
