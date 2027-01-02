import { readFile } from "node:fs/promises";

import type { Page } from "@playwright/test";

import {
  FIXTURE_JOB_ID,
  FIXTURE_SNAPSHOT_ID,
  fixtureLiveArtifact,
  fixtureSnapshotArtifact,
  fixtureSymbols,
  fixtureTicks,
  pipelineCompletedWithPartials,
  pipelineExecutorUnavailable,
  pipelineMidRunMixed,
} from "../../src/views/research/twResearchPipeline.testFixtures";
import {
  setE2eAuthenticatedUser,
  setE2eTwResearchFirstPass,
  type E2eTwResearchFirstPassFixture,
} from "./e2eApiMocks";
import { expect, test } from "./setup";

/**
 * #379-B — First-Pass Stage View inside Step 2 (mocked API).
 */

type Scenario = "unavailable" | "midRun" | "completed";

function scenarioFixture(
  scenario: Scenario,
  options: { activeSnapshotId?: string | null } = {},
): E2eTwResearchFirstPassFixture {
  const processed = scenario === "unavailable" ? 0 : scenario === "midRun" ? 13 : 73;
  const status =
    scenario === "unavailable" ? "pending" : scenario === "midRun" ? "running" : "completed";
  const activeSnapshotId = options.activeSnapshotId ?? null;
  const pipeline =
    scenario === "unavailable"
      ? pipelineExecutorUnavailable()
      : scenario === "midRun"
        ? pipelineMidRunMixed()
        : pipelineCompletedWithPartials();
  return {
    researchRun: {
      researchRunId: "rr_fixture_379b",
      userId: "pipeline-user",
      phase: "phase1_first_pass",
      status: scenario === "completed" ? "awaiting_analyst" : "running",
      firstPassJobId: FIXTURE_JOB_ID,
      createdAt: "2026-12-22T01:00:00Z",
      scheduleEnabled: false,
      firstPassDrain: { armed: false, available: false },
    },
    jobs: [
      {
        jobId: FIXTURE_JOB_ID,
        status,
        qualityStatus: scenario === "completed" ? "complete_attempted" : "incomplete",
        createdAt: "2026-12-22T01:00:00Z",
        updatedAt: "2026-12-22T03:15:00Z",
        activeSnapshotId,
        universeSize: 73,
        cursor: processed,
      },
    ],
    progress: {
      jobId: FIXTURE_JOB_ID,
      status,
      qualityStatus: scenario === "completed" ? "complete_attempted" : "incomplete",
      universeSize: 73,
      cursor: processed,
      processedCount: processed,
      pendingCount: 73 - processed,
      okCount: scenario === "midRun" ? 10 : scenario === "completed" ? 65 : 0,
      partialCount: scenario === "midRun" ? 2 : scenario === "completed" ? 5 : 0,
      failedCount: scenario === "midRun" ? 1 : scenario === "completed" ? 3 : 0,
      deferredCount: 0,
      activeSnapshotId,
      leaseActive: false,
      updatedAt: "2026-12-22T03:15:00Z",
    },
    batchResult: null,
    symbolsResult: fixtureSymbols(),
    filterSymbols: true,
    pipeline,
    ticks: fixtureTicks(),
    liveArtifacts: { "TW:2330": fixtureLiveArtifact(), "TW:2317": fixtureLiveArtifact("TW:2317") },
    snapshotArtifacts: { "TW:2330": fixtureSnapshotArtifact() },
  };
}

async function openResearch(
  page: Page,
  fixture: E2eTwResearchFirstPassFixture,
  options?: { language?: "zh-TW" | "en"; viewport?: { width: number; height: number } },
) {
  setE2eAuthenticatedUser(page, { id: "pipeline-user", username: "pipeline-user" });
  setE2eTwResearchFirstPass(page, fixture);
  if (options?.viewport) {
    await page.setViewportSize(options.viewport);
  }
  await page.addInitScript((lang) => {
    window.localStorage.setItem("stock-ticker-language", lang);
  }, options?.language ?? "zh-TW");
  await page.goto("/research/tw");
  await expect(page.locator("#main-content")).toBeVisible();
  await expect(page.getByTestId("tw-research-status-card")).toBeVisible();
  const panel = page.getByTestId("tw-research-pipeline");
  await expect(panel).toHaveCount(1);
  return panel;
}

