import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, useLanguage } from "../../app/i18n";
import {
  downloadTwResearchFirstPassArtifact,
  fetchTwResearchFirstPassArtifact,
  fetchTwResearchFirstPassPipeline,
  fetchTwResearchFirstPassSymbols,
  fetchTwResearchFirstPassTicks,
} from "../../services/api/twResearch";
import { TwResearchPipelinePanel } from "./TwResearchPipelinePanel";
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
} from "./twResearchPipeline.testFixtures";

vi.mock("../../services/api/twResearch", async () => {
  const actual = await vi.importActual<typeof import("../../services/api/twResearch")>(
    "../../services/api/twResearch",
  );
  return {
    ...actual,
    fetchTwResearchFirstPassPipeline: vi.fn(),
    fetchTwResearchFirstPassTicks: vi.fn(),
    fetchTwResearchFirstPassSymbols: vi.fn(),
    fetchTwResearchFirstPassArtifact: vi.fn(),
    downloadTwResearchFirstPassArtifact: vi.fn(),
  };
});

function PanelHarness({ activeSnapshotId }: { activeSnapshotId: string | null }) {
  const { t, language } = useLanguage();
  return (
    <TwResearchPipelinePanel
      jobId={FIXTURE_JOB_ID}
      activeSnapshotId={activeSnapshotId}
      t={t}
      language={language}
    />
  );
}

function renderPanel(activeSnapshotId: string | null = null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <LanguageProvider>
        <PanelHarness activeSnapshotId={activeSnapshotId} />
      </LanguageProvider>
    </QueryClientProvider>,
  );
}

function visibleText(container: HTMLElement) {
  const clone = container.cloneNode(true) as HTMLElement;
  clone
    .querySelectorAll('[data-testid="tw-research-advanced-details"]')
    .forEach((node) => node.remove());
  return clone.textContent ?? "";
}

async function openDetails(user: ReturnType<typeof userEvent.setup>) {
  const panel = await screen.findByTestId("tw-research-pipeline");
  const details = within(panel).getByTestId("tw-research-advanced-details");
  await user.click(details.querySelector("summary") as HTMLElement);
  return screen.findByTestId("tw-research-pipeline-technical");
}

