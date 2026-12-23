import type { TranslationKey } from "../../app/i18n";
import type {
  FirstPassArtifactSource,
  FirstPassPipeline,
  FirstPassPipelineStage,
  FirstPassPipelineStageKey,
  FirstPassPipelineStageState,
  FirstPassStockArtifact,
} from "../../services/api/twResearch";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

export const PIPELINE_STAGE_ORDER: readonly FirstPassPipelineStageKey[] = [
  "preflight",
  "source_datasets",
  "stock_collection",
  "quality_gate",
  "analyst_gate",
];

const STAGE_LABEL_KEYS: Record<FirstPassPipelineStageKey, TranslationKey> = {
  preflight: "research.tw.pipeline.stage.preflight",
  source_datasets: "research.tw.pipeline.stage.sourceDatasets",
  stock_collection: "research.tw.pipeline.stage.stockCollection",
  quality_gate: "research.tw.pipeline.stage.qualityGate",
  analyst_gate: "research.tw.pipeline.stage.analystGate",
};

const STATE_LABEL_KEYS: Record<FirstPassPipelineStageState, TranslationKey> = {
  success: "research.tw.pipeline.state.success",
  running: "research.tw.pipeline.state.running",
  waiting: "research.tw.pipeline.state.waiting",
  partial: "research.tw.pipeline.state.partial",
  failed: "research.tw.pipeline.state.failed",
  blocked: "research.tw.pipeline.state.blocked",
  unknown: "research.tw.pipeline.state.unknown",
};

const KNOWN_STATES = new Set<string>(Object.keys(STATE_LABEL_KEYS));

/** Anything outside the documented state set is shown as unknown, never coerced. */
export function normalizeStageState(raw: unknown): FirstPassPipelineStageState {
  const value = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  return KNOWN_STATES.has(value) ? (value as FirstPassPipelineStageState) : "unknown";
}

export function stageStateLabelKey(state: FirstPassPipelineStageState): TranslationKey {
  return STATE_LABEL_KEYS[state];
}

export function stageLabelKey(key: FirstPassPipelineStageKey): TranslationKey {
  return STAGE_LABEL_KEYS[key];
}

export type PipelineStageView = {
  key: FirstPassPipelineStageKey;
  state: FirstPassPipelineStageState;
  reason: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  durationMs: number | null;
  evidence: Record<string, unknown>;
  /** True when the API response did not include this stage at all. */
  missing: boolean;
};

/** Accept only ISO timestamps; naive backend timestamps are UTC. */
export function parseApiTimestamp(value: unknown): string | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const text = value.trim();
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text);
  const iso = hasZone || !text.includes("T") ? text : `${text}Z`;
  return Number.isNaN(new Date(iso).getTime()) ? null : iso;
}

/** Durations only when both ends were durably recorded; never inferred. */
export function durableTiming(stage: Pick<FirstPassPipelineStage, "startedAt" | "finishedAt">): {
  startedAt: string | null;
  finishedAt: string | null;
  durationMs: number | null;
} {
  const startedAt = parseApiTimestamp(stage.startedAt);
  const finishedAt = parseApiTimestamp(stage.finishedAt);
  let durationMs: number | null = null;
  if (startedAt && finishedAt) {
    const delta = new Date(finishedAt).getTime() - new Date(startedAt).getTime();
    durationMs = delta >= 0 ? delta : null;
  }
  return { startedAt, finishedAt, durationMs };
}

/** Always five stages in pipeline order; a stage absent from the response is unknown. */
export function pipelineStageViews(pipeline: FirstPassPipeline | null | undefined): PipelineStageView[] {
  const byKey = new Map<string, FirstPassPipelineStage>();
  for (const stage of pipeline?.stages ?? []) {
    if (stage && typeof stage.key === "string") byKey.set(stage.key, stage);
  }
  return PIPELINE_STAGE_ORDER.map((key) => {
    const stage = byKey.get(key);
    if (!stage) {
      return {
        key,
        state: "unknown",
        reason: null,
        startedAt: null,
        finishedAt: null,
        durationMs: null,
        evidence: {},
        missing: true,
      };
    }
    return {
      key,
      state: normalizeStageState(stage.state),
      reason: typeof stage.reason === "string" && stage.reason ? stage.reason : null,
      ...durableTiming(stage),
      evidence:
        stage.evidence && typeof stage.evidence === "object" ? stage.evidence : {},
      missing: false,
    };
  });
}

const TICK_FAILED = new Set(["job_failed", "job_lookup_failed", "lease_lost"]);
const TICK_SUCCESS = new Set(["already_complete", "job_completed", "max_batches_reached"]);
const TICK_WAITING = new Set([
  "lease_held",
  "waiting_for_retry",
  "paused",
  "budget_resume_required",
  "budget_exhausted",
  "budget_cap_reached",
]);