/** Technical details sit inside Step 2's existing (closed) raw-data disclosure. */
async function openPipelineDetails(page: Page) {
  const panel = page.getByTestId("tw-research-pipeline");
  const parent = panel.locator('xpath=ancestor::details[@data-testid="tw-research-advanced-details"][1]');
  if ((await parent.getAttribute("open")) === null) {
    await parent.locator(":scope > summary").click();
  }
  const disclosure = panel.locator(':scope > [data-testid="tw-research-advanced-details"]');
  await expect(disclosure.locator(":scope > summary")).toBeVisible();
  await disclosure.locator(":scope > summary").click();
  await expect(disclosure).toHaveAttribute("open", "");
  const details = page.getByTestId("tw-research-pipeline-details");
  await expect(details).toBeVisible();
  return details;
}

/** Same measurement as the #406 baseline (default view, nothing opened). */
async function measureDefaultStep2(page: Page) {
  await page.waitForLoadState("networkidle");
  return page.getByTestId("tw-research-flow-stage-2").evaluate((root) => {
    const visible = (el: Element) => (el as HTMLElement).checkVisibility();
    const lines = (root as HTMLElement).innerText
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    return {
      sections: [root, ...Array.from(root.querySelectorAll("section"))].filter(visible).length,
      summaries: Array.from(root.querySelectorAll("summary")).filter(visible).length,
      lineCount: lines.length,
      text: lines.join("\n"),
    };
  });
}

/**
 * Default Step 2 for the mid-run fixture. #408 PR2 merged the two identical
 * advanced disclosures and collapsed manage actions, so the default text is
 * shorter than the #406 measurement (46 lines). Sections and summaries stay 4 / 3.
 */
const PR406_DEFAULT_STEP2 = { sections: 4, summaries: 3, lineCount: 40 };

test("default view: no stage view, no pipeline fetch, Step 2 unchanged vs #406", async ({ page }) => {
  const pipelineRequests: string[] = [];
  page.on("request", (request) => {
    if (/\/first-pass\/jobs\/[^/]+\/(pipeline|ticks)\b/.test(request.url())) {
      pipelineRequests.push(request.url());
    }
  });
  const panel = await openResearch(page, scenarioFixture("midRun"));

  const measured = await measureDefaultStep2(page);
  expect({
    sections: measured.sections,
    summaries: measured.summaries,
    lineCount: measured.lineCount,
  }).toEqual(PR406_DEFAULT_STEP2);
  expect(measured.text).not.toMatch(
    /收集流程|流程狀態|前置檢查|執行狀態|資料品質|權杖|技術細節|快照|snapshot|\btick|\blease|\bdrain/i,
  );
  await expect(panel).toBeHidden();
  await expect(page.getByTestId("tw-research-pipeline-stages")).toHaveCount(0);
  await expect(page.getByTestId("tw-research-pipeline-execution")).toHaveCount(0);
  expect(pipelineRequests).toEqual([]);

  await openPipelineDetails(page);
  await expect(page.getByTestId("tw-research-pipeline-stages").locator(":scope > li")).toHaveCount(5);
  await expect(page.getByTestId("tw-research-pipeline-execution")).toBeVisible();
  expect(pipelineRequests.some((url) => url.includes("/pipeline"))).toBe(true);
});