beforeEach(() => {
  window.localStorage.setItem("stock-ticker-language", "zh-TW");
  vi.mocked(fetchTwResearchFirstPassTicks).mockResolvedValue({
    jobId: FIXTURE_JOB_ID,
    limit: 50,
    retentionPerJob: 500,
    ticks: [...fixtureTicks()].reverse(),
  });
  vi.mocked(fetchTwResearchFirstPassSymbols).mockResolvedValue(fixtureSymbols() as never);
  vi.mocked(fetchTwResearchFirstPassArtifact).mockImplementation(async (source) =>
    source.kind === "snapshot" ? fixtureSnapshotArtifact() : fixtureLiveArtifact(),
  );
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("TwResearchPipelinePanel", () => {
  it("is a closed technical disclosure that fetches and renders nothing until opened", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineMidRunMixed());
    const user = userEvent.setup();
    const { container } = renderPanel();

    const panel = await screen.findByTestId("tw-research-pipeline");
    const details = within(panel).getByTestId("tw-research-advanced-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.querySelector("summary")).toHaveTextContent("技術細節（供驗證使用）");
    expect(screen.queryByTestId("tw-research-pipeline-stages")).toBeNull();
    expect(screen.queryByTestId("tw-research-pipeline-execution")).toBeNull();
    expect(visibleText(container).trim()).toBe("");
    expect(fetchTwResearchFirstPassPipeline).not.toHaveBeenCalled();
    expect(fetchTwResearchFirstPassTicks).not.toHaveBeenCalled();

    await openDetails(user);
    expect(await screen.findByTestId("tw-research-pipeline-stages")).toBeInTheDocument();
    expect(fetchTwResearchFirstPassPipeline).toHaveBeenCalledTimes(1);
  });

  it("shows executor unavailable at 0/73 with separate execution and quality indicators", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineExecutorUnavailable());
    const user = userEvent.setup();
    renderPanel();
    await openDetails(user);

    const execution = await screen.findByTestId("tw-research-pipeline-execution");
    expect(execution).toHaveAttribute("data-state", "blocked");
    expect(execution).toHaveTextContent("自動收集無法使用");
    const quality = screen.getByTestId("tw-research-pipeline-quality");
    expect(quality).toHaveAttribute("data-state", "waiting");
    expect(quality).toHaveTextContent("等待中");
    expect(screen.getByTestId("tw-research-pipeline-coverage")).toHaveTextContent("0/73");
    expect(screen.queryByTestId("tw-research-pipeline-completed-note")).toBeNull();

    const stageList = screen.getByTestId("tw-research-pipeline-stages");
    expect(within(stageList).getAllByRole("listitem")).toHaveLength(5);
    expect(screen.getByTestId("tw-research-pipeline-stage-stock_collection")).toHaveAttribute(
      "data-state",
      "blocked",
    );
    expect(screen.getByTestId("tw-research-pipeline-stage-stock_collection")).toHaveTextContent(
      "0/73",
    );
  });

  it("renders state as text plus icon and omits timing the API did not return", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineMidRunMixed());
    const user = userEvent.setup();
    renderPanel();
    await openDetails(user);

    const collection = await screen.findByTestId("tw-research-pipeline-stage-stock_collection");
    expect(collection).toHaveAttribute("data-state", "running");
    expect(collection).toHaveTextContent("執行中");
    expect(collection.querySelector("svg[aria-hidden='true']")).not.toBeNull();
    expect(collection).toHaveTextContent("13/73");
    expect(collection).not.toHaveTextContent("開始");
    expect(collection).not.toHaveTextContent("耗時");

    const preflight = screen.getByTestId("tw-research-pipeline-stage-preflight");
    expect(preflight).toHaveTextContent("完成");
    expect(preflight).not.toHaveTextContent("開始");
    expect(preflight).not.toHaveTextContent("耗時");
  });

  it("never lets 'execution completed' read as complete evidence", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineCompletedWithPartials());
    const user = userEvent.setup();
    renderPanel();
    await openDetails(user);

    const execution = await screen.findByTestId("tw-research-pipeline-execution");
    expect(execution).toHaveAttribute("data-state", "success");
    const quality = screen.getByTestId("tw-research-pipeline-quality");
    expect(quality).toHaveAttribute("data-state", "partial");
    expect(quality).toHaveTextContent("部分完成");
    expect(screen.getByTestId("tw-research-pipeline-coverage")).toHaveTextContent("73/73");
    expect(screen.getByTestId("tw-research-pipeline-completed-note")).toBeInTheDocument();
  });

  it("lists ticks newest first with error outcomes as failed and token drains not called scheduled", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineMidRunMixed());
    const user = userEvent.setup();
    renderPanel();

    await openDetails(user);
    const table = await screen.findByTestId("tw-research-pipeline-ticks");
    const rows = await within(table).findAllByTestId(/^tw-research-pipeline-tick-\d+$/);
    expect(rows.map((row) => row.getAttribute("data-testid"))).toEqual([
      "tw-research-pipeline-tick-3",
      "tw-research-pipeline-tick-2",
      "tw-research-pipeline-tick-1",
    ]);
    expect(rows[0]).toHaveAttribute("data-state", "failed");
    expect(rows[0]).toHaveTextContent("失敗");
    expect(rows[0]).toHaveTextContent("error:RuntimeError");
    expect(rows[1]).toHaveAttribute("data-state", "success");
    expect(rows[1]).toHaveTextContent("41 秒");
    expect(rows[1]).toHaveTextContent("成功 1／部分 1／失敗 1");
    expect(rows[2]).toHaveAttribute("data-state", "waiting");

    const triggers = within(table).getAllByTestId("tw-research-pipeline-tick-trigger");
    expect(triggers[0]).toHaveTextContent("權杖授權的收集");
    expect(triggers[2]).toHaveTextContent("使用者");
    for (const trigger of triggers) expect(trigger).not.toHaveTextContent("排程");
    expect(fetchTwResearchFirstPassTicks).toHaveBeenCalledWith(FIXTURE_JOB_ID, 50);
  });

  it("shows P/E day files as not persisted / unknown in the source datasets", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineMidRunMixed());
    const user = userEvent.setup();
    renderPanel();

    await openDetails(user);
    const datasets = await screen.findByTestId("tw-research-pipeline-datasets");
    expect(within(datasets).getByTestId("tw-research-pipeline-dataset-institutional-TWSE")).toHaveTextContent(
      "2026-12-22",
    );
    expect(within(datasets).getByTestId("tw-research-pipeline-dataset-not-persisted")).toHaveTextContent(
      "未保存／未知",
    );
  });

  it("labels live artifacts as may-change and shows the SHA-256", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineMidRunMixed());
    const user = userEvent.setup();
    renderPanel(null);

    await openDetails(user);
    expect(await screen.findByTestId("tw-research-artifacts-source")).toHaveAttribute("data-kind", "live");
    await user.click(await screen.findByTestId("tw-research-artifact-view-TW:2330"));

    const viewer = await screen.findByTestId("tw-research-artifact-viewer");
    const label = await within(viewer).findByTestId("tw-research-artifact-label");
    expect(label).toHaveAttribute("data-kind", "live");
    expect(label).toHaveTextContent("即時－可能變動");
    expect(within(viewer).getByTestId("tw-research-artifact-updated")).toBeInTheDocument();
    expect(within(viewer).getByTestId("tw-research-artifact-sha")).toHaveTextContent(
      fixtureLiveArtifact().contentSha256 as string,
    );
    const json = within(viewer).getByTestId("tw-research-artifact-json") as HTMLTextAreaElement;
    expect(json.readOnly).toBe(true);
    expect(JSON.parse(json.value).mutability).toBe("live");
    expect(fetchTwResearchFirstPassArtifact).toHaveBeenCalledWith(
      { kind: "live", jobId: FIXTURE_JOB_ID },
      "TW:2330",
    );
  });

  it("uses the immutable snapshot artifact when the job has one", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineCompletedWithPartials());
    const user = userEvent.setup();
    renderPanel(FIXTURE_SNAPSHOT_ID);

    await openDetails(user);
    expect(await screen.findByTestId("tw-research-artifacts-source")).toHaveAttribute(
      "data-kind",
      "snapshot",
    );
    await user.click(await screen.findByTestId("tw-research-artifact-view-TW:2330"));
    const label = await screen.findByTestId("tw-research-artifact-label");
    expect(label).toHaveAttribute("data-kind", "snapshot");
    expect(screen.queryByTestId("tw-research-artifact-updated")).toBeNull();
    expect(fetchTwResearchFirstPassArtifact).toHaveBeenCalledWith(
      { kind: "snapshot", snapshotId: FIXTURE_SNAPSHOT_ID },
      "TW:2330",
    );
  });

  it("switches artifacts to the snapshot when a refreshed snapshot id arrives", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineCompletedWithPartials());
    const user = userEvent.setup();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const tree = (snapshotId: string | null) => (
      <QueryClientProvider client={client}>
        <LanguageProvider>
          <PanelHarness activeSnapshotId={snapshotId} />
        </LanguageProvider>
      </QueryClientProvider>
    );
    const { rerender } = render(tree(null));

    await openDetails(user);
    expect(await screen.findByTestId("tw-research-artifacts-source")).toHaveAttribute(
      "data-kind",
      "live",
    );

    rerender(tree(FIXTURE_SNAPSHOT_ID));
    await waitFor(() =>
      expect(screen.getByTestId("tw-research-artifacts-source")).toHaveAttribute(
        "data-kind",
        "snapshot",
      ),
    );
    await user.click(await screen.findByTestId("tw-research-artifact-view-TW:2330"));
    await waitFor(() =>
      expect(fetchTwResearchFirstPassArtifact).toHaveBeenCalledWith(
        { kind: "snapshot", snapshotId: FIXTURE_SNAPSHOT_ID },
        "TW:2330",
      ),
    );
  });

  it("downloads through the API and saves with the server filename", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockResolvedValue(pipelineCompletedWithPartials());
    vi.mocked(downloadTwResearchFirstPassArtifact).mockResolvedValue({
      blob: new Blob(["{}"], { type: "application/json" }),
      filename: "TW-2330-first-pass-fps_fixture_379b.json",
    });
    const createObjectURL = vi.fn(() => "blob:fixture");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const downloads: string[] = [];
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        downloads.push(this.download);
      });
    const user = userEvent.setup();
    renderPanel(FIXTURE_SNAPSHOT_ID);

    await openDetails(user);
    await user.click(await screen.findByTestId("tw-research-artifact-download-TW:2330"));
    await waitFor(() => expect(downloads).toEqual(["TW-2330-first-pass-fps_fixture_379b.json"]));
    expect(downloadTwResearchFirstPassArtifact).toHaveBeenCalledWith(
      { kind: "snapshot", snapshotId: FIXTURE_SNAPSHOT_ID },
      "TW:2330",
    );
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    clickSpy.mockRestore();
  });

  it("shows a clean unavailable message and keeps the raw error inside Advanced", async () => {
    vi.mocked(fetchTwResearchFirstPassPipeline).mockRejectedValue(new Error("pipeline_boom_detail"));
    const user = userEvent.setup();
    renderPanel();
    await openDetails(user);

    expect(await screen.findByTestId("tw-research-pipeline-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("tw-research-pipeline-execution")).toBeNull();
    const detail = screen.getByTestId("tw-research-pipeline-error-detail");
    expect(detail.closest('[data-testid="tw-research-advanced-details"]')).not.toBeNull();
  });
});
