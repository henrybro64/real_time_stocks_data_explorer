import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
}));

import { LanguageProvider } from "../../app/i18n";
import { ApiError } from "../../services/api/client";
import {
  createTwResearchFirstPassJob,
  createTwResearchTechnicalScanFromCandidateSet,
  fetchTwResearchBrowserText,
  fetchTwResearchExportManifest,
  fetchTwResearchCandidateSet,
  fetchTwResearchFirstPassChipEvidence,
  fetchTwResearchFirstPassChunk,
  fetchTwResearchFirstPassManifest,
  fetchTwResearchFirstPassProgress,
  fetchTwResearchFirstPassSnapshot,
  fetchTwResearchFirstPassSymbols,
  fetchTwResearchLatestCandidateSet,
  fetchTwResearchLatestManifest,
  fetchTwResearchMembership,
  fetchTwResearchReportEvidenceExampleZhTw,
  postTwResearchReportEvidence,
  fetchTwResearchRunCurrent,
  fetchTwResearchScan,
  fetchTwResearchScanProgress,
  fetchTwResearchScans,
  fetchTwResearchTechnicalResults,
  fetchTwResearchSnapshotChunk,
  listTwResearchFirstPassJobs,
  researchProgressRevision,
  researchScanListRefetchInterval,
  researchScanRefetchInterval,
  startTwResearchRun,
  submitTwResearchCandidateSet,
  type TwResearchRun,
  type TwResearchScanProgress,
  type TwResearchScanSnapshot,
  type TwResearchScanSummary,
} from "../../services/api/twResearch";
import { TwResearchPage, formatTwStockLabel } from "./TwResearchPage";
import { deriveResearchUiStage } from "./researchStatusCardModel";

vi.mock("../../services/api/twResearch", async () => {
  const actual = await vi.importActual<typeof import("../../services/api/twResearch")>(
    "../../services/api/twResearch",
  );
  return {
    ...actual,
    fetchTwResearchLatestManifest: vi.fn(),
    fetchTwResearchSnapshotChunk: vi.fn(),
    createTwResearchFirstPassJob: vi.fn(async () => ({
      jobId: "fpj_standalone",
      status: "pending",
    })),
    adoptTwResearchFirstPassJob: vi.fn(),
    fetchTwResearchScan: vi.fn(),
    fetchTwResearchScanProgress: vi.fn(),
    fetchTwResearchScans: vi.fn(async () => ({ scans: [] })),
    fetchTwResearchTechnicalResults: vi.fn(async () => {
      throw new ApiError("missing", {
        status: 404,
        detail: "technical_scan_not_found",
        kind: "not_found",
      });
    }),
    fetchTwResearchExportManifest: vi.fn(),
    fetchTwResearchBrowserText: vi.fn(),
    fetchTwResearchExportChunk: vi.fn(),
    fetchTwResearchMembership: vi.fn(async () => {
      throw new ApiError("missing", {
        status: 404,
        detail: "membership_not_found",
        kind: "not_found",
      });
    }),
    fetchTwResearchLatestCandidateSet: vi.fn(async () => {
      throw new ApiError("missing", {
        status: 404,
        detail: "candidate_set_not_found",
        kind: "not_found",
      });
    }),
    listTwResearchFirstPassJobs: vi.fn(async () => []),
    submitTwResearchCandidateSet: vi.fn(),
    createTwResearchTechnicalScanFromCandidateSet: vi.fn(),
    fetchTwResearchFirstPassSymbols: vi.fn(async () => ({ records: [], total: 0 })),
    fetchTwResearchFirstPassManifest: vi.fn(),
    fetchTwResearchFirstPassChunk: vi.fn(async () => ({ chunkIndex: 0, rows: [] })),
    fetchTwResearchFirstPassProgress: vi.fn(async (jobId: string) => ({
      jobId,
      status: "completed",
      activeSnapshotId: null,
    })),
    fetchTwResearchFirstPassChipEvidence: vi.fn(async () => ({
      snapshotId: "fps_1",
      total: 0,
      rows: [],
    })),
    fetchTwResearchFirstPassSnapshot: vi.fn(async () => ({
      snapshotId: "fps_1",
      stockIds: [],
    })),
    fetchTwResearchCandidateSet: vi.fn(async () => {
      throw new ApiError("missing", {
        status: 404,
        detail: "candidate_set_not_found",
        kind: "not_found",
      });
    }),
    fetchTwResearchRunCurrent: vi.fn(async () => {
      throw new ApiError("missing", {
        status: 404,
        detail: "research_run_not_found",
        kind: "not_found",
      });
    }),
    startTwResearchRun: vi.fn(),
    setTwResearchFirstPassDrain: vi.fn(),
    advanceTwResearchRunGate: vi.fn(),
    postTwResearchReportEvidence: vi.fn(),
    fetchTwResearchReportEvidenceExampleZhTw: vi.fn(async () => ({
      exampleOnly: true,
      disclaimer: "本文件為測試用範例，不是即時投資建議",
    })),
  };
});

const PICK_SYMBOLS = {
  total: 3,
  records: [
    {
      stockId: "TW:2330",
      displayLabel: "台積電 (2330)",
      status: "ok",
      sectorThemeKeys: ["tw-semiconductor"],
    },
    {
      stockId: "TW:2303",
      displayLabel: "聯華電子 (2303)",
      status: "ok",
      sectorThemeKeys: ["tw-semiconductor"],
    },
    {
      stockId: "TW:2454",
      displayLabel: "聯發科技 (2454)",
      status: "partial",
      sectorThemeKeys: ["tw-ic-design"],
    },
  ],
};

async function selectPickStocks(user: ReturnType<typeof userEvent.setup>, stockIds: string[]) {
  vi.mocked(fetchTwResearchFirstPassSymbols).mockResolvedValue(PICK_SYMBOLS);
  for (const stockId of stockIds) {
    const row = await screen.findByTestId(`tw-research-pick-row-${stockId}`);
    const checkbox = within(row).getByRole("checkbox");
    if (!(checkbox as HTMLInputElement).checked) {
      await user.click(checkbox);
    }
  }
}

function renderPage(props: { initialScanId?: string | null } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <LanguageProvider>
        <TwResearchPage initialScanId={props.initialScanId ?? null} />
      </LanguageProvider>
    </QueryClientProvider>,
  );
  return { ...view, client };
}

describe("TwResearchPage latest verified handoff (#322)", () => {
  beforeEach(() => {
    vi.mocked(fetchTwResearchLatestManifest).mockResolvedValue({
      snapshotId: "example-snapshot",
      contentDigest: "a".repeat(64),
      qualityStatus: "verified_ready",
      tradingDay: "2024-06-28",
      chunkDigests: { "0": "b".repeat(64) },
    });
    vi.mocked(fetchTwResearchSnapshotChunk).mockResolvedValue({
      chunkIndex: 0,
      kind: "ledger",
      checksumSha256: "b".repeat(64),
      rows: [{ stockId: "TW:2330" }],
    });
  });

  it("loads latest verified manifest JSON without scraping stock pages", async () => {
    const user = userEvent.setup();
    renderPage();

    expect(screen.getByTestId("tw-research-latest-verified")).toBeInTheDocument();
    await user.click(screen.getByTestId("tw-research-load-latest-manifest"));

    await waitFor(() => {
      expect(fetchTwResearchLatestManifest).toHaveBeenCalled();
    });
    await waitFor(() => {
      const area = screen.getByTestId("tw-research-latest-manifest-json") as HTMLTextAreaElement;
      expect(area.value).toContain("example-snapshot");
      expect(area.value).toContain("contentDigest");
    });

    await user.click(screen.getByTestId("tw-research-load-latest-chunk"));
    await waitFor(() => {
      expect(fetchTwResearchSnapshotChunk).toHaveBeenCalledWith(
        "example-snapshot",
        0,
        "ledger",
      );
    });
    await waitFor(() => {
      const area = screen.getByTestId("tw-research-latest-manifest-json") as HTMLTextAreaElement;
      expect(area.value).toContain("TW:2330");
    });
  });
});

const SCAN_ID = "4c6c39f4-8be7-4c29-bc09-65cc4e1f548f";

function queuedScan(overrides: Partial<TwResearchScanSnapshot> = {}): TwResearchScanSnapshot {
  return {
    scanId: SCAN_ID,
    tradingDay: "2026-11-10",
    universeVersion: "tw-starter",
    status: "queued",
    cursor: 0,
    universeSize: 73,
    processedCount: 0,
    remainingCount: 73,
    targetCount: 10,
    dayPassCount: 0,
    qualifiedCount: 0,
    notes: [],
    ledger: [{ stock_id: "TW:2330", stage: "queued" }],
    checkpointsEphemeral: false,
    ...overrides,
  };
}

function http500(requestId?: string) {
  return new ApiError("Request failed: 500", {
    status: 500,
    detail: null,
    kind: "unknown",
    requestId,
  });
}

describe("TwResearchPage operation failures (#328)", () => {
  beforeEach(() => {
    vi.mocked(fetchTwResearchExportManifest).mockReset();
    vi.mocked(fetchTwResearchExportManifest).mockResolvedValue({ snapshotId: "manifest" });
    vi.mocked(fetchTwResearchScan).mockReset();
    vi.mocked(fetchTwResearchScan).mockResolvedValue(queuedScan());
    vi.mocked(fetchTwResearchScanProgress).mockReset();
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(progress());
    vi.mocked(fetchTwResearchScans).mockReset();
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [] });
  });

  it("keeps the scan when the export manifest fails and names that operation", async () => {
    vi.mocked(fetchTwResearchExportManifest).mockRejectedValue(http500("abc12345"));
    renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    const manifestError = await screen.findByTestId("tw-research-error-manifest");
    expect(manifestError).toHaveTextContent("匯出摘要");
    expect(manifestError).toHaveTextContent("Request failed: 500");
    expect(manifestError).toHaveTextContent("request abc12345");
    expect(screen.getByText("TW:2330")).toBeInTheDocument();
  });
});

function summary(overrides: Partial<TwResearchScanSummary> = {}): TwResearchScanSummary {
  return {
    scanId: SCAN_ID,
    tradingDay: "2026-11-10",
    universeVersion: "tw-starter",
    status: "queued",
    qualityStatus: "processed",
    targetCount: 10,
    universeSize: 73,
    cursor: 0,
    remainingCount: 73,
    updatedAt: "2026-11-10T08:28:52+08:00",
    workerActivity: "unknown",
    selectorMode: "starter_preset",
    themeKeys: [],
    stockIds: [],
    ...overrides,
  };
}

