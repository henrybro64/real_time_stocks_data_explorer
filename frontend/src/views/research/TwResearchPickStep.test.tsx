import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider } from "../../app/i18n";
import { ApiError } from "../../services/api/client";
import {
  fetchTwResearchCandidateSet,
  fetchTwResearchFirstPassSymbols,
} from "../../services/api/twResearch";
import { twResearchMessages } from "./twResearchI18n";
import { TwResearchPickStep, type TwResearchPickStepProps } from "./TwResearchPickStep";

vi.mock("../../services/api/twResearch", async () => {
  const actual = await vi.importActual<typeof import("../../services/api/twResearch")>(
    "../../services/api/twResearch",
  );
  return {
    ...actual,
    fetchTwResearchFirstPassSymbols: vi.fn(),
    fetchTwResearchCandidateSet: vi.fn(),
  };
});

const t = (key: string, params?: Record<string, string | number>) => {
  const template = twResearchMessages("zh-TW")[key as keyof ReturnType<typeof twResearchMessages>] ?? key;
  return template.replace(/\{(\w+)\}/g, (_, name: string) => String(params?.[name] ?? ""));
};

const SYMBOLS = {
  total: 2,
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
      status: "partial",
      sectorThemeKeys: ["tw-semiconductor"],
    },
  ],
};

function renderPick(overrides: Partial<TwResearchPickStepProps> = {}) {
  window.localStorage.setItem("stock-ticker-language", "zh-TW");
  const saveCandidates = vi.fn(async (stockIds: string[]) => ({
    version: 2,
    stockIds,
    firstPassSnapshotId: "snap_a",
  }));
  const startTechnical = vi.fn(async () => ({ scanId: "scan_1" }));
  const refreshLatestCandidateSet = vi.fn(async () => ({
    version: 3,
    stockIds: ["TW:2454"],
    firstPassSnapshotId: "snap_a",
  }));
  const onCandidateSetSaved = vi.fn();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const props: TwResearchPickStepProps = {
    t,
    language: "zh-TW",
    researchUiStage: "awaiting_candidate_selection",
    run: {
      researchRunId: "rr_1",
      userId: "u1",
      phase: "awaiting_analyst_candidate_selection",
      status: "gated",
      firstPassJobId: "fpj_run",
      firstPassSnapshotId: "snap_a",
      gates: { candidateSelection: "pending" },
    },
    pickJobId: "fpj_run",
    snapshotReason: null,
    onRetryDigest: vi.fn(),
    snapshotId: "snap_a",
    candidateSetVersion: 1,
    latestCandidateSet: null,
    candidateApproved: false,
    candidateSetText: "",
    saveCandidates,
    startTechnical,
    refreshLatestCandidateSet,
    onCandidateSetSaved,
    ...overrides,
  };
  const ui = (next: TwResearchPickStepProps) => (
    <QueryClientProvider client={client}>
      <LanguageProvider>
        <TwResearchPickStep {...next} />
      </LanguageProvider>
    </QueryClientProvider>
  );
  const view = render(ui(props));
  return {
    ...view,
    props,
    rerenderPick: (next: Partial<TwResearchPickStepProps>) => view.rerender(ui({ ...props, ...next })),
    saveCandidates,
    startTechnical,
    refreshLatestCandidateSet,
    onCandidateSetSaved,
  };
}

