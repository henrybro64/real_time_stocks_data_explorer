import { describe, expect, it } from "vitest";

import type { TranslationKey } from "../../app/i18n";
import { twResearchMessages } from "./twResearchI18n";
import {
  artifactLabel,
  artifactSourceFor,
  durableTiming,
  executionIndicator,
  formatDurationMs,
  isNotPersistedDataset,
  normalizeStageState,
  parseApiTimestamp,
  pipelineStageViews,
  qualityIndicator,
  shouldPollExecutionState,
  tickOutcomeState,
  tickTriggerLabelKey,
} from "./twResearchPipeline";
import {
  FIXTURE_JOB_ID,
  FIXTURE_SNAPSHOT_ID,
  fixtureLiveArtifact,
  fixtureSnapshotArtifact,
  pipelineCompletedWithPartials,
  pipelineExecutorUnavailable,
  pipelineMidRunMixed,
} from "./twResearchPipeline.testFixtures";

const en = twResearchMessages("en") as Record<string, string>;
const zh = twResearchMessages("zh-TW") as Record<string, string>;

function makeT(messages: Record<string, string>) {
  return (key: TranslationKey, params?: Record<string, string | number>) => {
    let text = messages[key] ?? key;
    for (const [name, value] of Object.entries(params ?? {})) {
      text = text.replaceAll(`{${name}}`, String(value));
    }
    return text;
  };
}

describe("stage state mapping", () => {
  it("keeps documented states and maps anything else to unknown", () => {
    for (const state of ["success", "running", "waiting", "partial", "failed", "blocked", "unknown"]) {
      expect(normalizeStageState(state)).toBe(state);
    }
    expect(normalizeStageState("SUCCESS")).toBe("success");
    expect(normalizeStageState("completed")).toBe("unknown");
    expect(normalizeStageState(null)).toBe("unknown");
    expect(normalizeStageState(undefined)).toBe("unknown");
    expect(normalizeStageState(3)).toBe("unknown");
  });

  it("always returns the five stages in order, marking absent stages unknown", () => {
    const views = pipelineStageViews({ jobId: FIXTURE_JOB_ID, stages: [] });
    expect(views.map((view) => view.key)).toEqual([
      "preflight",
      "source_datasets",
      "stock_collection",
      "quality_gate",
      "analyst_gate",
    ]);
    expect(views.every((view) => view.state === "unknown" && view.missing)).toBe(true);
    expect(pipelineStageViews(null)).toHaveLength(5);
  });

  it("maps an unexpected stage state to unknown instead of guessing", () => {
    const pipeline = pipelineMidRunMixed();
    pipeline.stages[0] = { ...pipeline.stages[0], state: "green" };
    expect(pipelineStageViews(pipeline)[0].state).toBe("unknown");
  });
});

describe("durable timing", () => {
  it("omits start, end and duration when the API returns null", () => {
    expect(durableTiming({ startedAt: null, finishedAt: null })).toEqual({
      startedAt: null,
      finishedAt: null,
      durationMs: null,
    });
  });

  it("shows an end time without inventing a start or a duration", () => {
    const timing = durableTiming({ startedAt: null, finishedAt: "2026-12-20T01:00:00" });
    expect(timing.startedAt).toBeNull();
    expect(timing.finishedAt).toBe("2026-12-20T01:00:00Z");
    expect(timing.durationMs).toBeNull();
  });

  it("computes a duration only when both ends are recorded", () => {
    const timing = durableTiming({
      startedAt: "2026-12-20T01:00:00+00:00",
      finishedAt: "2026-12-20T01:00:41+00:00",
    });
    expect(timing.durationMs).toBe(41_000);
  });

  it("drops unparseable timestamps and negative durations", () => {
    expect(durableTiming({ startedAt: "not a date", finishedAt: "" })).toEqual({
      startedAt: null,
      finishedAt: null,
      durationMs: null,
    });
    expect(
      durableTiming({ startedAt: "2026-12-20T02:00:00Z", finishedAt: "2026-12-20T01:00:00Z" })
        .durationMs,
    ).toBeNull();
  });

  it("treats naive backend timestamps as UTC", () => {
    expect(parseApiTimestamp("2026-12-20T01:00:00")).toBe("2026-12-20T01:00:00Z");
    expect(parseApiTimestamp("2026-12-20T01:00:00+08:00")).toBe("2026-12-20T01:00:00+08:00");
    expect(parseApiTimestamp(null)).toBeNull();
  });

  it("formats durations with translated units", () => {
    const t = makeT(en);
    expect(formatDurationMs(41_000, t)).toBe("41s");
    expect(formatDurationMs(125_000, t)).toBe("2m 5s");
    expect(formatDurationMs(3_720_000, t)).toBe("1h 2m");
    expect(formatDurationMs(null, t)).toBeNull();
    expect(formatDurationMs(5_000, makeT(zh))).toBe("5 秒");
  });
});

