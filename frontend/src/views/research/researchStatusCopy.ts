/** Plain-language status mapping for TW research UI (#350/#351). */

export type FirstPassProgressLike = {
  status?: string | null;
  qualityStatus?: string | null;
  universeSize?: number | null;
  processedCount?: number | null;
  pendingCount?: number | null;
  okCount?: number | null;
  partialCount?: number | null;
  failedCount?: number | null;
  deferredCount?: number | null;
  cursor?: number | null;
  activeSnapshotId?: string | null;
  nextRetryAt?: string | null;
  updatedAt?: string | null;
  /** Additive (#350/#351): a batch lease is currently held by a live worker. */
  leaseActive?: boolean | null;
  leaseExpiresAt?: string | null;
  lastError?: string | null;
  // Research-run nested progress shape
  processed?: number | null;
  total?: number | null;
};

export type FirstPassDrainLike = {
  armed?: boolean | null;
  available?: boolean | null;
  reason?: string | null;
  lastTickAt?: string | null;
  lastOutcome?: string | null;
  autoPaused?: boolean | null;
  autoPauseReason?: string | null;
};

/** A drain tick older than this no longer counts as "recently ran". */
export const DRAIN_TICK_FRESH_MS = 5 * 60 * 1000;

export type InvestorSummaryCounts = {
  universe: number;
  processed: number;
  ok: number;
  partial: number;
  failed: number;
  deferred: number;
  pending: number;
};

export function normalizeFirstPassCounts(
  progress: FirstPassProgressLike | null | undefined,
): InvestorSummaryCounts | null {
  if (!progress) return null;
  const universe = Number(progress.universeSize ?? progress.total ?? 0);
  const processed = Number(progress.processedCount ?? progress.processed ?? 0);
  const ok = Number(progress.okCount ?? 0);
  const partial = Number(progress.partialCount ?? 0);
  const failed = Number(progress.failedCount ?? 0);
  const deferred = Number(progress.deferredCount ?? 0);
  const pending = Number(
    progress.pendingCount ?? Math.max(0, universe - processed),
  );
  if (!Number.isFinite(universe) || universe <= 0) {
    // Still allow zero-universe empty state if status is known.
    if (!progress.status) return null;
  }
  return {
    universe: Math.max(0, universe),
    processed: Math.max(0, processed),
    ok: Math.max(0, ok),
    partial: Math.max(0, partial),
    failed: Math.max(0, failed),
    deferred: Math.max(0, deferred),
    pending: Math.max(0, pending),
  };
}

export function batchLooksAllFailed(counts: InvestorSummaryCounts | null): boolean {
  if (!counts) return false;
  return (
    counts.processed > 0 &&
    counts.failed > 0 &&
    counts.ok === 0 &&
    counts.partial === 0 &&
    counts.failed === counts.processed
  );
}

/**
 * Whether unattended scheduling is actually known (#371).
 *
 * `verified` is the only value that may promise the next automatic run.
 * Nothing in the ordinary API sets it: armed/available, `scheduleEnabled`,
 * a fresh tick (including a manual batch), and “no lease” are not evidence.
 * `paused` is used only for an explicit pause or a known-unavailable executor.
 */
export type SchedulingReadiness = "verified" | "paused" | "unknown";

export type SchedulingReadinessInput = {
  drain?: FirstPassDrainLike | null;
  /** Legacy flag. `true` does not prove a scheduler will run. */
  scheduleEnabled?: boolean | null;
  /**
   * Explicit observation only. Callers must not derive `verified` from
   * authorization, tick time, or `cronjobRemainsSuspended === false`.
   */
  schedulingReadiness?: SchedulingReadiness | null;
  /**
   * `true` is a confirmed suspend observation. `false` / null are not
   * proof the scheduler is healthy (#361/#362).
   */
  cronjobRemainsSuspended?: boolean | null;
};

export function resolveSchedulingReadiness(
  options: SchedulingReadinessInput = {},
): SchedulingReadiness {
  if (options.cronjobRemainsSuspended === true) return "paused";
  if (options.schedulingReadiness === "paused") return "paused";
  const drain = options.drain;
  if (drain) {
    if (drain.armed === false || drain.available === false) return "paused";
    return options.schedulingReadiness === "verified" ? "verified" : "unknown";
  }
  if (options.scheduleEnabled === false) return "paused";
  return options.schedulingReadiness === "verified" ? "verified" : "unknown";
}

