import {
  ApiError,
  apiUrl,
  requestDownload,
  requestJson,
  requestJsonWithBody,
  toApiError,
  type DownloadedFile,
} from "./client";

type TwResearchUniverseMode = "starter_preset" | "theme_keys" | "stock_ids";

export type TwResearchScanSnapshot = {
  scanId: string;
  tradingDay: string;
  universeVersion: string;
  calculationVersion?: string;
  /** ``daily_first`` (legacy) or ``monthly_first`` (candidate #336). */
  stageOrder?: "daily_first" | "monthly_first" | (string & {});
  dailyContinuationPolicy?: string | null;
  status: string;
  cursor: number;
  enrichCursor?: number;
  universeSize: number;
  processedCount: number;
  definitiveEvaluatedCount?: number;
  budgetExhaustedCount?: number;
  sourceIncompleteCount?: number;
  unresolvedCount?: number;
  unprocessedCount?: number;
  remainingCount: number;
  targetCount: number;
  dayPassCount: number;
  monthPassCount?: number;
  firstStagePassCount?: number;
  dualPassCount?: number;
  dailyDeferredCount?: number;
  monthlyIncompleteCount?: number;
  monthlyIncompleteIds?: string[];
  dailyNotRunByDesignCount?: number;
  dailyNotRunByDesignIds?: string[];
  monthlyFailWatchlistCount?: number;
  monthlyFailWatchlistIds?: string[];
  stageProgressSemanticsVersion?: string;
  qualifiedCount?: number;
  qualifiedIds?: string[];
  enrichmentsRun?: number;
  maxEnrichmentsPerRun?: number;
  notes: string[];
  ledger: Array<Record<string, unknown>>;
  checkpointsEphemeral: boolean;
  qualityStatus?: string;
  upstreamMonthFetches?: number;
  maxUpstreamMonthFetches?: number;
  createdAt?: string;
  updatedAt?: string;
  workerActivity?: "active" | "unknown" | "idle";
  activeSnapshotId?: string | null;
  stockIds?: string[];
  /** Present when the scan was created from an analyst candidate set (#336). */
  candidateProvenance?: {
    candidateSetId?: string;
    candidateSetVersion?: number;
    firstPassSnapshotId?: string;
    firstPassDigest?: string;
    approvedStockIds?: string[];
    dailyOverrideIds?: string[];
    universeVersion?: string;
    calculationVersion?: string;
    tradingDay?: string;
    notNotionReportList?: boolean;
  } | null;
}

export type TwResearchScanSummary = {
  scanId: string;
  tradingDay: string;
  universeVersion: string;
  status: string;
  qualityStatus: string;
  targetCount: number;
  universeSize: number;
  cursor: number;
  remainingCount: number;
  updatedAt: string;
  activeSnapshotId?: string | null;
  workerActivity: "active" | "unknown" | "idle";
  selectorMode: TwResearchUniverseMode;
  themeKeys: string[];
  stockIds: string[];
};

export type TwResearchScanProgress = {
  scanId: string;
  tradingDay: string;
  universeVersion: string;
  status: string;
  qualityStatus: string;
  cursor: number;
  enrichCursor?: number;
  universeSize: number;
  processedCount: number;
  definitiveEvaluatedCount?: number;
  budgetExhaustedCount?: number;
  sourceIncompleteCount?: number;
  unresolvedCount?: number;
  unprocessedCount?: number;
  remainingCount: number;
  targetCount: number;
  dayPassCount: number;
  monthPassCount?: number;
  firstStagePassCount?: number;
  dualPassCount?: number;
  dailyDeferredCount?: number;
  monthlyIncompleteCount?: number;
  calculationVersion?: string;
  stageOrder?: "daily_first" | "monthly_first" | (string & {});
  stageProgressSemanticsVersion?: string;
  qualifiedCount?: number;
  enrichmentsRun?: number;
  maxEnrichmentsPerRun?: number;
  upstreamMonthFetches?: number;
  maxUpstreamMonthFetches?: number;
  createdAt?: string;
  updatedAt?: string;
  activeSnapshotId?: string | null;
  workerActivity?: "active" | "unknown" | "idle";
  ledgerRevision: string;
  includesLedger: boolean;
};

