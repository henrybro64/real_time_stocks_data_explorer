import { describe, expect, it } from "vitest";

import {
  DRAIN_TICK_FRESH_MS,
  batchLooksAllFailed,
  drainAllowsAutomaticCollection,
  drainTickIsFresh,
  firstPassNextActionKey,
  firstPassPlainStatusKey,
  firstPassPlainStatusMessageKey,
  resolveSchedulingReadiness,
  formatTaipeiDate,
  formatTaipeiDateTime,
  jobHistoryOptionLabel,
  jobQualityPlainKey,
  normalizeFailureClass,
  normalizeFirstPassCounts,
  technicalScanPlainStatusKey,
  technicalScanQualityPlainKey,
} from "./researchStatusCopy";

const NOW = Date.parse("2026-11-13T04:00:00Z");
const freshTick = new Date(NOW - 5 * 60 * 1000).toISOString();
const oldTick = new Date(NOW - 30 * 60 * 1000).toISOString();
const armedFresh = { armed: true, available: true, lastTickAt: freshTick };
const armedStale = { armed: true, available: true, lastTickAt: oldTick };
const armedNoTick = { armed: true, available: true };
const drainOff = { armed: false, available: false };

const unfinished = {
  status: "running",
  universeSize: 73,
  processedCount: 20,
  pendingCount: 53,
  okCount: 20,
  cursor: 20,
};