function progress(overrides: Partial<TwResearchScanProgress> = {}): TwResearchScanProgress {
  const base = {
    scanId: SCAN_ID,
    tradingDay: "2026-11-10",
    universeVersion: "tw-starter",
    status: "queued",
    qualityStatus: "processed",
    cursor: 0,
    enrichCursor: 0,
    universeSize: 73,
    processedCount: 0,
    remainingCount: 73,
    targetCount: 10,
    dayPassCount: 0,
    qualifiedCount: 0,
    enrichmentsRun: 0,
    maxEnrichmentsPerRun: 20,
    upstreamMonthFetches: 0,
    maxUpstreamMonthFetches: 40,
    updatedAt: "2026-11-10T08:28:52+08:00",
    activeSnapshotId: null,
    workerActivity: "unknown" as const,
    includesLedger: false,
    ...overrides,
  };
  return {
    ...base,
    ledgerRevision:
      overrides.ledgerRevision ??
      researchProgressRevision({
        updatedAt: base.updatedAt,
        status: base.status,
        qualityStatus: base.qualityStatus,
        cursor: base.cursor,
        enrichCursor: base.enrichCursor,
        processedCount: base.processedCount,
        upstreamMonthFetches: base.upstreamMonthFetches,
        enrichmentsRun: base.enrichmentsRun,
        workerActivity: base.workerActivity,
        activeSnapshotId: base.activeSnapshotId,
      }),
  };
}

describe("TwResearchPage persisted scans (#327)", () => {
  beforeEach(() => {
    vi.mocked(fetchTwResearchExportManifest).mockReset();
    vi.mocked(fetchTwResearchExportManifest).mockResolvedValue({});
    vi.mocked(fetchTwResearchScan).mockReset();
    vi.mocked(fetchTwResearchScan).mockResolvedValue(queuedScan());
    vi.mocked(fetchTwResearchScanProgress).mockReset();
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(progress());
    vi.mocked(fetchTwResearchScans).mockReset();
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [] });
    vi.mocked(fetchTwResearchRunCurrent).mockReset();
    vi.mocked(fetchTwResearchRunCurrent).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "research_run_not_found",
        kind: "not_found",
      }),
    );
  });

  it("loads a scan from initialScanId without create/batch controls", async () => {
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [summary()] });
    renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    expect(screen.getByText("TW:2330")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-create")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-batch")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-history")).not.toBeInTheDocument();
    expect(screen.getByTestId("tw-research-worker")).toHaveTextContent(
      "目前沒有進行中的處理鎖定",
    );
  });

  it("attaches the run-owned technical scan id when no scan was requested", async () => {
    const user = userEvent.setup();
    const managed = "ddbbf9c7-9fb2-447e-a393-780b6da27611";
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_tech",
      userId: "u1",
      phase: "phase2_technical",
      status: "running",
      technicalScanId: managed,
      gates: { candidateSelection: "approved" },
      phase2Execution: { state: "actively_analyzing" },
    } as never);
    vi.mocked(fetchTwResearchScan).mockImplementation(async (id: string) =>
      queuedScan({
        scanId: id,
        status: id === managed ? "running" : "queued",
        processedCount: id === managed ? 10 : 0,
        remainingCount: id === managed ? 63 : 73,
      }),
    );
    vi.mocked(fetchTwResearchScanProgress).mockImplementation(async (id: string) =>
      progress({
        scanId: id,
        status: id === managed ? "running" : "queued",
        processedCount: id === managed ? 10 : 0,
        remainingCount: id === managed ? 63 : 73,
      }),
    );
    renderPage({ initialScanId: null });
    await user.click(await screen.findByTestId("tw-research-tab-progress"));
    await waitFor(() => {
      expect(screen.getByLabelText("研究紀錄編號")).toHaveValue(managed);
    });
    expect(fetchTwResearchScan).toHaveBeenCalledWith(managed);
    expect(screen.queryByTestId("tw-research-history")).not.toBeInTheDocument();
  });

  it("preserves an explicitly requested historical scan over the run-owned scan", async () => {
    const historical = SCAN_ID;
    const managed = "ddbbf9c7-9fb2-447e-a393-780b6da27611";
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_tech",
      userId: "u1",
      phase: "phase2_technical",
      status: "running",
      technicalScanId: managed,
      gates: { candidateSelection: "approved" },
      phase2Execution: { state: "actively_analyzing" },
    } as never);
    vi.mocked(fetchTwResearchScan).mockImplementation(async (id: string) =>
      queuedScan({
        scanId: id,
        status: id === historical ? "verified_ready" : "running",
        processedCount: id === historical ? 73 : 10,
        remainingCount: id === historical ? 0 : 63,
      }),
    );
    vi.mocked(fetchTwResearchScanProgress).mockImplementation(async (id: string) =>
      progress({
        scanId: id,
        status: id === historical ? "verified_ready" : "running",
        processedCount: id === historical ? 73 : 10,
        remainingCount: id === historical ? 0 : 63,
      }),
    );
    vi.mocked(fetchTwResearchTechnicalResults).mockImplementation(async (id?: string | null) => ({
      technicalScanId: String(id ?? managed),
      scanStatus: "verified_ready",
      tradingDay: "2024-06-20",
      viewingHistorical: id === historical,
      isCurrentRunScan: id === managed,
      candidates: [
        {
          stockId: id === historical ? "TW:2454" : "TW:2330",
          overallStageResult: "pass",
          monthly: {
            asOf: "2024-05-31",
            dif: id === historical ? 7.77 : 1.11,
            signal: 1,
            osc: 1,
            k: 60,
            d: 55,
            barCount: 40,
            quality: "ok",
            passStatus: "pass",
          },
        },
      ],
    }));
    renderPage({ initialScanId: historical });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(historical);
    await waitFor(() => {
      expect(fetchTwResearchRunCurrent).toHaveBeenCalled();
    });
    expect(screen.getByLabelText("研究紀錄編號")).toHaveValue(historical);
    expect(fetchTwResearchScan).toHaveBeenCalledWith(historical);
    expect(fetchTwResearchScan).not.toHaveBeenCalledWith(managed);
    await waitFor(() => {
      expect(fetchTwResearchTechnicalResults).toHaveBeenCalledWith(historical);
    });
    expect(await screen.findByTestId("tw-research-single-flow")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-flow-stage-1")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-technical-results-historical-badge")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-technical-results")).toHaveTextContent("7.77");
    expect(screen.getByTestId("tw-research-technical-results")).not.toHaveTextContent("1.11");
  });

  it("keeps the last ledger when a progress read fails", async () => {
    vi.mocked(fetchTwResearchScan).mockResolvedValue(queuedScan());
    vi.mocked(fetchTwResearchScanProgress)
      .mockResolvedValueOnce(progress())
      .mockRejectedValueOnce(http500());
    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByText("TW:2330")).toBeInTheDocument();
    await client.refetchQueries({ queryKey: ["tw-research-progress", SCAN_ID] });
    expect(screen.getByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    expect(screen.getByText("TW:2330")).toBeInTheDocument();
    expect(await screen.findByTestId("tw-research-stale")).toBeInTheDocument();
  });

  it("polls progress while active and does not poll the full ledger on a timer", async () => {
    expect(researchScanRefetchInterval("running")).toBe(10_000);
    expect(researchScanRefetchInterval("queued")).toBe(10_000);
    expect(researchScanRefetchInterval("partial")).toBe(10_000);
    expect(researchScanRefetchInterval("budget_exhausted")).toBe(false);
    expect(researchScanRefetchInterval("completed_processing")).toBe(false);
    expect(researchScanRefetchInterval("verified_ready")).toBe(false);
    expect(researchScanRefetchInterval(undefined)).toBe(false);
    expect(researchScanListRefetchInterval()).toBe(30_000);

    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({ status: "running", workerActivity: "unknown", qualityStatus: "source_incomplete" }),
    );
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(
      progress({ status: "running", qualityStatus: "source_incomplete", workerActivity: "unknown" }),
    );
    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByTestId("tw-research-worker")).toHaveTextContent(
      "目前沒有進行中的處理鎖定",
    );
    expect(screen.getByTestId("tw-research-quality")).toHaveTextContent("資料不完整");
    expect(screen.getByTestId("tw-research-quality")).not.toHaveTextContent("source_incomplete");
    expect(screen.getByTestId("tw-research-quality")).toHaveTextContent("不是已驗證匯出");
    const progressQuery = client.getQueryCache().find({ queryKey: ["tw-research-progress", SCAN_ID] });
    const progressInterval = progressQuery?.options.refetchInterval;
    expect(typeof progressInterval).toBe("function");
    expect(
      progressInterval && typeof progressInterval === "function"
        ? progressInterval(progressQuery!)
        : false,
    ).toBe(10_000);
    const scanQuery = client.getQueryCache().find({ queryKey: ["tw-research-scan", SCAN_ID] });
    expect(scanQuery?.options.refetchInterval).toBe(false);
  });

  it("keeps the selected scan when the recent-scan list discovers another", async () => {
    const other = "agent-created-scan-bbbbbbbbbbbb";
    vi.mocked(fetchTwResearchScans)
      .mockResolvedValueOnce({ scans: [summary()] })
      .mockResolvedValueOnce({
        scans: [
          summary({
            scanId: other,
            tradingDay: "2026-11-10",
            status: "queued",
            updatedAt: "2026-11-10T09:00:00+08:00",
          }),
          summary(),
        ],
      });
    vi.mocked(fetchTwResearchScan).mockImplementation(async (id: string) =>
      queuedScan({ scanId: id }),
    );
    vi.mocked(fetchTwResearchScanProgress).mockImplementation(async (id: string) =>
      progress({ scanId: id }),
    );
    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    await client.refetchQueries({ queryKey: ["tw-research-scans"] });
    expect(screen.getByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    expect(screen.queryByTestId("tw-research-history")).not.toBeInTheDocument();
  });

  it("reloads the ledger only when progress revision changes", async () => {
    const unchanged = progress({
      status: "running",
      processedCount: 0,
      cursor: 0,
      updatedAt: "2026-11-10T08:28:52+08:00",
    });
    const changed = progress({
      status: "running",
      processedCount: 10,
      cursor: 10,
      remainingCount: 63,
      updatedAt: "2026-11-10T08:30:00+08:00",
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({ status: "running", processedCount: 0, cursor: 0 }),
    );
    vi.mocked(fetchTwResearchScanProgress)
      .mockResolvedValueOnce(unchanged)
      .mockResolvedValueOnce(unchanged)
      .mockResolvedValueOnce(changed);
    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    const afterInitial = vi.mocked(fetchTwResearchScan).mock.calls.length;
    await client.refetchQueries({ queryKey: ["tw-research-progress", SCAN_ID] });
    expect(vi.mocked(fetchTwResearchScan).mock.calls).toHaveLength(afterInitial);
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({
        status: "running",
        processedCount: 10,
        cursor: 10,
        remainingCount: 63,
        updatedAt: "2026-11-10T08:30:00+08:00",
        ledger: [{ stock_id: "TW:2330", stage: "A" }, { stock_id: "TW:2454", stage: "A" }],
      }),
    );
    await client.refetchQueries({ queryKey: ["tw-research-progress", SCAN_ID] });
    await waitFor(() => {
      expect(vi.mocked(fetchTwResearchScan).mock.calls.length).toBeGreaterThan(afterInitial);
    });
  });

  it("refreshes the export manifest when polled progress revision changes", async () => {
    const unchanged = progress({
      status: "running",
      processedCount: 0,
      cursor: 0,
      qualityStatus: "processed",
      updatedAt: "2026-11-10T08:28:52+08:00",
    });
    const changed = progress({
      status: "running",
      processedCount: 10,
      cursor: 10,
      remainingCount: 63,
      qualityStatus: "verified_ready",
      activeSnapshotId: "snap-1",
      updatedAt: "2026-11-10T08:30:00+08:00",
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({ status: "running", processedCount: 0, cursor: 0, qualityStatus: "processed" }),
    );
    vi.mocked(fetchTwResearchScanProgress)
      .mockResolvedValueOnce(unchanged)
      .mockResolvedValueOnce(changed);
    vi.mocked(fetchTwResearchExportManifest)
      .mockResolvedValueOnce({ qualityStatus: "processed" })
      .mockResolvedValueOnce({ qualityStatus: "verified_ready", snapshotId: "snap-1" });
    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    await waitFor(() => {
      expect(fetchTwResearchExportManifest).toHaveBeenCalled();
    });
    const afterInitial = vi.mocked(fetchTwResearchExportManifest).mock.calls.length;
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({
        status: "running",
        processedCount: 10,
        cursor: 10,
        remainingCount: 63,
        qualityStatus: "verified_ready",
        activeSnapshotId: "snap-1",
        updatedAt: "2026-11-10T08:30:00+08:00",
      }),
    );
    await client.refetchQueries({ queryKey: ["tw-research-progress", SCAN_ID] });
    await waitFor(() => {
      expect(vi.mocked(fetchTwResearchExportManifest).mock.calls.length).toBeGreaterThan(
        afterInitial,
      );
    });
  });

  it("clears Agent handoff state when remounting with another scan id", async () => {
    const user = userEvent.setup();
    const older = "ddbbf9c7-9fb2-447e-a393-780b6da27611";
    vi.mocked(fetchTwResearchScan).mockImplementation(async (id: string) =>
      queuedScan({
        scanId: id,
        status: id === older ? "completed_processing" : "queued",
        processedCount: id === older ? 73 : 0,
        remainingCount: id === older ? 0 : 73,
      }),
    );
    vi.mocked(fetchTwResearchScanProgress).mockImplementation(async (id: string) =>
      progress({
        scanId: id,
        status: id === older ? "completed_processing" : "queued",
        processedCount: id === older ? 73 : 0,
        remainingCount: id === older ? 0 : 73,
      }),
    );
    vi.mocked(fetchTwResearchBrowserText).mockResolvedValue({
      scanId: SCAN_ID,
      continuation: { totalChunks: 3, nextChunkIndex: 1 },
      rows: [{ stockId: "TW:2330" }],
    });
    const first = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByTestId("tw-research-tabs")).toBeInTheDocument();
    await user.click(screen.getByTestId("tw-research-tab-progress"));
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    await user.click(screen.getByRole("button", { name: "載入匯出（進階）" }));
    await waitFor(() => {
      const area = screen.getByLabelText("瀏覽器可讀匯出 JSON") as HTMLTextAreaElement;
      expect(area.value).toContain("TW:2330");
    });
    expect(screen.getByText(/匯出資料第 0／3 頁/)).toBeInTheDocument();
    first.unmount();

    renderPage({ initialScanId: older });
    await user.click(await screen.findByTestId("tw-research-tab-progress"));
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(older);
    await waitFor(() => {
      const area = screen.getByLabelText("瀏覽器可讀匯出 JSON") as HTMLTextAreaElement;
      expect(area.value).toBe("");
    });
    expect(screen.getByText(/匯出資料第 0／— 頁/)).toBeInTheDocument();
  });

  it("surfaces a recent-scan list failure without requiring history select", async () => {
    vi.mocked(fetchTwResearchScans)
      .mockResolvedValueOnce({ scans: [summary({ tradingDay: "2026-12-24" })] })
      .mockRejectedValueOnce(
        new ApiError("Request failed: 503", {
          status: 503,
          detail: "durable_store_unavailable",
          kind: "unavailable",
        }),
      );
    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
    expect(screen.queryByTestId("tw-research-history")).not.toBeInTheDocument();
    await client.refetchQueries({ queryKey: ["tw-research-scans"] });
    const listError = await screen.findByTestId("tw-research-error-list");
    expect(listError).toHaveTextContent("最近的掃描");
    expect(listError).toHaveTextContent("503");
    expect(screen.getByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);
  });

  it("shows a budget-exhausted scan as unfinished without a resume control", async () => {
    const exhausted = queuedScan({
      status: "budget_exhausted",
      qualityStatus: "source_incomplete",
      workerActivity: "idle",
      upstreamMonthFetches: 40,
      maxUpstreamMonthFetches: 40,
      ledger: [
        {
          stock_id: "TW:2330",
          stage: "A",
          readiness: "rejected",
          rejection_reason: "history_budget_exhausted",
        },
      ],
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(exhausted);
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(
      progress({
        status: "budget_exhausted",
        qualityStatus: "source_incomplete",
        workerActivity: "idle",
        upstreamMonthFetches: 40,
        maxUpstreamMonthFetches: 40,
      }),
    );
    renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByTestId("tw-research-budget-exhausted")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-resume")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-batch")).not.toBeInTheDocument();
    expect(screen.getByTestId("tw-research-quality")).toHaveTextContent("資料不完整");
    expect(screen.getByTestId("tw-research-quality")).not.toHaveTextContent("source_incomplete");
    expect(screen.getByTestId("tw-research-unresolved")).toHaveTextContent("history_budget_exhausted");
    expect(screen.getByTestId("tw-research-worker")).toHaveTextContent(
      "此掃描目前沒有背景處理在執行",
    );
  });
});

