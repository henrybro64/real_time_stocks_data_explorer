import type { Page } from "@playwright/test";

import {
  setE2eAuthenticatedUser,
  setE2eTwResearchFirstPass,
  type E2eTwResearchFirstPassFixture,
} from "./e2eApiMocks";
import { expect, test } from "./setup";

/**
 * #408 — Step 3 approval needs no hidden Step 2 click; Step 4 shows selected
 * stocks as selected (not "not selected"), with plain status labels (zh-TW).
 */

const USER_ID = "user-408";
const JOB_ID = "fpj_408";
const RUN_ID = "rr_408";
const SNAPSHOT_ID = "fps_408";
const FROZEN_STOCK_IDS = ["TW:2303", "TW:2330", "TW:2454", "TW:3711"];

const LABEL_WAITING = "已選入，等待技術分析";
const LABEL_NOT_SELECTED = "未選入技術計算";

function awaitingFixture(): E2eTwResearchFirstPassFixture {
  return {
    researchRun: {
      researchRunId: RUN_ID,
      userId: USER_ID,
      phase: "awaiting_analyst_candidate_selection",
      status: "gated",
      firstPassJobId: JOB_ID,
      firstPassSnapshotId: SNAPSHOT_ID,
      gates: { candidateSelection: "pending" },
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

async function pickStocks(page: Page, stockIds: string[]) {
  for (const stockId of stockIds) {
    const row = page.getByTestId(`tw-research-pick-row-${stockId}`);
    await row.scrollIntoViewIfNeeded();
    await row.locator("label.cds--checkbox-label").click();
  }
}

async function openResearch(page: Page, fixture: E2eTwResearchFirstPassFixture) {
  setE2eAuthenticatedUser(page, { id: USER_ID, username: USER_ID });
  setE2eTwResearchFirstPass(page, fixture);
  // The first-pass snapshot holds the full universe, so Step 4 has rows to show.
  await page.route(`**/api/tw-research/first-pass/snapshots/${SNAPSHOT_ID}`, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        snapshotId: SNAPSHOT_ID,
        contentDigest: "e2e-digest",
        stockIds: FROZEN_STOCK_IDS,
        payload: { records: [], tradingDay: "2024-06-27" },
      }),
    }),
  );
  await page.addInitScript(() => {
    window.localStorage.setItem("stock-ticker-language", "zh-TW");
  });
  await page.goto("/research/tw");
  await expect(page.getByTestId("tw-research-page")).toBeVisible();
}

/** Until the analyst saves, the latest candidate set does not exist (no pre-filled digest). */
async function hideCandidateSetUntilSaved(page: Page) {
  let saved = false;
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/tw-research/candidate-sets") {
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
}

