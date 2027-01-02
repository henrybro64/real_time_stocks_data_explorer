/** Pure status-card view model for the TW research page (#408 PR1). */

import type { TwResearchRun } from "../../services/api/twResearch";
import type { TwResearchTranslationKey } from "./twResearchI18n";

export type TwResearchUiStage =
  | "select_scope"
  | "collecting"
  | "awaiting_candidate_selection"
  | "technical_analysis"
  | "results";

/** Persisted ordinary-page workflow stage for one-primary-CTA rules (#361). */
export function deriveResearchUiStage(
  run: TwResearchRun | null | undefined,
): TwResearchUiStage {
  if (!run) return "select_scope";
  const phase = String(run.phase ?? "");
  const status = String(run.status ?? "");
  const approved = String(run.gates?.candidateSelection ?? "") === "approved";
  const phase2State = String(run.phase2Execution?.state ?? "");
  const hasPersistedFirstPass = Boolean(
    run.firstPassJobId || run.firstPassSnapshotId,
  );
  const failedOrCancelled =
    ["failed", "cancelled"].includes(status) || phase2State === "failed";

  // Failure/cancel must win over results — never present as a successful Stage-4 (#362).
  if (failedOrCancelled) {
    if (
      phase === "phase2_technical" ||
      phase2State === "failed" ||
      (approved && run.technicalScanId)
    ) {
      return "technical_analysis";
    }
    if (phase === "phase1_first_pass") {
      return hasPersistedFirstPass ? "collecting" : "select_scope";
    }
    if (hasPersistedFirstPass) {
      return "collecting";
    }
    return "select_scope";
  }

  if (
    phase === "awaiting_analyst_report_decision" ||
    phase === "complete_evidence_ready" ||
    status === "evidence_ready" ||
    phase2State === "completed"
  ) {
    return "results";
  }
  if (phase === "phase2_technical" || (approved && run.technicalScanId)) {
    return "technical_analysis";
  }
  if (approved && phase === "awaiting_analyst_candidate_selection") {
    return "technical_analysis";
  }
  if (phase === "awaiting_analyst_candidate_selection" || status === "gated") {
    return "awaiting_candidate_selection";
  }
  if (phase === "phase1_first_pass") {
    return "collecting";
  }
  return "select_scope";
}

const ACTIVE_PHASES = new Set(["phase1_first_pass", "phase2_technical"]);
const TERMINAL_STATUSES = new Set(["failed", "cancelled", "budget_exhausted"]);
const JOB_TERMINAL = new Set([
  "completed",
  "partial",
  "failed",
  "budget_exhausted",
  "cancelled",
]);
const SCAN_TERMINAL = new Set([
  "completed_processing",
  "completed_no_results",
  "verified_ready",
  "failed",
  "budget_exhausted",
  "cancelled",
  "gated",
  "evidence_ready",
]);

export type ResearchStatusPrimaryAction =
  | "start"
  | "resume"
  | "go_to_selection"
  | "start_technical"
  | "view_results";

export type ResearchStatusCardInput = {
  run: TwResearchRun | null;
  uiStage: TwResearchUiStage;
  progress: { processedCount?: number | null; universeSize?: number | null } | null;
  executionStatusMessage: string | null;
  executionState: string | null;
  runIsActive: boolean;
  drainPaused: { autoPaused: boolean; reason: string | null } | null;
  needsRestart: boolean;
};

export type ResearchStatusCardModel = {
  step: 1 | 2 | 3 | 4;
  headlineKey: TwResearchTranslationKey;
  detailKey: TwResearchTranslationKey;
  detailParams: Record<string, string>;
  progress: { done: number; total: number } | null;
  primary: { action: ResearchStatusPrimaryAction; labelKey: TwResearchTranslationKey } | null;
  showStop: boolean;
  canStartNew: boolean;
  tone: "idle" | "running" | "attention" | "done" | "error";
};

/** Matches backend `research_run._is_active_nonterminal` using fields the page already has. */
export function researchRunIsActive(run: TwResearchRun | null | undefined): boolean {
  if (!run) return false;
  const phase = String(run.phase ?? "");
  const status = String(run.status ?? "");
  if (!ACTIVE_PHASES.has(phase) || TERMINAL_STATUSES.has(status)) return false;
  if (phase === "phase1_first_pass") {
    return (
      status === "queued" ||
      status === "running" ||
      status === "waiting_for_next_window" ||
      (Boolean(run.firstPassJobId) && !JOB_TERMINAL.has(status))
    );
  }
  return (
    status === "queued" ||
    status === "running" ||
    status === "waiting_for_next_window" ||
    (Boolean(run.technicalScanId) && !SCAN_TERMINAL.has(status))
  );
}