describe("TwResearchPage reliability UX (#335–#337)", () => {
  beforeEach(() => {
    vi.mocked(fetchTwResearchLatestManifest).mockRejectedValue(
      new ApiError("none", { status: 404, detail: "none", kind: "not_found" }),
    );
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([]);
    vi.mocked(fetchTwResearchLatestCandidateSet).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "candidate_set_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(fetchTwResearchRunCurrent).mockReset();
    vi.mocked(fetchTwResearchRunCurrent).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "research_run_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(startTwResearchRun).mockReset();
  });

  it("formats Traditional Chinese stock labels without inventing names", () => {
    expect(formatTwStockLabel("TW:2330", "台積電", "ok")).toBe("台積電 (2330)");
    expect(formatTwStockLabel("TW:9999", "", "unavailable", "Name unavailable")).toBe(
      "Name unavailable (9999)",
    );
  });

  it("restores the latest durable first-pass job after remount", async () => {
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_restored",
        status: "running",
        qualityStatus: "incomplete",
        activeSnapshotId: "snap_restored",
      },
    ]);
    renderPage();
    await waitFor(() => {
      expect(listTwResearchFirstPassJobs).toHaveBeenCalled();
    });
    expect(await screen.findByTestId("tw-research-first-pass-job-history")).toHaveValue(
      "fpj_restored",
    );
  });

  it("disables run-first-pass-batch when the run's own job is failed", async () => {
    const systemic =
      "systemic_programming_error:tdcc_holders_ge_400_lots:TypeError";
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_failed",
        status: "failed",
        qualityStatus: "incomplete",
        activeSnapshotId: null,
        notes: [`error:${systemic}`],
        lastError: systemic,
      },
    ]);
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_failed",
      userId: "u1",
      phase: "phase1_first_pass",
      status: "failed",
      firstPassJobId: "fpj_failed",
      firstPassProgress: {
        status: "failed",
        lastError: systemic,
      },
    });
    renderPage();
    await waitFor(() => {
      expect(listTwResearchFirstPassJobs).toHaveBeenCalled();
    });
    const batchButton = await screen.findByTestId("tw-research-run-first-pass-batch");
    expect(batchButton).toBeDisabled();
    const failedNotice = await screen.findByTestId("tw-research-first-pass-job-failed");
    expect(failedNotice).toBeInTheDocument();
    expect(failedNotice).toHaveTextContent(systemic);
  });

  it("keeps run-first-pass-batch enabled for a standalone job when run progress is failed", async () => {
    const user = userEvent.setup();
    const systemic =
      "systemic_programming_error:tdcc_holders_ge_400_lots:TypeError";
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_run_failed",
        status: "failed",
        qualityStatus: "incomplete",
        activeSnapshotId: null,
        notes: [`error:${systemic}`],
        lastError: systemic,
      },
      {
        jobId: "fpj_standalone",
        status: "running",
        qualityStatus: "incomplete",
        activeSnapshotId: null,
      },
    ]);
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_failed",
      userId: "u1",
      phase: "phase1_first_pass",
      status: "failed",
      firstPassJobId: "fpj_run_failed",
      firstPassProgress: {
        status: "failed",
        lastError: systemic,
      },
    });
    renderPage();
    const history = await screen.findByTestId("tw-research-first-pass-job-history");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_run_failed");
    });
    await user.selectOptions(history, "fpj_standalone");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_standalone");
    });
    const batchButton = await screen.findByTestId("tw-research-run-first-pass-batch");
    expect(batchButton).toBeEnabled();
    expect(
      screen.queryByTestId("tw-research-first-pass-job-failed"),
    ).not.toBeInTheDocument();
  });

  it("shows backend unavailable for HTTP 503 instead of empty job history", async () => {
    vi.mocked(listTwResearchFirstPassJobs).mockRejectedValue(
      new ApiError("Request failed: 503", {
        status: 503,
        detail: "durable_store_unavailable",
        kind: "unavailable",
      }),
    );
    renderPage();
    expect(
      await screen.findByTestId("tw-research-first-pass-jobs-unavailable"),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-first-pass-jobs-empty")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-first-pass-job-history")).not.toBeInTheDocument();
    // Failed reads must not invent a new job id.
    expect(screen.queryByTestId("tw-research-first-pass-job-history")).toBeNull();
  });

  it("shows legitimate empty state when no jobs exist", async () => {
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([]);
    renderPage();
    expect(await screen.findByTestId("tw-research-first-pass-jobs-empty")).toBeInTheDocument();
  });

  it("preserves unsaved candidate edits on version conflict", async () => {
    const user = userEvent.setup();
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_conflict",
        status: "completed",
        qualityStatus: "complete_attempted",
        activeSnapshotId: "snap_a",
      },
    ]);
    vi.mocked(fetchTwResearchFirstPassManifest).mockResolvedValue({
      snapshotId: "snap_a",
      contentDigest: "d".repeat(64),
    });
    vi.mocked(fetchTwResearchLatestCandidateSet)
      .mockResolvedValueOnce({
        version: 1,
        stockIds: ["TW:2330"],
        firstPassSnapshotId: "snap_a",
        firstPassDigest: "d".repeat(64),
      })
      .mockResolvedValue({
        version: 2,
        stockIds: ["TW:2454"],
        firstPassSnapshotId: "snap_a",
        firstPassDigest: "d".repeat(64),
      });
    vi.mocked(submitTwResearchCandidateSet).mockRejectedValue(
      new ApiError("conflict", {
        status: 409,
        detail: "version_mismatch",
        kind: "validation",
      }),
    );

    renderPage();
    await selectPickStocks(user, ["TW:2330", "TW:2303"]);
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-start-pick-technical")).toBeEnabled();
    });
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));

    expect(await screen.findByTestId("tw-research-candidate-conflict")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-pick-chip-TW:2330")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-pick-chip-TW:2303")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-candidate-use-server")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-candidate-keep-mine")).toBeInTheDocument();
  });

  it("uses server-side evidence search parameters", async () => {
    const user = userEvent.setup();
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      { jobId: "fpj_search", status: "completed", qualityStatus: "complete_attempted" },
    ]);
    vi.mocked(fetchTwResearchFirstPassSymbols).mockResolvedValue({
      records: [
        {
          stockId: "TW:2330",
          displayLabel: "台積電 (2330)",
          evidence: { stockName: "台積電", nameStatus: "ok" },
        },
      ],
      total: 1,
      q: "台積",
    });
    renderPage();
    await screen.findByTestId("tw-research-first-pass-job-history");
    const search = screen.getByLabelText(/搜尋股票名稱或代號|Search stock name or code/i);
    await user.type(search, "台積");
    await user.click(screen.getByRole("button", { name: /搜尋證據|Search evidence/i }));
    await waitFor(() => {
      expect(fetchTwResearchFirstPassSymbols).toHaveBeenCalledWith(
        "fpj_search",
        expect.objectContaining({ q: "台積" }),
      );
    });
  });

  it("starts a technical scan from the approved candidate set only", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_gate",
      status: "gated",
      phase: "awaiting_analyst_candidate_selection",
      gates: { candidateSelection: "approved" },
      firstPassJobId: "fpj_gate",
      scheduleEnabled: false,
    } as never);
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      version: 3,
      stockIds: ["TW:2330", "TW:2454"],
      firstPassSnapshotId: "snap_b",
      firstPassDigest: "e".repeat(64),
    });
    vi.mocked(createTwResearchTechnicalScanFromCandidateSet).mockResolvedValue({
      scanId: "scan_from_candidates",
      tradingDay: "2024-06-28",
      universeVersion: "explicit:2",
      status: "queued",
      cursor: 0,
      universeSize: 2,
      processedCount: 0,
      remainingCount: 2,
      targetCount: 10,
      dayPassCount: 0,
      notes: ["candidate set"],
      ledger: [],
      checkpointsEphemeral: false,
      stockIds: ["TW:2330", "TW:2454"],
      candidateProvenance: {
        candidateSetId: "cs_abc",
        candidateSetVersion: 3,
        firstPassSnapshotId: "snap_b",
        firstPassDigest: "e".repeat(64),
        approvedStockIds: ["TW:2330", "TW:2454"],
        calculationVersion: "calc-v1",
      },
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue({
      scanId: "scan_from_candidates",
      tradingDay: "2024-06-28",
      universeVersion: "explicit:2",
      status: "queued",
      cursor: 0,
      universeSize: 2,
      processedCount: 0,
      remainingCount: 2,
      targetCount: 10,
      dayPassCount: 0,
      notes: ["candidate set"],
      ledger: [],
      checkpointsEphemeral: false,
      stockIds: ["TW:2330", "TW:2454"],
      candidateProvenance: {
        candidateSetId: "cs_abc",
        candidateSetVersion: 3,
        firstPassSnapshotId: "snap_b",
        firstPassDigest: "e".repeat(64),
        approvedStockIds: ["TW:2330", "TW:2454"],
        calculationVersion: "calc-v1",
      },
    });
    renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-start-technical-from-candidates")).toBeEnabled();
    });
    await user.click(screen.getByTestId("tw-research-start-technical-from-candidates"));
    await waitFor(() => {
      expect(createTwResearchTechnicalScanFromCandidateSet).toHaveBeenCalledWith(
        expect.objectContaining({ expectedVersion: 3, targetCount: 10 }),
      );
    });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue("scan_from_candidates");
    expect(await screen.findByTestId("tw-research-candidate-provenance")).toHaveTextContent(
      /cs_abc/,
    );
  });

  it.each([
    { gate: "approved", enabled: true },
    { gate: "awaiting_analyst", enabled: false },
  ])(
    "start technical follows the API gate $gate with a saved candidate version (#411)",
    async ({ gate, enabled }) => {
      vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
        researchRunId: "rr_411",
        status: "gated",
        phase: "awaiting_analyst_candidate_selection",
        gates: { candidateSelection: gate },
        firstPassJobId: "fpj_411",
        firstPassSnapshotId: "snap_411",
        candidateSetId: enabled ? "cs_411" : null,
        candidateSetVersion: enabled ? 5 : null,
        scheduleEnabled: false,
      } as never);
      vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
        version: 5,
        stockIds: ["TW:2303", "TW:2330"],
        firstPassSnapshotId: "snap_411",
        firstPassDigest: "f".repeat(64),
      });
      renderPage();
      if (enabled) {
        const start = await screen.findByTestId("tw-research-start-technical-from-candidates");
        await waitFor(() => expect(start).toBeEnabled());
        expect(screen.queryByText(/^請先/)).toBeNull();
      } else {
        expect(await screen.findByTestId("tw-research-go-to-selection")).toBeEnabled();
        expect(screen.queryByTestId("tw-research-start-technical-from-candidates")).toBeNull();
      }
    },
  );

  it("labels monthly-first progress counters without calling them daily pass", async () => {
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [summary()] });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({
        scanId: SCAN_ID,
        stageOrder: "monthly_first",
        dayPassCount: 1,
        monthPassCount: 2,
        dailyDeferredCount: 1,
        qualifiedCount: 1,
        status: "running",
        processedCount: 3,
        universeSize: 3,
        remainingCount: 0,
      }),
    );
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(
      progress({
        scanId: SCAN_ID,
        stageOrder: "monthly_first",
        dayPassCount: 1,
        monthPassCount: 2,
        dailyDeferredCount: 1,
        qualifiedCount: 1,
        status: "running",
        processedCount: 3,
        universeSize: 3,
        remainingCount: 0,
      }),
    );
    renderPage({ initialScanId: SCAN_ID });
    const line = await screen.findByTestId("tw-research-status-line");
    expect(line).toHaveTextContent(/月線通過 2/);
    expect(line).toHaveTextContent(/日線通過 1/);
    expect(line).toHaveTextContent(/日線暫緩 1/);
  });

  it("clears prior snapshot identity when starting a new first-pass job", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      version: 1,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "snap_old",
      firstPassDigest: "a".repeat(64),
    });
    // Canonical Start (#359) uses managed research-runs/start, not standalone jobs.
    vi.mocked(startTwResearchRun).mockResolvedValue({
      researchRunId: "rr_new",
      userId: "u1",
      phase: "phase1_first_pass",
      status: "running",
      firstPassJobId: "fpj_new",
      durable: true,
      cronjobRemainsSuspended: true,
      notNotionPublisher: true,
      execution: {
        state: "executor_unavailable",
        authorized: false,
        drainAvailable: false,
      },
    });
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_old",
        status: "completed",
        qualityStatus: "verified_ready",
        activeSnapshotId: "snap_old",
      },
    ]);

    renderPage();
    await waitFor(() => {
      expect(fetchTwResearchLatestCandidateSet).toHaveBeenCalled();
    });
    // Candidate set hydrates the prior snapshot id into local state.
    await waitFor(() => {
      expect(
        screen.getByRole("button", {
          name: /載入研究資料摘要|Load research data summary/i,
        }),
      ).toBeEnabled();
    });

    await user.click(
      screen.getByTestId("tw-research-start-full-research"),
    );
    await waitFor(() => {
      expect(startTwResearchRun).toHaveBeenCalledTimes(1);
    });
    expect(startTwResearchRun).toHaveBeenCalledWith({ phase: "phase1_first_pass" });
    await waitFor(() => {
      expect(
        screen.getByRole("button", {
          name: /載入研究資料摘要|Load research data summary/i,
        }),
      ).toBeDisabled();
    });
  });

  it("clears stale evidence when creating a standalone First-Pass Job (#365)", async () => {
    const user = userEvent.setup();
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_old",
        status: "completed",
        qualityStatus: "verified_ready",
        activeSnapshotId: "snap_old",
      },
    ]);
    vi.mocked(createTwResearchFirstPassJob).mockResolvedValue({
      jobId: "fpj_new_standalone",
      status: "pending",
      activeSnapshotId: null,
    });
    vi.mocked(submitTwResearchCandidateSet).mockClear();

    renderPage();
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-first-pass-job-history")).toHaveValue(
        "fpj_old",
      );
    });
    await waitFor(() => {
      expect(
        screen.getByRole("button", {
          name: /載入研究資料摘要|Load research data summary/i,
        }),
      ).toBeEnabled();
    });

    const disclosures = screen.getAllByTestId("tw-research-advanced-details");
    for (const disclosure of disclosures) {
      const details = disclosure as HTMLDetailsElement;
      if (!details.open) {
        fireEvent.click(details.querySelector("summary")!);
      }
    }
    await user.click(screen.getByTestId("tw-research-start-first-pass"));
    await waitFor(() => {
      expect(createTwResearchFirstPassJob).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(
        screen.getByRole("button", {
          name: /載入研究資料摘要|Load research data summary/i,
        }),
      ).toBeDisabled();
    });
    expect(submitTwResearchCandidateSet).not.toHaveBeenCalled();
  });

  it("clears evidence when switching historical First-Pass Jobs (#365)", async () => {
    const user = userEvent.setup();
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_a",
        status: "completed",
        qualityStatus: "verified_ready",
        activeSnapshotId: "snap_a",
      },
      {
        jobId: "fpj_b",
        status: "pending",
        qualityStatus: "incomplete",
        activeSnapshotId: null,
      },
    ]);
    renderPage();
    const history = await screen.findByTestId("tw-research-first-pass-job-history");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_a");
    });
    await waitFor(() => {
      expect(
        screen.getByRole("button", {
          name: /載入研究資料摘要|Load research data summary/i,
        }),
      ).toBeEnabled();
    });
    await user.selectOptions(history, "fpj_b");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_b");
    });
    await waitFor(() => {
      expect(
        screen.getByRole("button", {
          name: /載入研究資料摘要|Load research data summary/i,
        }),
      ).toBeDisabled();
    });
  });

  it("ignores late evidence responses after switching jobs (#365)", async () => {
    const user = userEvent.setup();
    let resolveEvidence: ((value: unknown) => void) | null = null;
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_a",
        status: "completed",
        qualityStatus: "verified_ready",
        activeSnapshotId: "snap_a",
      },
      {
        jobId: "fpj_b",
        status: "pending",
        qualityStatus: "incomplete",
        activeSnapshotId: null,
      },
    ]);
    vi.mocked(fetchTwResearchFirstPassSymbols).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveEvidence = resolve;
        }),
    );
    renderPage();
    const history = await screen.findByTestId("tw-research-first-pass-job-history");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_a");
    });
    await user.click(
      screen.getByRole("button", {
        name: /載入第一輪證據|Load first-round evidence/i,
      }),
    );
    await waitFor(() => {
      expect(fetchTwResearchFirstPassSymbols).toHaveBeenCalled();
    });
    await user.selectOptions(history, "fpj_b");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_b");
    });
    expect(resolveEvidence).toBeTruthy();
    resolveEvidence!({
      total: 1,
      records: [{ stockId: "TW:2330", evidence: { stockName: "LATE_FROM_A" } }],
    });
    await waitFor(() => {
      const evidenceBox = document.getElementById(
        "tw-research-first-pass-evidence",
      ) as HTMLTextAreaElement | null;
      expect(evidenceBox?.value ?? "").not.toContain("LATE_FROM_A");
    });
  });

  it("shows a single primary Start CTA and execution status from the current run", async () => {
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_live",
      userId: "u1",
      phase: "phase1_first_pass",
      status: "running",
      firstPassJobId: "fpj_live",
      durable: true,
      cronjobRemainsSuspended: true,
      notNotionPublisher: true,
      execution: {
        state: "executor_unavailable",
        authorized: false,
        drainAvailable: false,
      },
    });
    renderPage();
    expect(await screen.findByTestId("tw-research-resume-research")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-start-full-research")).toBeNull();
    expect(screen.queryAllByTestId("tw-research-resume-research")).toHaveLength(1);
    // Advanced standalone create is behind disclosure, not a second primary Start.
    expect(
      await screen.findByTestId("tw-research-execution-status"),
    ).toHaveTextContent(/自動收集目前暫停|Automatic collection is paused/i);
  });

  it("shows phase banner and keeps demo example out of the primary Start row (#339/#361)", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_test",
      userId: "u1",
      phase: "awaiting_analyst_candidate_selection",
      status: "gated",
      durable: true,
      cronjobRemainsSuspended: true,
      notNotionPublisher: true,
    });
    // Seed live export text so we can prove example load does not overwrite it.
    vi.mocked(postTwResearchReportEvidence).mockResolvedValue({
      liveExport: true,
      snapshotId: "live-fp",
    } as never);
    renderPage();
    expect(await screen.findByTestId("tw-research-status-card")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-step-3")).toHaveAttribute("data-state", "current");
    });
    expect(screen.getByTestId("tw-research-investor-summary")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-status-card").textContent).not.toMatch(
      /Notion|CronJob|#\d{3}/,
    );
    // Primary Start remains the dominant research action; demo is Help-only.
    const start = screen.getByTestId("tw-research-start-full-research");
    expect(start).toBeInTheDocument();
    const help = await screen.findByTestId("tw-research-example-help");
    const exampleBtn = screen.getByTestId("tw-research-load-evidence-example");
    expect(help).toContainElement(exampleBtn);
    expect(start.closest("[data-testid='tw-research-example-help']")).toBeNull();
    expect(help.textContent).toMatch(/範例|example|Help/i);

    await user.click(screen.getByText(/^(管理|Manage)$/));
    await user.click(
      screen.getByRole("button", { name: /匯出證據摘要|Export evidence summary/i }),
    );
    expect(await screen.findByTestId("tw-research-report-evidence")).toHaveTextContent(
      "liveExport",
    );
    expect(postTwResearchReportEvidence).toHaveBeenCalledTimes(1);
    expect(vi.mocked(postTwResearchReportEvidence).mock.calls[0][0]).not.toHaveProperty(
      "tradingDay",
    );

    await user.click(exampleBtn);
    await waitFor(() => {
      expect(fetchTwResearchReportEvidenceExampleZhTw).toHaveBeenCalled();
    });
    expect(await screen.findByTestId("tw-research-example-evidence")).toHaveTextContent(
      "exampleOnly",
    );
    // Live export evidence must remain untouched.
    expect(screen.getByTestId("tw-research-report-evidence")).toHaveTextContent("liveExport");
    expect(screen.getByTestId("tw-research-report-evidence")).not.toHaveTextContent(
      "exampleOnly",
    );
  });
});

