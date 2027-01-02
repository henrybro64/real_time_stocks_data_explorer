"use client";

import {
  Button,
  Checkbox,
  Select,
  SelectItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeader,
  TableRow,
  DismissibleTag,
  Tag,
  TextInput,
  Tile,
} from "@carbon/react";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import { toApiError } from "../../services/api/client";
import {
  fetchTwResearchCandidateSet,
  fetchTwResearchFirstPassSymbols,
  type TwResearchRun,
} from "../../services/api/twResearch";
import { AdvancedDetailsDisclosure } from "./ResearchInvestorSummary";
import { themeDisplayLabel, useThemeLabels } from "./membershipDisplay";
import {
  filterPickRows,
  industryKeysFromRows,
  isCandidateVersionConflict,
  parsePickSymbolRows,
  pickChipRows,
  pickReadOnly,
  pickStartDisabledReason,
  pickStartErrorMessage,
  pickStatusCopyKey,
  pickSubmittedSet,
  pickSymbolsTruncated,
  PICK_SYMBOLS_LIMIT,
  plainResearchText,
  runCandidateSetRef,
  seedPickSelection,
  shouldSkipCandidateSave,
  togglePickSelection,
  type PickCandidateSetLike,
  type PickSymbolRow,
} from "./pickStepModel";
import { candidateSaveErrorKey } from "./researchTruthfulCopy";
import type { TwResearchUiStage } from "./researchStatusCardModel";
import type { TwResearchTranslationKey } from "./twResearchI18n";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;
type ThemeLabels = ReturnType<typeof useThemeLabels>;

export type TwResearchPickStepProps = {
  t: Translate;
  language: AppLanguage;
  researchUiStage: TwResearchUiStage;
  run: TwResearchRun | null | undefined;
  pickJobId: string | null;
  snapshotReason: TwResearchTranslationKey | null;
  onRetryDigest: () => void;
  snapshotId: string | null;
  candidateSetVersion: number;
  latestCandidateSet: PickCandidateSetLike;
  candidateApproved: boolean;
  candidateSetText: string;
  saveCandidates: (
    stockIds: string[],
    expectedVersion: number,
  ) => Promise<Record<string, unknown>>;
  startTechnical: (expectedVersion: number) => Promise<unknown>;
  refreshLatestCandidateSet: () => Promise<Record<string, unknown> | null>;
  onCandidateSetSaved: (candidateSet: Record<string, unknown>) => void;
};

function industryLabel(
  keys: string[],
  themes: ThemeLabels,
  language: AppLanguage,
  t: Translate,
): string {
  if (keys.length === 0) return t("research.tw.pick.unclassified");
  return keys.map((key) => themeDisplayLabel(key, themes, language, t)).join(t("research.tw.watchlistReasonJoiner"));
}

function pickDraftIdentity(run: TwResearchRun | null | undefined, snapshotId: string | null): string {
  return `${run?.researchRunId ?? ""}:${snapshotId ?? ""}`;
}

function pickSubmittedIds(submittedSet: PickCandidateSetLike): string[] {
  if (!Array.isArray(submittedSet?.stockIds)) return [];
  return submittedSet.stockIds.map(plainResearchText).filter(Boolean);
}

function fetchPickSymbols(pickJobId: string | null) {
  if (!pickJobId) throw new Error("missing_pick_job");
  return fetchTwResearchFirstPassSymbols(pickJobId, { limit: PICK_SYMBOLS_LIMIT });
}

function fetchRunCandidateSet(run: TwResearchRun | null | undefined) {
  const ref = runCandidateSetRef(run);
  if (!ref) throw new Error("missing_run_candidate_set");
  return fetchTwResearchCandidateSet(ref.id, ref.version);
}

function PickChips({
  t,
  chips,
  readOnly,
  onRemove,
}: Readonly<{
  t: Translate;
  chips: PickSymbolRow[];
  readOnly: boolean;
  onRemove: (stockId: string) => void;
}>) {
  if (chips.length === 0) return null;
  return (
    <div data-testid="tw-research-pick-chips">
      <p className="cds--label-01">{t("research.tw.pick.selected")}</p>
      <Stack gap={2} orientation="horizontal">
        {chips.map((chip) =>
          readOnly ? (
            <Tag key={chip.stockId} type="blue" data-testid={`tw-research-pick-chip-${chip.stockId}`}>
              {chip.displayLabel}
            </Tag>
          ) : (
            <DismissibleTag
              key={chip.stockId}
              type="blue"
              text={chip.displayLabel}
              data-testid={`tw-research-pick-chip-${chip.stockId}`}
              onClose={() => onRemove(chip.stockId)}
              dismissTooltipLabel={t("research.tw.pick.removeChip", { label: chip.displayLabel })}
            />
          ),
        )}
      </Stack>
    </div>
  );
}

