"use client";

import {
  CheckmarkFilled,
  ErrorFilled,
  HelpFilled,
  InProgress,
  Locked,
  PendingFilled,
  WarningAltFilled,
} from "@carbon/icons-react";
import { Tile } from "@carbon/react";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import type { FirstPassPipelineStageState } from "../../services/api/twResearch";
import { formatTaipeiDateTime } from "./researchStatusCopy";
import {
  formatDurationMs,
  parseApiTimestamp,
  stageLabelKey,
  stageStateLabelKey,
  type PipelineStageView,
} from "./twResearchPipeline";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

const STATE_ICONS: Record<FirstPassPipelineStageState, { Icon: typeof CheckmarkFilled; color: string }> = {
  success: { Icon: CheckmarkFilled, color: "var(--cds-support-success, #24a148)" },
  running: { Icon: InProgress, color: "var(--cds-support-info, #0f62fe)" },
  waiting: { Icon: PendingFilled, color: "var(--cds-icon-secondary, #6f6f6f)" },
  partial: { Icon: WarningAltFilled, color: "var(--cds-support-warning, #b28600)" },
  failed: { Icon: ErrorFilled, color: "var(--cds-support-error, #da1e28)" },
  blocked: { Icon: Locked, color: "var(--cds-support-error, #da1e28)" },
  unknown: { Icon: HelpFilled, color: "var(--cds-icon-secondary, #6f6f6f)" },
};

/** Wide tables scroll inside the panel; `contain` stops their min-content width widening the page. */
export const HORIZONTAL_SCROLL_STYLE = { overflowX: "auto", contain: "inline-size" } as const;

/** Icon plus state text; colour is never the only signal. */
export function PipelineStateBadge({
  state,
  label,
  testId,
}: {
  state: FirstPassPipelineStageState;
  label: string;
  testId?: string;
}) {
  const { Icon, color } = STATE_ICONS[state];
  return (
    <span
      data-testid={testId}
      data-state={state}
      style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
    >
      <Icon size={16} aria-hidden style={{ fill: color, flexShrink: 0 }} />
      <span className="cds--body-compact-01">{label}</span>
    </span>
  );
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function StageTile({
  stage,
  index,
  t,
  language,
}: {
  stage: PipelineStageView;
  index: number;
  t: Translate;
  language: AppLanguage;
}) {
  const locale = language === "en" ? "en-US" : "zh-TW";
  const duration = formatDurationMs(stage.durationMs, t);
  const processed = numberOrNull(stage.evidence.processedCount);
  const universe = numberOrNull(stage.evidence.universeSize);
  const lastProgressAt =
    stage.key === "stock_collection" ? parseApiTimestamp(stage.evidence.lastProgressAt) : null;
  return (
    <li style={{ listStyle: "none", minWidth: 0 }}>
      <Tile
        data-testid={`tw-research-pipeline-stage-${stage.key}`}
        data-state={stage.state}
        style={{ height: "100%", padding: 12 }}
      >
        <p className="cds--label-01">
          {t("research.tw.pipeline.stageNumber", { n: index + 1 })}
        </p>
        <h4 className="cds--productive-heading-01" style={{ marginBottom: 6 }}>
          {t(stageLabelKey(stage.key))}
        </h4>
        <PipelineStateBadge state={stage.state} label={t(stageStateLabelKey(stage.state))} />
        {stage.key === "stock_collection" && processed !== null && universe !== null ? (
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-stage-processed">
            {t("research.tw.pipeline.processedOf", { processed, total: universe })}
          </p>
        ) : null}
        {lastProgressAt ? (
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-stage-last-progress">
            {t("research.tw.pipeline.lastProgressAt", {
              time: formatTaipeiDateTime(lastProgressAt, locale),
            })}
          </p>
        ) : null}
        {stage.startedAt ? (
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-stage-started">
            {t("research.tw.pipeline.startedAt", {
              time: formatTaipeiDateTime(stage.startedAt, locale),
            })}
          </p>
        ) : null}
        {stage.finishedAt ? (
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-stage-finished">
            {t("research.tw.pipeline.finishedAt", {
              time: formatTaipeiDateTime(stage.finishedAt, locale),
            })}
          </p>
        ) : null}
        {duration ? (
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-stage-duration">
            {t("research.tw.pipeline.duration", { duration })}
          </p>
        ) : null}
      </Tile>
    </li>
  );
}

/** Five run-level stages; wraps into rows on narrow screens. */
export function TwResearchPipelineStages({
  stages,
  t,
  language,
}: {
  stages: PipelineStageView[];
  t: Translate;
  language: AppLanguage;
}) {
  return (
    <ol
      data-testid="tw-research-pipeline-stages"
      aria-label={t("research.tw.pipeline.stagesLabel")}
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 140px), 1fr))",
        gap: 8,
        margin: 0,
        padding: 0,
      }}
    >
      {stages.map((stage, index) => (
        <StageTile key={stage.key} stage={stage} index={index} t={t} language={language} />
      ))}
    </ol>
  );
}