describe("TwResearchPickStep", () => {
  beforeEach(() => {
    vi.mocked(fetchTwResearchFirstPassSymbols).mockResolvedValue(SYMBOLS);
    vi.mocked(fetchTwResearchCandidateSet).mockReset();
  });

  it("selects a stock, shows a chip, and puts N in the button label", async () => {
    const user = userEvent.setup();
    renderPick();
    const row = await screen.findByTestId("tw-research-pick-row-TW:2330");
    await user.click(within(row).getByRole("checkbox"));
    expect(await screen.findByTestId("tw-research-pick-chip-TW:2330")).toHaveTextContent("台積電 (2330)");
    expect(screen.getByTestId("tw-research-start-pick-technical")).toHaveTextContent(
      "開始技術分析（1 檔）",
    );
  });

  it("saves the selection and then starts technical analysis", async () => {
    const user = userEvent.setup();
    const { saveCandidates, startTechnical } = renderPick();
    const row = await screen.findByTestId("tw-research-pick-row-TW:2303");
    await user.click(within(row).getByRole("checkbox"));
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    await waitFor(() => {
      expect(saveCandidates).toHaveBeenCalledWith(["TW:2303"], 1);
    });
    await waitFor(() => {
      expect(startTechnical).toHaveBeenCalledWith(2);
    });
    expect(saveCandidates.mock.invocationCallOrder[0]).toBeLessThan(
      startTechnical.mock.invocationCallOrder[0],
    );
  });

  it("shows the start error and does not claim analysis started when start fails after save", async () => {
    const user = userEvent.setup();
    const startTechnical = vi.fn(async () => {
      throw new Error("start_failed");
    });
    renderPick({ startTechnical });
    const row = await screen.findByTestId("tw-research-pick-row-TW:2330");
    await user.click(within(row).getByRole("checkbox"));
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    expect(await screen.findByTestId("tw-research-pick-start-error")).toHaveTextContent(
      "技術分析尚未開始",
    );
    expect(screen.queryByText(/技術分析正在進行/)).toBeNull();
  });

  it("shows the plain start-error reason for a research-run version mismatch", async () => {
    const user = userEvent.setup();
    const startTechnical = vi.fn(async () => {
      throw new ApiError("conflict", {
        status: 409,
        detail: JSON.stringify({
          error: "candidate_set_version_mismatch_with_research_run",
        }),
        kind: "validation",
        body: { detail: { error: "candidate_set_version_mismatch_with_research_run" } },
      });
    });
    renderPick({ startTechnical });
    const row = await screen.findByTestId("tw-research-pick-row-TW:2330");
    await user.click(within(row).getByRole("checkbox"));
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    expect(await screen.findByTestId("tw-research-pick-start-error")).toHaveTextContent(
      "這筆研究使用的核准版本不同",
    );
    expect(screen.queryByText(/技術分析正在進行/)).toBeNull();
  });

  it("disables checkboxes in read-only mode and shows the submitted set", async () => {
    renderPick({
      run: {
        researchRunId: "rr_1",
        userId: "u1",
        phase: "phase2_technical",
        status: "running",
        firstPassJobId: "fpj_run",
        technicalScanId: "scan_1",
        gates: { candidateSelection: "approved" },
      },
      latestCandidateSet: { stockIds: ["TW:2330"], firstPassSnapshotId: "snap_a", version: 2 },
      candidateApproved: true,
    });
    const row = await screen.findByTestId("tw-research-pick-row-TW:2330");
    expect(within(row).getByRole("checkbox")).toBeDisabled();
    expect(screen.getByTestId("tw-research-pick-readonly-note")).toHaveTextContent(
      "已送出分析；要改選請開始新的研究",
    );
    expect(screen.getByTestId("tw-research-pick-chip-TW:2330")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-start-pick-technical")).toBeNull();
    expect(screen.queryByTestId("tw-research-candidate-conflict")).toBeNull();
  });

  it("shows the run's submitted candidate set in read-only chips", async () => {
    vi.mocked(fetchTwResearchCandidateSet).mockResolvedValue({
      stockIds: ["TW:2303"],
      firstPassSnapshotId: "snap_a",
      version: 2,
    });
    renderPick({
      run: {
        researchRunId: "rr_1",
        userId: "u1",
        phase: "phase2_technical",
        status: "running",
        firstPassJobId: "fpj_run",
        technicalScanId: "scan_1",
        candidateSetId: "cs_run",
        candidateSetVersion: 2,
        gates: { candidateSelection: "approved" },
      },
      latestCandidateSet: { stockIds: ["TW:2330"], firstPassSnapshotId: "snap_a", version: 9 },
      candidateApproved: true,
    });
    expect(await screen.findByTestId("tw-research-pick-chip-TW:2303")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-pick-chip-TW:2330")).toBeNull();
    expect(fetchTwResearchCandidateSet).toHaveBeenCalledWith("cs_run", 2);
  });

  it("offers both conflict actions after a version mismatch", async () => {
    const user = userEvent.setup();
    const saveCandidates = vi.fn(async () => {
      throw new ApiError("conflict", {
        status: 409,
        detail: "version_mismatch",
        kind: "validation",
      });
    });
    renderPick({ saveCandidates });
    const row = await screen.findByTestId("tw-research-pick-row-TW:2330");
    await user.click(within(row).getByRole("checkbox"));
    await user.click(screen.getByTestId("tw-research-start-pick-technical"));
    expect(await screen.findByTestId("tw-research-candidate-conflict")).toBeInTheDocument();
    expect(screen.getByTestId("tw-research-candidate-use-server")).toHaveTextContent(
      "使用伺服器的選取",
    );
    expect(screen.getByTestId("tw-research-candidate-keep-mine")).toHaveTextContent(
      "保留我的選取並重新送出",
    );
  });

  it("loads symbols from the run-owned job id", async () => {
    renderPick({ pickJobId: "fpj_run" });
    await waitFor(() => {
      expect(fetchTwResearchFirstPassSymbols).toHaveBeenCalledWith("fpj_run", { limit: 200 });
    });
    expect(fetchTwResearchFirstPassSymbols).not.toHaveBeenCalledWith(
      "fpj_hist",
      expect.anything(),
    );
  });

  it("reloads checklist symbols when collection finishes and a snapshot appears", async () => {
    vi.mocked(fetchTwResearchFirstPassSymbols).mockResolvedValueOnce({ total: 0, records: [] });
    const { rerenderPick } = renderPick({
      snapshotId: null,
      run: {
        researchRunId: "rr_1",
        userId: "u1",
        phase: "phase1_first_pass",
        status: "running",
        firstPassJobId: "fpj_run",
      },
    });
    expect(await screen.findByTestId("tw-research-pick-empty")).toBeInTheDocument();
    vi.mocked(fetchTwResearchFirstPassSymbols).mockResolvedValue(SYMBOLS);
    rerenderPick({
      snapshotId: "snap_a",
      run: {
        researchRunId: "rr_1",
        userId: "u1",
        phase: "awaiting_analyst_candidate_selection",
        status: "gated",
        firstPassJobId: "fpj_run",
        firstPassSnapshotId: "snap_a",
      },
    });
    expect(await screen.findByTestId("tw-research-pick-row-TW:2330")).toBeInTheDocument();
  });

  it("clears the checklist draft when the research run identity changes", async () => {
    const user = userEvent.setup();
    const { rerenderPick, props } = renderPick();
    const row = await screen.findByTestId("tw-research-pick-row-TW:2330");
    await user.click(within(row).getByRole("checkbox"));
    expect(await screen.findByTestId("tw-research-pick-chip-TW:2330")).toBeInTheDocument();
    rerenderPick({
      run: { ...props.run!, researchRunId: "rr_2" },
      snapshotId: "snap_b",
    });
    await waitFor(() => {
      expect(screen.queryByTestId("tw-research-pick-chip-TW:2330")).toBeNull();
    });
  });
});
