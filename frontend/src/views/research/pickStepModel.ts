/** Pure Step 3 checklist helpers for the TW research page (#408 PR2). */

import { toApiError } from "../../services/api/client";
import type { TwResearchRun } from "../../services/api/twResearch";
import { researchErrorCopy } from "./researchErrorCopy";
import { candidateSaveErrorCode } from "./researchTruthfulCopy";
import { normalizeTwStockId, normalizeTwStockIds } from "./twStockIds";
import type { TwResearchTranslationKey } from "./twResearchI18n";

export const PICK_SYMBOLS_LIMIT = 200;

const VERSION_CONFLICT_CODES = new Set(["version_mismatch", "candidate_set_version_mismatch"]);

const PICK_STATUS_KEYS: Record<string, TwResearchTranslationKey> = {
  ok: "research.tw.evidenceStatusOk",
  partial: "research.tw.evidenceStatusPartial",
  failed: "research.tw.evidenceStatusFailed",
  deferred: "research.tw.evidenceStatusDeferred",
};

export type PickSymbolRow = {
  stockId: string;
  displayLabel: string;
  code: string;
  sectorThemeKeys: string[];
  status: string;
};

export type PickCandidateSetLike = {
  stockIds?: unknown;
  firstPassSnapshotId?: unknown;
  version?: unknown;
} | null | undefined;

const RESULTS_PHASES = new Set(["awaiting_analyst_report_decision", "complete_evidence_ready"]);

function compareText(left: string, right: string): number {
  return left.localeCompare(right);
}

export function plainResearchText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return "";
}

export function pickStockCode(stockId: string): string {
  const normalized = normalizeTwStockId(stockId);
  return normalized.includes(":") ? normalized.split(":").slice(1).join(":") : normalized;
}

export function parsePickSymbolRows(result: unknown): { rows: PickSymbolRow[]; total: number } {
  const payload = result && typeof result === "object" ? (result as Record<string, unknown>) : {};
  const records = Array.isArray(payload.records) ? payload.records : [];
  const rows = records
    .map((raw) => toPickSymbolRow(raw))
    .filter((row): row is PickSymbolRow => Boolean(row));
  const total = Number(payload.total ?? rows.length);
  return { rows, total: Number.isFinite(total) ? total : rows.length };
}

function toPickSymbolRow(raw: unknown): PickSymbolRow | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const stockId = normalizeTwStockId(record.stockId);
  if (!stockId) return null;
  const code = pickStockCode(stockId);
  const displayLabel = plainResearchText(record.displayLabel).trim() || code;
  const keys = Array.isArray(record.sectorThemeKeys)
    ? record.sectorThemeKeys.map(plainResearchText).filter(Boolean)
    : [];
  return {
    stockId,
    displayLabel,
    code,
    sectorThemeKeys: keys,
    status: plainResearchText(record.status),
  };
}

export function pickSymbolsTruncated(total: number, loaded: number): boolean {
  return total > loaded;
}

export function filterPickRows(
  rows: PickSymbolRow[],
  search: string,
  industryKey: string,
): PickSymbolRow[] {
  const query = search.trim().toLowerCase();
  return rows.filter((row) => {
    if (industryKey && !row.sectorThemeKeys.includes(industryKey)) return false;
    if (!query) return true;
    return (
      row.displayLabel.toLowerCase().includes(query) ||
      row.code.toLowerCase().includes(query) ||
      row.stockId.toLowerCase().includes(query)
    );
  });
}

export function industryKeysFromRows(rows: PickSymbolRow[]): string[] {
  const keys = new Set<string>();
  for (const row of rows) {
    for (const key of row.sectorThemeKeys) keys.add(key);
  }
  return [...keys].sort(compareText);
}

export function togglePickSelection(selected: string[], stockId: string, checked: boolean): string[] {
  const id = normalizeTwStockId(stockId);
  const current = normalizeTwStockIds(selected);
  if (!id) return current;
  if (checked) return current.includes(id) ? current : [...current, id];
  return current.filter((item) => item !== id);
}

export function pickChipRows(selected: string[], rows: PickSymbolRow[]): PickSymbolRow[] {
  const byId = new Map(rows.map((row) => [row.stockId, row]));
  return normalizeTwStockIds(selected).map((stockId) => {
    const existing = byId.get(stockId);
    if (existing) return existing;
    const code = pickStockCode(stockId);
    return { stockId, displayLabel: code, code, sectorThemeKeys: [], status: "" };
  });
}