/** Read-only poll while a scan can still make progress. Stop on a terminal status. */
export function researchScanRefetchInterval(status: string | undefined): number | false {
  if (status === "queued" || status === "running" || status === "partial") return 10_000;
  return false;
}

/** Recent-scan discovery for Agent/other-session creates. Slower than progress. */
export function researchScanListRefetchInterval(): number {
  return 30_000;
}

/** Keep in sync with backend persistence.progress_revision. */
export function researchProgressRevision(input: {
  updatedAt?: string | null;
  status?: string | null;
  qualityStatus?: string | null;
  cursor?: number | null;
  enrichCursor?: number | null;
  processedCount?: number | null;
  upstreamMonthFetches?: number | null;
  enrichmentsRun?: number | null;
  workerActivity?: string | null;
  activeSnapshotId?: string | null;
}): string {
  return [
    input.updatedAt ?? "",
    input.status ?? "",
    input.qualityStatus ?? "",
    String(input.cursor ?? 0),
    String(input.enrichCursor ?? 0),
    String(input.processedCount ?? 0),
    String(input.upstreamMonthFetches ?? 0),
    String(input.enrichmentsRun ?? 0),
    input.workerActivity ?? "",
    input.activeSnapshotId ?? "",
  ].join("|");
}

function scanPath(scanId: string, suffix = "") {
  return `/tw-research/scans/${encodeURIComponent(scanId)}${suffix}`;
}

export async function fetchTwResearchScans(limit = 20) {
  const response = await requestJson<{ scans: TwResearchScanSummary[] }>(
    `/tw-research/scans?limit=${limit}`,
  );
  return response;
}

export async function fetchTwResearchScan(scanId: string) {
  const response = await requestJson<{ scan: TwResearchScanSnapshot }>(scanPath(scanId));
  return response.scan;
}

export async function fetchTwResearchScanProgress(scanId: string) {
  const response = await requestJson<{ progress: TwResearchScanProgress }>(
    scanPath(scanId, "/progress"),
  );
  return response.progress;
}

export async function fetchTwResearchExportManifest(scanId: string) {
  const response = await requestJson<{ manifest: Record<string, unknown> }>(
    scanPath(scanId, "/export/manifest"),
  );
  return response.manifest;
}

export async function fetchTwResearchExportChunk(
  scanId: string,
  chunkIndex = 0,
  kind: "ledger" | "qualified" | "enriched" = "ledger",
) {
  const response = await requestJson<{ chunk: Record<string, unknown> }>(
    `${scanPath(scanId, "/export/chunk")}?chunkIndex=${chunkIndex}&kind=${kind}`,
  );
  return response.chunk;
}

export async function fetchTwResearchBrowserText(scanId: string, chunkIndex = 0) {
  return requestJson<Record<string, unknown>>(
    `${scanPath(scanId, "/export/browser-text")}?chunkIndex=${chunkIndex}`,
  );
}

/** Latest verified immutable manifest for this user (#319 / #322). */
export async function fetchTwResearchLatestManifest(params?: {
  universeVersion?: string;
  tradingDay?: string;
}) {
  const query = new URLSearchParams();
  if (params?.universeVersion) query.set("universeVersion", params.universeVersion);
  if (params?.tradingDay) query.set("tradingDay", params.tradingDay);
  const suffix = query.size ? `?${query.toString()}` : "";
  const response = await requestJson<{ manifest: Record<string, unknown> }>(
    `/tw-research/exports/latest/manifest${suffix}`,
  );
  return response.manifest;
}

/** Immutable verified snapshot chunk (#319 / #322). */
export async function fetchTwResearchSnapshotChunk(
  snapshotId: string,
  chunkIndex = 0,
  kind: "ledger" | "qualified" | "enriched" = "ledger",
) {
  const response = await requestJson<{ chunk: Record<string, unknown> }>(
    `/tw-research/exports/snapshots/${encodeURIComponent(snapshotId)}/chunk`
      + `?chunkIndex=${chunkIndex}&kind=${kind}`,
  );
  return response.chunk;
}

/** Browser navigation / download URL (includes `/api` prefix via apiUrl). */
export function twResearchCsvUrl(scanId: string) {
  return apiUrl(scanPath(scanId, "/export/csv"));
}