describe("tick outcomes and triggers", () => {
  it("shows error:* outcomes as failed", () => {
    expect(tickOutcomeState("error:RuntimeError")).toBe("failed");
    expect(tickOutcomeState("error:OperationalError")).toBe("failed");
    expect(tickOutcomeState("failed_batch")).toBe("failed");
    expect(tickOutcomeState("lease_lost")).toBe("failed");
  });

  it("maps known outcomes and leaves new ones unknown", () => {
    expect(tickOutcomeState("max_batches_reached")).toBe("success");
    expect(tickOutcomeState("already_complete")).toBe("success");
    expect(tickOutcomeState("lease_held")).toBe("waiting");
    expect(tickOutcomeState("waiting_for_retry")).toBe("waiting");
    expect(tickOutcomeState("something_new")).toBe("unknown");
    expect(tickOutcomeState("")).toBe("unknown");
    expect(tickOutcomeState(null)).toBe("unknown");
  });

  it("labels cronjob_token as a token-authorized drain, never as scheduled", () => {
    const key = tickTriggerLabelKey("cronjob_token");
    expect(key).toBe("research.tw.pipeline.trigger.cronjobToken");
    expect(en[key]).toBe("Token-authorized drain");
    expect(zh[key]).toBe("權杖授權的收集");
    expect(en[key]).not.toMatch(/schedul|cron/i);
    expect(zh[key]).not.toMatch(/排程/);
    expect(tickTriggerLabelKey("user")).toBe("research.tw.pipeline.trigger.user");
    expect(tickTriggerLabelKey("unspecified")).toBe("research.tw.pipeline.trigger.unspecified");
    expect(tickTriggerLabelKey(null)).toBe("research.tw.pipeline.trigger.unspecified");
  });
});

describe("execution status vs data quality", () => {
  it("keeps 'execution completed' separate from partial evidence quality", () => {
    const pipeline = pipelineCompletedWithPartials();
    const execution = executionIndicator(pipeline);
    const quality = qualityIndicator(pipeline);
    expect(execution.finished).toBe(true);
    expect(execution.iconState).toBe("success");
    expect(en[execution.labelKey]).toMatch(/Execution completed/);
    expect(quality.state).toBe("partial");
    expect(en[quality.labelKey]).toBe("Partial");
    expect(quality.coverage).toEqual({
      universeSize: 73,
      attempted: 73,
      ok: 65,
      partial: 5,
      failed: 3,
      pending: 0,
    });
    // Neither label claims the evidence is complete.
    expect(en[execution.labelKey]).not.toMatch(/evidence|complete data|all/i);
  });

  it("reports executor unavailable as blocked while quality is still waiting at 0/73", () => {
    const pipeline = pipelineExecutorUnavailable();
    const execution = executionIndicator(pipeline);
    const quality = qualityIndicator(pipeline);
    expect(execution.rawState).toBe("executor_unavailable");
    expect(execution.iconState).toBe("blocked");
    expect(execution.finished).toBe(false);
    expect(quality.state).toBe("waiting");
    expect(quality.coverage?.attempted).toBe(0);
    expect(quality.coverage?.universeSize).toBe(73);
  });

  it("falls back to job status for a historical job and never claims live execution", () => {
    const completed = pipelineCompletedWithPartials();
    completed.executionStatus = null;
    expect(executionIndicator(completed).labelKey).toBe("research.tw.pipeline.execution.completed");

    const running = pipelineMidRunMixed();
    running.executionStatus = null;
    const indicator = executionIndicator(running);
    expect(indicator.labelKey).toBe("research.tw.pipeline.execution.notCurrentRun");
    expect(indicator.iconState).toBe("unknown");
    expect(indicator.finished).toBe(false);
  });

  it("maps the backend's partially_complete state as finished with partial results", () => {
    const pipeline = pipelineCompletedWithPartials();
    pipeline.executionStatus = { state: "partially_complete", blocker: null };
    const execution = executionIndicator(pipeline);
    expect(execution.labelKey).toBe("research.tw.pipeline.execution.partiallyComplete");
    expect(execution.iconState).toBe("partial");
    expect(execution.finished).toBe(true);
    expect(en[execution.labelKey]).toBe("Execution completed (partial results)");
    expect(zh[execution.labelKey]).toBe("執行已完成（部分結果）");
  });

  it("maps the historical partial job status to partially complete", () => {
    const pipeline = pipelineCompletedWithPartials();
    pipeline.executionStatus = null;
    pipeline.stages = pipeline.stages.map((stage) =>
      stage.key === "stock_collection"
        ? { ...stage, evidence: { ...stage.evidence, jobStatus: "partial" } }
        : stage,
    );
    const execution = executionIndicator(pipeline);
    expect(execution.rawState).toBe("partial");
    expect(execution.labelKey).toBe("research.tw.pipeline.execution.partiallyComplete");
    expect(execution.finished).toBe(true);
  });

  it("maps queued as waiting instead of unknown", () => {
    const pipeline = pipelineMidRunMixed();
    pipeline.executionStatus = { state: "queued", blocker: null };
    const execution = executionIndicator(pipeline);
    expect(execution.labelKey).toBe("research.tw.pipeline.execution.queued");
    expect(execution.iconState).toBe("waiting");
    expect(execution.finished).toBe(false);
  });

  it("keeps polling every recoverable state and stops only on terminal ones", () => {
    for (const state of [
      "job_created",
      "queued",
      "execution_authorized",
      "executor_unavailable",
      "executor_not_ticking",
      "stalled",
      "actively_collecting",
      "between_batches",
      "waiting_for_retry",
      "waiting_for_budget_window",
      "paused",
      "some_future_state",
    ]) {
      expect(shouldPollExecutionState(state), state).toBe(true);
    }
    for (const state of [
      "completed",
      "partially_complete",
      "awaiting_analyst_candidate_selection",
      "failed",
      "cancelled",
    ]) {
      expect(shouldPollExecutionState(state), state).toBe(false);
    }
    expect(shouldPollExecutionState(null)).toBe(false);
    expect(shouldPollExecutionState(undefined)).toBe(false);
    expect(shouldPollExecutionState("")).toBe(false);
  });

  it("returns unknown for both indicators when there is no pipeline", () => {
    expect(executionIndicator(null).labelKey).toBe("research.tw.pipeline.execution.unknown");
    expect(qualityIndicator(null)).toEqual({
      state: "unknown",
      labelKey: "research.tw.pipeline.state.unknown",
      qualityStatus: null,
      coverage: null,
    });
  });

  it("does not invent coverage when counts are missing", () => {
    const pipeline = pipelineMidRunMixed();
    pipeline.stages = pipeline.stages.map((stage) =>
      stage.key === "quality_gate" ? { ...stage, evidence: { coverage: { attempted: 13 } } } : stage,
    );
    expect(qualityIndicator(pipeline).coverage).toBeNull();
  });
});

