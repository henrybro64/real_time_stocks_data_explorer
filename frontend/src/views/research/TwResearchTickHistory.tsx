"use client";

import {
  Button,
  InlineLoading,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeader,
  TableRow,
} from "@carbon/react";
import { useQuery } from "@tanstack/react-query";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import { fetchTwResearchFirstPassTicks, type FirstPassTick } from "../../services/api/twResearch";
import { formatTaipeiDateTime } from "./researchStatusCopy";
import { HORIZONTAL_SCROLL_STYLE, PipelineStateBadge } from "./TwResearchPipelineStages";
import { describeResearchFailure } from "./twResearchFormat";
import {
  formatDurationMs,
  parseApiTimestamp,
  stageStateLabelKey,
  tickOutcomeState,
  tickTriggerLabelKey,
} from "./twResearchPipeline";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

export const TICK_HISTORY_LIMIT = 50;

function formatProviders(providers: FirstPassTick["providerDiagnostics"]): string {
  if (!providers || typeof providers !== "object") return "—";
  const parts = Object.entries(providers).map(([provider, counters]) => {
    const values = Object.entries(counters ?? {})
      .filter(([, value]) => typeof value === "number")
      .map(([name, value]) => `${name} ${value}`)
      .join(", ");
    return values ? `${provider}: ${values}` : provider;
  });
  return parts.length ? parts.join(" · ") : "—";
}

function TickRow({ tick, t, locale }: { tick: FirstPassTick; t: Translate; locale: string }) {
  const state = tickOutcomeState(tick.outcome);
  const startedAt = parseApiTimestamp(tick.startedAt);
  const finishedAt = parseApiTimestamp(tick.finishedAt);
  const duration = formatDurationMs(tick.durationMs, t);
  const symbols = Array.isArray(tick.batchIds) ? tick.batchIds.length : null;
  return (
    <TableRow data-testid={`tw-research-pipeline-tick-${tick.id}`} data-state={state}>
      <TableCell>{startedAt ? formatTaipeiDateTime(startedAt, locale) : "—"}</TableCell>
      <TableCell>{finishedAt ? formatTaipeiDateTime(finishedAt, locale) : "—"}</TableCell>
      <TableCell>{duration ?? "—"}</TableCell>
      <TableCell>
        <PipelineStateBadge state={state} label={t(stageStateLabelKey(state))} />
        <span className="cds--label-01" style={{ display: "block" }}>
          {tick.outcome}
        </span>
      </TableCell>
      <TableCell>{symbols ?? "—"}</TableCell>
      <TableCell>
        {t("research.tw.pipeline.ticks.counts", {
          ok: tick.counts?.ok ?? 0,
          partial: tick.counts?.partial ?? 0,
          failed: tick.counts?.failed ?? 0,
        })}
      </TableCell>
      <TableCell>
        {tick.budgetStopped
          ? t("research.tw.pipeline.yes")
          : t("research.tw.pipeline.no")}
      </TableCell>
      <TableCell>{typeof tick.leaseGeneration === "number" ? tick.leaseGeneration : "—"}</TableCell>
      <TableCell data-testid="tw-research-pipeline-tick-trigger">
        {t(tickTriggerLabelKey(tick.trigger))}
      </TableCell>
      <TableCell>{formatProviders(tick.providerDiagnostics)}</TableCell>
    </TableRow>
  );
}

/** Drain tick history ("builds"), newest first, read from the append-only table. */
export function TwResearchTickHistory({
  jobId,
  t,
  language,
}: {
  jobId: string;
  t: Translate;
  language: AppLanguage;
}) {
  const locale = language === "en" ? "en-US" : "zh-TW";
  const ticksQuery = useQuery({
    queryKey: ["tw-research-first-pass-ticks", jobId, TICK_HISTORY_LIMIT],
    queryFn: () => fetchTwResearchFirstPassTicks(jobId, TICK_HISTORY_LIMIT),
    retry: false,
    staleTime: 15_000,
  });
  const ticks = [...(ticksQuery.data?.ticks ?? [])].sort((a, b) => b.id - a.id);
  const headers: TranslationKey[] = [
    "research.tw.pipeline.ticks.colStarted",
    "research.tw.pipeline.ticks.colFinished",
    "research.tw.pipeline.ticks.colDuration",
    "research.tw.pipeline.ticks.colOutcome",
    "research.tw.pipeline.ticks.colSymbols",
    "research.tw.pipeline.ticks.colCounts",
    "research.tw.pipeline.ticks.colBudgetStopped",
    "research.tw.pipeline.ticks.colLeaseGeneration",
    "research.tw.pipeline.ticks.colTrigger",
    "research.tw.pipeline.ticks.colProviders",
  ];
  return (
    <section data-testid="tw-research-pipeline-ticks" aria-label={t("research.tw.pipeline.ticks.title")}>
      <h4 className="cds--productive-heading-02">{t("research.tw.pipeline.ticks.title")}</h4>
      <p className="cds--helper-text-01">{t("research.tw.pipeline.ticks.triggerNote")}</p>
      {ticksQuery.isLoading ? (
        <InlineLoading description={t("research.tw.pipeline.ticks.loading")} status="active" />
      ) : null}
      {ticksQuery.isError ? (
        <div>
          <p className="cds--helper-text-01" data-testid="tw-research-pipeline-ticks-unavailable">
            {t("research.tw.pipeline.ticks.unavailable")}{" "}
            {t("research.tw.pipeline.errorDetail", {
              detail: describeResearchFailure(ticksQuery.error),
            })}
          </p>
          <Button kind="ghost" size="sm" onClick={() => void ticksQuery.refetch()}>
            {t("research.tw.pipeline.ticks.reload")}
          </Button>
        </div>
      ) : null}
      {ticksQuery.isSuccess && ticks.length === 0 ? (
        <p className="cds--helper-text-01" data-testid="tw-research-pipeline-ticks-empty">
          {t("research.tw.pipeline.ticks.empty")}
        </p>
      ) : null}
      {ticks.length > 0 ? (
        <>
          <p className="cds--helper-text-01">
            {t("research.tw.pipeline.ticks.retention", {
              limit: ticksQuery.data?.limit ?? TICK_HISTORY_LIMIT,
              retention: ticksQuery.data?.retentionPerJob ?? "—",
            })}
          </p>
          <div style={HORIZONTAL_SCROLL_STYLE}>
            <TableContainer style={{ minWidth: 960 }}>
              <Table size="sm" useZebraStyles>
                <TableHead>
                  <TableRow>
                    {headers.map((key) => (
                      <TableHeader key={key}>{t(key)}</TableHeader>
                    ))}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {ticks.map((tick) => (
                    <TickRow key={tick.id} tick={tick} t={t} locale={locale} />
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </div>
        </>
      ) : null}
    </section>
  );
}
