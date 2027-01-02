"use client";

import {
  Button,
  Select,
  SelectItem,
  Stack,
  TextArea,
  TextInput,
  Tile,
} from "@carbon/react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import { RequestStateNotice, errorToNoticeKind } from "../../components/state/RequestStateNotice";
import { toApiError } from "../../services/api/client";
import type {
  TwResearchRun,
  fetchTwResearchFirstPassChipEvidence,
} from "../../services/api/twResearch";
import { AdvancedDetailsDisclosure } from "./ResearchInvestorSummary";
import {
  firstPassJobLabelProgress,
  jobHistoryOptionLabel,
  type FirstPassProgressLike,
} from "./researchStatusCopy";
import type { TwResearchUiStage } from "./researchStatusCardModel";
import { TwResearchChipEvidenceTile } from "./TwResearchChipEvidenceTile";
import { TwResearchJobModals } from "./TwResearchJobModals";
import { TwResearchPipelinePanel } from "./TwResearchPipelinePanel";
import { plainResearchText } from "./pickStepModel";
import { PAGE_SIZE, describeResearchFailure } from "./twResearchFormat";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;
type StateSetter<T> = Dispatch<SetStateAction<T>>;

type MutationHandle<TVariables> = {
  isPending: boolean;
  mutate: (variables: TVariables) => void;
};

type RefetchableQuery = {
  isError: boolean;
  error: unknown;
  refetch: () => Promise<unknown>;
};

export type JobManageAction =
  | "cancel_job"
  | "archive"
  | "unarchive"
  | "delete"
  | "delete_full_run"
  | "retry_delete";

export type TwResearchConfirmModal =
  | "stop_run"
  | "cancel_job"
  | "archive"
  | "adopt"
  | "start_new"
  | null;

export type ChipEvidenceQueryData = Awaited<
  ReturnType<typeof fetchTwResearchFirstPassChipEvidence>
>;

