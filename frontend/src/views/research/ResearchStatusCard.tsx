"use client";

import { Button, Stack, Tile } from "@carbon/react";
import type { ReactNode } from "react";

import { useLanguage } from "../../app/i18n";
import { AdvancedDetailsDisclosure } from "./ResearchInvestorSummary";
import type {
  ResearchStatusCardModel,
  ResearchStatusPrimaryAction,
} from "./researchStatusCardModel";
import type { TwResearchTranslationKey } from "./twResearchI18n";

const STEP_KEYS: Record<1 | 2 | 3 | 4, TwResearchTranslationKey> = {
  1: "research.tw.statusCard.step1",
  2: "research.tw.statusCard.step2",
  3: "research.tw.statusCard.step3",
  4: "research.tw.statusCard.step4",
};

const PRIMARY_TEST_ID: Partial<Record<ResearchStatusPrimaryAction, string>> = {
  start: "tw-research-start-full-research",
  resume: "tw-research-resume-research",
  start_technical: "tw-research-start-technical-from-candidates",
  go_to_selection: "tw-research-go-to-selection",
  view_results: "tw-research-view-results",
};

type Props = {
  model: ResearchStatusCardModel;
  actionsReady?: boolean;
  startDisabled: boolean;
  startTechnicalDisabled: boolean;
  resumeDisabled?: boolean;
  exportPending: boolean;
  examplePending: boolean;
  runId: string | null;
  jobId: string | null;
  executionTimestamps: string | null;
  browsedJobId: string | null;
  reportEvidenceText: string | null;
  exampleEvidenceText: string | null;
  startRetryHint: string | null;
  startOutcomeMessage: string | null;
  executionStatusMessage: string | null;
  technicalSummary: ReactNode;
  onPrimary: (action: ResearchStatusPrimaryAction) => void;
  onStartNew: () => void;
  onStop: () => void;
  onExportEvidence: () => void;
  onLoadExample: () => void;
};

function stepState(step: 1 | 2 | 3 | 4, current: 1 | 2 | 3 | 4): "done" | "current" | "upcoming" {
  if (step < current) return "done";
  if (step === current) return "current";
  return "upcoming";
}

