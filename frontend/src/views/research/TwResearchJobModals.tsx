"use client";

import { Button, ComposedModal, ModalBody, ModalFooter, ModalHeader } from "@carbon/react";

import type { TranslationKey } from "../../app/i18n";
import type { FirstPassProgressLike } from "./researchStatusCopy";
import type { TwResearchCollectStepModel, TwResearchConfirmModal } from "./TwResearchCollectStep";

function confirmModalTitleKey(confirmModal: TwResearchConfirmModal): TranslationKey {
  if (confirmModal === "start_new") return "research.tw.startNewModalTitle";
  if (confirmModal === "adopt") return "research.tw.resumeCollectionModalTitle";
  if (confirmModal === "archive") return "research.tw.archiveJobModalTitle";
  if (confirmModal === "cancel_job") return "research.tw.cancelDisplayedJobModalTitle";
  return "research.tw.stopRunModalTitle";
}

function confirmModalActionKey(confirmModal: TwResearchConfirmModal): TranslationKey {
  if (confirmModal === "archive") return "research.tw.archiveJobConfirm";
  if (confirmModal === "cancel_job") return "research.tw.cancelDisplayedJobConfirm";
  return "research.tw.stopRunConfirm";
}

function confirmModalBusy(input: {
  confirmModal: TwResearchConfirmModal;
  adoptPending: boolean;
  hasDigest: boolean;
  jobManageBusy: boolean;
}): boolean {
  if (input.confirmModal === "adopt") return input.adoptPending || !input.hasDigest;
  if (input.confirmModal === "start_new") return false;
  return input.jobManageBusy;
}

function confirmModalBody(input: {
  confirmModal: TwResearchConfirmModal;
  t: TwResearchCollectStepModel["t"];
  firstPassJobId: string | null;
  firstPassProgressQuery: TwResearchCollectStepModel["firstPassProgressQuery"];
  selectedFirstPassJob: Record<string, unknown> | null;
}): string {
  if (input.confirmModal === "start_new") return input.t("research.tw.startNewConfirm");
  if (input.confirmModal === "adopt") {
    return adoptConfirmText({
      t: input.t,
      firstPassJobId: input.firstPassJobId,
      firstPassProgressQuery: input.firstPassProgressQuery,
      selectedFirstPassJob: input.selectedFirstPassJob,
    });
  }
  return input.t(confirmModalActionKey(input.confirmModal));
}

function adoptConfirmText(input: {
  t: TwResearchCollectStepModel["t"];
  firstPassJobId: string | null;
  firstPassProgressQuery: TwResearchCollectStepModel["firstPassProgressQuery"];
  selectedFirstPassJob: Record<string, unknown> | null;
}): string {
  const progress = input.firstPassProgressQuery.data as
    | (FirstPassProgressLike & { jobId?: string })
    | undefined;
  const progressMatches = Boolean(
    progress && String(progress.jobId ?? "") === String(input.firstPassJobId ?? ""),
  );
  const jobMeta = input.selectedFirstPassJob as
    | (FirstPassProgressLike & { universeSize?: number; stockIds?: string[] })
    | null;
  const universe = Number(
    (progressMatches ? progress?.universeSize : undefined) ??
      jobMeta?.universeSize ??
      (Array.isArray(jobMeta?.stockIds) ? jobMeta.stockIds.length : 0),
  );
  const done = progressMatches
    ? Number(progress?.okCount ?? 0) +
      Number(progress?.partialCount ?? 0) +
      Number(progress?.failedCount ?? 0)
    : Number(jobMeta?.processedCount ?? jobMeta?.okCount ?? 0);
  return input.t("research.tw.resumeCollectionConfirm", {
    done: String(done),
    total: String(universe || "?"),
    pending: String(Math.max(0, universe - done)),
  });
}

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
        <ModalHeader title={t(confirmModalTitleKey(confirmModal))} />
        <ModalBody>
          <p className="cds--body-compact-01">
            {confirmModalBody({
              confirmModal,
              t,
              firstPassJobId,
              firstPassProgressQuery,
              selectedFirstPassJob,
            })}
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
            disabled={confirmModalBusy({
              confirmModal,
              adoptPending: adoptFirstPassMutation.isPending,
              hasDigest: Boolean(selectedAdoptDigest),
              jobManageBusy,
            })}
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