describe("firstPassPlainStatusKey buckets", () => {
  it("does not call pending zero-progress jobs running", () => {
    expect(
      firstPassPlainStatusKey({
        status: "running",
        universeSize: 73,
        processedCount: 0,
        cursor: 0,
      }),
    ).toBe("not_started_unverified");
    expect(
      firstPassPlainStatusKey(
        {
          status: "pending",
          universeSize: 73,
          processedCount: 0,
        },
        { drain: drainOff },
      ),
    ).toBe("not_started");
  });

  it("collecting_now only when a live lease is held", () => {
    expect(
      firstPassPlainStatusKey(
        { ...unfinished, leaseActive: true },
        { drain: drainOff, now: NOW },
      ),
    ).toBe("collecting_now");
    // First batch in flight (0 processed) is also collecting_now, not not_started.
    expect(
      firstPassPlainStatusKey(
        {
          status: "running",
          universeSize: 73,
          processedCount: 0,
          cursor: 0,
          leaseActive: true,
        },
        { drain: drainOff, now: NOW },
      ),
    ).toBe("collecting_now");
  });

  it("never reports collecting_now when the data is stale", () => {
    expect(
      firstPassPlainStatusKey(
        { ...unfinished, leaseActive: true },
        { drain: armedFresh, now: NOW, stale: true },
      ),
    ).toBe("execution_unknown");
  });

  it("stale last-known active processing is unknown, not idle", () => {
    const bucket = firstPassPlainStatusKey(
      { ...unfinished, leaseActive: true },
      {
        drain: armedFresh,
        executionState: "actively_collecting",
        now: NOW,
        stale: true,
      },
    );
    expect(bucket).toBe("execution_unknown");
    expect(bucket).not.toBe("collecting_now");
    expect(bucket).not.toBe("scheduling_unverified");
    expect(firstPassNextActionKey(bucket)).toBe("execution_unknown");
    expect(firstPassPlainStatusMessageKey(bucket)).toBe(
      "research.tw.plainStatus.execution_unknown",
    );
  });

  it("stale previously-idle unfinished progress is unknown, not idle-now", () => {
    const bucket = firstPassPlainStatusKey(unfinished, {
      drain: armedFresh,
      scheduleEnabled: true,
      schedulingReadiness: "unknown",
      executionState: "execution_authorized",
      now: NOW,
      stale: true,
    });
    expect(bucket).toBe("execution_unknown");
    expect(bucket).not.toBe("scheduling_unverified");
    expect(bucket).not.toBe("paused_auto");
    expect(bucket).not.toBe("collecting_now");
    expect(firstPassNextActionKey(bucket)).toBe("execution_unknown");
  });

  it("stale refresh preserves durable terminal outcomes", () => {
    expect(
      firstPassPlainStatusKey(
        {
          status: "completed",
          universeSize: 73,
          processedCount: 73,
          pendingCount: 0,
          okCount: 70,
          partialCount: 3,
          failedCount: 0,
          activeSnapshotId: "fps_done",
        },
        { stale: true, now: NOW },
      ),
    ).toBe("ready_for_candidates");
    expect(
      firstPassPlainStatusKey(
        {
          status: "failed",
          universeSize: 10,
          processedCount: 10,
          okCount: 0,
          partialCount: 0,
          failedCount: 10,
          pendingCount: 0,
        },
        { stale: true, now: NOW },
      ),
    ).toBe("all_failed");
    expect(
      firstPassPlainStatusKey(
        { status: "budget_exhausted", universeSize: 73, processedCount: 20 },
        { stale: true, executionState: "failed", now: NOW },
      ),
    ).toBe("budget_exhausted");
  });

  it("running + cursor>0 + no lease + drain off → paused_manual (never collecting)", () => {
    const bucket = firstPassPlainStatusKey(
      { ...unfinished, leaseActive: false },
      { drain: drainOff, now: NOW },
    );
    expect(bucket).toBe("paused_manual");
    expect(bucket).not.toMatch(/collecting/);
    // Missing drain is not a confirmed pause and not automatic continuation.
    expect(
      firstPassPlainStatusKey(unfinished, { drain: null, now: NOW }),
    ).toBe("scheduling_unverified");
  });

  it("verified scheduling keeps paused_auto only when the tick is fresh", () => {
    const verified = { schedulingReadiness: "verified" as const, now: NOW };
    expect(
      firstPassPlainStatusKey(unfinished, { drain: armedFresh, ...verified }),
    ).toBe("paused_auto");
    expect(DRAIN_TICK_FRESH_MS).toBe(15 * 60 * 1000);
    const edge = { armed: true, available: true, lastTickAt: new Date(NOW - DRAIN_TICK_FRESH_MS).toISOString() };
    expect(firstPassPlainStatusKey(unfinished, { drain: edge, ...verified })).toBe(
      "paused_auto",
    );
    expect(
      firstPassPlainStatusKey(unfinished, { drain: armedFresh, now: NOW }),
    ).toBe("scheduling_unverified");
  });

  it("armed without verified scheduling is unverified, including a stale tick", () => {
    expect(
      firstPassPlainStatusKey(unfinished, { drain: armedStale, now: NOW }),
    ).toBe("scheduling_unverified_stale");
    expect(
      firstPassPlainStatusKey(unfinished, { drain: armedNoTick, now: NOW }),
    ).toBe("scheduling_unverified_stale");
    expect(
      firstPassPlainStatusKey(unfinished, {
        drain: { armed: true, available: true, lastTickAt: "not-a-date" },
        now: NOW,
      }),
    ).toBe("scheduling_unverified_stale");
    expect(
      firstPassPlainStatusKey(unfinished, {
        drain: armedStale,
        schedulingReadiness: "verified",
        now: NOW,
      }),
    ).toBe("paused_auto_stale");
  });

  it("paused_manual when drain is armed but unavailable or disarmed", () => {
    expect(
      firstPassPlainStatusKey(unfinished, {
        drain: { armed: true, available: false, lastTickAt: freshTick },
        now: NOW,
      }),
    ).toBe("paused_manual");
    expect(
      firstPassPlainStatusKey(unfinished, {
        drain: { armed: false, available: true, lastTickAt: freshTick },
        now: NOW,
      }),
    ).toBe("paused_manual");
  });

  it("does not treat scheduleEnabled as scheduler readiness when drain is absent", () => {
    expect(
      firstPassPlainStatusKey(unfinished, {
        drain: null,
        scheduleEnabled: true,
        now: NOW,
      }),
    ).toBe("scheduling_unverified");
    expect(
      firstPassNextActionKey("not_started", {
        drain: null,
        scheduleEnabled: true,
      }),
    ).toBe("not_started_unverified");
    // Drain present and off is a known pause, even if a legacy flag says enabled.
    expect(
      firstPassPlainStatusKey(unfinished, {
        drain: drainOff,
        scheduleEnabled: true,
        now: NOW,
      }),
    ).toBe("paused_manual");
    expect(drainAllowsAutomaticCollection(drainOff, true)).toBe(false);
    expect(drainAllowsAutomaticCollection(null, true)).toBe(false);
    expect(drainAllowsAutomaticCollection(undefined, false)).toBe(false);
    expect(
      drainAllowsAutomaticCollection(armedFresh, true, "verified"),
    ).toBe(true);
    expect(resolveSchedulingReadiness({ cronjobRemainsSuspended: false, drain: armedFresh })).toBe(
      "unknown",
    );
    expect(resolveSchedulingReadiness({ cronjobRemainsSuspended: true, drain: armedFresh })).toBe(
      "paused",
    );
  });

  it("accepts a function clock", () => {
    expect(drainTickIsFresh(armedFresh, () => NOW)).toBe(true);
    expect(drainTickIsFresh(armedFresh, () => new Date(NOW + 60 * 60 * 1000))).toBe(
      false,
    );
  });

  it("keeps waiting_retry / failed / budget_exhausted", () => {
    expect(
      firstPassPlainStatusKey({ ...unfinished, status: "deferred", failedCount: 3 }),
    ).toBe("waiting_retry");
    expect(
      firstPassPlainStatusKey({
        status: "failed",
        universeSize: 73,
        processedCount: 20,
        okCount: 15,
        failedCount: 5,
      }),
    ).toBe("failed");
    expect(
      firstPassPlainStatusKey({ status: "budget_exhausted", universeSize: 5 }),
    ).toBe("budget_exhausted");
    expect(firstPassPlainStatusKey(null)).toBe("idle");
    expect(firstPassPlainStatusKey({ status: "" })).toBe("idle");
  });

  it("marks snapshot-complete jobs ready for candidates", () => {
    expect(
      firstPassPlainStatusKey({
        status: "completed",
        universeSize: 73,
        processedCount: 73,
        okCount: 60,
        partialCount: 10,
        failedCount: 3,
        activeSnapshotId: "fps_1",
      }),
    ).toBe("ready_for_candidates");
  });

  it("treats count-free partial list rows with a snapshot as terminal", () => {
    // Job-list payloads often omit processed/pending counts.
    expect(
      firstPassPlainStatusKey({
        status: "partial",
        activeSnapshotId: "fps_done",
      }),
    ).toBe("ready_for_candidates");
    expect(
      jobHistoryOptionLabel(
        {
          status: "partial",
          qualityStatus: "complete_attempted",
          createdAt: "2026-11-13T02:00:00Z",
          activeSnapshotId: "fps_done",
        },
        ((key: string) => {
          const map: Record<string, string> = {
            "research.tw.dateUnknown": "date unknown",
            "research.tw.plainStatus.ready_for_candidates": "Ready for candidates",
            "research.tw.plainStatus.paused_manual": "Paused: no collection is running",
            "research.tw.jobQuality.attempted": "All attempted (may have gaps)",
            "research.tw.jobQuality.incomplete": "Incomplete",
          };
          return map[key] ?? key;
        }) as never,
        "en",
      ),
    ).toMatch(/Ready for candidates/);
  });

  it("completed 73/73 with only failures is all_failed (terminal)", () => {
    const progress = {
      status: "completed" as const,
      universeSize: 10,
      processedCount: 10,
      okCount: 0,
      partialCount: 0,
      failedCount: 10,
      pendingCount: 0,
    };
    const counts = normalizeFirstPassCounts(progress);
    expect(batchLooksAllFailed(counts)).toBe(true);
    expect(firstPassPlainStatusKey(progress)).toBe("all_failed");
    expect(
      firstPassPlainStatusKey({ ...progress, status: "partial" }),
    ).toBe("all_failed");
    expect(firstPassPlainStatusKey({ ...progress, status: "failed" })).toBe(
      "all_failed",
    );
    expect(firstPassNextActionKey("all_failed")).toBe("all_failed");
  });

  it("unfinished job with only failures so far is NOT all_failed", () => {
    const onlyFailures = {
      status: "running" as const,
      universeSize: 73,
      processedCount: 10,
      okCount: 0,
      partialCount: 0,
      failedCount: 10,
      pendingCount: 63,
      cursor: 10,
    };
    expect(firstPassPlainStatusKey(onlyFailures, { drain: drainOff, now: NOW })).toBe(
      "paused_manual",
    );
    expect(
      firstPassPlainStatusKey(onlyFailures, { drain: armedFresh, now: NOW }),
    ).toBe("scheduling_unverified");
    expect(
      firstPassPlainStatusKey(
        { ...onlyFailures, leaseActive: true },
        { drain: drainOff, now: NOW },
      ),
    ).toBe("collecting_now");
    expect(
      firstPassPlainStatusKey({ ...onlyFailures, status: "deferred" }),
    ).toBe("waiting_retry");
    // `partial` with symbols still pending is unfinished, not terminal.
    expect(
      firstPassPlainStatusKey(
        { ...onlyFailures, status: "partial" },
        { drain: drainOff, now: NOW },
      ),
    ).toBe("paused_manual");
  });

  it("73/73 with gaps and no snapshot is not shown as ready or complete", () => {
    const bucket = firstPassPlainStatusKey(
      {
        status: "completed",
        universeSize: 73,
        processedCount: 73,
        okCount: 60,
        partialCount: 5,
        failedCount: 8,
        pendingCount: 0,
      },
      { drain: drainOff, now: NOW },
    );
    expect(bucket).not.toBe("ready_for_candidates");
    expect(bucket).not.toBe("collecting_now");
  });
});