/** Step 2 view-model. All state, queries and mutations stay owned by TwResearchPage. */
export type TwResearchCollectStepModel = {
  t: Translate;
  language: AppLanguage;
  researchUiStage: TwResearchUiStage;
  researchRunQuery: { data: TwResearchRun | null | undefined };
  firstPassProgressQuery: { data: unknown };
  firstPassJobsQuery: RefetchableQuery & { isSuccess: boolean };
  chipEvidenceQueryResult: RefetchableQuery & {
    data: ChipEvidenceQueryData | undefined;
    isLoading: boolean;
  };
  loadFirstPassEvidenceMutation: MutationHandle<number>;
  loadFirstPassManifestMutation: MutationHandle<number>;
  createStandaloneFirstPassMutation: MutationHandle<void>;
  firstPassBatchMutation: MutationHandle<void>;
  startFullResearchMutation: { isPending: boolean };
  adoptFirstPassMutation: { isPending: boolean };
  firstPassJobId: string | null;
  setFirstPassJobId: StateSetter<string | null>;
  firstPassSnapshotId: string | null;
  setFirstPassSnapshotId: StateSetter<string | null>;
  setFirstPassProgressText: StateSetter<string>;
  firstPassSelectionGenRef: MutableRefObject<number>;
  clearFirstPassEvidenceState: () => void;
  loadFirstPassJobDetails: (jobId: string, selectionGen: number) => void;
  runIsActiveNonTerminal: boolean;
  firstPassBatchDisabledReason: TranslationKey | null;
  firstPassJobIsTerminalFailed: boolean;
  firstPassJobLastError: string | null;
  firstPassJobs: Record<string, unknown>[];
  firstPassJobsStale: boolean;
  includeArchivedJobs: boolean;
  setIncludeArchivedJobs: StateSetter<boolean>;
  selectedJobMissingFromList: boolean;
  selectedFirstPassJob: Record<string, unknown> | null;
  /** Completed snapshot of the selected job, from polled progress first, then the job list. */
  artifactSnapshotId: string | null;
  runOwnsSelectedFirstPassJob: boolean;
  runOwnedFirstPassJobId: string | null;
  runOwnedStale: boolean;
  investorProgress: FirstPassProgressLike | null;
  firstPassDrain: TwResearchRun["firstPassDrain"] | null;
  scheduleEnabled: TwResearchRun["scheduleEnabled"] | null;
  firstPassJobDetailError: string | null;
  setFirstPassJobDetailError: StateSetter<string | null>;
  firstPassJobDetailRetryId: string | null;
  setFirstPassJobDetailRetryId: StateSetter<string | null>;
  adoptErrorMessage: string | null;
  setAdoptErrorMessage: StateSetter<string | null>;
  adoptConflictCode: string | null;
  setAdoptConflictCode: StateSetter<string | null>;
  adoptReasonI18n: Record<string, TranslationKey>;
  selectedAdoptDigest: string;
  confirmAdoptModal: () => void;
  confirmModal: TwResearchConfirmModal;
  setConfirmModal: StateSetter<TwResearchConfirmModal>;
  confirmManageModal: () => Promise<void>;
  confirmStartNew: () => void;
  jobManageBusy: boolean;
  jobManageMessage: string | null;
  runJobManage: (action: JobManageAction) => Promise<void>;
  deleteModalOpen: boolean;
  setDeleteModalOpen: StateSetter<boolean>;
  deleteModalMode: "job" | "full_run";
  deletePreview: Record<string, unknown> | null;
  setDeletePreview: StateSetter<Record<string, unknown> | null>;
  closureCounts: (preview: Record<string, unknown> | null) => Record<string, number>;
  confirmDeleteFromModal: () => Promise<void>;
  evidenceSearch: string;
  setEvidenceSearch: StateSetter<string>;
  evidenceStatusFilter: string;
  setEvidenceStatusFilter: StateSetter<string>;
  evidenceOffset: number;
  membershipText: string;
  firstPassProgressText: string;
  firstPassEvidenceText: string;
  chipEvidenceSearch: string;
  setChipEvidenceSearch: StateSetter<string>;
  chipEvidenceOffset: number;
  setChipEvidenceOffset: StateSetter<number>;
  setChipEvidenceQuery: StateSetter<string>;
  pinnedFirstPassSnapshotId: string | null;
  chipEvidenceRangeText: string;
};

