"use client";

import { Button, ComposedModal, ModalBody, ModalFooter, ModalHeader } from "@carbon/react";

import type { FirstPassProgressLike } from "./researchStatusCopy";
import type { TwResearchCollectStepModel } from "./TwResearchCollectStep";

type TwResearchJobModalsModel = Pick<
  TwResearchCollectStepModel,
  | "t"
  | "language"
  | "confirmModal"
  | "setConfirmModal"
  | "firstPassProgressQuery"
  | "firstPassJobId"
  | "selectedFirstPassJob"
  | "selectedAdoptDigest"
  | "adoptFirstPassMutation"
  | "jobManageBusy"
  | "confirmAdoptModal"
  | "confirmManageModal"
  | "confirmStartNew"
  | "deleteModalOpen"
  | "setDeleteModalOpen"
  | "setDeletePreview"
  | "deleteModalMode"
  | "deletePreview"
  | "closureCounts"
  | "confirmDeleteFromModal"
>;

export function TwResearchJobModals({ model }: { model: TwResearchJobModalsModel }) {
  const {
    t,
    language,
    confirmModal,
    setConfirmModal,
    firstPassProgressQuery,
    firstPassJobId,
    selectedFirstPassJob,
    selectedAdoptDigest,
    adoptFirstPassMutation,
    jobManageBusy,
    confirmAdoptModal,
    confirmManageModal,
    confirmStartNew,
    deleteModalOpen,
    setDeleteModalOpen,
    setDeletePreview,
    deleteModalMode,
    deletePreview,
    closureCounts,
    confirmDeleteFromModal,
  } = model;
  return (
    <>
      <ComposedModal
        open={confirmModal != null}
        onClose={() => setConfirmModal(null)}
        size="sm"
        data-testid="tw-research-confirm-modal"
      >
        <ModalHeader
          title={t(
            confirmModal === "start_new"
              ? "research.tw.startNewModalTitle"
              : confirmModal === "adopt"
                ? "research.tw.resumeCollectionModalTitle"
                : confirmModal === "archive"
                  ? "research.tw.archiveJobModalTitle"
                  : confirmModal === "cancel_job"
                    ? "research.tw.cancelDisplayedJobModalTitle"
                    : "research.tw.stopRunModalTitle",
          )}
        />
        <ModalBody>
          <p className="cds--body-compact-01">
            {confirmModal === "start_new"
              ? t("research.tw.startNewConfirm")
              : confirmModal === "adopt"
              ? (() => {
                  const progress = firstPassProgressQuery.data as
                    | (FirstPassProgressLike & { jobId?: string })
                    | undefined;
                  const progressMatches =
                    progress &&
                    String(progress.jobId ?? "") === String(firstPassJobId ?? "");
                  const jobMeta = selectedFirstPassJob as
                    | (FirstPassProgressLike & {
                        universeSize?: number;
                        stockIds?: string[];
                      })
                    | null;
                  const universe = Number(
                    (progressMatches ? progress?.universeSize : undefined) ??
                      jobMeta?.universeSize ??
                      (Array.isArray(jobMeta?.stockIds)
                        ? jobMeta?.stockIds.length
                        : 0),
                  );
                  const done = progressMatches
                    ? Number(progress?.okCount ?? 0) +
                      Number(progress?.partialCount ?? 0) +
                      Number(progress?.failedCount ?? 0)
                    : Number(
                        jobMeta?.processedCount ?? jobMeta?.okCount ?? 0,
                      );
                  const pending = Math.max(0, universe - done);
                  return t("research.tw.resumeCollectionConfirm", {
                    done: String(done),
                    total: String(universe || "?"),
                    pending: String(pending),
                  });
                })()
              : t(
                  confirmModal === "archive"
                    ? "research.tw.archiveJobConfirm"
                    : confirmModal === "cancel_job"
                      ? "research.tw.cancelDisplayedJobConfirm"
                      : "research.tw.stopRunConfirm",
                )}
          </p>
          {confirmModal === "adopt" && !selectedAdoptDigest ? (
            <p
              className="cds--helper-text-01"
              data-testid="tw-research-adopt-missing-digest"
            >
              {t("research.tw.adoptMissingDigest")}
            </p>
          ) : null}
        </ModalBody>
        <ModalFooter>
          <Button kind="secondary" onClick={() => setConfirmModal(null)}>
            {t("research.tw.confirmModalCancel")}
          </Button>
          <Button
            kind={
              confirmModal === "stop_run" || confirmModal === "cancel_job"
                ? "danger"
                : "primary"
            }
            disabled={
              confirmModal === "adopt"
                ? adoptFirstPassMutation.isPending || !selectedAdoptDigest
                : confirmModal === "start_new"
                  ? false
                  : jobManageBusy
            }
            data-testid="tw-research-confirm-modal-confirm"
            onClick={() => {
              if (confirmModal === "start_new") {
                confirmStartNew();
                return;
              }
              if (confirmModal === "adopt") {
                confirmAdoptModal();
                return;
              }
              void confirmManageModal();
            }}
          >
            {t("research.tw.confirmModalConfirm")}
          </Button>
        </ModalFooter>
      </ComposedModal>
      <ComposedModal
        open={deleteModalOpen}
        onClose={() => {
          setDeleteModalOpen(false);
          setDeletePreview(null);
        }}
        size="md"
        data-testid="tw-research-delete-modal"
      >
        <ModalHeader
          title={t(
            deleteModalMode === "full_run"
              ? "research.tw.deleteModalFullRunTitle"
              : "research.tw.deleteModalTitle",
          )}
        />
        <ModalBody>
          <p className="cds--body-compact-01">{t("research.tw.deleteModalIntro")}</p>
          {deletePreview ? (
            <>
              <p
                className="cds--helper-text-01"
                data-testid="tw-research-delete-closure"
              >
                {t("research.tw.deleteModalClosure", closureCounts(deletePreview))}
              </p>
              {Array.isArray(deletePreview.retained) &&
              deletePreview.retained.length > 0 ? (
                <p className="cds--helper-text-01">
                  {t("research.tw.deleteModalRetained", {
                    items: deletePreview.retained
                      .map((item) => {
                        if (typeof item === "object" && item && "code" in item) {
                          const code = String((item as { code: string }).code);
                          if (code === "first_pass_snapshot") {
                            return language === "en"
                              ? "shared first-round data"
                              : "共用的第一輪資料";
                          }
                          return code;
                        }
                        return String(item);
                      })
                      .join(", "),
                  })}
                </p>
              ) : null}
            </>
          ) : null}
        </ModalBody>
        <ModalFooter>
          <Button
            kind="secondary"
            onClick={() => {
              setDeleteModalOpen(false);
              setDeletePreview(null);
            }}
          >
            {t("research.tw.deleteModalCancel")}
          </Button>
          <Button
            kind="danger"
            disabled={jobManageBusy}
            data-testid="tw-research-delete-modal-confirm"
            onClick={() => void confirmDeleteFromModal()}
          >
            {t("research.tw.deleteModalConfirm")}
          </Button>
        </ModalFooter>
      </ComposedModal>
    </>
  );
}