describe("jobHistoryOptionLabel / jobQualityPlainKey", () => {
  const t = (key: string) => {
    const map: Record<string, string> = {
      "research.tw.dateUnknown": "date unknown",
      "research.tw.plainStatus.paused_manual": "Progress is saved. Automatic collection is paused.",
      "research.tw.plainStatus.scheduling_unverified":
        "Progress is saved and no batch is running; it has not been confirmed whether automatic collection will continue.",
      "research.tw.plainStatus.not_started": "Not started yet",
      "research.tw.plainStatus.ready_for_candidates": "Ready for candidates",
      "research.tw.jobQuality.complete": "Complete",
      "research.tw.jobQuality.attempted": "All attempted (may have gaps)",
      "research.tw.jobQuality.partial": "Partial",
      "research.tw.jobQuality.incomplete": "Incomplete",
    };
    return map[key] ?? key;
  };

  it("maps qualityStatus to Complete / Attempted / Partial / Incomplete", () => {
    expect(jobQualityPlainKey("complete_attempted")).toBe("attempted");
    expect(jobQualityPlainKey("verified_ready")).toBe("complete");
    expect(jobQualityPlainKey("incomplete")).toBe("incomplete");
    expect(jobQualityPlainKey("processed")).toBe("partial");
  });

  it("builds plain dropdown labels without snake_case tokens", () => {
    const label = jobHistoryOptionLabel(
      {
        status: "running",
        qualityStatus: "complete_attempted",
        createdAt: "2026-11-13T02:00:00Z",
        cursor: 20,
        processedCount: 20,
        universeSize: 73,
        leaseActive: false,
      },
      t as never,
      "en",
    );
    expect(label).toMatch(/2026/);
    expect(label).toMatch(/has not been confirmed whether automatic collection will continue/);
    expect(label).not.toMatch(/Paused: no collection is running/);
    expect(label).not.toMatch(/next automatic/);
    expect(label).toMatch(/All attempted \(may have gaps\)/);
    expect(label).not.toMatch(/Complete/);
    expect(label).not.toMatch(/complete_attempted|_/);
  });
});