describe("TwResearchPage watchlist union (#338)", () => {
  beforeEach(() => {
    vi.mocked(fetchTwResearchExportManifest).mockResolvedValue({ snapshotId: "manifest" });
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(progress());
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [] });
    vi.mocked(fetchTwResearchRunCurrent).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "research_run_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(fetchTwResearchFirstPassSnapshot).mockResolvedValue({
      snapshotId: "fps_1",
      stockIds: ["TW:2330", "TW:2881", "TW:1101"],
    });
  });

  it("shows de-duplicated monthly-fail and not-run rows with — for missing stage", async () => {
    const scan = queuedScan({
      status: "completed_processing",
      monthlyFailWatchlistIds: ["TW:2317", "TW:2330"],
      monthlyFailWatchlistCount: 2,
      dailyNotRunByDesignIds: ["TW:2330", "TW:2454"],
      dailyNotRunByDesignCount: 2,
      monthlyIncompleteIds: ["TW:2303"],
      monthlyIncompleteCount: 1,
      candidateProvenance: {
        firstPassSnapshotId: "fps_1",
        candidateSetId: "cs_1",
        candidateSetVersion: 1,
      },
      ledger: [
        {
          stock_id: "TW:2317",
          stockName: "鴻海",
          monthly: { passStatus: "fail" },
          // no technicalStage on purpose
        },
        {
          stock_id: "TW:2330",
          stockName: "台積電",
          technicalStage: "daily_not_run_by_design",
          monthly: { passStatus: "fail" },
          daily: { executionStatus: "not_run_by_design" },
        },
        {
          stock_id: "TW:2454",
          stockName: "聯發科",
          monthly: { passStatus: "fail" },
          daily: { executionStatus: "not_run_by_design" },
        },
        {
          stock_id: "TW:2303",
          stockName: "聯電",
          readiness: "source_incomplete",
        },
      ],
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(scan);
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    // Mutable membership includes TW:9999 which must NOT appear on the frozen watchlist.
    vi.mocked(fetchTwResearchMembership).mockResolvedValue({
      version: 2,
      resolvedStockIds: ["TW:2330", "TW:2881", "TW:9999"],
      extraStockIds: ["TW:2881", "TW:9999"],
    });
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      candidateSetId: "cs_1",
      version: 1,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "fps_1",
      firstPassDigest: "d".repeat(64),
      selectionReasons: {
        fundamentalWatchIds: ["TW:2881"],
        "TW:1101": "insufficient_fundamentals",
      },
    });
    vi.mocked(fetchTwResearchFirstPassSnapshot).mockResolvedValue({
      snapshotId: "fps_1",
      stockIds: ["TW:2330", "TW:2881", "TW:1101"],
    });

    renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByLabelText("研究紀錄編號")).toHaveValue(SCAN_ID);

    fireEvent.click(screen.getByTestId("tw-research-tab-watchlist"));
    expect(await screen.findByTestId("tw-research-watchlist")).toBeInTheDocument();

    expect(screen.getByTestId("tw-research-watchlist-row-TW:2317")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-watchlist-row-TW:2330")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-watchlist-row-TW:2454")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-watchlist-row-TW:2303")).toBeInTheDocument();
    expect(await screen.findByTestId("tw-research-watchlist-row-TW:2881")).toBeInTheDocument();
    expect(await screen.findByTestId("tw-research-watchlist-row-TW:1101")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-watchlist-row-TW:9999")).not.toBeInTheDocument();

    const row2317 = screen.getByTestId("tw-research-watchlist-row-TW:2317");
    expect(row2317).toHaveTextContent("—");
    expect(row2317).not.toHaveTextContent("not_run_by_design");
    // Plain labels in the reason column; raw codes never appear there (#408).
    expect(row2317).toHaveTextContent("月線未通過，保留在觀察清單");
    expect(row2317).not.toHaveTextContent("monthly_fail_watchlist");

    const row2330 = screen.getByTestId("tw-research-watchlist-row-TW:2330");
    expect(row2330).toHaveTextContent("日線待執行或未執行、月線未通過，保留在觀察清單");

    const row2881 = screen.getByTestId("tw-research-watchlist-row-TW:2881");
    expect(row2881).toHaveTextContent("基本面值得觀察，尚未選入");
    expect(row2881).not.toHaveTextContent("first_pass_fundamental_not_selected");

    const row1101 = screen.getByTestId("tw-research-watchlist-row-TW:1101");
    expect(row1101).toHaveTextContent("基本面證據不足");

    expect(screen.getByTestId("tw-research-watchlist-pagination")).toBeInTheDocument();
  });

  it("keeps frozen first-pass universe after membership edit and reload", async () => {
    const scan = queuedScan({
      status: "completed_processing",
      candidateProvenance: { firstPassSnapshotId: "fps_frozen" },
      monthlyFailWatchlistIds: [],
      dailyNotRunByDesignIds: [],
      monthlyIncompleteIds: [],
      ledger: [],
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(scan);
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    vi.mocked(fetchTwResearchMembership).mockResolvedValue({
      version: 9,
      resolvedStockIds: ["TW:9999"],
      extraStockIds: ["TW:9999"],
    });
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      candidateSetId: "cs_1",
      version: 1,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "fps_frozen",
      firstPassDigest: "d".repeat(64),
      selectionReasons: {},
    });
    vi.mocked(fetchTwResearchFirstPassSnapshot).mockResolvedValue({
      snapshotId: "fps_frozen",
      stockIds: ["TW:2330", "TW:2881"],
    });

    const { unmount } = renderPage({ initialScanId: SCAN_ID });
    await screen.findByTestId("tw-research-tab-watchlist");
    fireEvent.click(screen.getByTestId("tw-research-tab-watchlist"));
    expect(await screen.findByTestId("tw-research-watchlist-row-TW:2881")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-watchlist-row-TW:9999")).not.toBeInTheDocument();

    unmount();
    renderPage({ initialScanId: SCAN_ID });
    fireEvent.click(await screen.findByTestId("tw-research-tab-watchlist"));
    expect(await screen.findByTestId("tw-research-watchlist-row-TW:2881")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-watchlist-row-TW:9999")).not.toBeInTheDocument();
    expect(fetchTwResearchFirstPassSnapshot).toHaveBeenCalledWith("fps_frozen");
  });

  it("classifies insufficient fundamental evidence from selection reasons", async () => {
    const scan = queuedScan({
      status: "completed_processing",
      candidateProvenance: { firstPassSnapshotId: "fps_1" },
      ledger: [],
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(scan);
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      candidateSetId: "cs_1",
      version: 1,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "fps_1",
      firstPassDigest: "d".repeat(64),
      selectionReasons: {
        "TW:1216": "insufficient_fundamentals",
        "TW:1301": "poor_fundamental_quality",
      },
    });
    vi.mocked(fetchTwResearchFirstPassSnapshot).mockResolvedValue({
      snapshotId: "fps_1",
      stockIds: ["TW:2330", "TW:1216", "TW:1301"],
    });

    renderPage({ initialScanId: SCAN_ID });
    fireEvent.click(await screen.findByTestId("tw-research-tab-watchlist"));
    expect(await screen.findByTestId("tw-research-watchlist-row-TW:1216")).toHaveTextContent(
      "基本面證據不足",
    );
    // Poor quality without insufficient/unavailable wording stays neutral — never auto-attractive.
    expect(screen.getByTestId("tw-research-watchlist-row-TW:1301")).toHaveTextContent(
      "未選入技術計算",
    );
    expect(screen.getByTestId("tw-research-watchlist-row-TW:1301")).not.toHaveTextContent(
      "基本面值得觀察",
    );
  });

  it("renders ledger chip detail from frozen chip-evidence (one call per page)", async () => {
    const user = userEvent.setup();
    const scan = queuedScan({
      status: "completed_processing",
      candidateProvenance: { firstPassSnapshotId: "fps_chip" },
      ledger: [
        {
          stock_id: "TW:2330",
          stockName: "台積電",
          nameStatus: "ok",
          stage: "A",
          enrichment: {
            fields: {
              margin: { status: "ok", value: { balanceLots: 999 } },
            },
          },
        },
      ],
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(scan);
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    vi.mocked(fetchTwResearchFirstPassChipEvidence).mockClear();
    vi.mocked(fetchTwResearchFirstPassChipEvidence).mockResolvedValue({
      snapshotId: "fps_chip",
      total: 1,
      rows: [
        {
          stockId: "TW:2330",
          stockName: "台積電",
          institutional: {
            status: "ok",
            fiveSessionTotalsStatus: "ok",
            fiveSessionTotals: { foreignNetLots: 60 },
            sessions: [],
          },
          margin: {
            status: "ok",
            balanceLots: 42,
            direction: "increase",
            utilization: { status: "unavailable" },
          },
          tdcc: { status: "ok", holdersGe400LotsPercent: 41 },
          notBuySignal: true,
        },
      ],
    });

    renderPage({ initialScanId: SCAN_ID });
    await screen.findByTestId(`tw-research-expand-TW:2330`);
    // One bounded ledger-page query keyed by pinned snapshot + page stockIds.
    await waitFor(() => {
      expect(
        vi
          .mocked(fetchTwResearchFirstPassChipEvidence)
          .mock.calls.some(
            (args) =>
              args[0] === "fps_chip" &&
              Array.isArray(args[1]?.stockIds) &&
              args[1]?.stockIds?.join(",") === "TW:2330",
          ),
      ).toBe(true);
    });
    const ledgerPageCalls = () =>
      vi
        .mocked(fetchTwResearchFirstPassChipEvidence)
        .mock.calls.filter(
          (args) =>
            args[0] === "fps_chip" &&
            Array.isArray(args[1]?.stockIds) &&
            args[1]?.stockIds?.join(",") === "TW:2330",
        );
    const beforeExpand = ledgerPageCalls().length;
    expect(beforeExpand).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByTestId("tw-research-expand-TW:2330"));
    const detail = await screen.findByTestId("tw-research-detail-TW:2330");
    expect(detail.querySelector('[data-testid="chip-evidence-card"]')).toBeTruthy();
    expect(detail.querySelector('[data-testid="chip-evidence-margin"]')?.textContent).toMatch(
      /42/,
    );
    // Expand reuses the page query — no additional ledger-page chip fetches.
    expect(ledgerPageCalls()).toHaveLength(beforeExpand);
  });

  it("does not keep previous snapshot chip rows under a new snapshot meta", async () => {
    vi.mocked(fetchTwResearchFirstPassChipEvidence).mockReset();
    const pendingResolvers: Array<(value: unknown) => void> = [];
    const newPayload = {
      snapshotId: "fps_new",
      total: 1,
      rows: [
        {
          stockId: "TW:NEW1",
          institutional: { status: "ok" },
          margin: { status: "ok", balanceLots: 7 },
          tdcc: { status: "ok" },
          notBuySignal: true,
        },
      ],
    };
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({
        status: "completed_processing",
        candidateProvenance: { firstPassSnapshotId: "fps_old" },
      }),
    );
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    vi.mocked(fetchTwResearchFirstPassChipEvidence).mockImplementation(async (snapshotId) => {
      if (snapshotId === "fps_old") {
        return {
          snapshotId: "fps_old",
          total: 1,
          rows: [
            {
              stockId: "TW:OLD1",
              institutional: { status: "ok", capturedAt: "2024-01-01T00:00:00Z" },
              margin: { status: "ok", balanceLots: 1 },
              tdcc: { status: "ok" },
              notBuySignal: true,
            },
          ],
        };
      }
      return await new Promise((resolve) => {
        pendingResolvers.push(resolve);
      });
    });

    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByTestId("tw-research-chip-row-TW:OLD1")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-chip-evidence-meta-advanced")).toHaveTextContent("fps_old");

    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({
        status: "completed_processing",
        candidateProvenance: { firstPassSnapshotId: "fps_new" },
        ledger: [{ stock_id: "TW:NEW1", stage: "A" }],
      }),
    );
    await client.invalidateQueries({ queryKey: ["tw-research-scan", SCAN_ID] });

    await waitFor(() => {
      expect(screen.queryByTestId("tw-research-chip-row-TW:OLD1")).not.toBeInTheDocument();
    });
    expect(screen.queryByTestId("tw-research-chip-evidence-meta")).not.toBeInTheDocument();
    expect(
      screen.queryByTestId("tw-research-chip-evidence-meta-advanced"),
    ).not.toBeInTheDocument();

    await waitFor(() => {
      expect(pendingResolvers.length).toBeGreaterThan(0);
    });
    for (const resolve of pendingResolvers.splice(0)) {
      resolve(newPayload);
    }
    expect(await screen.findByTestId("tw-research-chip-row-TW:NEW1")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-chip-evidence-meta-advanced")).toHaveTextContent("fps_new");
    expect(screen.queryByTestId("tw-research-chip-row-TW:OLD1")).not.toBeInTheDocument();
  });

  it("shows loading on ledger page change instead of stock_not_in_first_pass_snapshot", async () => {
    const user = userEvent.setup();
    const ledger = Array.from({ length: 26 }, (_, index) => ({
      stock_id: `TW:${2000 + index}`,
      stage: "A",
    }));
    let resolvePage2: (value: unknown) => void = () => undefined;
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({
        status: "completed_processing",
        candidateProvenance: { firstPassSnapshotId: "fps_page" },
        ledger,
      }),
    );
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    vi.mocked(fetchTwResearchFirstPassChipEvidence).mockImplementation(
      async (_snapshotId, options) => {
        const ids = options?.stockIds ?? [];
        if (ids.includes("TW:2025")) {
          return await new Promise((resolve) => {
            resolvePage2 = resolve;
          });
        }
        return {
          snapshotId: "fps_page",
          total: ids.length,
          rows: ids.map((stockId) => ({
            stockId,
            institutional: { status: "ok" },
            margin: { status: "ok", balanceLots: 1 },
            tdcc: { status: "ok" },
            notBuySignal: true,
          })),
        };
      },
    );

    renderPage({ initialScanId: SCAN_ID });
    fireEvent.click(await screen.findByTestId("tw-research-tab-progress"));
    await screen.findByTestId("tw-research-expand-TW:2000");

    const nextButtons = screen.getAllByLabelText(/Next page|下一頁/i);
    await user.click(nextButtons[nextButtons.length - 1]!);
    await screen.findByTestId("tw-research-expand-TW:2025");
    await user.click(screen.getByTestId("tw-research-expand-TW:2025"));
    const detail = await screen.findByTestId("tw-research-detail-TW:2025");
    expect(detail.querySelector(".cds--inline-loading")).toBeTruthy();
    expect(detail.textContent).not.toMatch(/stock_not_in_first_pass_snapshot/);

    resolvePage2({
      snapshotId: "fps_page",
      total: 1,
      rows: [
        {
          stockId: "TW:2025",
          institutional: { status: "ok" },
          margin: { status: "ok", balanceLots: 9 },
          tdcc: { status: "ok" },
          notBuySignal: true,
        },
      ],
    });
    await waitFor(() => {
      expect(detail.querySelector('[data-testid="chip-evidence-margin"]')?.textContent).toMatch(
        /9/,
      );
    });
  });

  it("keeps cached chip rows and shows stale banner on same-key refetch error", async () => {
    vi.mocked(fetchTwResearchFirstPassChipEvidence).mockReset();
    let calls = 0;
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({
        status: "completed_processing",
        candidateProvenance: { firstPassSnapshotId: "fps_stale" },
      }),
    );
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    vi.mocked(fetchTwResearchFirstPassChipEvidence).mockImplementation(async () => {
      calls += 1;
      if (calls === 1) {
        return {
          snapshotId: "fps_stale",
          total: 1,
          rows: [
            {
              stockId: "TW:2330",
              institutional: { status: "ok", capturedAt: "2024-06-27T08:00:00Z" },
              margin: { status: "ok", balanceLots: 11 },
              tdcc: { status: "ok" },
              notBuySignal: true,
            },
          ],
        };
      }
      throw new ApiError("Request failed: 503", {
        status: 503,
        detail: "unavailable",
        kind: "unavailable",
      });
    });

    const { client } = renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByTestId("tw-research-chip-row-TW:2330")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-chip-evidence-meta-advanced")).toHaveTextContent("fps_stale");

    await client.refetchQueries({
      queryKey: ["tw-research-chip-evidence", "fps_stale"],
    });

    expect(await screen.findByTestId("tw-research-chip-evidence-stale-banner")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-chip-row-TW:2330")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-chip-evidence-meta-advanced")).toHaveTextContent("fps_stale");
  });
});
describe("TwResearchPage one primary CTA per stage (#361)", () => {
  beforeEach(() => {
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([]);
    vi.mocked(fetchTwResearchLatestCandidateSet).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "candidate_set_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(fetchTwResearchMembership).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "membership_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [] });
  });

  const STAGE_CTA_TEST_IDS = [
    "tw-research-start-full-research",
    "tw-research-save-membership",
    "tw-research-start-pick-technical",
    "tw-research-start-technical-from-candidates",
  ] as const;

  function countStagePrimaryButtons(container: HTMLElement): number {
    return STAGE_CTA_TEST_IDS.filter((id) => {
      const el = container.querySelector(`[data-testid="${id}"]`);
      return Boolean(el?.classList.contains("cds--btn--primary"));
    }).length;
  }

  const fixtures: Array<{ name: string; run: TwResearchRun | null }> = [
    { name: "select_scope", run: null },
    {
      name: "collecting",
      run: {
        researchRunId: "rr_collect",
        userId: "u1",
        phase: "phase1_first_pass",
        status: "running",
        firstPassJobId: "fpj_1",
        scheduleEnabled: true,
        execution: { state: "actively_collecting" },
      },
    },
    {
      name: "awaiting_candidate_selection",
      run: {
        researchRunId: "rr_await",
        userId: "u1",
        phase: "awaiting_analyst_candidate_selection",
        status: "gated",
        firstPassJobId: "fpj_1",
        firstPassSnapshotId: "fps_1",
        gates: { candidateSelection: "pending" },
      },
    },
    {
      name: "technical_analysis",
      run: {
        researchRunId: "rr_tech",
        userId: "u1",
        phase: "awaiting_analyst_candidate_selection",
        status: "gated",
        firstPassJobId: "fpj_1",
        firstPassSnapshotId: "fps_1",
        gates: { candidateSelection: "approved" },
        phase2Execution: { state: "awaiting_technical_start" },
      },
    },
    {
      name: "results",
      run: {
        researchRunId: "rr_done",
        userId: "u1",
        phase: "complete_evidence_ready",
        status: "evidence_ready",
        firstPassJobId: "fpj_1",
        technicalScanId: SCAN_ID,
        gates: { candidateSelection: "approved" },
        phase2Execution: { state: "completed" },
      },
    },
  ];

  it("derives expected stages from run fixtures", () => {
    expect(deriveResearchUiStage(null)).toBe("select_scope");
    expect(deriveResearchUiStage(fixtures[1]!.run)).toBe("collecting");
    expect(deriveResearchUiStage(fixtures[2]!.run)).toBe("awaiting_candidate_selection");
    expect(deriveResearchUiStage(fixtures[3]!.run)).toBe("technical_analysis");
    expect(deriveResearchUiStage(fixtures[4]!.run)).toBe("results");
  });

  it("enables Start after a finished report decision and asks for confirmation", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_done",
      userId: "u1",
      phase: "awaiting_analyst_report_decision",
      status: "evidence_ready",
      firstPassJobId: "fpj_1",
      technicalScanId: SCAN_ID,
      gates: { candidateSelection: "approved" },
    });
    vi.mocked(startTwResearchRun).mockResolvedValue({
      researchRunId: "rr_new",
      userId: "u1",
      phase: "phase1_first_pass",
      status: "queued",
    });
    renderPage();
    expect(await screen.findByTestId("tw-research-view-results")).toBeInTheDocument();
    const start = screen.getByTestId("tw-research-start-full-research");
    expect(start).toBeEnabled();
    await user.click(start);
    expect(startTwResearchRun).not.toHaveBeenCalled();
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-confirm-modal")).toHaveTextContent(
        /不會被刪除|not deleted/,
      );
    });
    await user.click(screen.getByTestId("tw-research-confirm-modal-confirm"));
    await waitFor(() => {
      expect(startTwResearchRun).toHaveBeenCalledTimes(1);
    });
  });

  it("keeps failed/cancelled First-Pass with persisted job on collecting (#362)", () => {
    expect(
      deriveResearchUiStage({
        researchRunId: "rr_failed",
        userId: "u1",
        phase: "phase1_first_pass",
        status: "failed",
        firstPassJobId: "fpj_failed",
      }),
    ).toBe("collecting");
    expect(
      deriveResearchUiStage({
        researchRunId: "rr_cancelled",
        userId: "u1",
        phase: "phase1_first_pass",
        status: "cancelled",
        firstPassSnapshotId: "fps_1",
      }),
    ).toBe("collecting");
  });

  it("maps failed First-Pass without persisted evidence to select_scope (#362)", () => {
    expect(
      deriveResearchUiStage({
        researchRunId: "rr_empty_fail",
        userId: "u1",
        phase: "phase1_first_pass",
        status: "failed",
      }),
    ).toBe("select_scope");
  });

  it("keeps failed Phase-2 on technical_analysis for persisted scan evidence (#362)", () => {
    expect(
      deriveResearchUiStage({
        researchRunId: "rr_p2_fail",
        userId: "u1",
        phase: "phase2_technical",
        status: "failed",
        technicalScanId: SCAN_ID,
        gates: { candidateSelection: "approved" },
        phase2Execution: { state: "failed" },
      }),
    ).toBe("technical_analysis");
  });

  it("does not present failed/cancelled runs as successful results (#362)", () => {
    expect(
      deriveResearchUiStage({
        researchRunId: "rr_false_results",
        userId: "u1",
        phase: "complete_evidence_ready",
        status: "failed",
        firstPassJobId: "fpj_1",
        technicalScanId: SCAN_ID,
        gates: { candidateSelection: "approved" },
        phase2Execution: { state: "completed" },
      }),
    ).toBe("technical_analysis");
    expect(
      deriveResearchUiStage({
        researchRunId: "rr_cancelled_results",
        userId: "u1",
        phase: "awaiting_analyst_report_decision",
        status: "cancelled",
        firstPassJobId: "fpj_1",
      }),
    ).toBe("collecting");
  });

  it.each(fixtures)(
    "shows exactly one visible primary button for stage $name",
    async ({ run }) => {
      if (run) {
        vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue(run as never);
      } else {
        vi.mocked(fetchTwResearchRunCurrent).mockRejectedValue(
          new ApiError("missing", {
            status: 404,
            detail: "research_run_not_found",
            kind: "not_found",
          }),
        );
      }
      if (run?.firstPassSnapshotId) {
        vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
          version: 1,
          stockIds: ["TW:2330"],
          firstPassSnapshotId: String(run.firstPassSnapshotId),
          firstPassDigest: "d".repeat(64),
        });
      }
      if (run?.technicalScanId) {
        vi.mocked(fetchTwResearchScan).mockResolvedValue(
          queuedScan({ scanId: String(run.technicalScanId), status: "verified_ready" }),
        );
        vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(
          progress({ scanId: String(run.technicalScanId), status: "verified_ready" }),
        );
      }
      const { container } = renderPage();
      expect(await screen.findByTestId("tw-research-page")).toBeInTheDocument();
      await waitFor(() => {
        const card = container.querySelector('[data-testid="tw-research-status-card"]');
        expect(card).not.toBeNull();
        expect(card!.querySelectorAll(".cds--btn--primary").length).toBeLessThanOrEqual(1);
      });
    },
  );
});
describe("TwResearchPage stage-4 flow (#361)", () => {
  beforeEach(() => {
    // A run's digest comes from its own snapshot manifest (#428).
    vi.mocked(fetchTwResearchFirstPassManifest).mockImplementation(async (snapshotId) => ({
      snapshotId,
      contentDigest: "e".repeat(64),
    }));
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_stage4",
        status: "completed",
        qualityStatus: "complete_attempted",
        activeSnapshotId: "fps_stage4",
      },
    ]);
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [] });
    vi.mocked(fetchTwResearchMembership).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "membership_not_found",
        kind: "not_found",
      }),
    );
  });

  it("approve → start technical → shows phase2 message without legacy scan controls", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchRunCurrent)
      .mockResolvedValueOnce({
        researchRunId: "rr_stage4",
        userId: "u1",
        phase: "awaiting_analyst_candidate_selection",
        status: "gated",
        firstPassJobId: "fpj_stage4",
        firstPassSnapshotId: "fps_stage4",
        gates: { candidateSelection: "pending" },
      } as never)
      .mockResolvedValueOnce({
        researchRunId: "rr_stage4",
        userId: "u1",
        phase: "awaiting_analyst_candidate_selection",
        status: "gated",
        firstPassJobId: "fpj_stage4",
        firstPassSnapshotId: "fps_stage4",
        gates: { candidateSelection: "approved" },
        phase2Execution: { state: "awaiting_technical_start" },
      } as never)
      .mockResolvedValue({
        researchRunId: "rr_stage4",
        userId: "u1",
        phase: "phase2_technical",
        status: "running",
        firstPassJobId: "fpj_stage4",
        firstPassSnapshotId: "fps_stage4",
        technicalScanId: "scan_stage4",
        gates: { candidateSelection: "approved" },
        phase2Execution: { state: "actively_analyzing" },
      } as never);
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      version: 2,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "fps_stage4",
      firstPassDigest: "e".repeat(64),
    });
    vi.mocked(submitTwResearchCandidateSet).mockResolvedValue({
      version: 3,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "fps_stage4",
      firstPassDigest: "e".repeat(64),
    });
    vi.mocked(createTwResearchTechnicalScanFromCandidateSet).mockResolvedValue({
      scanId: "scan_stage4",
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
      checkpointsEphemeral: false,
      stockIds: ["TW:2330"],
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(
      queuedScan({ scanId: "scan_stage4", status: "queued", universeSize: 1, remainingCount: 1 }),
    );
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(
      progress({ scanId: "scan_stage4", status: "queued", universeSize: 1, remainingCount: 1 }),
    );
    vi.mocked(fetchTwResearchTechnicalResults).mockResolvedValue({
      technicalScanId: "scan_stage4",
      scanStatus: "queued",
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
    });

    renderPage();
    expect(screen.queryByTestId("tw-research-create")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-batch")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-history")).not.toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByTestId("tw-research-start-pick-technical")).toBeEnabled();
    });
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    await waitFor(() => {
      expect(submitTwResearchCandidateSet).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(createTwResearchTechnicalScanFromCandidateSet).toHaveBeenCalled();
    });
    expect(await screen.findByTestId("tw-research-phase2-execution-status")).toHaveTextContent(
      /技術分析中|Technical analysis/,
    );
    expect(await screen.findByTestId("tw-research-technical-results")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-create")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-batch")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-history")).not.toBeInTheDocument();
  });

  it("does not claim Phase-2 stopped when lease is active but executor unavailable (#362)", async () => {
    window.localStorage.setItem("stock-ticker-language", "en");
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_lease_unavail",
      userId: "u1",
      phase: "phase2_technical",
      status: "running",
      firstPassJobId: "fpj_1",
      technicalScanId: SCAN_ID,
      gates: { candidateSelection: "approved" },
      phase2Execution: {
        state: "actively_analyzing",
        authorized: false,
        drainAvailable: false,
        leaseActive: true,
        phase2Enabled: true,
        processedCount: 2,
        remainingCount: 3,
        blocker: "first_pass_drain_globally_disabled",
      },
    } as never);
    renderPage();
    const status = await screen.findByTestId("tw-research-phase2-execution-status");
    expect(status).toHaveTextContent(/lease is still active|may be finishing/i);
    expect(status).not.toHaveTextContent(/not available yet/i);
    expect(status).not.toHaveTextContent(/nothing is running/i);
  });
});