/**
 * True only when scheduling continuation is explicitly verified.
 * Armed/available and `scheduleEnabled` never count (#371).
 */
export function drainAllowsAutomaticCollection(
  drain: FirstPassDrainLike | null | undefined,
  scheduleEnabled?: boolean | null,
  schedulingReadiness?: SchedulingReadiness | null,
): boolean {
  return (
    resolveSchedulingReadiness({ drain, scheduleEnabled, schedulingReadiness }) ===
    "verified"
  );
}

export type NowLike = number | Date | (() => number | Date);

function nowMs(now: NowLike | undefined): number {
  const value = typeof now === "function" ? now() : now;
  if (value instanceof Date) return value.getTime();
  if (typeof value === "number") return value;
  return Date.now();
}

/** True when the drain reported a tick within {@link DRAIN_TICK_FRESH_MS}. */
export function drainTickIsFresh(
  drain: FirstPassDrainLike | null | undefined,
  now?: NowLike,
): boolean {
  const raw = drain?.lastTickAt;
  if (typeof raw !== "string" || !raw.trim()) return false;
  const tick = Date.parse(raw);
  if (!Number.isFinite(tick)) return false;
  return nowMs(now) - tick <= DRAIN_TICK_FRESH_MS;
}

export type PlainStatusOptions = SchedulingReadinessInput & {
  now?: NowLike;
  /** Last known state could not be refreshed: never claim collection is live. */
  stale?: boolean;
  /**
   * Backend `execution.state`. `execution_authorized` is authorization,
   * not proof the scheduler will continue.
   */
  executionState?: string | null;
};

function isTerminalProgress(
  status: string,
  counts: InvestorSummaryCounts | null,
  hasSnapshot: boolean,
): boolean {
  if (status === "failed" || status === "cancelled" || status === "completed") {
    return true;
  }
  if (status === "partial") {
    // Job-list rows often omit counts; a durable snapshot means the attempt finished.
    if (hasSnapshot) return true;
    // `partial` is only terminal once every symbol has been attempted.
    return Boolean(counts && counts.universe > 0 && counts.pending === 0);
  }
  return false;
}

/** Every attempted symbol failed and nothing verified/partial exists. */
function jobHasOnlyFailures(counts: InvestorSummaryCounts | null): boolean {
  if (!counts) return false;
  return (
    counts.processed > 0 &&
    counts.failed > 0 &&
    counts.ok === 0 &&
    counts.partial === 0
  );
}

function executionStateOf(options: PlainStatusOptions): string {
  return String(options.executionState ?? "").trim().toLowerCase();
}

/**
 * No fresh tick is not the same as "there is no tick record".
 * A missing drain block must not invent that claim.
 */
function unverifiedSchedulingBucket(options: PlainStatusOptions): string {
  if (options.drain && !drainTickIsFresh(options.drain, options.now)) {
    return "scheduling_unverified_stale";
  }
  return "scheduling_unverified";
}

type PlainStatusContext = {
  status: string;
  executionState: string;
  counts: InvestorSummaryCounts | null;
  terminal: boolean;
  hasSnapshot: boolean;
};

function failedOrCancelledBucket(ctx: PlainStatusContext): string | null {
  const { status, executionState, counts, terminal } = ctx;
  // A finished First-Pass job stays authoritative if a later phase fails the run.
  const firstPassFinishedOk =
    terminal && status !== "failed" && status !== "cancelled";

  if (
    status === "failed" ||
    status === "cancelled" ||
    ((executionState === "failed" || executionState === "cancelled") &&
      !firstPassFinishedOk)
  ) {
    return jobHasOnlyFailures(counts) ? "all_failed" : "failed";
  }
  return null;
}

function settledBucket(ctx: PlainStatusContext): string | null {
  const { executionState, counts, terminal, hasSnapshot } = ctx;
  if (executionState === "waiting_for_budget_window") {
    return "budget_exhausted";
  }

  const awaitingCandidates =
    executionState === "awaiting_analyst_candidate_selection";
  // Zero usable rows beats the analyst gate (a snapshot can still be finalized).
  // Honesty: HTTP-success jobs with 0 usable rows must not look ready.
  if (jobHasOnlyFailures(counts) && (terminal || awaitingCandidates)) {
    return "all_failed";
  }
  if (awaitingCandidates) {
    return "ready_for_candidates";
  }
  // Completed but no snapshot yet: fall through — when stale, do not invent
  // lease/drain claims from cached unfinished evidence.
  if (terminal && hasSnapshot) return "ready_for_candidates";
  return null;
}