export function sameStockIdSet(left: unknown, right: unknown): boolean {
  const a = normalizeTwStockIds(Array.isArray(left) ? left : []).slice().sort(compareText);
  const b = normalizeTwStockIds(Array.isArray(right) ? right : []).slice().sort(compareText);
  return a.length === b.length && a.every((id, index) => id === b[index]);
}

export function shouldSkipCandidateSave(input: {
  selectedIds: string[];
  latest: PickCandidateSetLike;
  snapshotId: string | null;
  candidateApproved: boolean;
}): boolean {
  if (!input.candidateApproved || !input.snapshotId || !input.latest) return false;
  if (plainResearchText(input.latest.firstPassSnapshotId) !== input.snapshotId) return false;
  return sameStockIdSet(input.selectedIds, input.latest.stockIds);
}

export function pickReadOnly(run: TwResearchRun | null | undefined): boolean {
  if (!run) return false;
  const phase = run.phase;
  const status = run.status;
  const approved = plainResearchText(run.gates?.candidateSelection) === "approved";
  if (phase === "phase2_technical" || RESULTS_PHASES.has(phase)) return true;
  if (status === "evidence_ready") return true;
  return approved && Boolean(run.technicalScanId);
}

export function pickChecklistJobId(input: {
  runOwnedJobId: string | null;
  hasResearchRun: boolean;
  selectedJobId: string | null;
}): string | null {
  if (input.hasResearchRun) return input.runOwnedJobId;
  return input.selectedJobId;
}

export function pickStatusCopyKey(status: string): TwResearchTranslationKey | null {
  return PICK_STATUS_KEYS[status] ?? null;
}

export function pickStartDisabledReason(input: {
  selectedCount: number;
  snapshotReason: TwResearchTranslationKey | null;
}): TwResearchTranslationKey | null {
  if (input.snapshotReason) return input.snapshotReason;
  if (input.selectedCount <= 0) return "research.tw.approveReason.needStock";
  return null;
}

export function isCandidateVersionConflict(detail: unknown, status: number | null): boolean {
  if (status !== 409) return false;
  return VERSION_CONFLICT_CODES.has(candidateSaveErrorCode(detail));
}

export function seedPickSelection(input: {
  current: string[];
  latest: PickCandidateSetLike;
  snapshotId: string | null;
}): string[] {
  if (input.current.length > 0) return input.current;
  if (!input.latest || !Array.isArray(input.latest.stockIds)) return input.current;
  const latestSnapshotId = input.latest.firstPassSnapshotId;
  if (!input.snapshotId || !latestSnapshotId) return input.current;
  if (plainResearchText(latestSnapshotId) !== input.snapshotId) return input.current;
  return normalizeTwStockIds(input.latest.stockIds);
}

export function runCandidateSetRef(
  run: TwResearchRun | null | undefined,
): { id: string; version: number } | null {
  const id = typeof run?.candidateSetId === "string" ? run.candidateSetId : "";
  if (!id || run?.candidateSetVersion == null) return null;
  const version = Number(run.candidateSetVersion);
  if (!Number.isFinite(version)) return null;
  return { id, version };
}

export function pickSubmittedSet(input: {
  runSetRef: { id: string; version: number } | null;
  runCandidateSet: PickCandidateSetLike;
  latest: PickCandidateSetLike;
}): PickCandidateSetLike {
  if (input.runSetRef && Array.isArray(input.runCandidateSet?.stockIds)) {
    return input.runCandidateSet;
  }
  return input.latest;
}

export function pickStartErrorMessage(
  error: unknown,
  language: string,
  translate: (key: TwResearchTranslationKey) => string,
): string {
  const api = toApiError(error);
  const code = candidateSaveErrorCode(api.body ?? api.detail ?? api.message);
  if (code === "candidate_set_version_mismatch_with_research_run") {
    return translate("research.tw.pick.startVersionMismatch");
  }
  const copy = researchErrorCopy(error, language);
  if (copy.kind !== "generic") return `${copy.title} ${copy.nextAction}`;
  return translate("research.tw.pick.startFailed");
}
