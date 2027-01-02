import { describe, expect, it } from "vitest";

import type { TwResearchRun } from "../../services/api/twResearch";
import { twResearchMessages } from "./twResearchI18n";
import {
  researchRunIsActive,
  researchStatusCardModel,
  type ResearchStatusCardInput,
} from "./researchStatusCardModel";

const zh = twResearchMessages("zh-TW");
const en = twResearchMessages("en");

function run(partial: Partial<TwResearchRun>): TwResearchRun {
  return {
    researchRunId: "rr_1",
    userId: "u1",
    phase: "phase1_first_pass",
    status: "running",
    ...partial,
  };
}

function model(input: Partial<ResearchStatusCardInput> & Pick<ResearchStatusCardInput, "uiStage">) {
  const current = input.run === undefined ? null : input.run;
  return researchStatusCardModel({
    run: current,
    progress: input.progress ?? null,
    executionStatusMessage: input.executionStatusMessage ?? null,
    executionState: input.executionState ?? null,
    runIsActive: input.runIsActive ?? researchRunIsActive(current),
    uiStage: input.uiStage,
    drainPaused: input.drainPaused ?? null,
    needsRestart: input.needsRestart ?? false,
  });
}

function expectSingleResume(card: ReturnType<typeof researchStatusCardModel>) {
  expect(card.primary).toEqual({
    action: "resume",
    labelKey: "research.tw.statusCard.resume",
  });
  expect([card.primary].filter(Boolean)).toHaveLength(1);
  expect(card.headlineKey).not.toBe("research.tw.statusCard.collectingHeadline");
  expect(card.headlineKey).not.toBe("research.tw.statusCard.technicalRunningHeadline");
}

function rendered(keys: string[]): string {
  return keys.map((key) => `${zh[key as keyof typeof zh] ?? ""} ${en[key as keyof typeof en] ?? ""}`).join(" ");
}