test("0/73 executor unavailable: blocked execution, waiting quality, five stages", async ({ page }) => {
  const panel = await openResearch(page, scenarioFixture("unavailable"));
  await openPipelineDetails(page);

  await expect(
    panel.locator(':scope > [data-testid="tw-research-advanced-details"] > summary'),
  ).toHaveText("技術細節（供驗證使用）");
  const execution = panel.getByTestId("tw-research-pipeline-execution");
  await expect(execution).toHaveAttribute("data-state", "blocked");
  await expect(execution).toContainText("自動收集無法使用");
  await expect(panel.getByTestId("tw-research-pipeline-quality")).toHaveAttribute(
    "data-state",
    "waiting",
  );
  await expect(panel.getByTestId("tw-research-pipeline-coverage")).toContainText("0/73");
  await expect(panel.getByTestId("tw-research-pipeline-completed-note")).toHaveCount(0);

  const stages = panel.getByTestId("tw-research-pipeline-stages").locator(":scope > li");
  await expect(stages).toHaveCount(5);
  const collection = panel.getByTestId("tw-research-pipeline-stage-stock_collection");
  await expect(collection).toHaveAttribute("data-state", "blocked");
  await expect(collection).toContainText("受阻");
  await expect(collection).toContainText("0/73");
  await expect(panel.locator(".cds--btn--primary")).toHaveCount(0);
});

test("mid-run mixed 13/73: per-stage states and source datasets drill-down", async ({ page }) => {
  const panel = await openResearch(page, scenarioFixture("midRun"));
  const details = await openPipelineDetails(page);

  await expect(panel.getByTestId("tw-research-pipeline-stage-preflight")).toHaveAttribute(
    "data-state",
    "success",
  );
  await expect(panel.getByTestId("tw-research-pipeline-stage-source_datasets")).toHaveAttribute(
    "data-state",
    "waiting",
  );
  const collection = panel.getByTestId("tw-research-pipeline-stage-stock_collection");
  await expect(collection).toHaveAttribute("data-state", "running");
  await expect(collection).toContainText("13/73");
  await expect(panel.getByTestId("tw-research-pipeline-stage-quality_gate")).toHaveAttribute(
    "data-state",
    "running",
  );
  await expect(panel.getByTestId("tw-research-pipeline-execution")).toContainText("收集中");
  await expect(panel.getByTestId("tw-research-pipeline-coverage")).toContainText("13/73");

  const datasets = details.getByTestId("tw-research-pipeline-datasets");
  await expect(datasets.getByTestId("tw-research-pipeline-dataset-institutional-TWSE")).toContainText(
    "2026-12-22",
  );
  await expect(datasets.getByTestId("tw-research-pipeline-dataset-margin-TPEx")).toContainText(
    "2026-12-19",
  );
  await expect(datasets.getByTestId("tw-research-pipeline-dataset-not-persisted")).toContainText(
    "未保存／未知",
  );
});

test("completed with partials: execution completed is not complete evidence", async ({ page }) => {
  const panel = await openResearch(page, scenarioFixture("completed"), { language: "en" });
  await openPipelineDetails(page);
  await expect(
    panel.locator(':scope > [data-testid="tw-research-advanced-details"] > summary'),
  ).toHaveText("Technical details (for verification)");

  const execution = panel.getByTestId("tw-research-pipeline-execution");
  await expect(execution).toHaveAttribute("data-state", "success");
  const quality = panel.getByTestId("tw-research-pipeline-quality");
  await expect(quality).toHaveAttribute("data-state", "partial");
  await expect(quality).toContainText("Partial");
  await expect(panel.getByTestId("tw-research-pipeline-coverage")).toContainText("73/73");
  await expect(panel.getByTestId("tw-research-pipeline-completed-note")).toBeVisible();
  await expect(panel.getByTestId("tw-research-pipeline-stage-quality_gate")).toHaveAttribute(
    "data-state",
    "partial",
  );
  await expect(panel.locator(".cds--btn--primary")).toHaveCount(0);
});