/** `error:<Type>` (drain raised) and `failed_*` outcomes are failures. */
export function tickOutcomeState(outcome: unknown): FirstPassPipelineStageState {
  const value = typeof outcome === "string" ? outcome.trim() : "";
  if (!value) return "unknown";
  if (value.startsWith("error:") || value.startsWith("failed_") || TICK_FAILED.has(value)) {
    return "failed";
  }
  if (TICK_SUCCESS.has(value)) return "success";
  if (TICK_WAITING.has(value)) return "waiting";
  return "unknown";
}

/** `cronjob_token` proves only that the drain token was used, not that a schedule ran. */
export function tickTriggerLabelKey(trigger: unknown): TranslationKey {
  switch (trigger) {
    case "cronjob_token":
      return "research.tw.pipeline.trigger.cronjobToken";
    case "user":
      return "research.tw.pipeline.trigger.user";
    default:
      return "research.tw.pipeline.trigger.unspecified";
  }
}

const EXECUTION_LABEL_KEYS: Record<string, TranslationKey> = {
  job_created: "research.tw.pipeline.execution.jobCreated",
  executor_unavailable: "research.tw.pipeline.execution.executorUnavailable",
  execution_authorized: "research.tw.pipeline.execution.executionAuthorized",
  executor_not_ticking: "research.tw.pipeline.execution.executorNotTicking",
  stalled: "research.tw.pipeline.execution.stalled",
  actively_collecting: "research.tw.pipeline.execution.activelyCollecting",
  between_batches: "research.tw.pipeline.execution.betweenBatches",
  waiting_for_retry: "research.tw.pipeline.execution.waitingForRetry",
  waiting_for_budget_window: "research.tw.pipeline.execution.waitingForBudgetWindow",
  paused: "research.tw.pipeline.execution.paused",
  queued: "research.tw.pipeline.execution.queued",
  completed: "research.tw.pipeline.execution.completed",
  partially_complete: "research.tw.pipeline.execution.partiallyComplete",
  awaiting_analyst_candidate_selection: "research.tw.pipeline.execution.awaitingAnalyst",
  failed: "research.tw.pipeline.execution.failed",
  cancelled: "research.tw.pipeline.execution.cancelled",
};

const EXECUTION_ICON_STATE: Record<string, FirstPassPipelineStageState> = {
  job_created: "waiting",
  executor_unavailable: "blocked",
  execution_authorized: "waiting",
  executor_not_ticking: "waiting",
  stalled: "waiting",
  actively_collecting: "running",
  between_batches: "running",
  waiting_for_retry: "waiting",
  waiting_for_budget_window: "waiting",
  paused: "waiting",
  queued: "waiting",
  completed: "success",
  partially_complete: "partial",
  awaiting_analyst_candidate_selection: "success",
  failed: "failed",
  cancelled: "blocked",
};

const EXECUTION_FINISHED = new Set([
  "completed",
  "partially_complete",
  "awaiting_analyst_candidate_selection",
]);

const EXECUTION_TERMINAL = new Set([...EXECUTION_FINISHED, "failed", "cancelled"]);

/** Any live state that can still change (including stalled / executor_not_ticking) keeps polling. */
export function shouldPollExecutionState(state: unknown): boolean {
  return typeof state === "string" && state !== "" && !EXECUTION_TERMINAL.has(state);
}

const HISTORICAL_JOB_EXECUTION: Record<string, string> = {
  completed: "completed",
  partial: "partially_complete",
  failed: "failed",
  cancelled: "cancelled",
};

export type ExecutionIndicator = {
  /** Raw backend state (or historical job status) for the Advanced area. */
  rawState: string | null;
  labelKey: TranslationKey;
  iconState: FirstPassPipelineStageState;
  /** Execution finished; says nothing about evidence completeness. */
  finished: boolean;
};

/** Execution status from `executionStatus.state` only (job status for historical jobs). */
export function executionIndicator(pipeline: FirstPassPipeline | null | undefined): ExecutionIndicator {
  const liveState =
    typeof pipeline?.executionStatus?.state === "string" ? pipeline.executionStatus.state : null;
  if (liveState) {
    return {
      rawState: liveState,
      labelKey: EXECUTION_LABEL_KEYS[liveState] ?? "research.tw.pipeline.execution.unknown",
      iconState: EXECUTION_ICON_STATE[liveState] ?? "unknown",
      finished: EXECUTION_FINISHED.has(liveState),
    };
  }
  const collection = pipeline?.stages?.find((stage) => stage?.key === "stock_collection");
  const jobStatus =
    typeof collection?.evidence?.jobStatus === "string" ? collection.evidence.jobStatus : null;
  const mapped = jobStatus ? HISTORICAL_JOB_EXECUTION[jobStatus] : undefined;
  if (mapped) {
    return {
      rawState: jobStatus,
      labelKey: EXECUTION_LABEL_KEYS[mapped],
      iconState: EXECUTION_ICON_STATE[mapped],
      finished: EXECUTION_FINISHED.has(mapped),
    };
  }
  return {
    rawState: jobStatus,
    labelKey: pipeline
      ? "research.tw.pipeline.execution.notCurrentRun"
      : "research.tw.pipeline.execution.unknown",
    iconState: "unknown",
    finished: false,
  };
}

