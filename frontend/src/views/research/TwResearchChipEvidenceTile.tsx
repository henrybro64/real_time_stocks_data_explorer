"use client";

import { Button, InlineLoading, Stack, TextInput, Tile } from "@carbon/react";

import { RequestStateNotice, errorToNoticeKind } from "../../components/state/RequestStateNotice";
import { toApiError } from "../../services/api/client";
import { ChipEvidenceCard, type ChipEvidenceRow } from "./ChipEvidenceCard";
import { AdvancedDetailsDisclosure } from "./ResearchInvestorSummary";
import type { TwResearchCollectStepModel } from "./TwResearchCollectStep";
import { PAGE_SIZE, describeResearchFailure, formatTwStockLabel } from "./twResearchFormat";

type TwResearchChipEvidenceTileModel = Pick<
  TwResearchCollectStepModel,
  | "t"
  | "chipEvidenceSearch"
  | "setChipEvidenceSearch"
  | "chipEvidenceOffset"
  | "setChipEvidenceOffset"
  | "setChipEvidenceQuery"
  | "pinnedFirstPassSnapshotId"
  | "chipEvidenceQueryResult"
  | "chipEvidenceRangeText"
>;

export function TwResearchChipEvidenceTile({
  model,
}: {
  model: TwResearchChipEvidenceTileModel;
}) {
  const {
    t,
    chipEvidenceSearch,
    setChipEvidenceSearch,
    chipEvidenceOffset,
    setChipEvidenceOffset,
    setChipEvidenceQuery,
    pinnedFirstPassSnapshotId,
    chipEvidenceQueryResult,
    chipEvidenceRangeText,
  } = model;
  return (
    <Tile data-testid="tw-research-chip-evidence">
      <h3 className="cds--productive-heading-02">{t("research.tw.chipEvidenceTitle")}</h3>
      <p className="cds--helper-text-01">{t("research.tw.chipEvidenceDescription")}</p>
      <Stack gap={3} orientation="horizontal">
        <TextInput
          id="tw-research-chip-search"
          labelText={t("research.tw.chipEvidenceSearch")}
          value={chipEvidenceSearch}
          onChange={(event) => setChipEvidenceSearch(event.target.value)}
        />
        <Button
          kind="ghost"
          size="sm"
          disabled={!pinnedFirstPassSnapshotId}
          onClick={() => {
            setChipEvidenceOffset(0);
            setChipEvidenceQuery(chipEvidenceSearch.trim());
          }}
        >
          {t("research.tw.chipEvidenceSearchApply")}
        </Button>
        <Button
          kind="ghost"
          size="sm"
          disabled={!pinnedFirstPassSnapshotId || chipEvidenceOffset <= 0}
          onClick={() =>
            setChipEvidenceOffset((current) => Math.max(0, current - PAGE_SIZE))
          }
        >
          {t("research.tw.evidencePrev")}
        </Button>
        <Button
          kind="ghost"
          size="sm"
          disabled={
            !pinnedFirstPassSnapshotId ||
            !chipEvidenceQueryResult.data ||
            chipEvidenceOffset + PAGE_SIZE >=
              Number(chipEvidenceQueryResult.data.total ?? 0)
          }
          onClick={() => setChipEvidenceOffset((current) => current + PAGE_SIZE)}
        >
          {t("research.tw.evidenceNext")}
        </Button>
      </Stack>
      {!pinnedFirstPassSnapshotId ? (
        <p className="cds--helper-text-01">{t("research.tw.chipEvidenceNeedSnapshot")}</p>
      ) : null}
      {chipEvidenceQueryResult.isLoading ? (
        <InlineLoading description={t("research.tw.chipEvidenceLoading")} status="active" />
      ) : null}
      {chipEvidenceQueryResult.isError && !chipEvidenceQueryResult.data ? (
        <RequestStateNotice
          kind={errorToNoticeKind(chipEvidenceQueryResult.error)}
          scopeLabel={t("research.tw.chipEvidenceTitle")}
          status={toApiError(chipEvidenceQueryResult.error).status}
          detail={describeResearchFailure(chipEvidenceQueryResult.error)}
          onRetry={() => {
            void chipEvidenceQueryResult.refetch();
          }}
        />
      ) : null}
      {chipEvidenceQueryResult.isError && chipEvidenceQueryResult.data ? (
        <p className="cds--helper-text-01" data-testid="tw-research-chip-evidence-stale-banner">
          {t("research.tw.chipEvidenceStaleBanner", {
            capturedAt: String(
              (chipEvidenceQueryResult.data.rows?.[0] as { institutional?: { capturedAt?: string } } | undefined)
                ?.institutional?.capturedAt ?? "—",
            ),
          })}
        </p>
      ) : null}
      {chipEvidenceQueryResult.data ? (
        <p className="cds--helper-text-01" data-testid="tw-research-chip-evidence-meta">
          {chipEvidenceRangeText}
        </p>
      ) : null}
      {chipEvidenceQueryResult.data ? (
        <AdvancedDetailsDisclosure>
          <p
            className="cds--helper-text-01"
            data-testid="tw-research-chip-evidence-meta-advanced"
          >
            {t("research.tw.chipEvidenceMetaAdvanced", {
              limit: PAGE_SIZE,
              snapshot: pinnedFirstPassSnapshotId ?? "—",
            })}
          </p>
        </AdvancedDetailsDisclosure>
      ) : null}
      <Stack gap={4}>
        {(chipEvidenceQueryResult.data?.rows ?? []).map((row) => {
          const stockId = String(row.stockId ?? "");
          return (
            <div key={stockId || JSON.stringify(row)} data-testid={`tw-research-chip-row-${stockId}`}>
              <p className="cds--productive-heading-01">
                {formatTwStockLabel(
                  stockId,
                  row.stockName as string | undefined,
                  row.nameStatus as string | undefined,
                  t("research.tw.nameUnavailable"),
                )}
              </p>
              <ChipEvidenceCard
                row={row as ChipEvidenceRow}
                staleCacheBanner={
                  chipEvidenceQueryResult.isError && chipEvidenceQueryResult.data
                    ? {
                        capturedAt:
                          (row.institutional as { capturedAt?: string } | undefined)
                            ?.capturedAt ?? null,
                      }
                    : null
                }
              />
            </div>
          );
        })}
      </Stack>
    </Tile>
  );
}