test("tick list: newest first, error outcome failed, token drain not scheduled", async ({ page }) => {
  await openResearch(page, scenarioFixture("midRun"));
  const details = await openPipelineDetails(page);

  const table = details.getByTestId("tw-research-pipeline-ticks");
  const rows = table.locator('[data-testid^="tw-research-pipeline-tick-"][data-state]');
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toHaveAttribute("data-testid", "tw-research-pipeline-tick-3");
  await expect(rows.nth(0)).toHaveAttribute("data-state", "failed");
  await expect(rows.nth(0)).toContainText("失敗");
  await expect(rows.nth(0)).toContainText("error:RuntimeError");
  await expect(rows.nth(1)).toHaveAttribute("data-testid", "tw-research-pipeline-tick-2");
  await expect(rows.nth(1)).toContainText("41 秒");
  await expect(rows.nth(2)).toHaveAttribute("data-testid", "tw-research-pipeline-tick-1");

  const triggers = table.getByTestId("tw-research-pipeline-tick-trigger");
  await expect(triggers.nth(0)).toHaveText("權杖授權的收集");
  await expect(triggers.nth(2)).toHaveText("使用者");
  for (let index = 0; index < 3; index += 1) {
    await expect(rows.nth(index)).not.toContainText("排程");
  }
});

test("artifact browser: filter, view live JSON, download with server filename", async ({ page }) => {
  await openResearch(page, scenarioFixture("midRun"));
  const details = await openPipelineDetails(page);

  await expect(details.getByTestId("tw-research-artifacts-source")).toHaveAttribute(
    "data-kind",
    "live",
  );
  await expect(details.getByTestId("tw-research-artifact-row-TW:6202")).toBeVisible();
  await details.getByTestId("tw-research-artifact-search").fill("2317");
  await details.getByTestId("tw-research-artifact-search-apply").click();
  await expect(details.getByTestId("tw-research-artifact-row-TW:2317")).toBeVisible();
  await expect(details.getByTestId("tw-research-artifact-row-TW:2330")).toHaveCount(0);
  await details.getByTestId("tw-research-artifact-search").fill("");
  await details.getByTestId("tw-research-artifact-search-apply").click();

  await details.getByTestId("tw-research-artifact-view-TW:2330").click();
  const viewer = details.getByTestId("tw-research-artifact-viewer");
  await expect(viewer.getByTestId("tw-research-artifact-label")).toHaveAttribute("data-kind", "live");
  await expect(viewer.getByTestId("tw-research-artifact-label")).toContainText("即時－可能變動");
  await expect(viewer.getByTestId("tw-research-artifact-updated")).toBeVisible();
  await expect(viewer.getByTestId("tw-research-artifact-sha")).toContainText(
    fixtureLiveArtifact().contentSha256 as string,
  );
  const json = viewer.getByTestId("tw-research-artifact-json");
  await expect(json).toHaveAttribute("readonly", "");
  expect(JSON.parse(await json.inputValue()).stockId).toBe("TW:2330");

  const downloadPromise = page.waitForEvent("download");
  await viewer.getByTestId("tw-research-artifact-viewer-download").click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe(`TW-2330-first-pass-${FIXTURE_JOB_ID}.json`);
  const body = JSON.parse(await readFile((await download.path()) as string, "utf8"));
  expect(body.mutability).toBe("live");
  expect(body.contentSha256).toBe(fixtureLiveArtifact().contentSha256);
});

test("artifact browser uses the immutable snapshot when the job has one", async ({ page }) => {
  await openResearch(
    page,
    scenarioFixture("completed", { activeSnapshotId: FIXTURE_SNAPSHOT_ID }),
  );
  const details = await openPipelineDetails(page);

  await expect(details.getByTestId("tw-research-artifacts-source")).toHaveAttribute(
    "data-kind",
    "snapshot",
  );
  await details.getByTestId("tw-research-artifact-view-TW:2330").click();
  const viewer = details.getByTestId("tw-research-artifact-viewer");
  await expect(viewer.getByTestId("tw-research-artifact-label")).toHaveAttribute(
    "data-kind",
    "snapshot",
  );
  await expect(viewer.getByTestId("tw-research-artifact-updated")).toHaveCount(0);

  const downloadPromise = page.waitForEvent("download");
  await details.getByTestId("tw-research-artifact-download-TW:2330").click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe(`TW-2330-first-pass-${FIXTURE_SNAPSHOT_ID}.json`);
});