describe("artifact labelling", () => {
  it("uses the immutable snapshot when the job has one, otherwise live rows", () => {
    expect(artifactSourceFor(FIXTURE_JOB_ID, FIXTURE_SNAPSHOT_ID)).toEqual({
      kind: "snapshot",
      snapshotId: FIXTURE_SNAPSHOT_ID,
    });
    expect(artifactSourceFor(FIXTURE_JOB_ID, null)).toEqual({ kind: "live", jobId: FIXTURE_JOB_ID });
  });

  it("labels live artifacts as may-change with the row update time", () => {
    const label = artifactLabel(fixtureLiveArtifact());
    expect(label.kind).toBe("live");
    expect(en[label.labelKey]).toBe("Live – may change");
    expect(zh[label.labelKey]).toBe("即時－可能變動");
    expect(label.updatedAt).toBe("2026-12-22T03:10:30+00:00");
  });

  it("labels snapshot artifacts as immutable without an update time", () => {
    const label = artifactLabel(fixtureSnapshotArtifact());
    expect(label.kind).toBe("snapshot");
    expect(en[label.labelKey]).toBe("Immutable snapshot file");
    expect(label.updatedAt).toBeNull();
  });

  it("does not assume mutability the server did not state", () => {
    const { mutability: _unused, ...rest } = fixtureLiveArtifact();
    expect(artifactLabel(rest).kind).toBe("unknown");
    expect(artifactLabel(null).kind).toBe("unknown");
  });
});

describe("source datasets", () => {
  it("recognises P/E day files as not persisted", () => {
    const stage = pipelineMidRunMixed().stages.find((item) => item.key === "source_datasets");
    const datasets = (stage?.evidence?.datasets ?? []) as Array<Record<string, unknown>>;
    const pe = datasets.find((item) => item.dataset === "official_pe_day_files");
    expect(pe && isNotPersistedDataset(pe)).toBe(true);
    const institutional = datasets.find((item) => item.dataset === "institutional");
    expect(institutional && isNotPersistedDataset(institutional)).toBe(false);
  });
});