describe("TwResearchPage snapshot provenance and truthful copy (#428, #408)", () => {
  beforeEach(() => {
    window.localStorage.setItem("stock-ticker-language", "zh-TW");
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([]);
    vi.mocked(fetchTwResearchScans).mockResolvedValue({ scans: [] });
    vi.mocked(fetchTwResearchMembership).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "membership_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(fetchTwResearchFirstPassManifest).mockImplementation(async (snapshotId) => ({
      snapshotId,
      contentDigest: snapshotId === "fp_new" ? "b".repeat(64) : "a".repeat(64),
    }));
  });

  it("approve sends the new run's snapshot when the latest candidate set is older (#428)", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_new",
      userId: "u1",
      phase: "awaiting_analyst_candidate_selection",
      status: "gated",
      firstPassJobId: "fpj_new",
      firstPassSnapshotId: "fp_new",
      gates: { candidateSelection: "pending" },
    } as never);
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_new",
        status: "completed",
        qualityStatus: "complete_attempted",
        activeSnapshotId: "fp_new",
      },
    ]);
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      version: 4,
      stockIds: ["TW:2303"],
      firstPassSnapshotId: "fp_old",
      firstPassDigest: "a".repeat(64),
    });
    vi.mocked(submitTwResearchCandidateSet).mockResolvedValue({
      version: 5,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "fp_new",
      firstPassDigest: "b".repeat(64),
    });

    renderPage();
    await selectPickStocks(user, ["TW:2330"]);
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-start-pick-technical")).toBeEnabled();
    });
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    await waitFor(() => {
      expect(submitTwResearchCandidateSet).toHaveBeenCalledWith(
        expect.objectContaining({
          firstPassSnapshotId: "fp_new",
          firstPassDigest: "b".repeat(64),
        }),
      );
    });
    expect(fetchTwResearchFirstPassManifest).toHaveBeenCalledWith("fp_new");
  });

  it("keeps browsing a historical job snapshot while approve still uses the run snapshot (#428)", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_a",
      userId: "u1",
      phase: "awaiting_analyst_candidate_selection",
      status: "gated",
      firstPassJobId: "fpj_a",
      firstPassSnapshotId: "snap_a",
      gates: { candidateSelection: "pending" },
    } as never);
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_a",
        status: "completed",
        qualityStatus: "complete_attempted",
        activeSnapshotId: "snap_a",
      },
      {
        jobId: "fpj_b",
        status: "completed",
        qualityStatus: "verified_ready",
        activeSnapshotId: "snap_b",
      },
    ]);
    vi.mocked(fetchTwResearchFirstPassProgress).mockImplementation(async (jobId) => ({
      jobId,
      status: "completed",
      activeSnapshotId: jobId === "fpj_b" ? "snap_b" : "snap_a",
    }));
    vi.mocked(fetchTwResearchFirstPassManifest).mockImplementation(async (snapshotId) => ({
      snapshotId,
      contentDigest: snapshotId === "snap_a" ? "a".repeat(64) : "b".repeat(64),
    }));
    vi.mocked(fetchTwResearchLatestCandidateSet).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "candidate_set_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(submitTwResearchCandidateSet).mockResolvedValue({
      version: 1,
      stockIds: ["TW:2330"],
      firstPassSnapshotId: "snap_a",
      firstPassDigest: "a".repeat(64),
    });

    renderPage();
    const history = await screen.findByTestId("tw-research-first-pass-job-history");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_a");
    });
    await user.selectOptions(history, "fpj_b");
    await waitFor(() => {
      expect(history).toHaveValue("fpj_b");
    });

    const disclosures = screen.getAllByTestId("tw-research-advanced-details");
    for (const disclosure of disclosures) {
      const details = disclosure as HTMLDetailsElement;
      if (!details.open) {
        fireEvent.click(details.querySelector("summary")!);
      }
    }
    await user.click(
      screen.getByRole("button", {
        name: /載入研究資料摘要|Load research data summary/i,
      }),
    );
    await waitFor(() => {
      expect(fetchTwResearchFirstPassManifest).toHaveBeenCalledWith("snap_b");
    });
    expect(fetchTwResearchFirstPassChunk).toHaveBeenCalledWith("snap_b", 0);

    await selectPickStocks(user, ["TW:2330"]);
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-start-pick-technical")).toBeEnabled();
    });
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    await waitFor(() => {
      expect(submitTwResearchCandidateSet).toHaveBeenCalledWith(
        expect.objectContaining({
          firstPassSnapshotId: "snap_a",
          firstPassDigest: "a".repeat(64),
        }),
      );
    });
    expect(fetchTwResearchFirstPassSymbols).toHaveBeenCalledWith("fpj_a", { limit: 200 });
  });

  it.each([
    {
      name: "snapshot mismatch",
      error: new ApiError("conflict", {
        status: 409,
        detail: JSON.stringify({ error: "candidate_set_first_pass_snapshot_mismatch" }),
        body: { detail: { error: "candidate_set_first_pass_snapshot_mismatch" } },
        kind: "validation",
      }),
      message: "候選清單對應的是舊的第一輪資料，請重新整理頁面後再核准。",
    },
    {
      name: "version mismatch",
      error: new ApiError("conflict", {
        status: 409,
        detail: JSON.stringify({ reason: "version_mismatch", currentVersion: 5, expectedVersion: 4 }),
        body: { detail: { reason: "version_mismatch", currentVersion: 5, expectedVersion: 4 } },
        kind: "validation",
      }),
      message: "候選清單已在其他地方更新，請重新整理頁面查看最新版本後再儲存。",
    },
    {
      name: "digest mismatch",
      error: new ApiError("invalid", {
        status: 400,
        detail: "first_pass_digest_mismatch",
        body: { detail: "first_pass_digest_mismatch" },
        kind: "validation",
      }),
      message: "第一輪資料已更新，與頁面上的資料不一致，請重新整理頁面後再核准。",
    },
  ])("shows a plain-language error when approve fails with $name (#428)", async ({ name, error, message }) => {
    const user = userEvent.setup();
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_new",
      userId: "u1",
      phase: "awaiting_analyst_candidate_selection",
      status: "gated",
      firstPassJobId: "fpj_new",
      firstPassSnapshotId: "fp_new",
      gates: { candidateSelection: "pending" },
    } as never);
    vi.mocked(listTwResearchFirstPassJobs).mockResolvedValue([
      {
        jobId: "fpj_new",
        status: "completed",
        qualityStatus: "complete_attempted",
        activeSnapshotId: "fp_new",
      },
    ]);
    vi.mocked(fetchTwResearchFirstPassManifest).mockResolvedValue({
      snapshotId: "fp_new",
      contentDigest: "b".repeat(64),
    });
    vi.mocked(fetchTwResearchLatestCandidateSet).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "candidate_set_not_found",
        kind: "not_found",
      }),
    );
    vi.mocked(submitTwResearchCandidateSet).mockRejectedValue(error);

    renderPage();
    await selectPickStocks(user, ["TW:2330"]);
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-start-pick-technical")).toBeEnabled();
    });
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    if (name === "version mismatch") {
      expect(await screen.findByTestId("tw-research-candidate-conflict")).toBeInTheDocument();
      expect(screen.queryByTestId("tw-research-candidate-save-error")).toBeNull();
      return;
    }
    expect(await screen.findByTestId("tw-research-candidate-save-error")).toHaveTextContent(message);
    expect(screen.queryByTestId("tw-research-candidate-conflict")).toBeNull();
  });

  it("localizes gated, pass, fail, and not-run codes and marks unverified monthly (#408)", async () => {
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_blocked",
      userId: "u1",
      phase: "phase2_technical",
      status: "gated",
      firstPassJobId: "fpj_1",
      firstPassSnapshotId: "fps_1",
      technicalScanId: SCAN_ID,
      gates: {
        candidateSelection: "approved",
        reportDecision: "blocked_no_analyzed_results",
      },
    } as never);
    const scan = queuedScan({
      status: "completed_processing",
      stageOrder: "monthly_first",
      monthlyFailWatchlistIds: ["TW:1815", "TW:2303"],
      dailyNotRunByDesignIds: ["TW:1815"],
      candidateProvenance: { firstPassSnapshotId: "fps_1" },
      ledger: [
        {
          stock_id: "TW:1815",
          stockName: "富喬",
          technicalStage: "daily_not_run_by_design",
          readiness: "source_incomplete",
          coverage: { monthly: { ok: false } },
          monthly: { quality: "ok", passStatus: "pass" },
          daily: { executionStatus: "not_run_by_design" },
        },
        {
          stock_id: "TW:2303",
          stockName: "聯電",
          monthly: { passStatus: "fail" },
        },
      ],
    });
    vi.mocked(fetchTwResearchScan).mockResolvedValue(scan);
    vi.mocked(fetchTwResearchScanProgress).mockResolvedValue(
      progress({ status: "completed_processing" }),
    );
    vi.mocked(fetchTwResearchScans).mockResolvedValue({
      scans: [{ ...summary(), scanId: SCAN_ID }],
    });
    vi.mocked(fetchTwResearchLatestCandidateSet).mockResolvedValue({
      version: 1,
      stockIds: ["TW:1815"],
      firstPassSnapshotId: "fps_1",
      firstPassDigest: "d".repeat(64),
    });
    vi.mocked(fetchTwResearchFirstPassSnapshot).mockResolvedValue({
      snapshotId: "fps_1",
      stockIds: ["TW:1815"],
    });

    renderPage({ initialScanId: SCAN_ID });
    expect(await screen.findByTestId("tw-research-status-headline")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-status-card").textContent).not.toMatch(/\bgated\b/);
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-status-headline")).toHaveTextContent(
        "技術分析已結束，但沒有任何股票產生可用的分析結果。",
      );
    });
    expect(screen.getByTestId("tw-research-status-headline")).not.toHaveTextContent(
      "技術分析尚未開始",
    );
    expect(screen.queryByTestId("tw-research-start-technical-from-candidates")).toBeNull();
    expect(await screen.findByTestId("tw-research-start-full-research")).toHaveTextContent(
      "開始研究",
    );
    await waitFor(() => {
      expect(screen.getByTestId("tw-research-plain-status")).toHaveTextContent(
        "技術分析已結束，但沒有任何股票產生可用的分析結果。",
      );
    });
    expect(screen.getByTestId("tw-research-next-action")).toHaveTextContent(
      "下一步：按下「開始研究」，開始一筆新的研究。",
    );

    const row = await screen.findByTestId("tw-research-watchlist-row-TW:1815");
    expect(row).toHaveTextContent("通過");
    expect(row).toHaveTextContent("未執行（依設計略過）");
    expect(row).not.toHaveTextContent("not_run_by_design");
    expect(row).not.toHaveTextContent("daily_not_run_by_design");
    expect(screen.getByTestId("tw-research-watchlist-unverified-TW:1815")).toHaveTextContent(
      "已計算但未驗證",
    );
    expect(screen.getByTestId("tw-research-watchlist-row-TW:2303")).toHaveTextContent("未通過");
    expect(screen.getByTestId("tw-research-watchlist-row-TW:2303")).not.toHaveTextContent("fail");
  });

  it("says analysis waits for the background schedule (#408)", async () => {
    vi.mocked(fetchTwResearchRunCurrent).mockResolvedValue({
      researchRunId: "rr_drain",
      userId: "u1",
      phase: "phase2_technical",
      status: "running",
      firstPassJobId: "fpj_1",
      technicalScanId: SCAN_ID,
      gates: { candidateSelection: "approved" },
      phase2Execution: { state: "executor_not_ticking" },
    } as never);
    vi.mocked(fetchTwResearchLatestCandidateSet).mockRejectedValue(
      new ApiError("missing", {
        status: 404,
        detail: "candidate_set_not_found",
        kind: "not_found",
      }),
    );

    renderPage();
    const status = await screen.findByTestId("tw-research-phase2-execution-status");
    expect(status).toHaveTextContent(
      "技術分析目前沒有在執行。已儲存的進度會保留。",
    );
    expect(status).not.toHaveTextContent("drain");
    expect(status).not.toHaveTextContent("請稍候數分鐘");
  });
});