export type QualityCoverage = {
  universeSize: number;
  attempted: number;
  ok: number;
  partial: number;
  failed: number;
  pending: number;
};

export type QualityIndicator = {
  state: FirstPassPipelineStageState;
  labelKey: TranslationKey;
  qualityStatus: string | null;
  coverage: QualityCoverage | null;
};

function readCount(source: Record<string, unknown>, key: string): number | null {
  const value = source[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** Data quality from `dataQuality` plus quality-gate coverage; independent of execution. */
export function qualityIndicator(pipeline: FirstPassPipeline | null | undefined): QualityIndicator {
  const state = normalizeStageState(pipeline?.dataQuality?.state);
  const gate = pipeline?.stages?.find((stage) => stage?.key === "quality_gate");
  const rawCoverage = gate?.evidence?.coverage;
  let coverage: QualityCoverage | null = null;
  if (rawCoverage && typeof rawCoverage === "object") {
    const source = rawCoverage as Record<string, unknown>;
    const values = ["universeSize", "attempted", "ok", "partial", "failed", "pending"].map((key) =>
      readCount(source, key),
    );
    if (values.every((value) => value !== null)) {
      const [universeSize, attempted, ok, partial, failed, pending] = values as number[];
      coverage = { universeSize, attempted, ok, partial, failed, pending };
    }
  }
  const qualityStatus =
    typeof pipeline?.dataQuality?.qualityStatus === "string"
      ? pipeline.dataQuality.qualityStatus
      : null;
  return { state, labelKey: stageStateLabelKey(state), qualityStatus, coverage };
}

/** The completed snapshot is the immutable artifact; otherwise the live job rows. */
export function artifactSourceFor(
  jobId: string,
  activeSnapshotId: string | null | undefined,
): FirstPassArtifactSource {
  return activeSnapshotId
    ? { kind: "snapshot", snapshotId: activeSnapshotId }
    : { kind: "live", jobId };
}

export type ArtifactLabel = {
  kind: "snapshot" | "live" | "unknown";
  labelKey: TranslationKey;
  /** Live rows only: the stored row's `updated_at`. */
  updatedAt: string | null;
};

/** Label from the artifact's own `mutability`, not from what the UI requested. */
export function artifactLabel(artifact: FirstPassStockArtifact | null | undefined): ArtifactLabel {
  switch (artifact?.mutability) {
    case "immutable":
      return {
        kind: "snapshot",
        labelKey: "research.tw.pipeline.artifacts.labelSnapshot",
        updatedAt: null,
      };
    case "live":
      return {
        kind: "live",
        labelKey: "research.tw.pipeline.artifacts.labelLive",
        updatedAt: parseApiTimestamp(artifact.rowUpdatedAt),
      };
    default:
      return {
        kind: "unknown",
        labelKey: "research.tw.pipeline.artifacts.labelUnknown",
        updatedAt: null,
      };
  }
}

export function formatDurationMs(ms: number | null | undefined, t: Translate): string | null {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return null;
  const totalSeconds = Math.round(ms / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return t("research.tw.pipeline.durationHours", { h: hours, m: minutes });
  if (minutes > 0) return t("research.tw.pipeline.durationMinutes", { m: minutes, s: seconds });
  return t("research.tw.pipeline.durationSeconds", { s: seconds });
}

const DATASET_LABEL_KEYS: Record<string, TranslationKey> = {
  institutional: "research.tw.pipeline.dataset.institutional",
  margin: "research.tw.pipeline.dataset.margin",
  official_monthly_revenue: "research.tw.pipeline.dataset.monthlyRevenue",
  official_pe_day_files: "research.tw.pipeline.dataset.peDayFiles",
};

export function datasetLabelKey(dataset: string): TranslationKey | null {
  return DATASET_LABEL_KEYS[dataset] ?? null;
}

/** P/E day files are not persisted; the API reports them as unknown / not_persisted. */
export function isNotPersistedDataset(entry: { persisted?: boolean; reason?: string | null }): boolean {
  return entry.persisted === false || entry.reason === "not_persisted";
}
