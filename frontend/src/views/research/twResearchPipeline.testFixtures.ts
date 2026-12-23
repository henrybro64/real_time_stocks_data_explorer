/**
 * Test-only fixtures for the First-Pass Stage View (#379-B).
 * Shapes mirror the #379-A API; values (e.g. 13/73) are fixtures, never live data.
 */
import type {
  FirstPassPipeline,
  FirstPassStockArtifact,
  FirstPassTick,
} from "../../services/api/twResearch";

export const FIXTURE_JOB_ID = "fpj_fixture_379b";
export const FIXTURE_SNAPSHOT_ID = "fps_fixture_379b";

const peNotPersisted = (market: string) => ({
  dataset: "official_pe_day_files",
  market,
  state: "unknown",
  reason: "not_persisted",
  persisted: false,
});

export function pipelineExecutorUnavailable(): FirstPassPipeline {
  return {
    schemaVersion: "tw-first-pass-pipeline-v1",
    jobId: FIXTURE_JOB_ID,
    researchRunId: "rr_fixture_379b",
    isCurrentResearchRun: true,
    executionStatus: { state: "executor_unavailable", blocker: "first_pass_drain_not_armed" },
    dataQuality: { state: "waiting", qualityStatus: "incomplete" },
    stages: [
      {
        key: "preflight",
        state: "blocked",
        reason: "first_pass_drain_not_armed",
        startedAt: null,
        finishedAt: "2026-12-20T01:00:00",
        evidence: { universeSize: 73, executionState: "executor_unavailable" },
      },
      {
        key: "source_datasets",
        state: "unknown",
        reason: "aggregate_of_persisted_datasets",
        startedAt: null,
        finishedAt: null,
        evidence: {
          boards: ["TWSE"],
          datasets: [
            {
              dataset: "institutional",
              market: "TWSE",
              latestFinalDay: null,
              expectedLatestFinalDay: "2026-12-22",
              finalRowCount: 0,
              revisionCount: 0,
              state: "unknown",
              reason: "no_final_rows",
            },
            peNotPersisted("TWSE"),
          ],
          notPersisted: ["official_pe_day_files"],
        },
      },
      {
        key: "stock_collection",
        state: "blocked",
        reason: "first_pass_drain_not_armed",
        startedAt: null,
        finishedAt: null,
        evidence: {
          jobStatus: "pending",
          universeSize: 73,
          processedCount: 0,
          pendingCount: 73,
          lastProgressAt: null,
        },
      },
      {
        key: "quality_gate",
        state: "waiting",
        reason: "no_symbols_attempted",
        startedAt: null,
        finishedAt: null,
        evidence: {
          coverage: { universeSize: 73, attempted: 0, ok: 0, partial: 0, failed: 0, pending: 73 },
        },
      },
      {
        key: "analyst_gate",
        state: "blocked",
        reason: "first_pass_not_finalized",
        startedAt: null,
        finishedAt: null,
        evidence: { gates: { candidateSelection: "pending" }, phase2AutoStart: false },
      },
    ],
  };
}

/** Mid-run mixed fixture: 13/73 processed (10 ok, 2 partial, 1 failed). */
export function pipelineMidRunMixed(): FirstPassPipeline {
  return {
    schemaVersion: "tw-first-pass-pipeline-v1",
    jobId: FIXTURE_JOB_ID,
    researchRunId: "rr_fixture_379b",
    isCurrentResearchRun: true,
    executionStatus: { state: "actively_collecting", blocker: null },
    dataQuality: { state: "running", qualityStatus: "incomplete" },
    stages: [
      {
        key: "preflight",
        state: "success",
        reason: null,
        startedAt: null,
        finishedAt: "2026-12-22T01:00:00+00:00",
        evidence: { universeSize: 73, executionState: "actively_collecting" },
      },
      {
        key: "source_datasets",
        state: "waiting",
        reason: "aggregate_of_persisted_datasets",
        startedAt: null,
        finishedAt: null,
        evidence: {
          boards: ["TWSE", "TPEx"],
          datasets: [
            {
              dataset: "institutional",
              market: "TWSE",
              latestFinalDay: "2026-12-22",
              expectedLatestFinalDay: "2026-12-22",
              finalRowCount: 1325,
              revisionCount: 0,
              state: "success",
              reason: null,
            },
            {
              dataset: "margin",
              market: "TPEx",
              latestFinalDay: "2026-12-19",
              expectedLatestFinalDay: "2026-12-22",
              finalRowCount: 940,
              revisionCount: 2,
              state: "waiting",
              reason: "latest_final_day_behind_expected",
            },
            {
              dataset: "official_monthly_revenue",
              market: "TWSE",
              latestPeriod: "2026-11",
              rowCount: 1100,
              revisionCount: 3,
              state: "success",
              reason: null,
            },
            peNotPersisted("TWSE"),
          ],
          notPersisted: ["official_pe_day_files"],
        },
      },
      {
        key: "stock_collection",
        state: "running",
        reason: "actively_collecting",
        startedAt: null,
        finishedAt: null,
        evidence: {
          jobStatus: "running",
          universeSize: 73,
          processedCount: 13,
          pendingCount: 60,
          lastProgressAt: "2026-12-22T03:15:00+00:00",
        },
      },
      {
        key: "quality_gate",
        state: "running",
        reason: "collection_in_progress",
        startedAt: null,
        finishedAt: null,
        evidence: {
          coverage: { universeSize: 73, attempted: 13, ok: 10, partial: 2, failed: 1, pending: 60 },
        },
      },
      {
        key: "analyst_gate",
        state: "blocked",
        reason: "first_pass_not_finalized",
        startedAt: null,
        finishedAt: null,
        evidence: { gates: { candidateSelection: "pending" }, phase2AutoStart: false },
      },
    ],
  };
}