export function TwResearchCollectStep({ model }: { model: TwResearchCollectStepModel }) {
  const {
    t,
    language,
    researchUiStage,
    researchRunQuery,
    firstPassProgressQuery,
    firstPassJobsQuery,
    loadFirstPassEvidenceMutation,
    loadFirstPassManifestMutation,
    createStandaloneFirstPassMutation,
    firstPassBatchMutation,
    startFullResearchMutation,
    adoptFirstPassMutation,
    firstPassJobId,
    setFirstPassJobId,
    firstPassSnapshotId,
    setFirstPassSnapshotId,
    setFirstPassProgressText,
    firstPassSelectionGenRef,
    clearFirstPassEvidenceState,
    loadFirstPassJobDetails,
    runIsActiveNonTerminal,
    firstPassBatchDisabledReason,
    firstPassJobIsTerminalFailed,
    firstPassJobLastError,
    firstPassJobs,
    firstPassJobsStale,
    includeArchivedJobs,
    setIncludeArchivedJobs,
    selectedJobMissingFromList,
    selectedFirstPassJob,
    artifactSnapshotId,
    runOwnsSelectedFirstPassJob,
    runOwnedFirstPassJobId,
    runOwnedStale,
    investorProgress,
    firstPassDrain,
    scheduleEnabled,
    firstPassJobDetailError,
    setFirstPassJobDetailError,
    firstPassJobDetailRetryId,
    setFirstPassJobDetailRetryId,
    adoptErrorMessage,
    setAdoptErrorMessage,
    adoptConflictCode,
    setAdoptConflictCode,
    adoptReasonI18n: ADOPT_REASON_I18N,
    setConfirmModal,
    jobManageBusy,
    jobManageMessage,
    runJobManage,
    evidenceSearch,
    setEvidenceSearch,
    evidenceStatusFilter,
    setEvidenceStatusFilter,
    evidenceOffset,
    membershipText,
    firstPassProgressText,
    firstPassEvidenceText,
  } = model;
  return (
    <section
      data-testid="tw-research-flow-stage-2"
      aria-current={researchUiStage === "collecting" ? "step" : undefined}
    >
    <Tile data-testid="tw-research-collect-check">
      <Stack gap={4}>
        <div>
          <h2 className="cds--productive-heading-03">{t("research.tw.flow.stage2")}</h2>
          <p className="cds--helper-text-01">{t("research.tw.startFirstPassHint")}</p>
        </div>
        <Stack gap={3} orientation="horizontal">
          <Button
            kind="tertiary"
            size="sm"
            disabled={!firstPassJobId || loadFirstPassEvidenceMutation.isPending}
            onClick={() => loadFirstPassEvidenceMutation.mutate(0)}
          >
            {t("research.tw.loadFirstPassEvidence")}
          </Button>
        </Stack>
        {firstPassJobIsTerminalFailed ? (
          <div data-testid="tw-research-first-pass-job-failed">
            <RequestStateNotice
              kind="error"
              scopeLabel={t("research.tw.firstPassJobFailed")}
              detail={
                firstPassJobLastError
                  ? t("research.tw.firstPassJobLastError", {
                      error: firstPassJobLastError,
                    })
                  : t("research.tw.firstPassJobFailed")
              }
            />
          </div>
        ) : null}
        {firstPassJobsQuery.isError ? (
          <div data-testid="tw-research-first-pass-jobs-unavailable">
            <RequestStateNotice
              kind={errorToNoticeKind(firstPassJobsQuery.error)}
              scopeLabel={t("research.tw.firstPassJobHistory")}
              status={toApiError(firstPassJobsQuery.error).status}
              detail={describeResearchFailure(firstPassJobsQuery.error)}
              onRetry={() => {
                void firstPassJobsQuery.refetch();
              }}
            />
            {firstPassJobsStale ? (
              <p
                className="cds--helper-text-01"
                data-testid="tw-research-first-pass-jobs-stale"
              >
                {t("research.tw.firstPassJobsStale")}
              </p>
            ) : null}
          </div>
        ) : null}
        {!firstPassJobsQuery.isError &&
        firstPassJobsQuery.isSuccess &&
        firstPassJobs.length === 0 ? (
          <p
            className="cds--helper-text-01"
            data-testid="tw-research-first-pass-jobs-empty"
          >
            {t("research.tw.firstPassJobsEmpty")}
          </p>
        ) : null}
        <label className="cds--label" htmlFor="tw-research-show-archived">
          <input
            id="tw-research-show-archived"
            data-testid="tw-research-show-archived"
            type="checkbox"
            checked={includeArchivedJobs}
            onChange={(event) => setIncludeArchivedJobs(event.target.checked)}
          />{" "}
          {t("research.tw.showArchivedJobs")}
        </label>
        {firstPassJobs.length > 0 || selectedJobMissingFromList ? (
          <Select
            id="tw-research-first-pass-job-history"
            data-testid="tw-research-first-pass-job-history"
            labelText={
              firstPassJobsStale
                ? t("research.tw.firstPassJobHistoryStale")
                : t("research.tw.firstPassJobHistory")
            }
            value={firstPassJobId ?? ""}
            onChange={(event) => {
              const next = event.target.value;
              if (!next) return;
              firstPassSelectionGenRef.current += 1;
              const selectionGen = firstPassSelectionGenRef.current;
              setFirstPassJobId(next);
              clearFirstPassEvidenceState();
              setAdoptErrorMessage(null);
              setAdoptConflictCode(null);
              setFirstPassJobDetailError(null);
              setFirstPassJobDetailRetryId(null);
              const match = firstPassJobs.find((job) => String(job.jobId) === next);
              if (match) {
                setFirstPassProgressText(JSON.stringify(match, null, 2));
                if (
                  typeof match.activeSnapshotId === "string" &&
                  match.activeSnapshotId
                ) {
                  setFirstPassSnapshotId(match.activeSnapshotId);
                }
              } else {
                // Keep the selected id; do not fall back to an older listed job.
                loadFirstPassJobDetails(next, selectionGen);
              }
            }}
          >
            {selectedJobMissingFromList && firstPassJobId ? (
              <SelectItem
                key={`pending-${firstPassJobId}`}
                value={firstPassJobId}
                text={t("research.tw.firstPassJobHistoryPendingOption")}
              />
            ) : null}
            {firstPassJobs.map((job) => {
              const listedId = String(job.jobId ?? "");
              const isRunOwned = Boolean(
                runOwnedFirstPassJobId &&
                  listedId === String(runOwnedFirstPassJobId),
              );
              const isSelected = Boolean(
                firstPassJobId && listedId === String(firstPassJobId),
              );
              const countSource = isSelected
                ? investorProgress
                : isRunOwned
                  ? (researchRunQuery.data?.firstPassProgress as
                      | FirstPassProgressLike
                      | null
                      | undefined)
                  : null;
              return (
                <SelectItem
                  key={listedId}
                  value={listedId}
                  text={jobHistoryOptionLabel(
                    firstPassJobLabelProgress(
                      job as FirstPassProgressLike & {
                        jobId?: string | null;
                        createdAt?: string | null;
                        qualityStatus?: string | null;
                      },
                      countSource,
                    ),
                    t,
                    language,
                    {
                      drain: firstPassDrain,
                      scheduleEnabled,
                      schedulingReadiness:
                        researchRunQuery.data?.execution?.schedulingReadiness ??
                        null,
                      cronjobRemainsSuspended:
                        researchRunQuery.data?.cronjobRemainsSuspended ?? null,
                      executionState:
                        researchRunQuery.data?.execution?.state ?? null,
                      stale: runOwnedStale,
                      applyToJobId: runOwnedFirstPassJobId,
                    },
                  )}
                />
              );
            })}
          </Select>
        ) : null}
        {firstPassJobDetailError ? (
          <Stack gap={2}>
            <p
              className="cds--helper-text-01"
              role="alert"
              data-testid="tw-research-first-pass-job-detail-error"
            >
              {firstPassJobDetailError}
            </p>
            {firstPassJobDetailRetryId ? (
              <Button
                kind="tertiary"
                size="sm"
                data-testid="tw-research-first-pass-job-detail-retry"
                onClick={() => {
                  firstPassSelectionGenRef.current += 1;
                  const selectionGen = firstPassSelectionGenRef.current;
                  setFirstPassJobDetailError(null);
                  loadFirstPassJobDetails(
                    firstPassJobDetailRetryId,
                    selectionGen,
                  );
                }}
              >
                {t("research.tw.firstPassJobDetailRetry")}
              </Button>
            ) : null}
          </Stack>
        ) : null}
        {selectedFirstPassJob &&
        !runOwnsSelectedFirstPassJob &&
        !runIsActiveNonTerminal &&
        ["pending", "running", "deferred", "partial"].includes(
          String(selectedFirstPassJob.status ?? ""),
        ) ? (
          <Stack gap={2}>
            <Button
              kind="secondary"
              size="sm"
              data-testid="tw-research-adopt-first-pass"
              disabled={adoptFirstPassMutation.isPending}
              onClick={() => {
                setAdoptErrorMessage(null);
                setAdoptConflictCode(null);
                setConfirmModal("adopt");
              }}
            >
              {t("research.tw.resumeCollection")}
            </Button>
            {adoptErrorMessage ? (
              <Stack gap={1}>
                <p
                  className="cds--helper-text-01"
                  data-testid="tw-research-adopt-error"
                >
                  {adoptErrorMessage}
                </p>
                {adoptConflictCode &&
                !ADOPT_REASON_I18N[adoptConflictCode] ? (
                  <p
                    className="cds--label-01"
                    data-testid="tw-research-adopt-error-detail"
                  >
                    {t("research.tw.adoptConflictDetail", {
                      code: adoptConflictCode,
                    })}
                  </p>
                ) : null}
              </Stack>
            ) : null}
          </Stack>
        ) : null}
        {firstPassJobId &&
        !runOwnsSelectedFirstPassJob &&
        !["completed", "partial", "failed", "budget_exhausted", "cancelled"].includes(
          plainResearchText(
            selectedFirstPassJob?.status ??
              (firstPassProgressQuery.data as { status?: unknown } | undefined)?.status,
          ),
        ) ? (
          <Button
            size="sm"
            kind="ghost"
            disabled={jobManageBusy}
            data-testid="tw-research-job-cancel"
            onClick={() => void runJobManage("cancel_job")}
          >
            {t("research.tw.cancelDisplayedJob")}
          </Button>
        ) : null}
        {firstPassJobId ? (
          <details data-testid="tw-research-manage-job">
            <summary className="cds--productive-heading-01">{t("research.tw.manageJob")}</summary>
            <p className="cds--helper-text-01">{t("research.tw.manageJobHint")}</p>
            <Stack gap={3} orientation="horizontal">
              {selectedFirstPassJob?.archivedAt ? (
                <Button
                  size="sm"
                  kind="ghost"
                  disabled={jobManageBusy}
                  data-testid="tw-research-job-unarchive"
                  onClick={() => void runJobManage("unarchive")}
                >
                  {t("research.tw.unarchiveJob")}
                </Button>
              ) : (
                <Button
                  size="sm"
                  kind="ghost"
                  disabled={jobManageBusy}
                  data-testid="tw-research-job-archive"
                  onClick={() => void runJobManage("archive")}
                >
                  {t("research.tw.archiveJob")}
                </Button>
              )}
              <Button
                size="sm"
                kind="danger--ghost"
                disabled={jobManageBusy}
                data-testid="tw-research-job-delete"
                onClick={() => void runJobManage("delete")}
              >
                {t("research.tw.deleteJob")}
              </Button>
              <Button
                size="sm"
                kind="danger--ghost"
                disabled={jobManageBusy}
                data-testid="tw-research-delete-full-run"
                onClick={() => void runJobManage("delete_full_run")}
              >
                {t("research.tw.deleteFullResearch")}
              </Button>
            </Stack>
          </details>
        ) : null}
        {jobManageMessage ? (
          <Stack gap={2} orientation="horizontal">
            <p
              className="cds--helper-text-01"
              data-testid="tw-research-job-manage-message"
            >
              {jobManageMessage}
            </p>
            {String(jobManageMessage).includes("失敗") ||
            String(jobManageMessage).toLowerCase().includes("failed") ||
            String(jobManageMessage).toLowerCase().includes("retry") ? (
              <Button
                size="sm"
                kind="ghost"
                disabled={jobManageBusy}
                data-testid="tw-research-retry-delete"
                onClick={() => void runJobManage("retry_delete")}
              >
                {t("research.tw.retryDelete")}
              </Button>
            ) : null}
          </Stack>
        ) : null}
        <TwResearchJobModals model={model} />
        <Stack gap={3} orientation="horizontal">
          <TextInput
            id="tw-research-evidence-search"
            labelText={t("research.tw.evidenceSearch")}
            value={evidenceSearch}
            onChange={(event) => setEvidenceSearch(event.target.value)}
          />
          <Select
            id="tw-research-evidence-status"
            labelText={t("research.tw.evidenceStatus")}
            value={evidenceStatusFilter}
            onChange={(event) => setEvidenceStatusFilter(event.target.value)}
          >
            <SelectItem value="" text={t("research.tw.evidenceStatusAll")} />
            <SelectItem value="ok" text={t("research.tw.evidenceStatusOk")} />
            <SelectItem value="partial" text={t("research.tw.evidenceStatusPartial")} />
            <SelectItem value="failed" text={t("research.tw.evidenceStatusFailed")} />
            <SelectItem value="deferred" text={t("research.tw.evidenceStatusDeferred")} />
          </Select>
          <Button
            kind="ghost"
            size="sm"
            disabled={!firstPassJobId || loadFirstPassEvidenceMutation.isPending}
            onClick={() => loadFirstPassEvidenceMutation.mutate(0)}
          >
            {t("research.tw.evidenceSearchApply")}
          </Button>
          <Button
            kind="ghost"
            size="sm"
            disabled={!firstPassJobId || evidenceOffset <= 0 || loadFirstPassEvidenceMutation.isPending}
            onClick={() =>
              loadFirstPassEvidenceMutation.mutate(Math.max(0, evidenceOffset - PAGE_SIZE))
            }
          >
            {t("research.tw.evidencePrev")}
          </Button>
          <Button
            kind="ghost"
            size="sm"
            disabled={!firstPassJobId || loadFirstPassEvidenceMutation.isPending}
            onClick={() =>
              loadFirstPassEvidenceMutation.mutate(evidenceOffset + PAGE_SIZE)
            }
          >
            {t("research.tw.evidenceNext")}
          </Button>
        </Stack>
        <AdvancedDetailsDisclosure>
          <Stack gap={3} orientation="horizontal">
            <Button
              kind="ghost"
              size="sm"
              data-testid="tw-research-start-first-pass"
              disabled={
                createStandaloneFirstPassMutation.isPending ||
                startFullResearchMutation.isPending ||
                runIsActiveNonTerminal
              }
              onClick={() => createStandaloneFirstPassMutation.mutate()}
            >
              {t("research.tw.createStandaloneFirstPassAdvanced")}
            </Button>
            <Button
              kind="ghost"
              size="sm"
              data-testid="tw-research-run-first-pass-batch"
              title={
                firstPassBatchDisabledReason
                  ? t(firstPassBatchDisabledReason)
                  : t("research.tw.runFirstPassBatch")
              }
              disabled={
                !firstPassJobId ||
                firstPassBatchMutation.isPending ||
                firstPassJobIsTerminalFailed
              }
              onClick={() => firstPassBatchMutation.mutate()}
            >
              {t("research.tw.runFirstPassBatch")}
            </Button>
            <Button
              kind="ghost"
              size="sm"
              disabled={!firstPassSnapshotId || loadFirstPassManifestMutation.isPending}
              onClick={() => loadFirstPassManifestMutation.mutate(0)}
            >
              {t("research.tw.loadFirstPassManifest")}
            </Button>
          </Stack>
          {firstPassBatchDisabledReason ? (
            <p
              className="cds--helper-text-01"
              data-testid="tw-research-batch-disabled-reason"
            >
              {t(firstPassBatchDisabledReason)}
            </p>
          ) : null}
          <p className="cds--helper-text-01">{t("research.tw.historicalJobsLabel")}</p>
          {selectedFirstPassJob ? (
            <p
              className="cds--helper-text-01"
              data-testid="tw-research-job-history-raw-status"
            >
              {t("research.tw.jobHistoryRawStatus", {
                status: String(selectedFirstPassJob.status ?? ""),
                qualityStatus: String(selectedFirstPassJob.qualityStatus ?? ""),
              })}
            </p>
          ) : null}
          <TextArea
            id="tw-research-membership-json"
            labelText={t("research.tw.membershipJson")}
            value={membershipText}
            readOnly
            rows={6}
          />
          <TextArea
            id="tw-research-first-pass-progress"
            labelText={t("research.tw.firstPassProgress")}
            value={firstPassProgressText}
            readOnly
            rows={5}
          />
          <TextArea
            id="tw-research-first-pass-evidence"
            labelText={t("research.tw.firstPassEvidence")}
            value={firstPassEvidenceText}
            readOnly
            rows={6}
          />
          {firstPassJobId ? (
            <TwResearchPipelinePanel
              key={firstPassJobId}
              jobId={firstPassJobId}
              activeSnapshotId={artifactSnapshotId}
              t={t}
              language={language}
            />
          ) : null}
        </AdvancedDetailsDisclosure>
        <TwResearchChipEvidenceTile model={model} />
      </Stack>
    </Tile>
    </section>
  );
}