function PickFilters({
  t,
  language,
  search,
  industryKey,
  industryKeys,
  themeLabels,
  readOnly,
  onSearch,
  onIndustry,
}: Readonly<{
  t: Translate;
  language: AppLanguage;
  search: string;
  industryKey: string;
  industryKeys: string[];
  themeLabels: ThemeLabels;
  readOnly: boolean;
  onSearch: (value: string) => void;
  onIndustry: (value: string) => void;
}>) {
  return (
    <Stack gap={3}>
      <TextInput
        id="tw-research-pick-search"
        data-testid="tw-research-pick-search"
        labelText={t("research.tw.pick.search")}
        value={search}
        onChange={(event) => onSearch(event.target.value)}
        disabled={readOnly}
      />
      <Select
        id="tw-research-pick-industry"
        data-testid="tw-research-pick-industry"
        labelText={t("research.tw.pick.industry")}
        value={industryKey}
        onChange={(event) => onIndustry(event.target.value)}
        disabled={readOnly}
      >
        <SelectItem value="" text={t("research.tw.pick.industryAll")} />
        {industryKeys.map((key) => (
          <SelectItem
            key={key}
            value={key}
            text={themeDisplayLabel(key, themeLabels, language, t)}
          />
        ))}
      </Select>
    </Stack>
  );
}

