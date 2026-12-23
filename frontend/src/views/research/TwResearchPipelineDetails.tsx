"use client";

import {
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeader,
  TableRow,
  TextArea,
} from "@carbon/react";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import type {
  FirstPassArtifactSource,
  FirstPassPipeline,
  FirstPassSourceDataset,
} from "../../services/api/twResearch";
import { TwResearchArtifactBrowser } from "./TwResearchArtifactBrowser";
import { HORIZONTAL_SCROLL_STYLE, PipelineStateBadge } from "./TwResearchPipelineStages";
import { TwResearchTickHistory } from "./TwResearchTickHistory";
import {
  datasetLabelKey,
  isNotPersistedDataset,
  normalizeStageState,
  stageLabelKey,
  stageStateLabelKey,
  type ExecutionIndicator,
  type PipelineStageView,
  type QualityIndicator,
} from "./twResearchPipeline";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

function toDatasets(stage: PipelineStageView | undefined): FirstPassSourceDataset[] {
  const raw = stage?.evidence.datasets;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (item): item is FirstPassSourceDataset =>
      Boolean(item) && typeof item === "object" && typeof item.dataset === "string",
  );
}

function DatasetRow({ entry, t }: { entry: FirstPassSourceDataset; t: Translate }) {
  const labelKey = datasetLabelKey(entry.dataset);
  const label = labelKey ? t(labelKey) : entry.dataset;
  const testId = `tw-research-pipeline-dataset-${entry.dataset}-${entry.market}`;
  if (isNotPersistedDataset(entry)) {
    return (
      <TableRow data-testid={testId} data-state="unknown">
        <TableCell>{label}</TableCell>
        <TableCell>{entry.market}</TableCell>
        <TableCell colSpan={3} data-testid="tw-research-pipeline-dataset-not-persisted">
          {t("research.tw.pipeline.datasets.notPersisted")}
        </TableCell>
        <TableCell>
          <PipelineStateBadge state="unknown" label={t(stageStateLabelKey("unknown"))} />
        </TableCell>
        <TableCell>{entry.reason ?? "—"}</TableCell>
      </TableRow>
    );
  }
  const state = normalizeStageState(entry.state);
  const isMonthly = entry.dataset === "official_monthly_revenue";
  const latest = isMonthly ? entry.latestPeriod : entry.latestFinalDay;
  const rows = isMonthly ? entry.rowCount : entry.finalRowCount;
  return (
    <TableRow data-testid={testId} data-state={state}>
      <TableCell>{label}</TableCell>
      <TableCell>{entry.market}</TableCell>
      <TableCell>
        {latest ?? "—"}
        {!isMonthly && entry.expectedLatestFinalDay ? (
          <span className="cds--label-01" style={{ display: "block" }}>
            {t("research.tw.pipeline.datasets.expected", { day: entry.expectedLatestFinalDay })}
          </span>
        ) : null}
      </TableCell>
      <TableCell>{typeof rows === "number" ? rows : "—"}</TableCell>
      <TableCell>{typeof entry.revisionCount === "number" ? entry.revisionCount : "—"}</TableCell>
      <TableCell>
        <PipelineStateBadge state={state} label={t(stageStateLabelKey(state))} />
      </TableCell>
      <TableCell>{entry.reason ?? "—"}</TableCell>
    </TableRow>
  );
}

function SourceDatasetsTable({ stage, t }: { stage: PipelineStageView | undefined; t: Translate }) {
  const datasets = toDatasets(stage);
  const headers: TranslationKey[] = [
    "research.tw.pipeline.datasets.colDataset",
    "research.tw.pipeline.datasets.colMarket",
    "research.tw.pipeline.datasets.colLatestFinal",
    "research.tw.pipeline.datasets.colFinalRows",
    "research.tw.pipeline.datasets.colRevisions",
    "research.tw.pipeline.datasets.colState",
    "research.tw.pipeline.datasets.colReason",
  ];
  return (
    <section data-testid="tw-research-pipeline-datasets" aria-label={t("research.tw.pipeline.stage.sourceDatasets")}>
      <h4 className="cds--productive-heading-02">{t("research.tw.pipeline.stage.sourceDatasets")}</h4>
      <p className="cds--helper-text-01">{t("research.tw.pipeline.datasets.finalOnlyNote")}</p>
      {datasets.length === 0 ? (
        <p className="cds--helper-text-01">{t("research.tw.pipeline.datasets.empty")}</p>
      ) : (
        <div style={HORIZONTAL_SCROLL_STYLE}>
          <TableContainer style={{ minWidth: 720 }}>
            <Table size="sm" useZebraStyles>
              <TableHead>
                <TableRow>
                  {headers.map((key) => (
                    <TableHeader key={key}>{t(key)}</TableHeader>
                  ))}
                </TableRow>
              </TableHead>
              <TableBody>
                {datasets.map((entry) => (
                  <DatasetRow key={`${entry.dataset}-${entry.market}`} entry={entry} t={t} />
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </div>
      )}
    </section>
  );
}

/** Advanced-only drill-down: raw reasons, datasets, tick history, artifacts, raw JSON. */
export function TwResearchPipelineDetails({
  jobId,
  pipeline,
  stages,
  execution,
  quality,
  artifactSource,
  t,
  language,
}: {
  jobId: string;
  pipeline: FirstPassPipeline | null;
  stages: PipelineStageView[];
  execution: ExecutionIndicator;
  quality: QualityIndicator;
  artifactSource: FirstPassArtifactSource;
  t: Translate;
  language: AppLanguage;
}) {
  return (
    <Stack gap={5} data-testid="tw-research-pipeline-details">
      <div>
        <p className="cds--helper-text-01" data-testid="tw-research-pipeline-identity">
          {t("research.tw.pipeline.identity", {
            jobId,
            runId: pipeline?.researchRunId ?? "—",
          })}
        </p>
        <p className="cds--helper-text-01" data-testid="tw-research-pipeline-raw-states">
          {t("research.tw.pipeline.rawStates", {
            execution: execution.rawState ?? "—",
            quality: quality.qualityStatus ?? "—",
          })}
        </p>
        <p className="cds--helper-text-01">{t("research.tw.pipeline.schedulerUnknown")}</p>
      </div>
      {pipeline ? (
        <section aria-label={t("research.tw.pipeline.reasonsTitle")}>
          <h4 className="cds--productive-heading-02">{t("research.tw.pipeline.reasonsTitle")}</h4>
          <ul>
            {stages.map((stage) => (
              <li key={stage.key} data-testid={`tw-research-pipeline-reason-${stage.key}`}>
                <span className="cds--body-compact-01">{t(stageLabelKey(stage.key))}: </span>
                <span className="cds--body-compact-01">{t(stageStateLabelKey(stage.state))}</span>
                <span className="cds--label-01">
                  {" · "}
                  {stage.missing
                    ? t("research.tw.pipeline.stageMissing")
                    : t("research.tw.pipeline.stageReason", { reason: stage.reason ?? "—" })}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {pipeline ? (
        <SourceDatasetsTable stage={stages.find((stage) => stage.key === "source_datasets")} t={t} />
      ) : null}
      <TwResearchTickHistory jobId={jobId} t={t} language={language} />
      <TwResearchArtifactBrowser jobId={jobId} source={artifactSource} t={t} language={language} />
      {pipeline ? (
        <TextArea
          id="tw-research-pipeline-json"
          data-testid="tw-research-pipeline-json"
          labelText={t("research.tw.pipeline.jsonLabel")}
          value={JSON.stringify(pipeline, null, 2)}
          readOnly
          rows={8}
        />
      ) : null}
    </Stack>
  );
}
