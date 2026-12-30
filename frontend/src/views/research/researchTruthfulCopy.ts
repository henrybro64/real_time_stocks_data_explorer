/**
 * Plain-language mappings for the TW research page (#428, #408 wording).
 * Each function returns an i18n key (or null) so callers stay branch-free.
 */

import type { TwResearchTranslationKey } from "./twResearchI18n";

type LedgerRow = Record<string, unknown> | undefined;

const CANDIDATE_SAVE_ERROR_KEYS: Record<string, TwResearchTranslationKey> = {
  candidate_set_first_pass_snapshot_mismatch: "research.tw.candidateSaveError.snapshotMismatch",
  version_mismatch: "research.tw.candidateSaveError.versionMismatch",
  candidate_set_version_mismatch: "research.tw.candidateSaveError.versionMismatch",
  first_pass_digest_mismatch: "research.tw.candidateSaveError.digestMismatch",
};

const STATUS_CODE_KEYS: Record<string, TwResearchTranslationKey> = {
  gated: "research.tw.code.gated",
  pass: "research.tw.code.pass",
  fail: "research.tw.code.fail",
  not_run_by_design: "research.tw.code.notRunByDesign",
  daily_not_run_by_design: "research.tw.code.notRunByDesign",
};

const DAILY_NOT_RUN_KEYS: Record<string, TwResearchTranslationKey> = {
  monthly_coverage_unverified: "research.tw.technicalResults.dailyNotRunCoverageUnverified",
  monthly_indicators_incomplete: "research.tw.technicalResults.dailyNotRunMonthlyIncomplete",
  monthly_screen_failed: "research.tw.technicalResults.dailyNotRun",
  monthly_gate_failed: "research.tw.technicalResults.dailyNotRun",
};

function frame(row: LedgerRow, name: "monthly" | "daily"): Record<string, unknown> {
  const value = row?.[name];
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function frameWasComputed(value: Record<string, unknown>): boolean {
  return value.quality === "ok" || value.passStatus === "pass" || value.passStatus === "fail";
}

/**
 * Error code from a failed candidate-set save. The API client keeps an object
 * `detail` as its JSON text, so both the raw body and that text are accepted.
 */
export function candidateSaveErrorCode(detail: unknown): string {
  const body = detail as { detail?: unknown } | null;
  const value = parseJsonText(body && typeof body === "object" && "detail" in body ? body.detail : detail);
  if (typeof value === "string") return value;
  if (value && typeof value === "object") {
    const { error, reason } = value as { error?: unknown; reason?: unknown };
    return String(error ?? reason ?? "");
  }
  return "";
}

function parseJsonText(value: unknown): unknown {
  if (typeof value !== "string" || !value.trim().startsWith("{")) return value;
  try {
    return JSON.parse(value) as unknown;
  } catch {
    return value;
  }
}

export function candidateSaveErrorKey(detail: unknown): TwResearchTranslationKey {
  return CANDIDATE_SAVE_ERROR_KEYS[candidateSaveErrorCode(detail)] ?? "research.tw.candidateSaveError.generic";
}

/** Localized label key for a raw status code; null when the code has no label. */
export function statusCodeKey(code: unknown): TwResearchTranslationKey | null {
  return typeof code === "string" ? (STATUS_CODE_KEYS[code] ?? null) : null;
}

/** Display text for a raw status code; unknown codes stay as they are. */
export function localizedStatusCode(
  code: unknown,
  translate: (key: TwResearchTranslationKey) => string,
): string {
  const key = statusCodeKey(code);
  return key ? translate(key) : String(code ?? "—");
}

/** The current run's first-pass snapshot, or null when the run has none yet. */
export function researchRunSnapshotId(
  run: { firstPassSnapshotId?: unknown } | null | undefined,
): string | null {
  return typeof run?.firstPassSnapshotId === "string" && run.firstPassSnapshotId
    ? run.firstPassSnapshotId
    : null;
}

/** Step 3 snapshot: the current run's, else the page's (legacy no-run flow). */
export function snapshotIdForApprove(
  runSnapshotId: string | null,
  pageSnapshotId: string | null,
): string | null {
  return runSnapshotId ?? pageSnapshotId;
}

/**
 * Digest used when saving candidates. A run's digest comes only from that
 * run's snapshot manifest; a leftover page digest may belong to an older run.
 */
export function digestForApprove(input: {
  runSnapshotId: string | null;
  pageDigest: string | null;
  manifestDigest: string | null | undefined;
}): string | null {
  const manifest = input.manifestDigest ?? null;
  return input.runSnapshotId ? manifest : (input.pageDigest ?? manifest);
}

/** Candidate-set snapshot/digest seed only for a settled legacy no-run flow. */
export function seedSnapshotFromCandidateSet(input: {
  firstPassJobId: string | null;
  runQuerySettled: boolean;
  hasResearchRun: boolean;
}): boolean {
  return !input.firstPassJobId && input.runQuerySettled && !input.hasResearchRun;
}

/** Why daily MACD/KD was skipped (#338): monthly failed, unverified, or incomplete. */
export function dailyNotRunReasonKey(reason: string | null | undefined): TwResearchTranslationKey {
  return DAILY_NOT_RUN_KEYS[String(reason ?? "")] ?? "research.tw.technicalResults.dailyNotRunUnknown";
}

/** A stored ledger row whose monthly frame was computed but is not verified evidence (#416). */
export function ledgerMonthlyComputedUnverified(row: LedgerRow): boolean {
  const monthly = frame(row, "monthly");
  if (!frameWasComputed(monthly)) return false;
  if (row?.readiness === "source_incomplete") return true;
  const coverage = row?.coverage as { monthly?: { ok?: unknown } } | undefined;
  return coverage?.monthly?.ok === false;
}

/** Same fact for a Stage-4 results row, where daily was skipped for unverified monthly coverage. */
export function resultMonthlyComputedUnverified(row: {
  monthly?: { quality?: string | null; passStatus?: string | null } | null;
  dailyNotRunReason?: string | null;
}): boolean {
  return row.dailyNotRunReason === "monthly_coverage_unverified" && frameWasComputed(row.monthly ?? {});
}