function PickTable({
  t,
  language,
  rows,
  activeIds,
  readOnly,
  themeLabels,
  onToggle,
}: Readonly<{
  t: Translate;
  language: AppLanguage;
  rows: PickSymbolRow[];
  activeIds: string[];
  readOnly: boolean;
  themeLabels: ThemeLabels;
  onToggle: (stockId: string, checked: boolean) => void;
}>) {
  return (
    <div className="tw-research-pick-table-wrap">
      <TableContainer>
        <Table size="sm" data-testid="tw-research-pick-table">
          <TableHead>
            <TableRow>
              <TableHeader />
              <TableHeader>{t("research.tw.colStock")}</TableHeader>
              <TableHeader>{t("research.tw.pick.colIndustry")}</TableHeader>
              <TableHeader>{t("research.tw.pick.colStatus")}</TableHeader>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row) => {
              const checked = activeIds.includes(row.stockId);
              const statusKey = pickStatusCopyKey(row.status);
              return (
                <TableRow key={row.stockId} data-testid={`tw-research-pick-row-${row.stockId}`}>
                  <TableCell>
                    <Checkbox
                      id={`tw-research-pick-${row.stockId}`}
                      labelText={row.displayLabel}
                      hideLabel
                      checked={checked}
                      disabled={readOnly}
                      onChange={(_event, { checked: next }) => onToggle(row.stockId, Boolean(next))}
                    />
                  </TableCell>
                  <TableCell>
                    {row.displayLabel} {row.code}
                  </TableCell>
                  <TableCell>{industryLabel(row.sectorThemeKeys, themeLabels, language, t)}</TableCell>
                  <TableCell>{statusKey ? t(statusKey) : "—"}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </TableContainer>
    </div>
  );
}

function PickConflictPanel({
  t,
  message,
  pending,
  onUseServer,
  onKeepMine,
}: Readonly<{
  t: Translate;
  message: string;
  pending: boolean;
  onUseServer: () => Promise<void>;
  onKeepMine: () => void;
}>) {
  return (
    <Stack gap={3} data-testid="tw-research-candidate-conflict">
      <p className="cds--body-compact-01" role="alert">
        {message}
      </p>
      <Stack gap={3} orientation="horizontal">
        <Button
          kind="secondary"
          size="sm"
          data-testid="tw-research-candidate-use-server"
          onClick={() => void onUseServer()}
        >
          {t("research.tw.pick.useServerSelection")}
        </Button>
        <Button
          kind="primary"
          size="sm"
          data-testid="tw-research-candidate-keep-mine"
          disabled={pending}
          onClick={onKeepMine}
        >
          {t("research.tw.pick.keepMineAndResubmit")}
        </Button>
      </Stack>
    </Stack>
  );
}

function PickStartBar({
  t,
  count,
  disabledReason,
  pending,
  onStart,
  onRetryDigest,
}: Readonly<{
  t: Translate;
  count: number;
  disabledReason: TwResearchTranslationKey | null;
  pending: boolean;
  onStart: () => void;
  onRetryDigest: () => void;
}>) {
  return (
    <Stack gap={3} orientation="horizontal">
      <Button
        kind="primary"
        size="sm"
        data-testid="tw-research-start-pick-technical"
        disabled={Boolean(disabledReason) || pending}
        onClick={onStart}
      >
        {t("research.tw.pick.startTechnical", { count: String(count) })}
      </Button>
      {disabledReason ? (
        <p className="cds--helper-text-01" data-testid="tw-research-approve-reason">
          {t(disabledReason)}
        </p>
      ) : null}
      {disabledReason === "research.tw.approveReason.digestError" ? (
        <Button kind="ghost" size="sm" data-testid="tw-research-approve-retry" onClick={onRetryDigest}>
          {t("research.tw.approveReason.retry")}
        </Button>
      ) : null}
    </Stack>
  );
}

function pickSymbolsRefetchInterval(pickJobId: string | null, snapshotId: string | null): number | false {
  if (pickJobId && !snapshotId) return 5_000;
  return false;
}

function pickActiveIds(readOnly: boolean, submittedIds: string[], selectedIds: string[]): string[] {
  if (readOnly) return submittedIds;
  return selectedIds;
}

function PickReadOnlyNote({ t, readOnly }: Readonly<{ t: Translate; readOnly: boolean }>) {
  if (!readOnly) return null;
  return (
    <p className="cds--body-compact-01" data-testid="tw-research-pick-readonly-note">
      {t("research.tw.pick.readOnlyNote")}
    </p>
  );
}

function PickRowsBlock({
  t,
  language,
  parsed,
  visibleRows,
  activeIds,
  readOnly,
  themeLabels,
  fetching,
  onToggle,
}: Readonly<{
  t: Translate;
  language: AppLanguage;
  parsed: { rows: PickSymbolRow[]; total: number };
  visibleRows: PickSymbolRow[];
  activeIds: string[];
  readOnly: boolean;
  themeLabels: ThemeLabels;
  fetching: boolean;
  onToggle: (stockId: string, checked: boolean) => void;
}>) {
  const showEmpty = parsed.rows.length === 0 && !fetching;
  return (
    <>
      {pickSymbolsTruncated(parsed.total, parsed.rows.length) ? (
        <p className="cds--helper-text-01" data-testid="tw-research-pick-truncated">
          {t("research.tw.pick.truncated", {
            loaded: String(parsed.rows.length),
            total: String(parsed.total),
          })}
        </p>
      ) : null}
      {showEmpty ? (
        <p className="cds--helper-text-01" data-testid="tw-research-pick-empty">
          {t("research.tw.pick.empty")}
        </p>
      ) : (
        <PickTable
          t={t}
          language={language}
          rows={visibleRows}
          activeIds={activeIds}
          readOnly={readOnly}
          themeLabels={themeLabels}
          onToggle={onToggle}
        />
      )}
    </>
  );
}

function PickEditableActions({
  t,
  readOnly,
  conflictMessage,
  pending,
  activeCount,
  disabledReason,
  onUseServer,
  onKeepMine,
  onStart,
  onRetryDigest,
}: Readonly<{
  t: Translate;
  readOnly: boolean;
  conflictMessage: string | null;
  pending: boolean;
  activeCount: number;
  disabledReason: TwResearchTranslationKey | null;
  onUseServer: () => Promise<void>;
  onKeepMine: () => void;
  onStart: () => void;
  onRetryDigest: () => void;
}>) {
  if (readOnly) return null;
  return (
    <>
      {conflictMessage ? (
        <PickConflictPanel
          t={t}
          message={conflictMessage}
          pending={pending}
          onUseServer={onUseServer}
          onKeepMine={onKeepMine}
        />
      ) : null}
      <PickStartBar
        t={t}
        count={activeCount}
        disabledReason={disabledReason}
        pending={pending}
        onStart={onStart}
        onRetryDigest={onRetryDigest}
      />
    </>
  );
}

function PickSaveError({
  t,
  saveError,
  conflictMessage,
}: Readonly<{
  t: Translate;
  saveError: TwResearchTranslationKey | null;
  conflictMessage: string | null;
}>) {
  if (!saveError || conflictMessage) return null;
  return (
    <p className="cds--helper-text-01" role="alert" data-testid="tw-research-candidate-save-error">
      {t(saveError)}
    </p>
  );
}

function PickStartError({ startError }: Readonly<{ startError: string | null }>) {
  if (!startError) return null;
  return (
    <p className="cds--helper-text-01" role="alert" data-testid="tw-research-pick-start-error">
      {startError}
    </p>
  );
}

function PickJsonDetails({ candidateSetText }: Readonly<{ candidateSetText: string }>) {
  if (!candidateSetText) return null;
  return (
    <AdvancedDetailsDisclosure>
      <pre className="cds--body-compact-01" data-testid="tw-research-candidate-set-json">
        {candidateSetText}
      </pre>
    </AdvancedDetailsDisclosure>
  );
}

function usePickDraftEffects(input: {
  draftIdentity: string;
  readOnly: boolean;
  latestCandidateSet: PickCandidateSetLike;
  snapshotId: string | null;
  submittedKey: string;
  setSelectedIds: Dispatch<SetStateAction<string[]>>;
  setSearch: Dispatch<SetStateAction<string>>;
  setIndustryKey: Dispatch<SetStateAction<string>>;
  setSaveError: Dispatch<SetStateAction<TwResearchTranslationKey | null>>;
  setStartError: Dispatch<SetStateAction<string | null>>;
  setConflictMessage: Dispatch<SetStateAction<string | null>>;
}) {
  const {
    draftIdentity,
    readOnly,
    latestCandidateSet,
    snapshotId,
    submittedKey,
    setSelectedIds,
    setSearch,
    setIndustryKey,
    setSaveError,
    setStartError,
    setConflictMessage,
  } = input;

  useEffect(() => {
    setSelectedIds([]);
    setSearch("");
    setIndustryKey("");
    setSaveError(null);
    setStartError(null);
    setConflictMessage(null);
  }, [draftIdentity, setConflictMessage, setIndustryKey, setSaveError, setSearch, setSelectedIds, setStartError]);

  useEffect(() => {
    if (readOnly) return;
    setSelectedIds((current) =>
      seedPickSelection({
        current,
        latest: latestCandidateSet,
        snapshotId,
      }),
    );
  }, [latestCandidateSet, readOnly, snapshotId, setSelectedIds]);

  useEffect(() => {
    if (!readOnly) return;
    setSelectedIds(submittedKey ? submittedKey.split(",") : []);
    setConflictMessage(null);
  }, [readOnly, submittedKey, setConflictMessage, setSelectedIds]);
}

async function savePickSelection(input: {
  nextIds: string[];
  expectedVersion: number;
  latestCandidateSet: PickCandidateSetLike;
  snapshotId: string | null;
  candidateApproved: boolean;
  saveCandidates: TwResearchPickStepProps["saveCandidates"];
  onCandidateSetSaved: TwResearchPickStepProps["onCandidateSetSaved"];
}): Promise<number> {
  const skipSave = shouldSkipCandidateSave({
    selectedIds: input.nextIds,
    latest: input.latestCandidateSet,
    snapshotId: input.snapshotId,
    candidateApproved: input.candidateApproved,
  });
  if (skipSave) return input.expectedVersion;
  const saved = await input.saveCandidates(input.nextIds, input.expectedVersion);
  input.onCandidateSetSaved(saved);
  return Number(saved.version ?? input.expectedVersion);
}

async function applyCandidateConflict(input: {
  error: unknown;
  t: Translate;
  refreshLatestCandidateSet: TwResearchPickStepProps["refreshLatestCandidateSet"];
  onCandidateSetSaved: TwResearchPickStepProps["onCandidateSetSaved"];
  setConflictVersion: Dispatch<SetStateAction<number>>;
  setConflictMessage: Dispatch<SetStateAction<string | null>>;
}) {
  const apiError = toApiError(input.error);
  if (!isCandidateVersionConflict(apiError.body ?? apiError.detail, apiError.status)) {
    input.setConflictMessage(null);
    return;
  }
  try {
    const latest = await input.refreshLatestCandidateSet();
    const version = Number(latest?.version ?? 0);
    input.setConflictVersion(version);
    input.onCandidateSetSaved(latest ?? {});
    input.setConflictMessage(input.t("research.tw.candidateVersionConflict", { version: String(version) }));
  } catch {
    input.setConflictMessage(input.t("research.tw.candidateVersionConflictRefreshFailed"));
  }
}

async function submitPickSelection(input: {
  nextIds: string[];
  expectedVersion: number;
  language: AppLanguage;
  t: Translate;
  latestCandidateSet: PickCandidateSetLike;
  snapshotId: string | null;
  candidateApproved: boolean;
  saveCandidates: TwResearchPickStepProps["saveCandidates"];
  startTechnical: TwResearchPickStepProps["startTechnical"];
  refreshLatestCandidateSet: TwResearchPickStepProps["refreshLatestCandidateSet"];
  onCandidateSetSaved: TwResearchPickStepProps["onCandidateSetSaved"];
  setPending: Dispatch<SetStateAction<boolean>>;
  setSaveError: Dispatch<SetStateAction<TwResearchTranslationKey | null>>;
  setStartError: Dispatch<SetStateAction<string | null>>;
  setConflictMessage: Dispatch<SetStateAction<string | null>>;
  setConflictVersion: Dispatch<SetStateAction<number>>;
}) {
  input.setPending(true);
  input.setSaveError(null);
  input.setStartError(null);
  try {
    const version = await savePickSelection(input);
    try {
      await input.startTechnical(version);
      input.setConflictMessage(null);
    } catch (error) {
      input.setStartError(pickStartErrorMessage(error, input.language, input.t));
    }
  } catch (error) {
    const apiError = toApiError(error);
    input.setSaveError(candidateSaveErrorKey(apiError.body ?? apiError.detail));
    await applyCandidateConflict({
      error,
      t: input.t,
      refreshLatestCandidateSet: input.refreshLatestCandidateSet,
      onCandidateSetSaved: input.onCandidateSetSaved,
      setConflictVersion: input.setConflictVersion,
      setConflictMessage: input.setConflictMessage,
    });
  } finally {
    input.setPending(false);
  }
}

async function useServerPickSelection(input: {
  refreshLatestCandidateSet: TwResearchPickStepProps["refreshLatestCandidateSet"];
  onCandidateSetSaved: TwResearchPickStepProps["onCandidateSetSaved"];
  setSelectedIds: Dispatch<SetStateAction<string[]>>;
  setConflictMessage: Dispatch<SetStateAction<string | null>>;
}) {
  const latest = await input.refreshLatestCandidateSet();
  input.setSelectedIds(pickSubmittedIds(latest));
  input.setConflictMessage(null);
  if (latest) input.onCandidateSetSaved(latest);
}

export function TwResearchPickStep({
  t,
  language,
  researchUiStage,
  run,
  pickJobId,
  snapshotReason,
  onRetryDigest,
  snapshotId,
  candidateSetVersion,
  latestCandidateSet,
  candidateApproved,
  candidateSetText,
  saveCandidates,
  startTechnical,
  refreshLatestCandidateSet,
  onCandidateSetSaved,
}: Readonly<TwResearchPickStepProps>) {
  const themeLabels = useThemeLabels();
  const readOnly = pickReadOnly(run);
  const [search, setSearch] = useState("");
  const [industryKey, setIndustryKey] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [saveError, setSaveError] = useState<TwResearchTranslationKey | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [conflictVersion, setConflictVersion] = useState(candidateSetVersion);
  const [pending, setPending] = useState(false);
  const draftIdentity = pickDraftIdentity(run, snapshotId);

  const symbolsQuery = useQuery({
    queryKey: ["tw-research-pick-symbols", pickJobId, snapshotId, run?.phase ?? null],
    enabled: Boolean(pickJobId),
    queryFn: () => fetchPickSymbols(pickJobId),
    staleTime: 15_000,
    refetchInterval: pickSymbolsRefetchInterval(pickJobId, snapshotId),
    retry: false,
  });
  const runSetRef = runCandidateSetRef(run);
  const runCandidateSetQuery = useQuery({
    queryKey: ["tw-research-run-candidate-set", runSetRef?.id, runSetRef?.version],
    enabled: Boolean(runSetRef),
    queryFn: () => fetchRunCandidateSet(run),
    staleTime: 15_000,
    retry: false,
  });

  const parsed = useMemo(() => parsePickSymbolRows(symbolsQuery.data), [symbolsQuery.data]);
  const visibleRows = useMemo(
    () => filterPickRows(parsed.rows, search, industryKey),
    [parsed.rows, search, industryKey],
  );
  const industryKeys = useMemo(() => industryKeysFromRows(parsed.rows), [parsed.rows]);
  const submittedSet = pickSubmittedSet({
    runSetRef,
    runCandidateSet: runCandidateSetQuery.data,
    latest: latestCandidateSet,
  });
  const submittedIds = pickSubmittedIds(submittedSet);
  const activeIds = pickActiveIds(readOnly, submittedIds, selectedIds);
  const chips = pickChipRows(activeIds, parsed.rows);
  const disabledReason = pickStartDisabledReason({
    selectedCount: activeIds.length,
    snapshotReason,
  });
  const submittedKey = submittedIds.join(",");

  usePickDraftEffects({
    draftIdentity,
    readOnly,
    latestCandidateSet,
    snapshotId,
    submittedKey,
    setSelectedIds,
    setSearch,
    setIndustryKey,
    setSaveError,
    setStartError,
    setConflictMessage,
  });

  function submitSelection(nextIds: string[], expectedVersion: number) {
    return submitPickSelection({
      nextIds,
      expectedVersion,
      language,
      t,
      latestCandidateSet,
      snapshotId,
      candidateApproved,
      saveCandidates,
      startTechnical,
      refreshLatestCandidateSet,
      onCandidateSetSaved,
      setPending,
      setSaveError,
      setStartError,
      setConflictMessage,
      setConflictVersion,
    });
  }

  return (
    <section
      data-testid="tw-research-flow-stage-3"
      aria-current={researchUiStage === "awaiting_candidate_selection" ? "step" : undefined}
    >
      <Tile data-testid="tw-research-pick-candidates">
        <Stack gap={4}>
          <h2 className="cds--productive-heading-03">{t("research.tw.flow.stage3")}</h2>
          <PickReadOnlyNote t={t} readOnly={readOnly} />
          <PickChips
            t={t}
            chips={chips}
            readOnly={readOnly}
            onRemove={(stockId) =>
              setSelectedIds((current) => togglePickSelection(current, stockId, false))
            }
          />
          <PickFilters
            t={t}
            language={language}
            search={search}
            industryKey={industryKey}
            industryKeys={industryKeys}
            themeLabels={themeLabels}
            readOnly={readOnly}
            onSearch={setSearch}
            onIndustry={setIndustryKey}
          />
          <PickRowsBlock
            t={t}
            language={language}
            parsed={parsed}
            visibleRows={visibleRows}
            activeIds={activeIds}
            readOnly={readOnly}
            themeLabels={themeLabels}
            fetching={symbolsQuery.isFetching}
            onToggle={(stockId, checked) =>
              setSelectedIds((current: string[]) => togglePickSelection(current, stockId, checked))
            }
          />
          <PickEditableActions
            t={t}
            readOnly={readOnly}
            conflictMessage={conflictMessage}
            pending={pending}
            activeCount={activeIds.length}
            disabledReason={disabledReason}
            onUseServer={() =>
              useServerPickSelection({
                refreshLatestCandidateSet,
                onCandidateSetSaved,
                setSelectedIds,
                setConflictMessage,
              })
            }
            onKeepMine={() => void submitSelection(selectedIds, conflictVersion)}
            onStart={() => void submitSelection(selectedIds, candidateSetVersion)}
            onRetryDigest={onRetryDigest}
          />
          <PickSaveError t={t} saveError={saveError} conflictMessage={conflictMessage} />
          <PickStartError startError={startError} />
          <p className="cds--helper-text-01" data-testid="tw-research-candidate-version">
            {t("research.tw.candidateVersion", { version: candidateSetVersion })}
          </p>
          <PickJsonDetails candidateSetText={candidateSetText} />
        </Stack>
      </Tile>
    </section>
  );
}
