"use client";

import { Button, InlineLoading } from "@carbon/react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import { fetchTwResearchFirstPassPipeline } from "../../services/api/twResearch";
import { AdvancedDetailsDisclosure } from "./ResearchInvestorSummary";
import { TwResearchPipelineDetails } from "./TwResearchPipelineDetails";
import { PipelineStateBadge, TwResearchPipelineStages } from "./TwResearchPipelineStages";
import { describeResearchFailure } from "./twResearchFormat";
import {
  artifactSourceFor,
  executionIndicator,
  pipelineStageViews,
  qualityIndicator,
} from "./twResearchPipeline";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

const POLLING_EXECUTION_STATES = new Set([
  "actively_collecting",
  "between_batches",
  "waiting_for_retry",
  "execution_authorized",
]);

/**
 * Collapsed technical details for verification (owner rule on #379: the default
 * view stays plain language). Nothing is fetched or rendered until it is opened.
 */
export function TwResearchPipelinePanel({
  jobId,
  activeSnapshotId,
  t,
  language,
}: {
  jobId: string;
  activeSnapshotId: string | null;
  t: Translate;
  language: AppLanguage;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div data-testid="tw-research-pipeline">
      <AdvancedDetailsDisclosure
        titleKey="research.tw.pipeline.detailsTitle"
        hintKey="research.tw.pipeline.detailsHint"
        onToggle={setOpen}
      >
        {open ? (
          <PipelineTechnicalDetails
            jobId={jobId}
            activeSnapshotId={activeSnapshotId}
            t={t}
            language={language}
          />
        ) : null}
      </AdvancedDetailsDisclosure>
    </div>
  );
}

function PipelineTechnicalDetails({
  jobId,
  activeSnapshotId,
  t,
  language,
}: {
  jobId: string;
  activeSnapshotId: string | null;
  t: Translate;
  language: AppLanguage;
}) {
  const pipelineQuery = useQuery({
    queryKey: ["tw-research-first-pass-pipeline", jobId],
    queryFn: () => fetchTwResearchFirstPassPipeline(jobId),
    retry: false,
    staleTime: 10_000,
    refetchInterval: (query) => {
      const state = query.state.data?.executionStatus?.state;
      return typeof state === "string" && POLLING_EXECUTION_STATES.has(state) ? 30_000 : false;
    },
    refetchIntervalInBackground: false,
  });
  const pipeline = pipelineQuery.data ?? null;
  const stages = pipelineStageViews(pipeline);
  const execution = executionIndicator(pipeline);
  const quality = qualityIndicator(pipeline);
  const coverage = quality.coverage;

  return (
    <div data-testid="tw-research-pipeline-technical">
      {pipelineQuery.isLoading ? (
        <InlineLoading description={t("research.tw.pipeline.loading")} status="active" />
      ) : null}
      {pipelineQuery.isError ? (
        <div>
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-unavailable">
            {t("research.tw.pipeline.unavailable")}
          </p>
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-error-detail">
            {t("research.tw.pipeline.errorDetail", {
              detail: describeResearchFailure(pipelineQuery.error),
            })}
          </p>
          <Button
            kind="ghost"
            size="sm"
            data-testid="tw-research-pipeline-reload"
            onClick={() => void pipelineQuery.refetch()}
          >
            {t("research.tw.pipeline.reload")}
          </Button>
        </div>
      ) : null}
      {pipeline ? (
        <>
          <div
            data-testid="tw-research-pipeline-indicators"
            style={{ display: "flex", flexWrap: "wrap", gap: "8px 24px", margin: "8px 0" }}
          >
            <div>
              <p className="cds--label-01">{t("research.tw.pipeline.executionLabel")}</p>
              <PipelineStateBadge
                testId="tw-research-pipeline-execution"
                state={execution.iconState}
                label={t(execution.labelKey)}
              />
            </div>
            <div>
              <p className="cds--label-01">{t("research.tw.pipeline.qualityLabel")}</p>
              <PipelineStateBadge
                testId="tw-research-pipeline-quality"
                state={quality.state}
                label={t(quality.labelKey)}
              />
              {coverage ? (
                <p className="cds--helper-text-01" data-testid="tw-research-pipeline-coverage">
                  {t("research.tw.pipeline.qualityCoverage", {
                    attempted: coverage.attempted,
                    total: coverage.universeSize,
                    ok: coverage.ok,
                    partial: coverage.partial,
                    failed: coverage.failed,
                    pending: coverage.pending,
                  })}
                </p>
              ) : null}
            </div>
          </div>
          {execution.finished && quality.state !== "success" ? (
            <p className="cds--helper-text-01" data-testid="tw-research-pipeline-completed-note">
              {t("research.tw.pipeline.completedNotComplete")}
            </p>
          ) : null}
          <TwResearchPipelineStages stages={stages} t={t} language={language} />
          <TwResearchPipelineDetails
            jobId={jobId}
            pipeline={pipeline}
            stages={stages}
            execution={execution}
            quality={quality}
            artifactSource={artifactSourceFor(jobId, activeSnapshotId)}
            t={t}
            language={language}
          />
        </>
      ) : null}
    </div>
  );
}
