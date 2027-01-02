import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { LanguageProvider } from "../../app/i18n";
import { ResearchStatusCard } from "./ResearchStatusCard";
import { researchStatusCardModel } from "./researchStatusCardModel";

function renderCard(
  model: ReturnType<typeof researchStatusCardModel>,
  overrides?: Partial<Parameters<typeof ResearchStatusCard>[0]>,
) {
  window.localStorage.setItem("stock-ticker-language", "zh-TW");
  const onStartNew = vi.fn();
  const view = render(
    <LanguageProvider>
      <ResearchStatusCard
        model={model}
        startDisabled={false}
        startTechnicalDisabled={false}
        exportPending={false}
        examplePending={false}
        runId="rr_1"
        jobId="fpj_1"
        executionTimestamps={null}
        browsedJobId={null}
        reportEvidenceText={null}
        exampleEvidenceText={null}
        startRetryHint={null}
        startOutcomeMessage={null}
        executionStatusMessage={null}
        technicalSummary={null}
        onPrimary={vi.fn()}
        onStartNew={onStartNew}
        onStop={vi.fn()}
        onExportEvidence={vi.fn()}
        onLoadExample={vi.fn()}
        {...overrides}
      />
    </LanguageProvider>,
  );
  return { ...view, onStartNew };
}

describe("ResearchStatusCard", () => {
  it("renders at most one primary button", () => {
    const model = researchStatusCardModel({
      run: null,
      uiStage: "select_scope",
      progress: null,
      executionStatusMessage: null,
      executionState: null,
      runIsActive: false,
    });
    const { container } = renderCard(model);
    expect(container.querySelectorAll(".cds--btn--primary")).toHaveLength(1);
  });

  it("shows Stop only when showStop is true", async () => {
    const user = userEvent.setup();
    const collecting = researchStatusCardModel({
      run: {
        researchRunId: "rr_1",
        userId: "u1",
        phase: "phase1_first_pass",
        status: "running",
        firstPassJobId: "fpj_1",
      },
      uiStage: "collecting",
      progress: { processedCount: 2, universeSize: 4 },
      executionStatusMessage: null,
      executionState: null,
      runIsActive: true,
    });
    const { rerender } = renderCard(collecting);
    expect(screen.getByTestId("tw-research-stop-research")).not.toBeVisible();
    await user.click(screen.getByText("管理"));
    expect(screen.getByTestId("tw-research-stop-research")).toBeVisible();

    rerender(
      <LanguageProvider>
        <ResearchStatusCard
          model={{ ...collecting, showStop: false }}
          startDisabled={false}
          startTechnicalDisabled={false}
          exportPending={false}
          examplePending={false}
          runId="rr_1"
          jobId="fpj_1"
          executionTimestamps={null}
          browsedJobId={null}
          reportEvidenceText={null}
          exampleEvidenceText={null}
          startRetryHint={null}
          startOutcomeMessage={null}
          executionStatusMessage={null}
          technicalSummary={null}
          onPrimary={vi.fn()}
          onStartNew={vi.fn()}
          onStop={vi.fn()}
          onExportEvidence={vi.fn()}
          onLoadExample={vi.fn()}
        />
      </LanguageProvider>,
    );
    expect(screen.queryByTestId("tw-research-stop-research")).toBeNull();
  });

  it("opens confirmation before start-new calls the mutation", async () => {
    const user = userEvent.setup();
    const mutate = vi.fn();
    function Harness() {
      const [open, setOpen] = useState(false);
      const model = researchStatusCardModel({
        run: {
          researchRunId: "rr_done",
          userId: "u1",
          phase: "awaiting_analyst_report_decision",
          status: "evidence_ready",
        },
        uiStage: "results",
        progress: null,
        executionStatusMessage: null,
        executionState: null,
        runIsActive: false,
      });
      return (
        <LanguageProvider>
          <ResearchStatusCard
            model={model}
            startDisabled={false}
            startTechnicalDisabled={false}
            exportPending={false}
            examplePending={false}
            runId="rr_done"
            jobId={null}
            executionTimestamps={null}
            browsedJobId={null}
            reportEvidenceText={null}
            exampleEvidenceText={null}
            startRetryHint={null}
            startOutcomeMessage={null}
            executionStatusMessage={null}
            technicalSummary={null}
            onPrimary={vi.fn()}
            onStartNew={() => setOpen(true)}
            onStop={vi.fn()}
            onExportEvidence={vi.fn()}
            onLoadExample={vi.fn()}
          />
          {open ? (
            <button type="button" onClick={() => mutate()}>
              確認開始
            </button>
          ) : null}
        </LanguageProvider>
      );
    }
    render(<Harness />);
    await user.click(screen.getByTestId("tw-research-start-full-research"));
    expect(mutate).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "確認開始" }));
    expect(mutate).toHaveBeenCalledTimes(1);
  });
});