/** Execution completed while evidence is only partial (73/73: 65 ok, 5 partial, 3 failed). */
export function pipelineCompletedWithPartials(): FirstPassPipeline {
  const base = pipelineMidRunMixed();
  return {
    ...base,
    executionStatus: { state: "awaiting_analyst_candidate_selection", blocker: null },
    dataQuality: { state: "partial", qualityStatus: "complete_attempted" },
    stages: base.stages.map((stage) => {
      switch (stage.key) {
        case "stock_collection":
          return {
            ...stage,
            state: "success",
            reason: null,
            finishedAt: "2026-12-22T05:00:00+00:00",
            evidence: {
              jobStatus: "completed",
              universeSize: 73,
              processedCount: 73,
              pendingCount: 0,
              lastProgressAt: "2026-12-22T04:58:00+00:00",
            },
          };
        case "quality_gate":
          return {
            ...stage,
            state: "partial",
            reason: "partial_or_failed_evidence",
            finishedAt: "2026-12-22T05:00:00+00:00",
            evidence: {
              coverage: { universeSize: 73, attempted: 73, ok: 65, partial: 5, failed: 3, pending: 0 },
            },
          };
        case "analyst_gate":
          return { ...stage, state: "waiting", reason: "awaiting_analyst_candidate_selection" };
        default:
          return stage;
      }
    }),
  };
}

export function fixtureTicks(): FirstPassTick[] {
  return [
    {
      id: 3,
      jobId: FIXTURE_JOB_ID,
      leaseGeneration: 6,
      trigger: "cronjob_token",
      startedAt: "2026-12-22T03:20:00+00:00",
      finishedAt: "2026-12-22T03:20:05+00:00",
      outcome: "error:RuntimeError",
      batchCount: 0,
      batchIds: [],
      counts: { ok: 0, partial: 0, failed: 0 },
      budgetStopped: false,
      durationMs: 5000,
      providerDiagnostics: null,
    },
    {
      id: 2,
      jobId: FIXTURE_JOB_ID,
      leaseGeneration: 5,
      trigger: "cronjob_token",
      startedAt: "2026-12-22T03:10:00+00:00",
      finishedAt: "2026-12-22T03:10:41+00:00",
      outcome: "max_batches_reached",
      batchCount: 2,
      batchIds: ["TW:2330", "TW:2317", "TW:6202"],
      counts: { ok: 1, partial: 1, failed: 1 },
      budgetStopped: true,
      durationMs: 41000,
      providerDiagnostics: { twse: { requests: 6, timeouts: 1, rate_limited: 2 } },
    },
    {
      id: 1,
      jobId: FIXTURE_JOB_ID,
      leaseGeneration: 4,
      trigger: "user",
      startedAt: "2026-12-22T03:00:00+00:00",
      finishedAt: "2026-12-22T03:00:01+00:00",
      outcome: "lease_held",
      batchCount: 0,
      batchIds: [],
      counts: { ok: 0, partial: 0, failed: 0 },
      budgetStopped: false,
      durationMs: 1000,
      providerDiagnostics: null,
    },
  ];
}

export function fixtureSymbols() {
  return {
    jobId: FIXTURE_JOB_ID,
    offset: 0,
    limit: 20,
    total: 3,
    records: [
      {
        stockId: "TW:2330",
        stockName: "台積電",
        nameStatus: "ok",
        status: "ok",
        updatedAt: "2026-12-22T03:10:30+00:00",
      },
      {
        stockId: "TW:2317",
        stockName: "鴻海",
        nameStatus: "ok",
        status: "partial",
        updatedAt: "2026-12-22T03:10:35+00:00",
      },
      {
        stockId: "TW:6202",
        stockName: null,
        nameStatus: "unavailable",
        status: "failed",
        updatedAt: "2026-12-22T03:10:40+00:00",
      },
    ],
  };
}

export function fixtureLiveArtifact(stockId = "TW:2330"): FirstPassStockArtifact {
  return {
    schemaVersion: "tw-first-pass-stock-artifact-v1",
    mutability: "live",
    jobId: FIXTURE_JOB_ID,
    snapshotId: null,
    stockId,
    stockName: "台積電",
    status: "ok",
    statusSource: "symbol_row",
    rowUpdatedAt: "2026-12-22T03:10:30+00:00",
    fields: {
      official_pe: { value: 18.25, status: "ok", source: "twse_official", source_as_of: "2026-12-19" },
      official_pb: { value: null, status: "unavailable", reason: "official_pb_not_present" },
    },
    contentSha256: "1111111111111111111111111111111111111111111111111111111111111111",
    artifactGeneratedAt: "2026-12-22T03:30:00+00:00",
  };
}

export function fixtureSnapshotArtifact(stockId = "TW:2330"): FirstPassStockArtifact {
  return {
    schemaVersion: "tw-first-pass-stock-artifact-v1",
    mutability: "immutable",
    jobId: FIXTURE_JOB_ID,
    snapshotId: FIXTURE_SNAPSHOT_ID,
    snapshotCreatedAt: "2026-12-22T05:00:00",
    stockId,
    stockName: "台積電",
    status: null,
    statusSource: "not_recorded_in_snapshot",
    runId: null,
    runIdSource: "not_recorded_in_snapshot",
    rowUpdatedAt: null,
    fields: {
      official_pe: { value: 18.25, status: "ok", source: "twse_official", source_as_of: "2026-12-19" },
    },
    contentSha256: "2222222222222222222222222222222222222222222222222222222222222222",
    artifactGeneratedAt: "2026-12-22T05:30:00+00:00",
  };
}