/** Research membership / first-pass job helpers (#335/#336). */
export async function fetchTwResearchMembership() {
  const response = await requestJson<{ membership: Record<string, unknown> }>(
    "/tw-research/membership",
  );
  return response.membership;
}

export async function saveTwResearchMembership(body: Record<string, unknown>) {
  const response = await requestJsonWithBody<{ membership: Record<string, unknown> }>(
    "/tw-research/membership",
    "PUT",
    body,
  );
  return response.membership;
}

export async function previewTwResearchMembership(body: Record<string, unknown>) {
  const response = await requestJsonWithBody<{ membership: Record<string, unknown> }>(
    "/tw-research/membership/preview",
    "POST",
    body,
  );
  return response.membership;
}

export async function listTwResearchFirstPassJobs(
  limit = 20,
  includeArchived = false,
) {
  const params = new URLSearchParams({
    limit: String(limit),
    includeArchived: includeArchived ? "true" : "false",
  });
  const response = await requestJson<{ jobs: Record<string, unknown>[] }>(
    `/tw-research/first-pass/jobs?${params.toString()}`,
  );
  return response.jobs;
}

export async function cancelTwResearchFirstPassJob(jobId: string) {
  const response = await requestJsonWithBody<{ job: Record<string, unknown> }>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/cancel`,
    "POST",
    {},
  );
  return response.job;
}

export async function stopTwResearchRun() {
  return requestJsonWithBody<Record<string, unknown>>(
    "/tw-research/research-runs/stop",
    "POST",
    {},
  );
}

export async function setTwResearchFirstPassDrain(body: { enabled: boolean }) {
  const response = await requestJsonWithBody<{
    researchRun: TwResearchRun;
    execution?: TwResearchExecutionStatus | null;
    phase2Execution?: TwResearchPhase2ExecutionStatus | null;
  }>("/tw-research/research-runs/first-pass-drain", "POST", body);
  return {
    ...response.researchRun,
    execution: response.execution ?? response.researchRun.execution ?? null,
    phase2Execution:
      response.phase2Execution ?? response.researchRun.phase2Execution ?? null,
  };
}

export async function archiveTwResearchFirstPassJob(jobId: string) {
  const response = await requestJsonWithBody<{ job: Record<string, unknown> }>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/archive`,
    "POST",
    {},
  );
  return response.job;
}

export async function unarchiveTwResearchFirstPassJob(jobId: string) {
  const response = await requestJsonWithBody<{ job: Record<string, unknown> }>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/unarchive`,
    "POST",
    {},
  );
  return response.job;
}

export async function fetchTwResearchFirstPassDeletionPreview(jobId: string) {
  return requestJson<Record<string, unknown>>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/deletion-preview`,
  );
}

export async function deleteTwResearchFirstPassJob(
  jobId: string,
  previewToken: string,
) {
  return requestJson<Record<string, unknown>>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}`,
    {
      method: "DELETE",
      headers: { "X-Deletion-Preview-Token": previewToken },
    },
  );
}

function deletionStatusFromGone(error: unknown): Record<string, unknown> | null {
  const api = toApiError(error);
  if (api.status !== 410) return null;
  const body =
    api.body && typeof api.body === "object"
      ? (api.body as Record<string, unknown>)
      : {};
  return { gone: true, ...body };
}

export async function fetchTwResearchFirstPassDeletionStatus(jobId: string) {
  try {
    return await requestJson<Record<string, unknown>>(
      `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/deletion`,
    );
  } catch (error) {
    const gone = deletionStatusFromGone(error);
    if (gone) return gone;
    throw error instanceof ApiError ? error : toApiError(error);
  }
}

export async function fetchTwResearchRunDeletionPreview() {
  return requestJson<Record<string, unknown>>(
    "/tw-research/research-runs/current/deletion-preview",
  );
}

export async function fetchTwResearchRunDeletionStatus() {
  try {
    return await requestJson<Record<string, unknown>>(
      "/tw-research/research-runs/current/deletion",
    );
  } catch (error) {
    const gone = deletionStatusFromGone(error);
    if (gone) return gone;
    throw error instanceof ApiError ? error : toApiError(error);
  }
}

export async function deleteTwResearchRunCurrent(previewToken: string) {
  return requestJson<Record<string, unknown>>("/tw-research/research-runs/current", {
    method: "DELETE",
    headers: { "X-Deletion-Preview-Token": previewToken },
  });
}

export async function createTwResearchFirstPassJob(body?: {
  stockIds?: string[];
  useMembership?: boolean;
}) {
  const response = await requestJsonWithBody<{ job: Record<string, unknown> }>(
    "/tw-research/first-pass/jobs",
    "POST",
    body ?? { useMembership: true },
  );
  return response.job;
}

export async function fetchTwResearchFirstPassJob(jobId: string) {
  const response = await requestJson<{ job: Record<string, unknown> }>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}`,
  );
  return response.job;
}