test.describe("TW research Step 3 approval and Step 4 selected status (#408)", () => {
  test("completed first pass: start is enabled with no Step 2 click", async ({ page }) => {
    await hideCandidateSetUntilSaved(page);
    let manifestRequests = 0;
    await page.route(`**/api/tw-research/first-pass/snapshots/${SNAPSHOT_ID}/manifest`, (route) => {
      manifestRequests += 1;
      return route.fallback();
    });
    await openResearch(page, awaitingFixture());

    const start = page.getByTestId("tw-research-start-pick-technical");
    await expect(start).toBeDisabled();
    await expect(page.getByTestId("tw-research-approve-reason")).toHaveText(
      "請先勾選至少一檔股票，再開始技術分析。",
    );
    await page.getByTestId("tw-research-go-to-selection").click();
    await expect(page.getByTestId("tw-research-flow-stage-3")).toBeInViewport();

    await pickStocks(page, ["TW:2303", "TW:2330"]);

    await expect(start).toBeEnabled({ timeout: 15_000 });
    await expect(start).toHaveText("開始技術分析（2 檔）");
    await expect(page.getByTestId("tw-research-approve-reason")).toHaveCount(0);
    expect(manifestRequests).toBeGreaterThan(0);
  });

  test("manifest load failure: approve stays disabled with a visible reason, and retry recovers", async ({
    page,
  }) => {
    await hideCandidateSetUntilSaved(page);
    let failures = 1;
    await page.route(`**/api/tw-research/first-pass/snapshots/${SNAPSHOT_ID}/manifest`, (route) => {
      if (failures > 0) {
        failures -= 1;
        return route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({ detail: "manifest_unavailable" }),
        });
      }
      return route.fallback();
    });
    await openResearch(page, awaitingFixture());

    await pickStocks(page, ["TW:2303"]);

    await expect(page.getByTestId("tw-research-start-pick-technical")).toBeDisabled();
    await expect(page.getByTestId("tw-research-approve-reason")).toHaveText(
      "無法讀取第一輪資料摘要，請重試。",
    );
    await page.getByTestId("tw-research-approve-retry").click();
    await expect(page.getByTestId("tw-research-start-pick-technical")).toBeEnabled({
      timeout: 15_000,
    });
  });

  test("starting technical analysis from the checklist saves the selected stocks", async ({
    page,
  }) => {
    await hideCandidateSetUntilSaved(page);
    await openResearch(page, awaitingFixture());

    await pickStocks(page, ["TW:2303", "TW:2330"]);
    await expect(page.getByTestId("tw-research-start-pick-technical")).toBeEnabled({
      timeout: 15_000,
    });
    await page.getByTestId("tw-research-start-pick-technical").click();
    await expect(page.getByTestId("tw-research-pick-readonly-note")).toBeVisible({
      timeout: 15_000,
    });
  });

  test("pinned scan with a newer approved selection: new picks show as waiting, not not-selected", async ({
    page,
  }) => {
    // The displayed scan analysed an older selection (TW:3711 only). The analyst
    // then approved 2303 and 2330 (version 2) and those have not been analysed yet.
    const fixture = awaitingFixture();
    fixture.researchRun = {
      ...fixture.researchRun!,
      phase: "complete_evidence_ready",
      status: "evidence_ready",
      technicalScanId: "scan_408",
      gates: { candidateSelection: "approved" },
    };
    fixture.phase2Execution = { state: "completed", technicalScanId: "scan_408" };
    fixture.candidateSet = {
      candidateSetId: "cs_408_v2",
      version: 2,
      firstPassSnapshotId: SNAPSHOT_ID,
      firstPassDigest: "e2e-digest",
      stockIds: ["TW:2303", "TW:2330"],
      origin: "manual",
    };
    fixture.technicalScan = {
      scanId: "scan_408",
      tradingDay: "2024-06-28",
      status: "verified_ready",
      cursor: 1,
      universeSize: 1,
      processedCount: 1,
      remainingCount: 0,
      ledger: [],
      stockIds: ["TW:3711"],
      candidateProvenance: {
        candidateSetId: "cs_408_v1",
        candidateSetVersion: 1,
        firstPassSnapshotId: SNAPSHOT_ID,
        firstPassDigest: "e2e-digest",
        approvedStockIds: ["TW:3711"],
      },
    };
    await openResearch(page, fixture);

    await expectSelectedStatusInStep4(page, {
      waiting: ["TW:2303", "TW:2330"],
      notSelected: ["TW:2454", "TW:3711"],
    });
  });
});

async function expectSelectedStatusInStep4(
  page: Page,
  expected: { waiting: string[]; notSelected: string[] },
) {
  for (const id of expected.waiting) {
    await expect(page.getByTestId(`tw-research-watchlist-reason-${id}`)).toHaveText(LABEL_WAITING);
  }
  for (const id of expected.notSelected) {
    await expect(page.getByTestId(`tw-research-watchlist-reason-${id}`)).toHaveText(
      LABEL_NOT_SELECTED,
    );
  }

  // The summary counts and the rows come from the same reason codes.
  const reasonCells = page.locator('[data-testid^="tw-research-watchlist-reason-"]');
  const labels = await reasonCells.allTextContents();
  expect(labels.filter((text) => text === LABEL_WAITING)).toHaveLength(expected.waiting.length);
  expect(labels.filter((text) => text === LABEL_NOT_SELECTED)).toHaveLength(
    expected.notSelected.length,
  );
  expect(labels.length).toBe(expected.waiting.length + expected.notSelected.length);
  for (const text of labels) {
    expect(text).not.toMatch(/[a-z]+_[a-z_]+/);
  }

  await expect(page.getByTestId("tw-research-watchlist-counts")).toContainText(
    `已選入，等待技術分析 ${expected.waiting.length}`,
  );
  await expect(page.getByTestId("tw-research-watchlist-counts")).toContainText(
    `未選入技術計算 ${expected.notSelected.length}`,
  );
}