function finiteCount(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function collectingProgress(
  progress: ResearchStatusCardInput["progress"],
): { done: number; total: number } | null {
  const done = finiteCount(progress?.processedCount);
  const total = finiteCount(progress?.universeSize);
  if (done == null || total == null) return null;
  return { done, total };
}

function stepForStage(uiStage: TwResearchUiStage): 1 | 2 | 3 | 4 {
  if (uiStage === "collecting") return 2;
  if (uiStage === "awaiting_candidate_selection") return 3;
  if (uiStage === "technical_analysis" || uiStage === "results") return 4;
  return 1;
}

function phaseLabelKey(run: TwResearchRun): TwResearchTranslationKey {
  const phase = String(run.phase ?? "");
  if (phase === "phase2_technical" || run.technicalScanId) {
    return "research.tw.statusCard.phaseTechnical";
  }
  if (phase === "awaiting_analyst_candidate_selection") {
    return "research.tw.statusCard.phaseSelection";
  }
  if (
    phase === "awaiting_analyst_report_decision" ||
    phase === "complete_evidence_ready"
  ) {
    return "research.tw.statusCard.phaseResults";
  }
  return "research.tw.statusCard.phaseCollecting";
}

function terminalModel(
  run: TwResearchRun,
  uiStage: TwResearchUiStage,
): ResearchStatusCardModel {
  const status = String(run.status ?? "");
  const phaseKey = phaseLabelKey(run);
  const headlineKey: TwResearchTranslationKey =
    status === "cancelled"
      ? "research.tw.statusCard.cancelledHeadline"
      : status === "budget_exhausted"
        ? "research.tw.statusCard.budgetHeadline"
        : "research.tw.statusCard.failedHeadline";
  return {
    step: stepForStage(uiStage),
    headlineKey,
    detailKey: "research.tw.statusCard.terminalDetail",
    detailParams: { phase: phaseKey },
    progress: null,
    primary: { action: "start", labelKey: "research.tw.startFullResearch" },
    showStop: false,
    canStartNew: false,
    tone: status === "failed" ? "error" : "attention",
  };
}

function detailFor(
  executionStatusMessage: string | null,
  fallback: TwResearchTranslationKey,
): Pick<ResearchStatusCardModel, "detailKey" | "detailParams"> {
  if (executionStatusMessage) {
    return {
      detailKey: "research.tw.statusCard.executionDetail",
      detailParams: { message: executionStatusMessage },
    };
  }
  return { detailKey: fallback, detailParams: {} };
}

function resumePrimary(): ResearchStatusCardModel["primary"] {
  return { action: "resume", labelKey: "research.tw.statusCard.resume" };
}

/** Shared collecting detail for pause, ready, and in-progress card states. */
export function collectingDetail(input: ResearchStatusCardInput): {
  detailKey: TwResearchTranslationKey;
  detailParams: Record<string, string>;
  progress: { done: number; total: number } | null;
} {
  const progress = collectingProgress(input.progress);
  const fallback = progress
    ? "research.tw.statusCard.collectingDetail"
    : "research.tw.statusCard.collectingDetailNoCount";
  const detail = detailFor(input.executionStatusMessage, fallback);
  return {
    detailKey: detail.detailKey,
    detailParams: collectingDetailParams(input.executionStatusMessage, progress),
    progress,
  };
}

function collectingDetailParams(
  executionStatusMessage: string | null | undefined,
  progress: { done: number; total: number } | null,
): Record<string, string> {
  if (executionStatusMessage) return { message: executionStatusMessage };
  if (progress) return { done: String(progress.done), total: String(progress.total) };
  return {};
}

function autoPausedModel(
  input: ResearchStatusCardInput,
  showStop: boolean,
): ResearchStatusCardModel {
  const collecting = input.uiStage === "collecting" ? collectingProgress(input.progress) : null;
  return {
    step: stepForStage(input.uiStage),
    headlineKey: "research.tw.statusCard.pausedHeadline",
    detailKey: "research.tw.plainStatus.auto_paused",
    detailParams: {},
    progress: collecting,
    primary: resumePrimary(),
    showStop,
    canStartNew: false,
    tone: "attention",
  };
}

function collectionPausedModel(
  input: ResearchStatusCardInput,
  showStop: boolean,
): ResearchStatusCardModel {
  const collecting = collectingDetail(input);
  return {
    step: 2,
    headlineKey: "research.tw.statusCard.collectionPausedHeadline",
    detailKey: collecting.detailKey,
    detailParams: collecting.detailParams,
    progress: collecting.progress,
    primary: resumePrimary(),
    showStop,
    canStartNew: false,
    tone: "attention",
  };
}

function collectingReadyModel(
  input: ResearchStatusCardInput,
  showStop: boolean,
): ResearchStatusCardModel {
  const collecting = collectingDetail(input);
  return {
    step: 2,
    headlineKey: "research.tw.statusCard.collectingReadyHeadline",
    detailKey: collecting.detailKey,
    detailParams: collecting.detailParams,
    progress: collecting.progress,
    primary: { action: "start", labelKey: "research.tw.startFullResearch" },
    showStop,
    canStartNew: false,
    tone: "attention",
  };
}

function collectingActiveModel(
  input: ResearchStatusCardInput,
  showStop: boolean,
): ResearchStatusCardModel {
  const collecting = collectingDetail(input);
  const running = Boolean(input.runIsActive);
  return {
    step: 2,
    headlineKey: running
      ? "research.tw.statusCard.collectingHeadline"
      : "research.tw.statusCard.collectingReadyHeadline",
    detailKey: collecting.detailKey,
    detailParams: collecting.detailParams,
    progress: collecting.progress,
    primary: running
      ? null
      : { action: "start", labelKey: "research.tw.startFullResearch" },
    showStop,
    canStartNew: false,
    tone: running ? "running" : "attention",
  };
}

function runBlockedWithoutResults(run: TwResearchRun): boolean {
  return (
    String(run.status ?? "") === "gated" &&
    String(run.gates?.reportDecision ?? "") === "blocked_no_analyzed_results"
  );
}

function blockedNoResultsModel(): ResearchStatusCardModel {
  return {
    step: 4,
    headlineKey: "research.tw.blockedNoResults.status",
    detailKey: "research.tw.blockedNoResults.nextAction",
    detailParams: {},
    progress: null,
    primary: { action: "start", labelKey: "research.tw.startFullResearch" },
    showStop: false,
    canStartNew: false,
    tone: "attention",
  };
}

function pausedOrRestartModel(
  input: ResearchStatusCardInput,
  showStop: boolean,
): ResearchStatusCardModel | null {
  const run = input.run;
  if (!run) return null;
  if (input.drainPaused?.autoPaused) {
    return autoPausedModel(input, showStop);
  }
  if (input.uiStage !== "collecting" || !input.needsRestart) return null;
  if (run.firstPassJobId) return collectionPausedModel(input, showStop);
  return collectingReadyModel(input, showStop);
}

export function researchStatusCardModel(
  input: ResearchStatusCardInput,
): ResearchStatusCardModel {
  const { run, uiStage, executionStatusMessage, runIsActive } = input;
  const showStop = Boolean(runIsActive && run?.firstPassJobId);
  if (run && TERMINAL_STATUSES.has(String(run.status ?? ""))) {
    return terminalModel(run, uiStage);
  }
  if (run && runBlockedWithoutResults(run)) {
    return blockedNoResultsModel();
  }
  const paused = pausedOrRestartModel(input, showStop);
  if (paused) return paused;
  if (!run || uiStage === "select_scope") {
    return {
      step: 1,
      headlineKey: "research.tw.statusCard.selectHeadline",
      ...detailFor(executionStatusMessage, "research.tw.statusCard.selectDetail"),
      progress: null,
      primary: { action: "start", labelKey: "research.tw.startFullResearch" },
      showStop: false,
      canStartNew: false,
      tone: "idle",
    };
  }
  if (uiStage === "collecting") {
    return collectingActiveModel(input, showStop);
  }
  if (uiStage === "awaiting_candidate_selection") {
    return {
      step: 3,
      headlineKey: "research.tw.statusCard.selectionHeadline",
      ...detailFor(executionStatusMessage, "research.tw.statusCard.selectionDetail"),
      progress: null,
      primary: {
        action: "go_to_selection",
        labelKey: "research.tw.statusCard.goToSelection",
      },
      showStop,
      canStartNew: !runIsActive,
      tone: "attention",
    };
  }
  if (uiStage === "technical_analysis" && runIsActive) {
    return {
      step: 4,
      headlineKey: "research.tw.statusCard.technicalRunningHeadline",
      ...detailFor(
        executionStatusMessage,
        "research.tw.statusCard.technicalRunningDetail",
      ),
      progress: null,
      primary: null,
      showStop,
      canStartNew: false,
      tone: "running",
    };
  }
  if (uiStage === "technical_analysis") {
    return {
      step: 4,
      headlineKey: "research.tw.statusCard.technicalReadyHeadline",
      ...detailFor(
        executionStatusMessage,
        "research.tw.statusCard.technicalReadyDetail",
      ),
      progress: null,
      primary: {
        action: "start_technical",
        labelKey: "research.tw.startTechnicalFromCandidates",
      },
      showStop,
      canStartNew: true,
      tone: "attention",
    };
  }
  return {
    step: 4,
    headlineKey: "research.tw.statusCard.resultsHeadline",
    ...detailFor(executionStatusMessage, "research.tw.statusCard.resultsDetail"),
    progress: null,
    primary: {
      action: "view_results",
      labelKey: "research.tw.statusCard.viewResults",
    },
    showStop,
    canStartNew: !runIsActive,
    tone: "done",
  };
}