export async function runTwResearchFirstPassBatch(
  jobId: string,
  batchSize = 10,
) {
  const response = await requestJsonWithBody<{ job: Record<string, unknown> }>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/batches`,
    "POST",
    { batchSize },
  );
  return response.job;
}

export async function fetchTwResearchFirstPassProgress(jobId: string) {
  const response = await requestJson<{ progress: Record<string, unknown> }>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/progress`,
  );
  return response.progress;
}

export async function fetchTwResearchFirstPassSymbols(
  jobId: string,
  params?: {
    status?: string;
    q?: string;
    completeness?: string;
    stockIds?: string[];
    offset?: number;
    limit?: number;
  },
) {
  const query = new URLSearchParams();
  if (params?.status) query.set("status", params.status);
  if (params?.q) query.set("q", params.q);
  if (params?.completeness) query.set("completeness", params.completeness);
  if (params?.stockIds && params.stockIds.length > 0) {
    query.set("stockIds", params.stockIds.slice(0, 50).join(","));
  }
  if (params?.offset != null) query.set("offset", String(params.offset));
  if (params?.limit != null) query.set("limit", String(params.limit));
  const suffix = query.size ? `?${query.toString()}` : "";
  const response = await requestJson<{ result: Record<string, unknown> }>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/symbols${suffix}`,
  );
  return response.result;
}

export async function fetchTwResearchFirstPassSnapshot(snapshotId: string) {
  return requestJson<Record<string, unknown>>(
    `/tw-research/first-pass/snapshots/${encodeURIComponent(snapshotId)}`,
  );
}

export async function fetchTwResearchFirstPassManifest(snapshotId: string) {
  return requestJson<Record<string, unknown>>(
    `/tw-research/first-pass/snapshots/${encodeURIComponent(snapshotId)}/manifest`,
  );
}

export async function fetchTwResearchFirstPassChunk(
  snapshotId: string,
  chunkIndex = 0,
) {
  return requestJson<Record<string, unknown>>(
    `/tw-research/first-pass/snapshots/${encodeURIComponent(snapshotId)}/chunk`
      + `?chunkIndex=${chunkIndex}`,
  );
}

/** Paginated chip summaries from a frozen first-pass snapshot (#346/#347). */
export async function fetchTwResearchFirstPassChipEvidence(
  snapshotId: string,
  options?: {
    offset?: number;
    limit?: number;
    q?: string;
    stockIds?: string[];
  },
) {
  const params = new URLSearchParams();
  params.set("offset", String(options?.offset ?? 0));
  params.set("limit", String(options?.limit ?? 25));
  if (options?.q) params.set("q", options.q);
  if (options?.stockIds?.length) {
    params.set("stockIds", options.stockIds.slice(0, 50).join(","));
  }
  return requestJson<{
    snapshotId: string;
    contentDigest?: string;
    total: number;
    referenceDay?: string | null;
    rows: Array<Record<string, unknown>>;
  }>(
    `/tw-research/first-pass/snapshots/${encodeURIComponent(snapshotId)}/chip-evidence?${params}`,
  );
}

/** Stage states returned by GET .../pipeline (#379-A). */
export type FirstPassPipelineStageState =
  | "success"
  | "running"
  | "waiting"
  | "partial"
  | "failed"
  | "blocked"
  | "unknown";

export type FirstPassPipelineStageKey =
  | "preflight"
  | "source_datasets"
  | "stock_collection"
  | "quality_gate"
  | "analyst_gate";

export type FirstPassPipelineStage = {
  key: string;
  state: string;
  reason?: string | null;
  /** Null unless durably recorded; never derived client-side. */
  startedAt?: string | null;
  finishedAt?: string | null;
  evidence?: Record<string, unknown> | null;
};

export type FirstPassSourceDataset = {
  dataset: string;
  market: string;
  state: string;
  reason?: string | null;
  persisted?: boolean;
  latestFinalDay?: string | null;
  expectedLatestFinalDay?: string | null;
  finalRowCount?: number;
  latestPeriod?: string | null;
  rowCount?: number;
  revisionCount?: number;
};

export type FirstPassPipeline = {
  schemaVersion?: string;
  jobId: string;
  researchRunId?: string | null;
  isCurrentResearchRun?: boolean;
  generatedAt?: string;
  /** Null for a job that the current research run does not own. */
  executionStatus?: (Record<string, unknown> & { state?: string | null }) | null;
  dataQuality?: { state?: string | null; qualityStatus?: string | null } | null;
  stages: FirstPassPipelineStage[];
  notes?: string[];
};

export type FirstPassTick = {
  id: number;
  jobId: string;
  researchRunId?: string | null;
  leaseGeneration?: number | null;
  trigger?: string | null;
  startedAt?: string | null;
  finishedAt?: string | null;
  outcome: string;
  batchCount?: number;
  batchIds?: string[];
  counts?: { ok?: number; partial?: number; failed?: number };
  budgetStopped?: boolean;
  releasedUnstarted?: number;
  durationMs?: number | null;
  cursorAfter?: number | null;
  reserveCursorAfter?: number | null;
  providerDiagnostics?: Record<string, Record<string, number>> | null;
};

export type FirstPassTicksResponse = {
  jobId: string;
  limit: number;
  retentionPerJob?: number;
  ticks: FirstPassTick[];
};

/** Schema ``tw-first-pass-stock-artifact-v1``; fields are copied from storage as-is. */
export type FirstPassStockArtifact = Record<string, unknown> & {
  schemaVersion?: string;
  mutability?: string;
  contentSha256?: string;
  rowUpdatedAt?: string | null;
  snapshotId?: string | null;
  snapshotCreatedAt?: string | null;
  stockId?: string;
  stockName?: string | null;
};

export type FirstPassArtifactSource =
  | { kind: "snapshot"; snapshotId: string }
  | { kind: "live"; jobId: string };

function firstPassArtifactPath(source: FirstPassArtifactSource, stockId: string): string {
  const stock = encodeURIComponent(stockId);
  return source.kind === "snapshot"
    ? `/tw-research/first-pass/snapshots/${encodeURIComponent(source.snapshotId)}/stocks/${stock}/artifact`
    : `/tw-research/first-pass/jobs/${encodeURIComponent(source.jobId)}/stocks/${stock}/artifact`;
}

export async function fetchTwResearchFirstPassPipeline(jobId: string) {
  return requestJson<FirstPassPipeline>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/pipeline`,
  );
}