function looksNotStarted(
  status: string,
  executionState: string,
  processed: number,
  cursor: number,
): boolean {
  const nothingProcessed = processed === 0 && cursor === 0;
  return (
    status === "pending" ||
    status === "queued" ||
    (executionState === "job_created" && nothingProcessed) ||
    ((status === "running" || status === "partial") && nothingProcessed)
  );
}

function schedulingBucket(options: PlainStatusOptions): string {
  const readiness = resolveSchedulingReadiness(options);
  if (readiness === "verified") {
    return drainTickIsFresh(options.drain, options.now)
      ? "paused_auto"
      : "paused_auto_stale";
  }
  if (readiness === "paused") return "paused_manual";
  return unverifiedSchedulingBucket(options);
}

function unfinishedBucket(
  progress: FirstPassProgressLike | null | undefined,
  ctx: PlainStatusContext,
  options: PlainStatusOptions,
): string {
  const { status, executionState, counts } = ctx;
  const lastKnownActive =
    Boolean(progress?.leaseActive) || executionState === "actively_collecting";
  if (lastKnownActive) return "collecting_now";

  if (status === "deferred" || executionState === "waiting_for_retry") {
    return "waiting_retry";
  }
  const processed = counts?.processed ?? 0;
  const cursor = Number(progress?.cursor ?? 0);
  if (looksNotStarted(status, executionState, processed, cursor)) {
    return resolveSchedulingReadiness(options) === "unknown"
      ? "not_started_unverified"
      : "not_started";
  }

  if (executionState === "stalled") return "stalled_unverified";
  if (executionState === "executor_not_ticking") return "scheduling_unverified_stale";
  if (executionState === "executor_unavailable") return "paused_manual";

  return schedulingBucket(options);
}

/**
 * Map durable job status into investor-facing buckets.
 *
 * - `collecting_now` only when a live batch lease is held (and the data is fresh).
 * - `execution_unknown` when unfinished last-known progress could not be refreshed —
 *   never claim collecting-now, idle-now, or paused-now from a failed refresh.
 *   Durable terminal outcomes (failed / ready / all_failed / budget) stay intact.
 * - `paused_auto*` only when scheduling continuation is explicitly verified.
 * - Known executor pause is `paused_manual`. Anything else unfinished is
 *   `scheduling_unverified*` — saved, idle, and not a promise to continue.
 * - Cumulative `all_failed` is reserved for terminal jobs with ok+partial == 0.
 */
export function firstPassPlainStatusKey(
  progress: FirstPassProgressLike | null | undefined,
  options: PlainStatusOptions = {},
): string {
  const status = String(progress?.status ?? "").trim().toLowerCase();
  const counts = normalizeFirstPassCounts(progress);
  const hasSnapshot = Boolean(progress?.activeSnapshotId);
  const executionState = executionStateOf(options);

  if (!status && !executionState) return "idle";

  // Job budget exhaustion must beat execution.state "failed" — the classifier
  // emits that state for budget_exhausted jobs.
  if (status === "budget_exhausted") {
    return "budget_exhausted";
  }

  const ctx: PlainStatusContext = {
    status,
    executionState,
    counts,
    terminal: isTerminalProgress(status, counts, hasSnapshot),
    hasSnapshot,
  };
  const finishedBucket = failedOrCancelledBucket(ctx) ?? settledBucket(ctx);
  if (finishedBucket) return finishedBucket;

  // Failed refresh: keep saved counts/timestamps visible, but do not claim
  // collecting-now, idle-now, paused-now, or unverified-idle (#371 / #383).
  if (options.stale) return "execution_unknown";

  return unfinishedBucket(progress, ctx, options);
}

