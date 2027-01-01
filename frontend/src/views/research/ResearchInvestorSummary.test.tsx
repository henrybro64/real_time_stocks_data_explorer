import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { LanguageProvider } from "../../app/i18n";
import {
  ResearchInvestorSummary,
  type BatchResultView,
} from "./ResearchInvestorSummary";

const NOW = Date.parse("2026-11-13T04:00:00Z");
const freshTick = new Date(NOW - 4 * 60 * 1000).toISOString(); // 11:56 Taipei
const unfinished = {
  status: "running",
  universeSize: 73,
  processedCount: 20,
  pendingCount: 53,
  okCount: 20,
  partialCount: 0,
  failedCount: 0,
  cursor: 20,
};

type Props = Parameters<typeof ResearchInvestorSummary>[0];

async function renderSummary(props: Props, language: "zh-TW" | "en" = "zh-TW") {
  window.localStorage.setItem("stock-ticker-language", language);
  const view = render(
    <LanguageProvider>
      <ResearchInvestorSummary now={NOW} {...props} />
    </LanguageProvider>,
  );
  // LanguageProvider applies the stored language in an effect.
  await waitFor(() => {
    const status = screen.queryByTestId("tw-research-plain-status");
    expect(status).toBeInTheDocument();
  });
  return view;
}

afterEach(() => {
  window.localStorage.clear();
});

const text = (id: string) => screen.getByTestId(id).textContent ?? "";