export async function fetchTwResearchFirstPassTicks(jobId: string, limit = 50) {
  const bounded = Math.min(200, Math.max(1, Math.trunc(limit)));
  return requestJson<FirstPassTicksResponse>(
    `/tw-research/first-pass/jobs/${encodeURIComponent(jobId)}/ticks?limit=${bounded}`,
  );
}

export async function fetchTwResearchFirstPassArtifact(
  source: FirstPassArtifactSource,
  stockId: string,
) {
  return requestJson<FirstPassStockArtifact>(firstPassArtifactPath(source, stockId));
}

/** Server bytes and server filename (Content-Disposition), credentials included. */
export async function downloadTwResearchFirstPassArtifact(
  source: FirstPassArtifactSource,
  stockId: string,
): Promise<DownloadedFile> {
  return requestDownload(firstPassArtifactPath(source, stockId));
}

export async function submitTwResearchCandidateSet(body: {
  firstPassSnapshotId: string;
  firstPassDigest: string;
  stockIds: string[];
  origin?: "manual" | "analyst";
  expectedVersion?: number;
  selectionReasons?: Record<string, unknown>;
}) {
  const response = await requestJsonWithBody<{ candidateSet: Record<string, unknown> }>(
    "/tw-research/candidate-sets",
    "POST",
    body,
  );
  return response.candidateSet;
}