describe("researchStatusCardModel", () => {
  it.each([
    {
      name: "no run",
      input: { run: null, uiStage: "select_scope" as const },
      step: 1,
      primary: "start",
      progress: null,
    },
    {
      name: "phase1 collecting",
      input: {
        run: run({ firstPassJobId: "fpj_1", scheduleEnabled: true }),
        uiStage: "collecting" as const,
        progress: { processedCount: 20, universeSize: 73 },
      },
      step: 2,
      primary: null,
      progress: { done: 20, total: 73 },
    },
    {
      name: "awaiting selection",
      input: {
        run: run({
          phase: "awaiting_analyst_candidate_selection",
          status: "gated",
          firstPassJobId: "fpj_1",
        }),
        uiStage: "awaiting_candidate_selection" as const,
      },
      step: 3,
      primary: "go_to_selection",
      progress: null,
    },
    {
      name: "approved scan not started",
      input: {
        run: run({
          phase: "awaiting_analyst_candidate_selection",
          status: "gated",
          gates: { candidateSelection: "approved" },
        }),
        uiStage: "technical_analysis" as const,
      },
      step: 4,
      primary: "start_technical",
      progress: null,
    },
    {
      name: "phase2 running",
      input: {
        run: run({
          phase: "phase2_technical",
          status: "running",
          technicalScanId: "scan_1",
          firstPassJobId: "fpj_1",
        }),
        uiStage: "technical_analysis" as const,
      },
      step: 4,
      primary: null,
      progress: null,
    },
    {
      name: "results",
      input: {
        run: run({
          phase: "awaiting_analyst_report_decision",
          status: "evidence_ready",
          technicalScanId: "scan_1",
        }),
        uiStage: "results" as const,
      },
      step: 4,
      primary: "view_results",
      progress: null,
    },
  ])("$name", ({ input, step, primary, progress }) => {
    const card = model(input);
    expect(card.step).toBe(step);
    expect(card.primary?.action ?? null).toBe(primary);
    expect(card.progress).toEqual(progress);
    expect(card.primary ? 1 : 0).toBeLessThanOrEqual(1);
  });

  it("shows collecting progress only when both counts exist", () => {
    const base = {
      run: run({ firstPassJobId: "fpj_1" }),
      uiStage: "collecting" as const,
    };
    expect(model({ ...base, progress: { processedCount: 4, universeSize: 10 } }).progress).toEqual({
      done: 4,
      total: 10,
    });
    expect(model({ ...base, progress: { processedCount: 4 } }).progress).toBeNull();
    expect(model({ ...base, progress: { universeSize: 10 } }).progress).toBeNull();
    expect(model({ ...base, progress: null }).progress).toBeNull();
  });

  it.each([
    {
      name: "failed in phase1",
      run: run({ status: "failed", firstPassJobId: "fpj_1" }),
      uiStage: "collecting" as const,
      phase: "research.tw.statusCard.phaseCollecting",
    },
    {
      name: "failed in phase2",
      run: run({
        phase: "phase2_technical",
        status: "failed",
        technicalScanId: "scan_1",
      }),
      uiStage: "technical_analysis" as const,
      phase: "research.tw.statusCard.phaseTechnical",
    },
    {
      name: "cancelled",
      run: run({ status: "cancelled", firstPassJobId: "fpj_1" }),
      uiStage: "collecting" as const,
      phase: "research.tw.statusCard.phaseCollecting",
    },
    {
      name: "budget exhausted",
      run: run({
        phase: "phase2_technical",
        status: "budget_exhausted",
        technicalScanId: "scan_1",
      }),
      uiStage: "technical_analysis" as const,
      phase: "research.tw.statusCard.phaseTechnical",
    },
  ])("$name says what happened and offers start", ({ run: current, uiStage, phase }) => {
    const card = model({ run: current, uiStage });
    expect(card.primary).toEqual({
      action: "start",
      labelKey: "research.tw.startFullResearch",
    });
    expect(card.detailParams.phase).toBe(phase);
    expect(card.showStop).toBe(false);
    const copy = rendered([card.headlineKey, card.detailKey, phase]);
    expect(copy).not.toMatch(/ETA|remaining time|預估|剩餘時間|約需/i);
  });

  it("never returns more than one primary action and never mentions an ETA", () => {
    const cases = [
      model({ run: null, uiStage: "select_scope" }),
      model({
        run: run({ firstPassJobId: "fpj_1" }),
        uiStage: "collecting",
        progress: { processedCount: 1, universeSize: 2 },
        executionStatusMessage: "正在收集",
      }),
      model({
        run: run({ phase: "awaiting_analyst_report_decision", status: "evidence_ready" }),
        uiStage: "results",
      }),
    ];
    for (const card of cases) {
      expect([card.primary].filter(Boolean)).toHaveLength(card.primary ? 1 : 0);
      const copy = rendered([card.headlineKey, card.detailKey, card.primary?.labelKey ?? ""]);
      expect(copy).not.toMatch(/ETA|remaining time|預估剩餘|約需/i);
    }
  });

  it("treats a finished report-decision run as inactive so a new start is allowed", () => {
    const finished = run({
      phase: "awaiting_analyst_report_decision",
      status: "evidence_ready",
    });
    expect(researchRunIsActive(finished)).toBe(false);
    expect(researchRunIsActive(run({ phase: "phase1_first_pass", status: "running", firstPassJobId: "fpj" }))).toBe(
      true,
    );
  });

  it("auto-paused phase1 with progress offers resume and does not look running", () => {
    const card = model({
      run: run({ firstPassJobId: "fpj_1", scheduleEnabled: false }),
      uiStage: "collecting",
      progress: { processedCount: 20, universeSize: 73 },
      drainPaused: { autoPaused: true, reason: "repeated_failures" },
      needsRestart: true,
      executionStatusMessage: "正在收集研究資料。",
    });
    expectSingleResume(card);
    expect(card.headlineKey).toBe("research.tw.statusCard.pausedHeadline");
    expect(card.detailKey).toBe("research.tw.plainStatus.auto_paused");
    expect(card.progress).toEqual({ done: 20, total: 73 });
    expect(card.tone).toBe("attention");
  });

  it("auto-paused phase2 offers resume and does not look running", () => {
    const card = model({
      run: run({
        phase: "phase2_technical",
        status: "running",
        technicalScanId: "scan_1",
        firstPassJobId: "fpj_1",
      }),
      uiStage: "technical_analysis",
      drainPaused: { autoPaused: true, reason: "repeated_failures" },
      needsRestart: false,
    });
    expectSingleResume(card);
    expect(card.headlineKey).toBe("research.tw.statusCard.pausedHeadline");
    expect(card.detailKey).toBe("research.tw.plainStatus.auto_paused");
    expect(card.tone).toBe("attention");
  });

  it("unarmed phase1 with a job offers resume and shows progress", () => {
    const card = model({
      run: run({ firstPassJobId: "fpj_1", scheduleEnabled: false }),
      uiStage: "collecting",
      progress: { processedCount: 12, universeSize: 73 },
      drainPaused: { autoPaused: false, reason: null },
      needsRestart: true,
    });
    expectSingleResume(card);
    expect(card.headlineKey).toBe("research.tw.statusCard.collectionPausedHeadline");
    expect(card.progress).toEqual({ done: 12, total: 73 });
    expect(card.tone).toBe("attention");
  });

  it("blocked no-results run offers start research instead of start technical", () => {
    const card = model({
      run: run({
        phase: "phase2_technical",
        status: "gated",
        technicalScanId: "scan_1",
        firstPassJobId: "fpj_1",
        gates: {
          candidateSelection: "approved",
          reportDecision: "blocked_no_analyzed_results",
        },
      }),
      uiStage: "technical_analysis",
      runIsActive: false,
    });
    expect(card.headlineKey).toBe("research.tw.blockedNoResults.status");
    expect(card.detailKey).toBe("research.tw.blockedNoResults.nextAction");
    expect(card.primary).toEqual({
      action: "start",
      labelKey: "research.tw.startFullResearch",
    });
    expect(card.primary?.action).not.toBe("start_technical");
    expect(card.canStartNew).toBe(false);
    expect(card.showStop).toBe(false);
    const copy = rendered([card.headlineKey, card.detailKey]);
    expect(copy).toMatch(/no stock produced a usable result|沒有任何股票產生可用的分析結果/);
    expect(copy).not.toMatch(/has not started|尚未開始/);
  });

  it("phase1 with no job keeps the not-started copy and a start action", () => {
    const card = model({
      run: run({ firstPassJobId: null, status: "queued" }),
      uiStage: "collecting",
      needsRestart: true,
    });
    expect(card.headlineKey).toBe("research.tw.statusCard.collectingReadyHeadline");
    expect(card.primary).toEqual({
      action: "start",
      labelKey: "research.tw.startFullResearch",
    });
    expect([card.primary].filter(Boolean)).toHaveLength(1);
    expect(card.headlineKey).not.toBe("research.tw.statusCard.collectingHeadline");
  });
});