describe("ResearchInvestorSummary", () => {
  it("shows not-started copy for 0/73 pending-style progress", async () => {
    await renderSummary({
      progress: {
        status: "pending",
        universeSize: 73,
        processedCount: 0,
        pendingCount: 73,
        okCount: 0,
        partialCount: 0,
        failedCount: 0,
        cursor: 0,
      },
      displayedJobId: "fpj_demo",
      drain: { armed: false, available: false },
    });
    expect(screen.getByTestId("tw-research-investor-summary")).toBeInTheDocument();
    expect(text("tw-research-plain-status")).toMatch(/尚未開始/);
    expect(text("tw-research-investor-counts")).toMatch(/73/);
    expect(text("tw-research-next-action")).toMatch(/尚未啟用/);
    expect(text("tw-research-next-action")).not.toMatch(/請再按/);
  });

  it("does not promise wait-for-auto when the drain is only armed", async () => {
    await renderSummary({
      progress: {
        status: "pending",
        universeSize: 73,
        processedCount: 0,
        pendingCount: 73,
        cursor: 0,
      },
      drain: { armed: true, available: true },
      scheduleEnabled: true,
    });
    expect(text("tw-research-next-action")).toMatch(/尚未確認自動收集是否會開始/);
    expect(text("tw-research-next-action")).not.toMatch(/等待自動收集/);
  });

  it("promises wait-for-auto only when scheduling is explicitly verified", async () => {
    await renderSummary({
      progress: {
        status: "pending",
        universeSize: 73,
        processedCount: 0,
        pendingCount: 73,
        cursor: 0,
      },
      drain: { armed: true, available: true },
      schedulingReadiness: "verified",
    });
    expect(text("tw-research-next-action")).toMatch(/等待自動收集/);
  });

  it("collecting_now (20/73): in-progress copy and the only safe-to-reload line", async () => {
    await renderSummary({
      progress: { ...unfinished, leaseActive: true },
      drain: { armed: false, available: false },
    });
    expect(screen.getByTestId("tw-research-plain-status")).toHaveAttribute(
      "data-bucket",
      "collecting_now",
    );
    expect(text("tw-research-plain-status")).toBe("正在收集資料（本批進行中）");
    expect(text("tw-research-investor-counts")).toMatch(/已處理 20/);
    expect(text("tw-research-next-action")).toMatch(/重新整理頁面不會中斷進度/);
  });

  it("collecting_now English copy", async () => {
    await renderSummary(
      { progress: { ...unfinished, leaseActive: true } },
      "en",
    );
    expect(text("tw-research-plain-status")).toBe(
      "Collecting data (this batch in progress)",
    );
    expect(text("tw-research-next-action")).toMatch(/Reloading this page is safe/);
  });

  it("paused_manual: running + cursor>0 + no lease + drain off is never 'collecting'", async () => {
    await renderSummary({
      progress: { ...unfinished, leaseActive: false },
      drain: { armed: false, available: false },
    });
    expect(text("tw-research-plain-status")).toBe(
      "進度已保存。自動收集目前暫停，尚有 53 檔待處理。",
    );
    expect(text("tw-research-plain-status")).not.toMatch(/正在收集/);
    expect(text("tw-research-next-action")).toMatch(/自動收集目前暫停/);
    expect(text("tw-research-next-action")).not.toMatch(/請再按|手動批次/);
  });

  it("paused_manual English copy", async () => {
    await renderSummary(
      { progress: unfinished, drain: { armed: false, available: false } },
      "en",
    );
    expect(text("tw-research-plain-status")).toBe(
      "Progress is saved. Automatic collection is paused, with 53 stocks still pending.",
    );
    expect(text("tw-research-next-action")).toMatch(/automatic collection is paused/i);
    expect(text("tw-research-next-action")).not.toMatch(/manual batch|Press Start/i);
  });

  it("verified scheduling still formats the last run in Taipei time", async () => {
    await renderSummary({
      progress: unfinished,
      drain: { armed: true, available: true, lastTickAt: freshTick },
      schedulingReadiness: "verified",
    });
    const status = text("tw-research-plain-status");
    expect(status).toMatch(/等待下一次自動收集（上次執行 .*11:56.*）/);
    expect(status).not.toMatch(/T0\d:|Z/);
    expect(text("tw-research-next-action")).toMatch(/不需要操作/);
  });

  it("verified scheduling English copy with Taipei time", async () => {
    await renderSummary(
      {
        progress: unfinished,
        drain: { armed: true, available: true, lastTickAt: freshTick },
        schedulingReadiness: "verified",
      },
      "en",
    );
    expect(text("tw-research-plain-status")).toMatch(
      /^Waiting for the next automatic collection \(last run .*11:56.*\)$/,
    );
  });

  it("armed without verified scheduling does not promise automatic continuation", async () => {
    const old = new Date(NOW - 40 * 60 * 1000).toISOString();
    const first = await renderSummary({
      progress: unfinished,
      drain: { armed: true, available: true, lastTickAt: old },
      scheduleEnabled: true,
    });
    expect(text("tw-research-plain-status")).toBe(
      "進度已保存，目前沒有批次正在執行，也沒有近期執行紀錄；尚未確認自動收集是否會繼續。",
    );
    expect(text("tw-research-next-action")).not.toMatch(/不需要操作|下一次自動收集時繼續/);
    first.unmount();
    await renderSummary(
      {
        progress: unfinished,
        drain: { armed: true, available: true },
        scheduleEnabled: true,
      },
      "en",
    );
    expect(text("tw-research-plain-status")).toBe(
      "Progress is saved, no batch is running, and there is no recent run record; automatic collection has not been confirmed to continue.",
    );
  });

  it("renders waiting_retry with a formatted next retry time", async () => {
    await renderSummary({
      progress: {
        ...unfinished,
        status: "deferred",
        failedCount: 4,
        nextRetryAt: "2026-11-13T04:30:00Z", // 12:30 Taipei
        updatedAt: "2026-11-13T03:50:00Z", // 11:50 Taipei
      },
    });
    expect(text("tw-research-plain-status")).toMatch(/等待下次重試/);
    expect(text("tw-research-next-retry")).toMatch(/12:30/);
    expect(text("tw-research-next-retry")).not.toMatch(/2026-11-13T/);
    expect(text("tw-research-progress-updated")).toMatch(/11:50/);
    expect(text("tw-research-failures-so-far")).toMatch(/目前 4 檔失敗，已排定重試（.*12:30.*）/);
  });

  it("unfinished with only failures so far is not all-failed: shows scheduled retry line", async () => {
    await renderSummary({
      progress: {
        status: "running",
        universeSize: 73,
        processedCount: 10,
        okCount: 0,
        partialCount: 0,
        failedCount: 10,
        pendingCount: 63,
        cursor: 10,
        nextRetryAt: "2026-11-13T04:30:00Z",
      },
      drain: { armed: true, available: true, lastTickAt: freshTick },
    });
    expect(text("tw-research-plain-status")).toMatch(/尚未確認自動收集是否會繼續/);
    expect(text("tw-research-plain-status")).not.toMatch(/等待下一次自動收集/);
    expect(text("tw-research-plain-status")).not.toMatch(/沒有可用/);
    expect(text("tw-research-failures-so-far")).toMatch(/目前 10 檔失敗，已排定重試/);
    expect(screen.queryByTestId("tw-research-batch-all-failed")).not.toBeInTheDocument();
  });

  it("terminal job with only failures shows cumulative all-failed status and next action", async () => {
    await renderSummary({
      progress: {
        status: "failed",
        universeSize: 10,
        processedCount: 10,
        okCount: 0,
        partialCount: 0,
        failedCount: 10,
        pendingCount: 0,
      },
    });
    expect(text("tw-research-plain-status")).toMatch(/沒有可用/);
    expect(text("tw-research-next-action")).toMatch(/失敗原因/);
  });

  it("73/73 with gaps is described as attempted, not complete or verified", async () => {
    await renderSummary({
      progress: {
        status: "completed",
        universeSize: 73,
        processedCount: 73,
        okCount: 60,
        partialCount: 5,
        failedCount: 8,
        pendingCount: 0,
        activeSnapshotId: "fps_1",
      },
    });
    expect(text("tw-research-investor-counts")).toMatch(/失敗 8/);
    expect(text("tw-research-investor-counts")).toMatch(/部分完成 5/);
    expect(text("tw-research-plain-status")).toMatch(/已嘗試完成/);
    expect(text("tw-research-plain-status")).not.toMatch(/全部.*(驗證|確認|完成)資料/);
  });

  it("per-batch banner: 10/10 failed with names, codes and plain reasons", async () => {
    const batchResult: BatchResultView = {
      processed: 2,
      ok: 0,
      partial: 0,
      failed: 2,
      failures: [
        { stockId: "TW:2330", label: "台積電 (2330)", reasonClass: "transient" },
        { stockId: "TW:9999", label: "名稱不可用 (9999)", reasonClass: "rate_limited" },
      ],
    };
    await renderSummary({
      // Cumulative job state intentionally different from the batch.
      progress: { ...unfinished, okCount: 20, failedCount: 0, leaseActive: false },
      drain: { armed: true, available: true, lastTickAt: freshTick },
      batchResult,
    });
    expect(text("tw-research-batch-all-failed")).toBe(
      "本批 2 檔資料收集失敗，尚無可驗證資料",
    );
    expect(text("tw-research-batch-failure-TW:2330")).toBe(
      "台積電 (2330) — 暫時無法取得，將自動重試",
    );
    expect(text("tw-research-batch-failure-TW:9999")).toBe(
      "名稱不可用 (9999) — 資料來源限流，稍後重試",
    );
    // Raw reasons never appear by default.
    expect(text("tw-research-batch-failed-symbols")).not.toMatch(
      /timeout|rate_limited|programming_error|transient/i,
    );
    // The cumulative status is unaffected by the batch banner.
    expect(text("tw-research-plain-status")).not.toMatch(/沒有可用/);
  });

  it("per-batch reason for retry_exhausted does not promise another automatic retry", async () => {
    await renderSummary({
      progress: unfinished,
      batchResult: {
        processed: 1,
        ok: 0,
        partial: 0,
        failed: 1,
        failures: [
          {
            stockId: "TW:2330",
            label: "台積電 (2330)",
            reasonClass: "retry_exhausted",
          },
        ],
      },
    });
    expect(text("tw-research-batch-failure-TW:2330")).toMatch(/已達重試上限/);
    expect(text("tw-research-batch-failure-TW:2330")).not.toMatch(/將自動重試/);
  });

  it("per-batch reasons for programming_error and permanent classes", async () => {
    await renderSummary({
      progress: unfinished,
      batchResult: {
        processed: 2,
        ok: 0,
        partial: 0,
        failed: 2,
        failures: [
          { stockId: "TW:1101", label: "台泥 (1101)", reasonClass: "programming_error" },
          { stockId: "TW:1102", label: "亞泥 (1102)", reasonClass: "permanent" },
        ],
      },
    });
    expect(text("tw-research-batch-failure-TW:1101")).toMatch(
      /系統錯誤，已停止並需要修復/,
    );
    expect(text("tw-research-batch-failure-TW:1102")).toMatch(/資料來源沒有此資料/);
  });

  it("does not show the all-failed batch banner when only some of the batch failed", async () => {
    await renderSummary({
      progress: unfinished,
      batchResult: { processed: 10, ok: 7, partial: 0, failed: 3, failures: [] },
    });
    expect(screen.queryByTestId("tw-research-batch-all-failed")).not.toBeInTheDocument();
    expect(text("tw-research-batch-summary")).toMatch(/處理 10 檔 · 已確認 7 · 部分完成 0 · 失敗 3/);
  });

  it("English per-batch banner", async () => {
    await renderSummary(
      {
        progress: unfinished,
        batchResult: {
          processed: 1,
          ok: 0,
          partial: 0,
          failed: 1,
          failures: [
            { stockId: "TW:2330", label: "台積電 (2330)", reasonClass: "permanent" },
          ],
        },
      },
      "en",
    );
    expect(text("tw-research-batch-all-failed")).toBe(
      "1 stocks in this batch failed to collect, and there is no verifiable data yet",
    );
    expect(text("tw-research-batch-failure-TW:2330")).toMatch(
      /The data source has no data for this stock/,
    );
  });

  it("no-op batch: leaseHeld shows wait banner", async () => {
    await renderSummary({
      progress: unfinished,
      batchResult: {
        kind: "lease_held",
        processed: 0,
        ok: 0,
        partial: 0,
        failed: 0,
        failures: [],
      },
    });
    expect(text("tw-research-batch-lease-held")).toBe(
      "已有一批資料正在收集中，請稍候再試",
    );
    expect(screen.queryByTestId("tw-research-batch-summary")).not.toBeInTheDocument();
  });

  it("no-op batch: leaseLost / budgetStopped shows continue-next-run banner", async () => {
    await renderSummary({
      progress: unfinished,
      batchResult: {
        kind: "batch_incomplete",
        processed: 0,
        ok: 0,
        partial: 0,
        failed: 0,
        failures: [],
      },
    });
    expect(text("tw-research-batch-incomplete")).toBe(
      "本批未完成，將在下一次執行時繼續",
    );
  });

  it("no-op batch English leaseHeld copy", async () => {
    await renderSummary(
      {
        progress: unfinished,
        batchResult: {
          kind: "lease_held",
          processed: 0,
          ok: 0,
          partial: 0,
          failed: 0,
          failures: [],
        },
      },
      "en",
    );
    expect(text("tw-research-batch-lease-held")).toBe(
      "Another batch is already collecting; please wait",
    );
  });

  it("stale banner replaces collecting_now with last-known-state copy", async () => {
    await renderSummary({
      progress: {
        ...unfinished,
        leaseActive: true,
        updatedAt: "2026-11-13T03:50:00Z",
      },
      drain: { armed: false, available: false },
      stale: true,
      staleAsOf: "2026-11-13T03:58:00Z", // 11:58 Taipei
    });
    expect(text("tw-research-stale-banner")).toMatch(
      /以下為最後已知狀態（.*11:58.*），可能已過時/,
    );
    expect(screen.getByTestId("tw-research-plain-status")).toHaveAttribute(
      "data-bucket",
      "execution_unknown",
    );
    expect(text("tw-research-plain-status")).toBe(
      "目前無法更新執行狀態，以下顯示上次已保存的進度。",
    );
    expect(text("tw-research-plain-status")).not.toMatch(/正在收集資料|目前沒有批次正在執行/);
    expect(text("tw-research-next-action")).toMatch(/目前無法更新執行狀態/);
    expect(text("tw-research-investor-counts")).toMatch(/已處理 20/);
    expect(text("tw-research-progress-updated")).toMatch(/11:50/);
  });

  it("stale banner English copy", async () => {
    await renderSummary(
      {
        progress: { ...unfinished, leaseActive: true },
        executionState: "actively_collecting",
        stale: true,
        staleAsOf: "2026-11-13T03:58:00Z",
      },
      "en",
    );
    expect(text("tw-research-stale-banner")).toMatch(
      /^Last known state \(.*11:58.*\); may be out of date$/,
    );
    expect(text("tw-research-plain-status")).toBe(
      "Execution status could not be refreshed. Showing the last saved progress.",
    );
    expect(text("tw-research-plain-status")).not.toMatch(
      /Collecting|no batch is running/i,
    );
    expect(text("tw-research-next-action")).toMatch(
      /could not be refreshed/i,
    );
    expect(text("tw-research-investor-counts")).toMatch(/processed 20/);
  });

  it("stale previously-idle unfinished progress shows unknown execution status", async () => {
    await renderSummary({
      progress: {
        ...unfinished,
        leaseActive: false,
        updatedAt: "2026-11-13T03:50:00Z",
      },
      drain: { armed: true, available: true, lastTickAt: freshTick },
      scheduleEnabled: true,
      schedulingReadiness: "unknown",
      executionState: "execution_authorized",
      stale: true,
      staleAsOf: "2026-11-13T03:58:00Z",
    });
    expect(screen.getByTestId("tw-research-plain-status")).toHaveAttribute(
      "data-bucket",
      "execution_unknown",
    );
    expect(text("tw-research-plain-status")).toBe(
      "目前無法更新執行狀態，以下顯示上次已保存的進度。",
    );
    expect(text("tw-research-plain-status")).not.toMatch(
      /正在收集|目前沒有批次正在執行|等待下一次自動收集/,
    );
    expect(text("tw-research-next-action")).toMatch(/目前無法更新執行狀態/);
    expect(text("tw-research-investor-counts")).toMatch(/已處理 20/);
    expect(text("tw-research-progress-updated")).toMatch(/11:50/);
  });

  it("separates browsed job from run-owned job using dates, not ids", async () => {
    await renderSummary({
      progress: {
        status: "completed",
        universeSize: 5,
        processedCount: 5,
        okCount: 5,
        activeSnapshotId: "fps_old",
      },
      displayedJobId: "fpj_old",
      runOwnedJobId: "fpj_active",
      displayedJobCreatedAt: "2026-11-10T02:00:00Z",
      runOwnedJobCreatedAt: "2026-11-13T02:00:00Z",
      browsingHistorical: true,
    });
    const note = text("tw-research-browsing-historical");
    expect(note).toMatch(/2026\/11\/10/);
    expect(note).toMatch(/2026\/11\/13/);
    expect(note).not.toMatch(/fpj_/);
    expect(text("tw-research-active-job")).toMatch(/瀏覽中的已儲存工作（建立於 2026\/11\/10）/);
    expect(text("tw-research-next-action")).toMatch(/瀏覽/);
    expect(screen.getByTestId("tw-research-investor-summary").textContent).not.toMatch(
      /fpj_|fps_|rr_/,
    );
  });

  it("does not promise automatic collection while browsing a historical unfinished job", async () => {
    await renderSummary({
      progress: {
        status: "running",
        universeSize: 73,
        processedCount: 20,
        pendingCount: 53,
        cursor: 20,
        leaseActive: false,
      },
      displayedJobId: "fpj_old",
      runOwnedJobId: "fpj_active",
      browsingHistorical: true,
      drain: {
        armed: true,
        available: true,
        lastTickAt: "2026-11-13T03:56:00Z",
      },
    });
    expect(screen.getByTestId("tw-research-plain-status")).toHaveAttribute(
      "data-bucket",
      "scheduling_unverified",
    );
    expect(text("tw-research-plain-status")).not.toMatch(
      /等待下一次自動收集|不需要操作|下一次自動執行/,
    );
    expect(text("tw-research-next-action")).toMatch(/瀏覽/);
  });

  it("labels the current research by creation date", async () => {
    await renderSummary({
      progress: unfinished,
      displayedJobId: "fpj_active",
      displayedJobCreatedAt: "2026-11-13T02:00:00Z",
    });
    expect(text("tw-research-active-job")).toBe("目前研究（建立於 2026/11/13）");
  });

  it("progress bar exposes an aria-label with the percentage", async () => {
    await renderSummary({ progress: unfinished }); // 20/73 ≈ 27%
    const bar = screen.getByTestId("tw-research-progress-bar");
    expect(bar).toHaveAttribute("aria-valuenow", "27");
    expect(bar).toHaveAttribute("aria-label", "研究進度 27%");
  });

  it("progress bar aria-label in English", async () => {
    await renderSummary({ progress: unfinished }, "en");
    expect(screen.getByTestId("tw-research-progress-bar")).toHaveAttribute(
      "aria-label",
      "Research progress 27%",
    );
  });

  const productionTick = "2026-12-03T02:28:00.000Z";
  const productionProgress = {
    status: "running",
    universeSize: 73,
    processedCount: 13,
    pendingCount: 60,
    okCount: 12,
    partialCount: 1,
    failedCount: 0,
    cursor: 13,
    leaseActive: false,
    updatedAt: productionTick,
  };
  const productionDrain = {
    armed: true,
    available: true,
    lastTickAt: productionTick,
  };

  it("production manual tick stays unverified in zh-TW and keeps authoritative counts", async () => {
    await renderSummary({
      progress: productionProgress,
      drain: productionDrain,
      scheduleEnabled: true,
      schedulingReadiness: "unknown",
      executionState: "execution_authorized",
      now: Date.parse("2026-12-03T02:31:00.000Z"),
    });
    const saved =
      "進度已保存，目前沒有批次正在執行；尚未確認自動收集是否會繼續。";
    expect(text("tw-research-plain-status")).toBe(saved);
    expect(text("tw-research-next-action")).toBe(
      "下一步：進度已保存。尚未確認自動收集是否會繼續。",
    );
    expect(text("tw-research-plain-status")).not.toMatch(/等待下一次自動收集|目前暫停|不需要操作/);
    expect(text("tw-research-investor-counts")).toBe(
      "研究股票 73 · 已處理 13 · 已確認 12 · 部分完成 1 · 失敗 0 · 待處理 60",
    );
    expect(text("tw-research-progress-updated")).toMatch(/2026\/12\/03 10:28/);
    expect(text("tw-research-investor-summary")).not.toMatch(/CronJob|維運|lease/i);
  });

  it("production manual tick uses the same unverified English sentence", async () => {
    await renderSummary(
      {
        progress: productionProgress,
        drain: productionDrain,
        scheduleEnabled: true,
        schedulingReadiness: "unknown",
        executionState: "execution_authorized",
        now: Date.parse("2026-12-03T02:31:00.000Z"),
      },
      "en",
    );
    expect(text("tw-research-plain-status")).toBe(
      "Progress is saved and no batch is running; it has not been confirmed whether automatic collection will continue.",
    );
    expect(text("tw-research-next-action")).toMatch(
      /Automatic collection has not been confirmed to continue/,
    );
    expect(text("tw-research-investor-counts")).toMatch(/Stocks 73/);
    expect(text("tw-research-investor-counts")).toMatch(/processed 13/);
    expect(text("tw-research-investor-counts")).toMatch(/pending 60/);
    expect(text("tw-research-progress-updated")).toMatch(/10:28/);
  });

  it("tells a blocked run with no results to start a new research run (#408)", async () => {
    await renderSummary({
      progress: {
        status: "completed",
        universeSize: 73,
        processedCount: 73,
        pendingCount: 0,
        okCount: 73,
        partialCount: 0,
        failedCount: 0,
        cursor: 73,
      },
      blockedNoResults: true,
    });
    expect(text("tw-research-plain-status")).toBe(
      "技術分析已結束，但沒有任何股票產生可用的分析結果。",
    );
    expect(text("tw-research-next-action")).toBe(
      "下一步：按下「開始研究」，開始一筆新的研究。",
    );
    expect(text("tw-research-next-action")).not.toMatch(/收集與檢查資料/);
  });
});
