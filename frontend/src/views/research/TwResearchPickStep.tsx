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
import { useEffect, useMemo, useState } from "react";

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
  runCandidateSetRef,
  seedPickSelection,
  shouldSkipCandidateSave,
  togglePickSelection,
  type PickCandidateSetLike,
} from "./pickStepModel";
import { candidateSaveErrorKey } from "./researchTruthfulCopy";
import type { TwResearchUiStage } from "./researchStatusCardModel";
import type { TwResearchTranslationKey } from "./twResearchI18n";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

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
  themes: ReturnType<typeof useThemeLabels>,
  language: AppLanguage,
  t: Translate,
): string {
  if (keys.length === 0) return t("research.tw.pick.unclassified");
  return keys.map((key) => themeDisplayLabel(key, themes, language, t)).join(t("research.tw.watchlistReasonJoiner"));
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
}: TwResearchPickStepProps) {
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

  const symbolsQuery = useQuery({
    queryKey: ["tw-research-pick-symbols", pickJobId],
    enabled: Boolean(pickJobId),
    queryFn: () => fetchTwResearchFirstPassSymbols(pickJobId as string, { limit: PICK_SYMBOLS_LIMIT }),
    staleTime: 15_000,
    retry: false,
  });
  const runSetRef = runCandidateSetRef(run);
  const runCandidateSetQuery = useQuery({
    queryKey: ["tw-research-run-candidate-set", runSetRef?.id, runSetRef?.version],
    enabled: Boolean(runSetRef),
    queryFn: () => {
      const ref = runCandidateSetRef(run);
      if (!ref) throw new Error("missing_run_candidate_set");
      return fetchTwResearchCandidateSet(ref.id, ref.version);
    },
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
  const submittedIds = Array.isArray(submittedSet?.stockIds)
    ? submittedSet.stockIds.map(String)
    : [];
  const activeIds = readOnly ? submittedIds : selectedIds;
  const chips = pickChipRows(activeIds, parsed.rows);
  const disabledReason = pickStartDisabledReason({
    selectedCount: activeIds.length,
    snapshotReason,
  });

  useEffect(() => {
    if (readOnly) return;
    setSelectedIds((current) =>
      seedPickSelection({
        current,
        latest: latestCandidateSet,
        snapshotId,
      }),
    );
  }, [latestCandidateSet, readOnly, snapshotId]);

  const submittedKey = submittedIds.join(",");
  useEffect(() => {
    if (!readOnly) return;
    setSelectedIds(submittedKey ? submittedKey.split(",") : []);
    setConflictMessage(null);
  }, [readOnly, submittedKey]);

  async function submitSelection(nextIds: string[], expectedVersion: number) {
    setPending(true);
    setSaveError(null);
    setStartError(null);
    try {
      let version = expectedVersion;
      const skipSave = shouldSkipCandidateSave({
        selectedIds: nextIds,
        latest: latestCandidateSet,
        snapshotId,
        candidateApproved,
      });
      if (!skipSave) {
        const saved = await saveCandidates(nextIds, expectedVersion);
        version = Number(saved.version ?? expectedVersion);
        onCandidateSetSaved(saved);
      }
      try {
        await startTechnical(version);
        setConflictMessage(null);
      } catch (error) {
        setStartError(pickStartErrorMessage(error, language, t));
      }
    } catch (error) {
      const apiError = toApiError(error);
      setSaveError(candidateSaveErrorKey(apiError.body ?? apiError.detail));
      if (!isCandidateVersionConflict(apiError.body ?? apiError.detail, apiError.status)) {
        setConflictMessage(null);
        return;
      }
      try {
        const latest = await refreshLatestCandidateSet();
        const version = Number(latest?.version ?? 0);
        setConflictVersion(version);
        onCandidateSetSaved(latest ?? {});
        setConflictMessage(
          t("research.tw.candidateVersionConflict", { version: String(version) }),
        );
      } catch {
        setConflictMessage(t("research.tw.candidateVersionConflictRefreshFailed"));
      }
    } finally {
      setPending(false);
    }
  }

  return (
    <section
      data-testid="tw-research-flow-stage-3"
      aria-current={researchUiStage === "awaiting_candidate_selection" ? "step" : undefined}
    >
      <Tile data-testid="tw-research-pick-candidates">
        <Stack gap={4}>
          <h2 className="cds--productive-heading-03">{t("research.tw.flow.stage3")}</h2>
          {readOnly ? (
            <p className="cds--body-compact-01" data-testid="tw-research-pick-readonly-note">
              {t("research.tw.pick.readOnlyNote")}
            </p>
          ) : null}
          {chips.length ? (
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
                      onClose={() =>
                        setSelectedIds((current) => togglePickSelection(current, chip.stockId, false))
                      }
                      dismissTooltipLabel={t("research.tw.pick.removeChip", { label: chip.displayLabel })}
                    />
                  ),
                )}
              </Stack>
            </div>
          ) : null}
          <Stack gap={3}>
            <TextInput
              id="tw-research-pick-search"
              data-testid="tw-research-pick-search"
              labelText={t("research.tw.pick.search")}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              disabled={readOnly}
            />
            <Select
              id="tw-research-pick-industry"
              data-testid="tw-research-pick-industry"
              labelText={t("research.tw.pick.industry")}
              value={industryKey}
              onChange={(event) => setIndustryKey(event.target.value)}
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
          {pickSymbolsTruncated(parsed.total, parsed.rows.length) ? (
            <p className="cds--helper-text-01" data-testid="tw-research-pick-truncated">
              {t("research.tw.pick.truncated", {
                loaded: String(parsed.rows.length),
                total: String(parsed.total),
              })}
            </p>
          ) : null}
          {parsed.rows.length === 0 && !symbolsQuery.isFetching ? (
            <p className="cds--helper-text-01" data-testid="tw-research-pick-empty">
              {t("research.tw.pick.empty")}
            </p>
          ) : (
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
                  {visibleRows.map((row) => {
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
                            onChange={(_event, { checked: next }) =>
                              setSelectedIds((current) =>
                                togglePickSelection(current, row.stockId, Boolean(next)),
                              )
                            }
                          />
                        </TableCell>
                        <TableCell>
                          {row.displayLabel} {row.code}
                        </TableCell>
                        <TableCell>
                          {industryLabel(row.sectorThemeKeys, themeLabels, language, t)}
                        </TableCell>
                        <TableCell>{statusKey ? t(statusKey) : "—"}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
            </div>
          )}
          {!readOnly && conflictMessage ? (
            <Stack gap={3} data-testid="tw-research-candidate-conflict">
              <p className="cds--body-compact-01" role="alert">
                {conflictMessage}
              </p>
              <Stack gap={3} orientation="horizontal">
                <Button
                  kind="secondary"
                  size="sm"
                  data-testid="tw-research-candidate-use-server"
                  onClick={async () => {
                    const latest = await refreshLatestCandidateSet();
                    const ids = Array.isArray(latest?.stockIds) ? latest.stockIds.map(String) : [];
                    setSelectedIds(ids);
                    setConflictMessage(null);
                    if (latest) onCandidateSetSaved(latest);
                  }}
                >
                  {t("research.tw.pick.useServerSelection")}
                </Button>
                <Button
                  kind="primary"
                  size="sm"
                  data-testid="tw-research-candidate-keep-mine"
                  disabled={pending}
                  onClick={() => void submitSelection(selectedIds, conflictVersion)}
                >
                  {t("research.tw.pick.keepMineAndResubmit")}
                </Button>
              </Stack>
            </Stack>
          ) : null}
          {!readOnly ? (
            <Stack gap={3} orientation="horizontal">
              <Button
                kind="primary"
                size="sm"
                data-testid="tw-research-start-pick-technical"
                disabled={Boolean(disabledReason) || pending}
                onClick={() => void submitSelection(selectedIds, candidateSetVersion)}
              >
                {t("research.tw.pick.startTechnical", { count: String(activeIds.length) })}
              </Button>
              {disabledReason ? (
                <p className="cds--helper-text-01" data-testid="tw-research-approve-reason">
                  {t(disabledReason)}
                </p>
              ) : null}
              {disabledReason === "research.tw.approveReason.digestError" ? (
                <Button
                  kind="ghost"
                  size="sm"
                  data-testid="tw-research-approve-retry"
                  onClick={onRetryDigest}
                >
                  {t("research.tw.approveReason.retry")}
                </Button>
              ) : null}
            </Stack>
          ) : null}
          {saveError && !conflictMessage ? (
            <p
              className="cds--helper-text-01"
              role="alert"
              data-testid="tw-research-candidate-save-error"
            >
              {t(saveError)}
            </p>
          ) : null}
          {startError ? (
            <p
              className="cds--helper-text-01"
              role="alert"
              data-testid="tw-research-pick-start-error"
            >
              {startError}
            </p>
          ) : null}
          <p className="cds--helper-text-01" data-testid="tw-research-candidate-version">
            {t("research.tw.candidateVersion", { version: candidateSetVersion })}
          </p>
          {candidateSetText ? (
            <AdvancedDetailsDisclosure>
              <pre className="cds--body-compact-01" data-testid="tw-research-candidate-set-json">
                {candidateSetText}
              </pre>
            </AdvancedDetailsDisclosure>
          ) : null}
        </Stack>
      </Tile>
    </section>
  );
}