/** True while the job still has symbols to collect (retry-scheduled included). */
export function firstPassBucketIsUnfinished(bucket: string): boolean {
  return (
    bucket === "collecting_now" ||
    bucket === "execution_unknown" ||
    bucket === "paused_auto" ||
    bucket === "paused_auto_stale" ||
    bucket === "paused_manual" ||
    bucket === "scheduling_unverified" ||
    bucket === "scheduling_unverified_stale" ||
    bucket === "stalled_unverified" ||
    bucket === "waiting_retry" ||
    bucket === "not_started" ||
    bucket === "not_started_unverified"
  );
}

export type NextActionOptions = PlainStatusOptions & {
  browsingHistorical?: boolean;
};

/**
 * Investor next-action key.
 * Automatic continuation is promised only for an explicitly verified scheduler.
 */
export function firstPassNextActionKey(
  bucket: string,
  options: NextActionOptions = {},
): string {
  if (options.browsingHistorical) return "browsing_historical";
  switch (bucket) {
    case "all_failed":
    case "failed":
    case "budget_exhausted":
    case "idle":
    case "ready_for_candidates":
    case "waiting_retry":
    case "collecting_now":
    case "execution_unknown":
    case "paused_auto":
    case "paused_auto_stale":
    case "paused_manual":
    case "scheduling_unverified":
    case "scheduling_unverified_stale":
    case "stalled_unverified":
    case "not_started_unverified":
      return bucket;
    case "not_started": {
      const readiness = resolveSchedulingReadiness(options);
      if (readiness === "verified") return "not_started_auto";
      if (readiness === "paused") return "not_started_manual";
      return "not_started_unverified";
    }
    default:
      return "default";
  }
}

const PLAIN_STATUS_BUCKETS = new Set([
  "not_started",
  "not_started_unverified",
  "collecting_now",
  "execution_unknown",
  "paused_auto",
  "paused_auto_stale",
  "paused_manual",
  "scheduling_unverified",
  "scheduling_unverified_stale",
  "stalled_unverified",
  "waiting_retry",
  "failed",
  "all_failed",
  "budget_exhausted",
  "ready_for_candidates",
  "idle",
]);

/** Shared investor sentence for overview, job selector, and execution copy. */
export function firstPassPlainStatusMessageKey(
  bucket: string,
  pending?: number | null,
): string {
  if (bucket === "paused_manual" && typeof pending === "number" && pending > 0) {
    return "research.tw.plainStatus.paused_manual_pending";
  }
  if (PLAIN_STATUS_BUCKETS.has(bucket)) return `research.tw.plainStatus.${bucket}`;
  return "research.tw.plainStatus.idle";
}

const NEXT_ACTION_KEYS = new Set([
  "not_started_auto",
  "not_started_manual",
  "not_started_unverified",
  "collecting_now",
  "execution_unknown",
  "paused_auto",
  "paused_auto_stale",
  "paused_manual",
  "scheduling_unverified",
  "scheduling_unverified_stale",
  "stalled_unverified",
  "waiting_retry",
  "failed",
  "all_failed",
  "budget_exhausted",
  "ready_for_candidates",
  "browsing_historical",
  "idle",
]);

export function firstPassNextActionMessageKey(action: string): string {
  if (action === "not_started") return "research.tw.nextAction.not_started_manual";
  if (NEXT_ACTION_KEYS.has(action)) return `research.tw.nextAction.${action}`;
  return "research.tw.nextAction.default";
}

/**
 * Execution-line key for the current run. Same sentences as the overview
 * wherever the claim is about scheduling rather than an in-flight batch.
 */
export function firstPassExecutionCopyKey(
  state: string,
  options: { processed?: number | null; pending?: number | null } = {},
): string | null {
  switch (state.trim().toLowerCase()) {
    case "executor_unavailable":
      return typeof options.pending === "number" && options.pending > 0
        ? "research.tw.plainStatus.paused_manual_pending"
        : "research.tw.plainStatus.paused_manual";
    case "job_created":
      return "research.tw.execution.awaitingStartToArm";
    case "executor_not_ticking":
      return "research.tw.plainStatus.scheduling_unverified_stale";
    case "stalled":
      return "research.tw.plainStatus.stalled_unverified";
    case "execution_authorized":
      return typeof options.processed === "number" && options.processed <= 0
        ? "research.tw.plainStatus.not_started_unverified"
        : "research.tw.plainStatus.scheduling_unverified";
    case "actively_collecting":
      return "research.tw.execution.activelyCollecting";
    case "waiting_for_retry":
      return null;
    default:
      return null;
  }
}