describe("technicalScanPlainStatusKey / technicalScanQualityPlainKey", () => {
  it("maps scan statuses including lease-aware running", () => {
    expect(technicalScanPlainStatusKey("queued")).toBe("not_started");
    expect(technicalScanPlainStatusKey("pending")).toBe("not_started");
    expect(technicalScanPlainStatusKey("running", { workerActive: true })).toBe(
      "collecting_now",
    );
    expect(technicalScanPlainStatusKey("running", { workerActive: false })).toBe("paused");
    expect(technicalScanPlainStatusKey("running")).toBe("paused");
    expect(technicalScanPlainStatusKey("partial")).toBe("waiting_retry");
    expect(technicalScanPlainStatusKey("deferred")).toBe("waiting_retry");
    expect(technicalScanPlainStatusKey("budget_exhausted")).toBe("budget_exhausted");
    expect(technicalScanPlainStatusKey("completed_processing")).toBe(
      "processed_not_verified",
    );
    expect(technicalScanPlainStatusKey("verified_ready")).toBe("verified");
    expect(technicalScanPlainStatusKey("completed_no_results")).toBe("no_results");
    expect(technicalScanPlainStatusKey("failed")).toBe("failed");
  });

  it("maps scan quality without treating complete_attempted as verified", () => {
    expect(technicalScanQualityPlainKey("verified_ready")).toBe("verified");
    expect(technicalScanQualityPlainKey("completed_no_results")).toBe("no_results");
    expect(technicalScanQualityPlainKey("complete_attempted")).toBe("attempted");
    expect(technicalScanQualityPlainKey("processed")).toBe("partial");
    expect(technicalScanQualityPlainKey("partial")).toBe("partial");
    expect(technicalScanQualityPlainKey("source_incomplete")).toBe("incomplete");
    expect(technicalScanQualityPlainKey("incomplete")).toBe("incomplete");
    expect(technicalScanQualityPlainKey("mystery")).toBe("unverified");
  });
});