test("open details refresh from job progress: not-ticking → partially complete, snapshot artifacts", async ({
  page,
}) => {
  const fixture = scenarioFixture("midRun");
  const notTicking = pipelineMidRunMixed();
  notTicking.executionStatus = { state: "executor_not_ticking", blocker: null };
  fixture.pipeline = notTicking;
  await openResearch(page, fixture);
  const details = await openPipelineDetails(page);
  const technical = page.getByTestId("tw-research-pipeline-technical");
  await expect(technical.getByTestId("tw-research-pipeline-execution")).toHaveAttribute(
    "data-state",
    "waiting",
  );
  await expect(details.getByTestId("tw-research-artifacts-source")).toHaveAttribute(
    "data-kind",
    "live",
  );

  // Drain finishes in the background; the jobs list (not polled) keeps no snapshot.
  const finished = pipelineCompletedWithPartials();
  finished.executionStatus = { state: "partially_complete", blocker: null };
  fixture.pipeline = finished;
  fixture.progress = {
    ...fixture.progress,
    status: "partial",
    processedCount: 73,
    cursor: 73,
    pendingCount: 0,
    okCount: 65,
    partialCount: 5,
    failedCount: 3,
    activeSnapshotId: FIXTURE_SNAPSHOT_ID,
    updatedAt: "2026-12-22T04:00:00Z",
  };
  expect(fixture.jobs[0].activeSnapshotId).toBeNull();

  const execution = technical.getByTestId("tw-research-pipeline-execution");
  await expect(execution).toContainText("執行已完成（部分結果）", { timeout: 15_000 });
  await expect(execution).toHaveAttribute("data-state", "partial");
  await expect(technical.getByTestId("tw-research-pipeline-completed-note")).toBeVisible();
  await expect(details.getByTestId("tw-research-artifacts-source")).toHaveAttribute(
    "data-kind",
    "snapshot",
  );
});

test("mobile viewport: stage tiles wrap inside the panel and add no page overflow", async ({
  page,
}) => {
  const panel = await openResearch(page, scenarioFixture("midRun"), {
    viewport: { width: 390, height: 844 },
  });
  const pageOverflow = () =>
    page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  const baselineOverflow = await pageOverflow();
  await expect(page.getByTestId("tw-research-pipeline-stages")).toHaveCount(0);

  await openPipelineDetails(page);
  const list = panel.getByTestId("tw-research-pipeline-stages");
  const listBox = (await list.boundingBox())!;
  const stages = list.locator(":scope > li");
  await expect(stages).toHaveCount(5);
  const boxes = [];
  for (let index = 0; index < 5; index += 1) {
    boxes.push((await stages.nth(index).boundingBox())!);
  }
  const rows = new Set(boxes.map((box) => Math.round(box.y)));
  expect(rows.size).toBeGreaterThan(1);
  for (const box of boxes) {
    expect(box.x).toBeGreaterThanOrEqual(listBox.x - 1);
    expect(box.x + box.width).toBeLessThanOrEqual(listBox.x + listBox.width + 1);
    expect(box.width).toBeGreaterThanOrEqual(Math.min(140, listBox.width) - 1);
  }
  await expect(panel.getByTestId("tw-research-pipeline-execution")).toBeVisible();
  await expect(panel.getByTestId("tw-research-pipeline-quality")).toBeVisible();

  await expect(page.getByTestId("tw-research-pipeline-ticks")).toBeVisible();
  await expect(page.getByTestId("tw-research-pipeline-datasets")).toBeVisible();
  await page.getByTestId("tw-research-artifact-view-TW:2330").click();
  await expect(page.getByTestId("tw-research-artifact-sha")).toBeVisible();
  expect(await pageOverflow()).toBeLessThanOrEqual(baselineOverflow);
});