export async function fetchTwResearchLatestCandidateSet() {
  const response = await requestJson<{ candidateSet: Record<string, unknown> }>(
    "/tw-research/candidate-sets/latest",
  );
  return response.candidateSet;
}

export async function fetchTwResearchCandidateSet(
  candidateSetId: string,
  version: number,
) {
  const response = await requestJson<{ candidateSet: Record<string, unknown> }>(
    `/tw-research/candidate-sets/${encodeURIComponent(candidateSetId)}`
      + `?version=${encodeURIComponent(String(version))}`,
  );
  return response.candidateSet;
}

export async function createTwResearchTechnicalScanFromCandidateSet(body?: {
  expectedVersion?: number;
  candidateSetId?: string;
  targetCount?: number;
  tradingDay?: string;
  dailyOverrideIds?: string[];
}) {
  const response = await requestJsonWithBody<{ scan: TwResearchScanSnapshot }>(
    "/tw-research/candidate-sets/technical-scan",
    "POST",
    body ?? {},
  );
  return response.scan;
}

type TwResearchFirstPassProgress = {
  status?: string;
  processed?: number;
  total?: number;
  okCount?: number;
  partialCount?: number;
  failedCount?: number;
  nextRetryAt?: string | null;
  lastError?: string | null;
  lastErrorClass?: string | null;
  updatedAt?: string | null;
};

type TwResearchFirstPassDrain = {
  armed: boolean;
  available: boolean;
  reason?: string | null;
  lastTickAt?: string | null;
  lastOutcome?: string | null;
  autoPaused?: boolean | null;
  autoPauseReason?: string | null;
};

export type TwResearchExecutionStatus = {
  state?: string;
  authorized?: boolean;
  scheduleEnabled?: boolean;
  drainAvailable?: boolean;
  drainBlocker?: string | null;
  drainLastTickAt?: string | null;
  drainLastOutcome?: string | null;
  drainNoopTick?: boolean | null;
  drainFresh?: boolean | null;
  jobUpdatedAt?: string | null;
  /** MAX(symbol.updated_at) for ok/partial/failed — not job lease/admin updates. */
  lastDataProgressAt?: string | null;
  blocker?: string | null;
  nextAction?: string | null;
  jobId?: string | null;
  jobStatus?: string | null;
  leaseActive?: boolean;
  leaseExpiresAt?: string | null;
  universeSize?: number | null;
  processedCount?: number | null;
  pendingCount?: number | null;
  /**
   * Scheduler observation. Ordinary responses are `unknown`: authorization
   * and a recent tick do not prove unattended continuation (#371).
   */
  schedulingReadiness?: "verified" | "paused" | "unknown" | null;
  notes?: string[];
};

/** Honest Phase-2 technical execution block (#361). Prefer over implying analysis ran. */
export type TwResearchPhase2ExecutionStatus = {
  state?: string;
  authorized?: boolean;
  drainAvailable?: boolean;
  drainBlocker?: string | null;
  drainLastTickAt?: string | null;
  drainFresh?: boolean | null;
  blocker?: string | null;
  nextAction?: string | null;
  technicalScanId?: string | null;
  scanStatus?: string | null;
  leaseActive?: boolean;
  leaseExpiresAt?: string | null;
  universeSize?: number | null;
  processedCount?: number | null;
  remainingCount?: number | null;
  /** Evaluated indicator rows only — excludes failed / insufficient / pending. */
  analyzedCount?: number | null;
  insufficientHistoryCount?: number | null;
  failedCount?: number | null;
  pendingCount?: number | null;
  hasTechnicalWork?: boolean | null;
  phase2Enabled?: boolean | null;
  candidateSelection?: string | null;
  notes?: string[];
};