describe("firstPassNextActionKey", () => {
  it("promises automatic collection only when scheduling is explicitly verified", () => {
    expect(
      firstPassNextActionKey("not_started", {
        drain: { armed: true, available: true },
        schedulingReadiness: "verified",
      }),
    ).toBe("not_started_auto");
    expect(
      firstPassNextActionKey("not_started", {
        drain: { armed: true, available: true },
      }),
    ).toBe("not_started_unverified");
    expect(
      firstPassNextActionKey("not_started", {
        drain: { armed: false, available: false },
      }),
    ).toBe("not_started_manual");
    expect(
      firstPassNextActionKey("not_started", {
        drain: drainOff,
        scheduleEnabled: true,
      }),
    ).toBe("not_started_manual");
  });

  it("passes new buckets through and never maps pauses to collecting", () => {
    for (const bucket of [
      "collecting_now",
      "execution_unknown",
      "paused_auto",
      "paused_auto_stale",
      "paused_manual",
      "scheduling_unverified",
      "scheduling_unverified_stale",
      "stalled_unverified",
    ]) {
      expect(firstPassNextActionKey(bucket)).toBe(bucket);
    }
    expect(firstPassNextActionKey("collecting")).toBe("default");
  });

  it("uses browsing next-action when viewing a historical job", () => {
    expect(
      firstPassNextActionKey("collecting_now", { browsingHistorical: true }),
    ).toBe("browsing_historical");
  });

  it("maps budget_exhausted to a dedicated next action", () => {
    expect(firstPassNextActionKey("budget_exhausted")).toBe("budget_exhausted");
  });
});

describe("Taipei time formatting", () => {
  it("formats in Asia/Taipei with the active locale and never returns raw ISO", () => {
    const iso = "2026-11-13T04:05:00Z"; // 12:05 in Taipei (UTC+8)
    const zh = formatTaipeiDateTime(iso, "zh-TW");
    const en = formatTaipeiDateTime(iso, "en-US");
    expect(zh).toMatch(/2026/);
    expect(zh).toMatch(/12:05/);
    expect(en).toMatch(/12:05/);
    expect(zh).not.toMatch(/T04:05/);
    expect(en).not.toMatch(/Z$/);
    expect(zh).not.toBe(en);
  });

  it("rolls the Taipei calendar date over midnight UTC+8", () => {
    expect(formatTaipeiDate("2026-11-12T17:00:00Z", "en-US")).toBe("11/13/2026");
    expect(formatTaipeiDate("2026-11-12T17:00:00Z", "zh-TW")).toBe("2026/11/13");
  });

  it("returns empty string for missing or invalid input", () => {
    expect(formatTaipeiDateTime(null, "zh-TW")).toBe("");
    expect(formatTaipeiDateTime("", "zh-TW")).toBe("");
    expect(formatTaipeiDateTime("garbage", "en-US")).toBe("");
    expect(formatTaipeiDate(undefined, "en-US")).toBe("");
  });

  it("collapses ICU thin/narrow spaces to ASCII space", () => {
    const zh = formatTaipeiDateTime("2026-11-13T03:56:00Z", "zh-TW");
    expect(zh).toMatch(/^\d{4}\/\d{2}\/\d{2} \d{2}:\d{2}$/);
    expect(zh).not.toMatch(/[\u00a0\u2000-\u200a\u202f]/);
  });
});

describe("normalizeFailureClass", () => {
  it("maps backend failure classes to investor-facing groups", () => {
    expect(normalizeFailureClass("timeout")).toBe("transient");
    expect(normalizeFailureClass("transient")).toBe("transient");
    expect(normalizeFailureClass(undefined)).toBe("transient");
    expect(normalizeFailureClass("rate_limited")).toBe("rate_limited");
    expect(normalizeFailureClass("programming_error")).toBe("programming_error");
    expect(normalizeFailureClass("permanent")).toBe("permanent");
  });

  it("honors retryExhausted over a transient failureClass", () => {
    expect(normalizeFailureClass("timeout", { retryExhausted: true })).toBe(
      "retry_exhausted",
    );
    expect(normalizeFailureClass("transient", { retryExhausted: false })).toBe(
      "transient",
    );
  });
});