export function ResearchStatusCard({
  model,
  actionsReady = true,
  startDisabled,
  startTechnicalDisabled,
  resumeDisabled = false,
  exportPending,
  examplePending,
  runId,
  jobId,
  executionTimestamps,
  browsedJobId,
  reportEvidenceText,
  exampleEvidenceText,
  startRetryHint,
  startOutcomeMessage,
  executionStatusMessage,
  technicalSummary,
  onPrimary,
  onStartNew,
  onStop,
  onExportEvidence,
  onLoadExample,
}: Props) {
  const { t } = useLanguage();
  const detail =
    model.detailKey === "research.tw.statusCard.terminalDetail"
      ? t(model.detailKey, { phase: t(model.detailParams.phase as TwResearchTranslationKey) })
      : t(model.detailKey, model.detailParams);
  const primaryDisabled =
    (model.primary?.action === "start" && startDisabled) ||
    (model.primary?.action === "resume" && resumeDisabled) ||
    (model.primary?.action === "start_technical" && startTechnicalDisabled);

  return (
    <Stack gap={4} data-testid="tw-research-status-card">
      <ol className="tw-research-step-bar" data-testid="tw-research-step-bar">
        {([1, 2, 3, 4] as const).map((step) => {
          const state = stepState(step, model.step);
          return (
            <li
              key={step}
              data-testid={`tw-research-step-${step}`}
              data-state={state}
              aria-current={state === "current" ? "step" : undefined}
            >
              <span aria-hidden="true">{state === "done" ? "✓" : step}</span>{" "}
              {t(STEP_KEYS[step])}
            </li>
          );
        })}
      </ol>

      <Tile data-testid="tw-research-status-card-body" data-tone={model.tone}>
        <Stack gap={3}>
          <p className="cds--label-01">
            {t("research.tw.statusCard.stepLabel", { step: String(model.step) })}
          </p>
          <h2 className="cds--productive-heading-03" data-testid="tw-research-status-headline">
            {t(model.headlineKey)}
          </h2>
          <p
            className="cds--body-compact-01"
            data-testid={
              executionStatusMessage
                ? "tw-research-execution-status"
                : "tw-research-status-detail"
            }
          >
            {detail}
          </p>
          {model.progress ? (
            <div data-testid="tw-research-status-progress">
              <p className="cds--helper-text-01">
                {t("research.tw.statusCard.progressLabel", {
                  done: String(model.progress.done),
                  total: String(model.progress.total),
                })}
              </p>
              <div
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={model.progress.total}
                aria-valuenow={model.progress.done}
                style={{
                  height: 8,
                  background: "var(--cds-border-subtle)",
                }}
              >
                <div
                  style={{
                    width: `${Math.min(100, (model.progress.done / Math.max(model.progress.total, 1)) * 100)}%`,
                    height: "100%",
                    background: "var(--cds-border-interactive)",
                  }}
                />
              </div>
            </div>
          ) : null}
          <Stack gap={2} orientation="horizontal">
            {actionsReady && model.primary ? (
              <Button
                kind="primary"
                size="sm"
                data-testid={PRIMARY_TEST_ID[model.primary.action]}
                disabled={primaryDisabled}
                onClick={() => onPrimary(model.primary!.action)}
              >
                {t(model.primary.labelKey)}
              </Button>
            ) : null}
            {actionsReady && model.canStartNew ? (
              <Button
                kind="secondary"
                size="sm"
                data-testid="tw-research-start-full-research"
                disabled={startDisabled}
                onClick={onStartNew}
              >
                {t("research.tw.statusCard.startNew")}
              </Button>
            ) : null}
          </Stack>
          {startRetryHint ? (
            <p className="cds--helper-text-01" data-testid="tw-research-start-retry-hint">
              {startRetryHint}
            </p>
          ) : null}
          {startOutcomeMessage ? (
            <p
              className="cds--helper-text-01"
              data-testid="tw-research-start-outcome"
              role="status"
            >
              {startOutcomeMessage}
            </p>
          ) : null}
        </Stack>
      </Tile>

      <AdvancedDetailsDisclosure
        titleKey="research.tw.statusCard.technicalTitle"
        hintKey="research.tw.statusCard.technicalHint"
      >
        {runId ? (
          <p className="cds--helper-text-01" data-testid="tw-research-phase-meta-advanced">
            {t("research.tw.phaseMetaAdvanced", {
              runId,
              jobId: jobId ?? "—",
            })}
          </p>
        ) : null}
        {executionTimestamps ? (
          <p
            className="cds--helper-text-01"
            data-testid="tw-research-execution-advanced-timestamps"
          >
            {executionTimestamps}
          </p>
        ) : null}
        {browsedJobId ? (
          <p className="cds--helper-text-01" data-testid="tw-research-browsed-job-advanced">
            {t("research.tw.browsedJobAdvanced", { jobId: browsedJobId })}
          </p>
        ) : null}
        {reportEvidenceText ? (
          <>
            <p className="cds--helper-text-01">{t("research.tw.evidencePackNote")}</p>
            <pre
              className="cds--body-compact-01"
              data-testid="tw-research-report-evidence"
              style={{ whiteSpace: "pre-wrap", maxHeight: 240, overflow: "auto" }}
            >
              {reportEvidenceText}
            </pre>
          </>
        ) : null}
        {technicalSummary}
      </AdvancedDetailsDisclosure>

      <AdvancedDetailsDisclosure
        titleKey="research.tw.statusCard.manageTitle"
        hintKey="research.tw.statusCard.manageHint"
      >
        <Stack gap={2} orientation="horizontal">
          <Button
            kind="tertiary"
            size="sm"
            disabled={exportPending}
            onClick={onExportEvidence}
          >
            {t("research.tw.exportReportEvidence")}
          </Button>
          {model.showStop ? (
            <Button
              size="sm"
              kind="ghost"
              data-testid="tw-research-stop-research"
              onClick={onStop}
            >
              {t("research.tw.cancelJob")}
            </Button>
          ) : null}
        </Stack>
        <div data-testid="tw-research-example-help">
          <p className="cds--helper-text-01">{t("research.tw.loadEvidenceExampleNote")}</p>
          <Button
            kind="ghost"
            size="sm"
            data-testid="tw-research-load-evidence-example"
            disabled={examplePending}
            onClick={onLoadExample}
          >
            {t("research.tw.loadEvidenceExample")}
          </Button>
          {exampleEvidenceText ? (
            <pre
              className="cds--body-compact-01"
              data-testid="tw-research-example-evidence"
              style={{ whiteSpace: "pre-wrap", maxHeight: 240, overflow: "auto" }}
            >
              {exampleEvidenceText}
            </pre>
          ) : null}
        </div>
      </AdvancedDetailsDisclosure>
    </Stack>
  );
}