/** Persisted MACD/KD snapshot on a Stage-4 results row (#361). */
export type TwResearchTechnicalIndicatorSnapshot = {
  asOf?: string | null;
  dif?: number | null;
  signal?: number | null;
  osc?: number | null;
  k?: number | null;
  d?: number | null;
  barCount?: number | null;
  quality?: string | null;
  passStatus?: string | null;
  executionStatus?: string | null;
  priceBasis?: string | null;
  calculationVersion?: string | null;
  timeframe?: string | null;
  reason?: string | null;
  sourceProvider?: string | null;
  historyCacheLocation?: string | null;
  historyOrigin?: string | null;
  firstBarAsOf?: string | null;
  lastBarAsOf?: string | null;
  calculatedAt?: string | null;
  sourceProviderStatus?: string | null;
  historyRangeStatus?: string | null;
  historyCacheStatus?: string | null;
};

type TwResearchTechnicalInsufficientHistory = {
  reason: string;
  requiredBars: number;
  availableBars?: number | null;
  timeframe: string;
};

type TwResearchTechnicalPassComponent = {
  component: string;
  value?: number | null;
  threshold: string;
  passed?: boolean | null;
  missing?: boolean;
};

export type TwResearchTechnicalPassEvaluation = {
  passStatus?: string | null;
  quality?: string | null;
  components?: TwResearchTechnicalPassComponent[];
};

export type TwResearchTechnicalResultCandidate = {
  stockId: string;
  name?: string | null;
  monthly?: TwResearchTechnicalIndicatorSnapshot | null;
  daily?: TwResearchTechnicalIndicatorSnapshot | null;
  overallStageResult: string;
  technicalStage?: string | null;
  insufficientHistory?: TwResearchTechnicalInsufficientHistory | null;
  rejectionReason?: string | null;
  dailyNotRunReason?: string | null;
  monthlyPassEvaluation?: TwResearchTechnicalPassEvaluation | null;
  dailyPassEvaluation?: TwResearchTechnicalPassEvaluation | null;
};

/** GET /research-runs/technical-results (#361). */
export type TwResearchTechnicalResults = {
  researchRunId?: string | null;
  technicalScanId: string;
  scanStatus: string;
  tradingDay?: string | null;
  calculationVersion?: string | null;
  priceBasis?: string | null;
  scanUpdatedAt?: string | null;
  universeSize?: number;
  processedCount?: number;
  remainingCount?: number;
  analyzedCount?: number;
  calculatedCount?: number;
  verifiedCount?: number;
  dailySkippedCount?: number;
  errorCount?: number;
  pendingCount?: number;
  deferredCount?: number;
  unknownCount?: number;
  insufficientHistoryCount?: number;
  waitingForHistoryCount?: number;
  viewingHistorical?: boolean;
  isCurrentRunScan?: boolean;
  phase2Execution?: TwResearchPhase2ExecutionStatus | null;
  passRule?: Record<string, unknown> | null;
  candidates: TwResearchTechnicalResultCandidate[];
  requiredBars?: { monthly?: number; daily?: number };
};

export async function fetchTwResearchTechnicalResults(scanId?: string | null) {
  const qs =
    typeof scanId === "string" && scanId.trim()
      ? `?scanId=${encodeURIComponent(scanId.trim())}`
      : "";
  return requestJson<TwResearchTechnicalResults>(
    `/tw-research/research-runs/technical-results${qs}`,
  );
}

export type TwResearchRun = {
  researchRunId: string;
  userId: string;
  phase: string;
  status: string;
  tradingDay?: string | null;
  firstPassJobId?: string | null;
  firstPassSnapshotId?: string | null;
  candidateSetId?: string | null;
  candidateSetVersion?: number | null;
  technicalScanId?: string | null;
  gates?: Record<string, unknown>;
  dimensions?: Record<string, unknown>;
  notes?: string[];
  scheduleEnabled?: boolean;
  firstPassProgress?: TwResearchFirstPassProgress | null;
  firstPassDrain?: TwResearchFirstPassDrain | null;
  execution?: TwResearchExecutionStatus | null;
  /** Phase-2 technical honesty; fall back to `execution` only for phase1 messages. */
  phase2Execution?: TwResearchPhase2ExecutionStatus | null;
  notNotionPublisher?: boolean;
  /**
   * CronJob suspend observation. Null/undefined = unknown (API does not probe
   * Kubernetes on ordinary requests). Never treat as authoritative readiness.
   */
  cronjobRemainsSuspended?: boolean | null;
  durable?: boolean;
  /** Creation claim is live (token present server-side and not expired). */
  jobClaimActive?: boolean | null;
  jobClaimExpiresAt?: string | null;
  pendingFirstPassJobId?: string | null;
  phase2ClaimActive?: boolean | null;
  phase2ClaimExpiresAt?: string | null;
  pendingTechnicalScanId?: string | null;
  createdAt?: string;
  updatedAt?: string;
};