const TAIPEI_TZ = "Asia/Taipei";

function toDate(iso: unknown): Date | null {
  if (typeof iso !== "string" || !iso.trim()) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

/**
 * Normalize ICU spacing so formatted times stay portable across Node/ICU builds.
 * CI Linux often inserts U+2009 thin space (or U+202F) between date and time.
 */
function normalizeIntlSpaces(value: string): string {
  return value
    .replace(/[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]/g, " ")
    .replace(/ {2,}/g, " ")
    .trim();
}

/** Locale-aware Asia/Taipei date-time; empty string when `iso` is missing/invalid. */
export function formatTaipeiDateTime(iso: unknown, locale: string): string {
  const date = toDate(iso);
  if (!date) return "";
  return normalizeIntlSpaces(
    new Intl.DateTimeFormat(locale, {
      timeZone: TAIPEI_TZ,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(date),
  );
}

/** Locale-aware Asia/Taipei calendar date; empty string when missing/invalid. */
export function formatTaipeiDate(iso: unknown, locale: string): string {
  const date = toDate(iso);
  if (!date) return "";
  return normalizeIntlSpaces(
    new Intl.DateTimeFormat(locale, {
      timeZone: TAIPEI_TZ,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(date),
  );
}

/** Failure classes → i18n key suffix for investor-facing per-symbol reasons. */
export type FailureReasonClass =
  | "transient"
  | "rate_limited"
  | "programming_error"
  | "permanent"
  | "retry_exhausted";

export function normalizeFailureClass(
  raw: unknown,
  meta?: { retryExhausted?: unknown },
): FailureReasonClass {
  if (meta?.retryExhausted === true) return "retry_exhausted";
  const text: unknown = raw ?? "";
  const value = String(text).trim().toLowerCase();
  if (value === "rate_limited") return "rate_limited";
  if (value === "programming_error") return "programming_error";
  if (value === "permanent") return "permanent";
  if (value === "retry_exhausted") return "retry_exhausted";
  // timeout / transient / provider_validation / stale / unknown → retryable.
  return "transient";
}

/**
 * Map job-list qualityStatus to investor quality labels.
 * Backend sets `complete_attempted` on every finished first-pass job
 * (including failed/partial rows), so it must not read as "Complete".
 */
export function jobQualityPlainKey(
  qualityStatus: string | null | undefined,
): "complete" | "attempted" | "partial" | "incomplete" {
  const value = String(qualityStatus ?? "").trim().toLowerCase();
  if (value === "verified_ready") {
    return "complete";
  }
  if (value === "complete_attempted") {
    return "attempted";
  }
  if (
    value === "incomplete" ||
    value === "source_incomplete" ||
    value === "" ||
    !value
  ) {
    return "incomplete";
  }
  // partial / processed / and other partial-ish labels
  return "partial";
}

/** Plain-language keys for technical-scan status (#351 progress tile). */
export type TechnicalScanPlainStatusKey =
  | "not_started"
  | "collecting_now"
  | "paused"
  | "waiting_retry"
  | "budget_exhausted"
  | "processed_not_verified"
  | "no_results"
  | "verified"
  | "failed";

/**
 * Map technical-scan API status to investor status keys.
 * `running` is collecting only while a worker/lease is active; otherwise paused.
 */
export function technicalScanPlainStatusKey(
  status: string | null | undefined,
  options?: { workerActive?: boolean | null },
): TechnicalScanPlainStatusKey {
  const value = String(status ?? "").trim().toLowerCase();
  if (value === "queued" || value === "pending") return "not_started";
  if (value === "running") {
    return options?.workerActive ? "collecting_now" : "paused";
  }
  if (value === "partial" || value === "deferred") return "waiting_retry";
  if (value === "budget_exhausted") return "budget_exhausted";
  if (value === "completed_processing") return "processed_not_verified";
  if (value === "completed_no_results") return "no_results";
  if (value === "verified_ready") return "verified";
  if (value === "failed") return "failed";
  return "paused";
}

/** Plain-language keys for technical-scan quality (#351 progress tile). */
export type TechnicalScanQualityPlainKey =
  | "verified"
  | "attempted"
  | "partial"
  | "incomplete"
  | "no_results"
  | "unverified";

export function technicalScanQualityPlainKey(
  qualityStatus: string | null | undefined,
): TechnicalScanQualityPlainKey {
  const value = String(qualityStatus ?? "").trim().toLowerCase();
  if (value === "verified_ready") return "verified";
  if (value === "completed_no_results") return "no_results";
  if (value === "complete_attempted") return "attempted";
  if (value === "processed" || value === "partial") return "partial";
  if (value === "source_incomplete" || value === "incomplete") return "incomplete";
  return "unverified";
}

export type JobHistoryLabelJob = FirstPassProgressLike & {
  jobId?: string | null;
  createdAt?: string | null;
  qualityStatus?: string | null;
  deletionState?: string | null;
};

export type JobHistoryLabelOptions = PlainStatusOptions & {
  /**
   * Drain / scheduling options apply only when this is set and equals the row.
   * A missing id applies them to no row, so a run without a job cannot paint
   * historical rows with the current execution state.
   */
  applyToJobId?: string | null;
};

/**
 * Overlay authoritative progress onto a list row without replacing its identity.
 * List payloads often omit symbol counts; missing counts must not become 0/N.
 */
export function firstPassJobLabelProgress(
  job: JobHistoryLabelJob,
  progress: FirstPassProgressLike | null | undefined,
): JobHistoryLabelJob {
  if (!progress) return job;
  return {
    ...job,
    status: progress.status ?? job.status,
    qualityStatus: job.qualityStatus ?? progress.qualityStatus,
    universeSize: progress.universeSize ?? progress.total ?? job.universeSize,
    processedCount: progress.processedCount ?? progress.processed ?? job.processedCount,
    pendingCount: progress.pendingCount ?? job.pendingCount,
    okCount: progress.okCount ?? job.okCount,
    partialCount: progress.partialCount ?? job.partialCount,
    failedCount: progress.failedCount ?? job.failedCount,
    deferredCount: progress.deferredCount ?? job.deferredCount,
    cursor: progress.cursor ?? job.cursor,
    leaseActive: progress.leaseActive ?? job.leaseActive,
    activeSnapshotId: progress.activeSnapshotId ?? job.activeSnapshotId,
    nextRetryAt: progress.nextRetryAt ?? job.nextRetryAt,
    updatedAt: progress.updatedAt ?? job.updatedAt,
  };
}

/**
 * Plain-language job history Select option: date · status · quality.
 * Raw snake_case status/quality stay out of the visible dropdown.
 * Scheduling options apply only when `applyToJobId` is set and matches the row.
 */
export function jobHistoryOptionLabel(
  job: JobHistoryLabelJob,
  // Callers pass the app `t`; keys are built from known plain-status / quality maps.
  t: (key: never, params?: Record<string, string | number>) => string,
  language: "en" | "zh-TW",
  options: JobHistoryLabelOptions = {},
): string {
  const locale = language === "en" ? "en-US" : "zh-TW";
  const translate = t as (key: string, params?: Record<string, string | number>) => string;
  const date =
    formatTaipeiDateTime(job.createdAt, locale) ||
    translate("research.tw.dateUnknown");
  const deletionState = String(job.deletionState ?? "").trim().toLowerCase();
  if (deletionState === "requested") {
    return `${date} · ${translate("research.tw.deletionState.requested")}`;
  }
  if (deletionState === "failed") {
    return `${date} · ${translate("research.tw.deletionState.failed")}`;
  }
  const applyScheduling =
    Boolean(options.applyToJobId) &&
    String(job.jobId ?? "") === String(options.applyToJobId);
  const statusOptions = applyScheduling ? options : {};
  const bucket = firstPassPlainStatusKey(job, statusOptions);
  const counts = normalizeFirstPassCounts(job);
  const tick = formatTaipeiDateTime(statusOptions.drain?.lastTickAt, locale);
  const statusText = translate(firstPassPlainStatusMessageKey(bucket, counts?.pending), {
    time: tick,
    pending: counts?.pending ?? 0,
    processed: counts?.processed ?? 0,
    universe: counts?.universe ?? 0,
  });
  const qualityKey = jobQualityPlainKey(job.qualityStatus);
  const qualityText = translate(`research.tw.jobQuality.${qualityKey}`);
  return `${date} · ${statusText} · ${qualityText}`;
}