const PRODUCTION_TICK = "2026-12-03T02:28:00.000Z"; // 10:28 Asia/Taipei
const productionProgress = {
  status: "running" as const,
  universeSize: 73,
  processedCount: 13,
  pendingCount: 60,
  okCount: 12,
  partialCount: 1,
  failedCount: 0,
  cursor: 13,
  leaseActive: false,
  updatedAt: PRODUCTION_TICK,
};
const productionDrain = {
  armed: true,
  available: true,
  lastTickAt: PRODUCTION_TICK,
};

describe("truthful execution status (#371)", () => {
  const now = Date.parse("2026-12-03T02:31:00.000Z");

  it("keeps the production manual-tick fixture unverified and preserves counts", () => {
    const options = {
      drain: productionDrain,
      scheduleEnabled: true,
      schedulingReadiness: "unknown" as const,
      cronjobRemainsSuspended: null,
      executionState: "execution_authorized",
      now,
    };
    const counts = normalizeFirstPassCounts(productionProgress);
    expect(counts).toMatchObject({
      universe: 73,
      processed: 13,
      ok: 12,
      partial: 1,
      failed: 0,
      pending: 60,
    });
    expect(firstPassPlainStatusKey(productionProgress, options)).toBe(
      "scheduling_unverified",
    );
    expect(firstPassNextActionKey("scheduling_unverified", options)).toBe(
      "scheduling_unverified",
    );
    expect(firstPassPlainStatusKey(productionProgress, options)).not.toBe("paused_auto");
    expect(firstPassPlainStatusKey(productionProgress, options)).not.toBe("paused_manual");
    expect(formatTaipeiDateTime(PRODUCTION_TICK, "zh-TW")).toMatch(/10:28/);
  });

  it("does not promise continuation from scheduleEnabled without a drain block", () => {
    expect(
      firstPassPlainStatusKey(productionProgress, {
        drain: null,
        scheduleEnabled: true,
        now,
      }),
    ).toBe("scheduling_unverified");
    expect(drainAllowsAutomaticCollection(null, true)).toBe(false);
  });

  it("keeps an active lease, retry, terminal, and analyst gate distinct", () => {
    expect(
      firstPassPlainStatusKey(
        { ...productionProgress, leaseActive: true },
        { drain: productionDrain, scheduleEnabled: true, now },
      ),
    ).toBe("collecting_now");
    expect(
      firstPassPlainStatusKey(
        { ...productionProgress, leaseActive: true },
        { drain: productionDrain, now, stale: true },
      ),
    ).toBe("execution_unknown");
    expect(
      firstPassPlainStatusKey(
        { ...productionProgress, leaseActive: true },
        {
          drain: productionDrain,
          executionState: "actively_collecting",
          now,
          stale: true,
        },
      ),
    ).toBe("execution_unknown");
    // Previously idle / unverified unfinished progress also becomes unknown.
    expect(
      firstPassPlainStatusKey(productionProgress, {
        drain: productionDrain,
        scheduleEnabled: true,
        schedulingReadiness: "unknown",
        executionState: "execution_authorized",
        now,
        stale: true,
      }),
    ).toBe("execution_unknown");
    expect(
      firstPassPlainStatusKey(
        { ...productionProgress, status: "deferred", nextRetryAt: PRODUCTION_TICK },
        { drain: productionDrain, executionState: "waiting_for_retry", now },
      ),
    ).toBe("waiting_retry");
    expect(
      firstPassPlainStatusKey(
        {
          ...productionProgress,
          status: "completed",
          processedCount: 73,
          pendingCount: 0,
          activeSnapshotId: "fps_done",
        },
        { drain: productionDrain, executionState: "awaiting_analyst_candidate_selection", now },
      ),
    ).toBe("ready_for_candidates");
    expect(
      firstPassPlainStatusKey(productionProgress, {
        drain: { armed: false, available: false },
        executionState: "executor_unavailable",
        now,
      }),
    ).toBe("paused_manual");
    expect(
      firstPassPlainStatusKey(productionProgress, {
        drain: productionDrain,
        executionState: "stalled",
        now,
      }),
    ).toBe("stalled_unverified");
  });

  it("keeps budget_exhausted when execution state is failed", () => {
    expect(
      firstPassPlainStatusKey(
        { status: "budget_exhausted", universeSize: 73, processedCount: 20 },
        { executionState: "failed", now },
      ),
    ).toBe("budget_exhausted");
  });

  it("keeps all_failed ahead of the analyst gate", () => {
    expect(
      firstPassPlainStatusKey(
        {
          status: "completed",
          universeSize: 10,
          processedCount: 10,
          okCount: 0,
          partialCount: 0,
          failedCount: 10,
          pendingCount: 0,
          activeSnapshotId: "fps_all_failed",
        },
        { executionState: "awaiting_analyst_candidate_selection", now },
      ),
    ).toBe("all_failed");
  });

  it("does not relabel a completed First-Pass job from a later-phase run failure", () => {
    expect(
      firstPassPlainStatusKey(
        {
          status: "completed",
          universeSize: 73,
          processedCount: 73,
          okCount: 70,
          partialCount: 3,
          failedCount: 0,
          pendingCount: 0,
          activeSnapshotId: "fps_done",
        },
        { executionState: "failed", now },
      ),
    ).toBe("ready_for_candidates");
    expect(
      firstPassPlainStatusKey(
        {
          status: "completed",
          universeSize: 73,
          processedCount: 73,
          okCount: 70,
          partialCount: 3,
          failedCount: 0,
          pendingCount: 0,
          activeSnapshotId: "fps_done",
        },
        { executionState: "cancelled", now },
      ),
    ).toBe("ready_for_candidates");
  });

  it("labels the current job with run scheduling and leaves history isolated", () => {
    const t = ((key: string) => key) as never;
    const current = jobHistoryOptionLabel(
      { ...productionProgress, jobId: "fpj_current", createdAt: PRODUCTION_TICK },
      t,
      "zh-TW",
      {
        drain: productionDrain,
        scheduleEnabled: true,
        executionState: "execution_authorized",
        applyToJobId: "fpj_current",
        now,
      },
    );
    const historical = jobHistoryOptionLabel(
      {
        jobId: "fpj_old",
        status: "running",
        createdAt: "2026-11-16T08:00:35.000Z",
        cursor: 0,
        processedCount: 0,
        universeSize: 73,
        qualityStatus: "incomplete",
      },
      t,
      "en",
      {
        drain: productionDrain,
        scheduleEnabled: true,
        schedulingReadiness: "verified",
        executionState: "execution_authorized",
        applyToJobId: "fpj_current",
        now,
      },
    );
    expect(current).toContain("research.tw.plainStatus.scheduling_unverified");
    expect(current).not.toContain("paused_auto");
    expect(historical).toContain("research.tw.plainStatus.not_started_unverified");
    expect(historical).not.toContain("paused_auto");
    expect(historical).not.toContain("scheduling_unverified.");
  });

  it("does not apply scheduling options when the run has no job id", () => {
    const t = ((key: string) => key) as never;
    const options = {
      scheduleEnabled: false as const,
      drain: { armed: false },
      executionState: "failed",
      applyToJobId: null,
      now,
    };
    const unfinished = jobHistoryOptionLabel(
      {
        jobId: "fpj_hist_open",
        status: "running",
        createdAt: "2026-11-16T08:00:35.000Z",
        cursor: 13,
        processedCount: 13,
        universeSize: 73,
        pendingCount: 60,
        leaseActive: false,
        qualityStatus: "incomplete",
      },
      t,
      "en",
      options,
    );
    const completed = jobHistoryOptionLabel(
      {
        jobId: "fpj_hist_done",
        status: "completed",
        createdAt: "2026-11-01T02:00:00.000Z",
        processedCount: 10,
        universeSize: 10,
        pendingCount: 0,
        okCount: 10,
        activeSnapshotId: "fps_done",
        qualityStatus: "complete_attempted",
      },
      t,
      "en",
      options,
    );
    expect(unfinished).toContain("research.tw.plainStatus.scheduling_unverified");
    expect(unfinished).not.toMatch(/paused/i);
    expect(unfinished).not.toMatch(/failed/i);
    expect(completed).toContain("research.tw.plainStatus.ready_for_candidates");
    expect(completed).not.toMatch(/paused/i);
    expect(completed).not.toMatch(/failed/i);
  });
});