export async function fetchTwResearchRunCurrent(init?: { signal?: AbortSignal }) {
  const response = await requestJson<{
    researchRun: TwResearchRun;
    execution?: TwResearchExecutionStatus | null;
    phase2Execution?: TwResearchPhase2ExecutionStatus | null;
  }>("/tw-research/research-runs/current", { signal: init?.signal });
  return {
    ...response.researchRun,
    execution: response.execution ?? response.researchRun.execution ?? null,
    phase2Execution:
      response.phase2Execution ?? response.researchRun.phase2Execution ?? null,
  };
}

export type TwResearchRunStartResult = TwResearchRun & {
  execution?: TwResearchExecutionStatus | null;
  phase2Execution?: TwResearchPhase2ExecutionStatus | null;
  /** Present on Start/Resume: new job vs existing job (#362). */
  startOutcome?:
    | "job_created"
    | "job_resumed"
    | "drain_rearmed"
    | "creation_in_progress"
    | (string & {})
    | null;
};

export async function startTwResearchRun(body?: {
  phase?: "phase1_first_pass";
  tradingDay?: string;
  notes?: string[];
}): Promise<TwResearchRunStartResult> {
  const response = await requestJsonWithBody<{
    researchRun: TwResearchRun;
    execution?: TwResearchExecutionStatus | null;
    phase2Execution?: TwResearchPhase2ExecutionStatus | null;
    startOutcome?: string | null;
  }>("/tw-research/research-runs/start", "POST", body ?? { phase: "phase1_first_pass" });
  return {
    ...response.researchRun,
    execution: response.execution ?? null,
    phase2Execution: response.phase2Execution ?? null,
    startOutcome: response.startOutcome ?? null,
  };
}

export async function adoptTwResearchFirstPassJob(body: {
  jobId: string;
  confirmUniverseDigest: string;
}): Promise<TwResearchRunStartResult> {
  const response = await requestJsonWithBody<{
    researchRun: TwResearchRun;
    execution?: TwResearchExecutionStatus | null;
    phase2Execution?: TwResearchPhase2ExecutionStatus | null;
    startOutcome?: string | null;
  }>("/tw-research/research-runs/adopt-first-pass-job", "POST", body);
  return {
    ...response.researchRun,
    execution: response.execution ?? null,
    phase2Execution: response.phase2Execution ?? null,
    startOutcome: response.startOutcome ?? null,
  };
}

export async function advanceTwResearchRunGate(params?: {
  firstPassJobId?: string;
  firstPassSnapshotId?: string;
  jobStatus?: string;
  scanStatus?: string;
}) {
  const query = new URLSearchParams();
  if (params?.firstPassJobId) query.set("firstPassJobId", params.firstPassJobId);
  if (params?.firstPassSnapshotId) {
    query.set("firstPassSnapshotId", params.firstPassSnapshotId);
  }
  if (params?.jobStatus) query.set("jobStatus", params.jobStatus);
  if (params?.scanStatus) query.set("scanStatus", params.scanStatus);
  const suffix = query.size ? `?${query.toString()}` : "";
  const response = await requestJsonWithBody<{ researchRun: TwResearchRun }>(
    `/tw-research/research-runs/gate${suffix}`,
    "POST",
    {},
  );
  return response.researchRun;
}

export async function postTwResearchReportEvidence(body?: {
  tradingDay?: string;
  firstPassSnapshotId?: string;
  scanId?: string;
}) {
  const response = await requestJsonWithBody<{ evidence: Record<string, unknown> }>(
    "/tw-research/report-evidence",
    "POST",
    body ?? {},
  );
  return response.evidence;
}

export async function fetchTwResearchReportEvidenceExampleZhTw() {
  return requestJson<Record<string, unknown>>(
    "/tw-research/report-evidence/example-zh-tw",
  );
}
