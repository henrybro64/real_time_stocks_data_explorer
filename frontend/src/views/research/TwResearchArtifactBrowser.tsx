"use client";

import {
  Button,
  InlineLoading,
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
  TextArea,
  TextInput,
} from "@carbon/react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { AppLanguage, TranslationKey } from "../../app/i18n";
import {
  downloadTwResearchFirstPassArtifact,
  fetchTwResearchFirstPassArtifact,
  fetchTwResearchFirstPassSymbols,
  type FirstPassArtifactSource,
} from "../../services/api/twResearch";
import { formatTaipeiDateTime } from "./researchStatusCopy";
import { HORIZONTAL_SCROLL_STYLE } from "./TwResearchPipelineStages";
import { describeResearchFailure, formatTwStockLabel } from "./twResearchFormat";
import { artifactLabel, parseApiTimestamp } from "./twResearchPipeline";

type Translate = (key: TranslationKey, params?: Record<string, string | number>) => string;

export const ARTIFACT_PAGE_SIZE = 20;

const STATUS_LABEL_KEYS: Record<string, TranslationKey> = {
  ok: "research.tw.evidenceStatusOk",
  partial: "research.tw.evidenceStatusPartial",
  failed: "research.tw.evidenceStatusFailed",
  deferred: "research.tw.evidenceStatusDeferred",
};

type SymbolRow = {
  stockId: string;
  stockName: string | null;
  nameStatus: string | null;
  status: string | null;
  updatedAt: string | null;
};

function toSymbolRows(records: unknown): SymbolRow[] {
  if (!Array.isArray(records)) return [];
  return records
    .filter((row): row is Record<string, unknown> => Boolean(row) && typeof row === "object")
    .map((row) => ({
      stockId: String(row.stockId ?? ""),
      stockName: typeof row.stockName === "string" ? row.stockName : null,
      nameStatus: typeof row.nameStatus === "string" ? row.nameStatus : null,
      status: typeof row.status === "string" ? row.status : null,
      updatedAt: typeof row.updatedAt === "string" ? row.updatedAt : null,
    }))
    .filter((row) => row.stockId);
}

function shortStockCode(stockId: string): string {
  return stockId.includes(":") ? stockId.split(":").slice(1).join(":") : stockId;
}

function fallbackFilename(source: FirstPassArtifactSource, stockId: string): string {
  const artifactId = source.kind === "snapshot" ? source.snapshotId : source.jobId;
  return `TW-${shortStockCode(stockId)}-first-pass-${artifactId}.json`;
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

function ArtifactViewer({
  source,
  stockId,
  stockLabel,
  t,
  locale,
  onDownload,
  downloading,
  onClose,
}: {
  source: FirstPassArtifactSource;
  stockId: string;
  stockLabel: string;
  t: Translate;
  locale: string;
  onDownload: () => void;
  downloading: boolean;
  onClose: () => void;
}) {
  const sourceId = source.kind === "snapshot" ? source.snapshotId : source.jobId;
  const artifactQuery = useQuery({
    queryKey: ["tw-research-first-pass-artifact", source.kind, sourceId, stockId],
    queryFn: () => fetchTwResearchFirstPassArtifact(source, stockId),
    retry: false,
    staleTime: source.kind === "snapshot" ? Infinity : 0,
  });
  const artifact = artifactQuery.data;
  const label = artifactLabel(artifact);
  const sha = typeof artifact?.contentSha256 === "string" ? artifact.contentSha256 : null;
  return (
    <section
      data-testid="tw-research-artifact-viewer"
      aria-label={t("research.tw.pipeline.artifacts.viewerTitle", { stock: stockLabel })}
      style={{ marginTop: 12 }}
    >
      <h5 className="cds--productive-heading-01">
        {t("research.tw.pipeline.artifacts.viewerTitle", { stock: stockLabel })}
      </h5>
      {artifactQuery.isLoading ? (
        <InlineLoading description={t("research.tw.pipeline.artifacts.viewerLoading")} status="active" />
      ) : null}
      {artifactQuery.isError ? (
        <p className="cds--helper-text-01" data-testid="tw-research-artifact-viewer-error">
          {t("research.tw.pipeline.artifacts.viewerUnavailable")}{" "}
          {t("research.tw.pipeline.errorDetail", {
            detail: describeResearchFailure(artifactQuery.error),
          })}
        </p>
      ) : null}
      {artifact ? (
        <Stack gap={2}>
          <p
            className="cds--body-compact-01"
            data-testid="tw-research-artifact-label"
            data-kind={label.kind}
          >
            {t(label.labelKey)}
          </p>
          {label.kind === "live" ? (
            <p className="cds--helper-text-01" data-testid="tw-research-artifact-updated">
              {label.updatedAt
                ? t("research.tw.pipeline.artifacts.updatedAt", {
                    time: formatTaipeiDateTime(label.updatedAt, locale),
                  })
                : t("research.tw.pipeline.artifacts.updatedAtUnknown")}
            </p>
          ) : null}
          <p
            className="cds--helper-text-01"
            data-testid="tw-research-artifact-sha"
            style={{ overflowWrap: "anywhere" }}
          >
            {t("research.tw.pipeline.artifacts.sha", { sha: sha ?? "—" })}
          </p>
          <TextArea
            id="tw-research-artifact-json"
            data-testid="tw-research-artifact-json"
            labelText={t("research.tw.pipeline.artifacts.jsonLabel")}
            value={JSON.stringify(artifact, null, 2)}
            readOnly
            rows={16}
          />
        </Stack>
      ) : null}
      <Stack gap={3} orientation="horizontal">
        <Button
          kind="ghost"
          size="sm"
          data-testid="tw-research-artifact-viewer-download"
          disabled={downloading}
          onClick={onDownload}
        >
          {t("research.tw.pipeline.artifacts.download")}
        </Button>
        <Button kind="ghost" size="sm" onClick={onClose}>
          {t("research.tw.pipeline.artifacts.closeViewer")}
        </Button>
      </Stack>
    </section>
  );
}

/** Per-stock JSON artifacts: immutable snapshot when one exists, otherwise live rows. */
export function TwResearchArtifactBrowser({
  jobId,
  source,
  t,
  language,
}: {
  jobId: string;
  source: FirstPassArtifactSource;
  t: Translate;
  language: AppLanguage;
}) {
  const locale = language === "en" ? "en-US" : "zh-TW";
  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [selectedStockId, setSelectedStockId] = useState<string | null>(null);
  const [downloadingStockId, setDownloadingStockId] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const symbolsQuery = useQuery({
    queryKey: ["tw-research-first-pass-artifact-symbols", jobId, query, status, offset],
    queryFn: () =>
      fetchTwResearchFirstPassSymbols(jobId, {
        q: query || undefined,
        status: status || undefined,
        offset,
        limit: ARTIFACT_PAGE_SIZE,
      }),
    retry: false,
    staleTime: 15_000,
  });
  const rows = toSymbolRows(symbolsQuery.data?.records);
  const total = typeof symbolsQuery.data?.total === "number" ? symbolsQuery.data.total : rows.length;
  const labelFor = (row: SymbolRow) =>
    formatTwStockLabel(row.stockId, row.stockName, row.nameStatus, t("research.tw.nameUnavailable"));
  const selectedRow = rows.find((row) => row.stockId === selectedStockId) ?? null;

  const download = async (stockId: string) => {
    setDownloadError(null);
    setDownloadingStockId(stockId);
    try {
      const file = await downloadTwResearchFirstPassArtifact(source, stockId);
      saveBlob(file.blob, file.filename ?? fallbackFilename(source, stockId));
    } catch (error) {
      setDownloadError(
        t("research.tw.pipeline.artifacts.downloadFailed", {
          detail: describeResearchFailure(error),
        }),
      );
    } finally {
      setDownloadingStockId(null);
    }
  };

  const applyFilter = () => {
    setOffset(0);
    setQuery(searchText.trim());
  };

  return (
    <section data-testid="tw-research-artifacts" aria-label={t("research.tw.pipeline.artifacts.title")}>
      <h4 className="cds--productive-heading-02">{t("research.tw.pipeline.artifacts.title")}</h4>
      <p
        className="cds--body-compact-01"
        data-testid="tw-research-artifacts-source"
        data-kind={source.kind}
      >
        {source.kind === "snapshot"
          ? t("research.tw.pipeline.artifacts.sourceSnapshot", { snapshotId: source.snapshotId })
          : t("research.tw.pipeline.artifacts.labelLive")}
      </p>
      <p className="cds--helper-text-01">
        {source.kind === "snapshot"
          ? t("research.tw.pipeline.artifacts.snapshotHint")
          : t("research.tw.pipeline.artifacts.liveHint")}
      </p>
      <Stack gap={3} orientation="horizontal">
        <TextInput
          id="tw-research-artifact-search"
          data-testid="tw-research-artifact-search"
          labelText={t("research.tw.pipeline.artifacts.search")}
          value={searchText}
          onChange={(event) => setSearchText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") applyFilter();
          }}
        />
        <Select
          id="tw-research-artifact-status"
          data-testid="tw-research-artifact-status"
          labelText={t("research.tw.pipeline.artifacts.statusFilter")}
          value={status}
          onChange={(event) => {
            setOffset(0);
            setStatus(event.target.value);
          }}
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
          data-testid="tw-research-artifact-search-apply"
          onClick={applyFilter}
        >
          {t("research.tw.pipeline.artifacts.applyFilter")}
        </Button>
      </Stack>
      {symbolsQuery.isLoading ? (
        <InlineLoading description={t("research.tw.pipeline.artifacts.loading")} status="active" />
      ) : null}
      {symbolsQuery.isError ? (
        <div>
          <p className="cds--helper-text-01" data-testid="tw-research-artifacts-unavailable">
            {t("research.tw.pipeline.artifacts.unavailable")}{" "}
            {t("research.tw.pipeline.errorDetail", {
              detail: describeResearchFailure(symbolsQuery.error),
            })}
          </p>
          <Button kind="ghost" size="sm" onClick={() => void symbolsQuery.refetch()}>
            {t("research.tw.pipeline.artifacts.reload")}
          </Button>
        </div>
      ) : null}
      {symbolsQuery.isSuccess && rows.length === 0 ? (
        <p className="cds--helper-text-01" data-testid="tw-research-artifacts-empty">
          {t("research.tw.pipeline.artifacts.empty")}
        </p>
      ) : null}
      {downloadError ? (
        <p className="cds--helper-text-01" role="status" data-testid="tw-research-artifact-download-error">
          {downloadError}
        </p>
      ) : null}
      {rows.length > 0 ? (
        <>
          <div style={HORIZONTAL_SCROLL_STYLE}>
            <TableContainer style={{ minWidth: 560 }}>
              <Table size="sm" useZebraStyles>
                <TableHead>
                  <TableRow>
                    <TableHeader>{t("research.tw.pipeline.artifacts.colStock")}</TableHeader>
                    <TableHeader>{t("research.tw.pipeline.artifacts.colStatus")}</TableHeader>
                    <TableHeader>{t("research.tw.pipeline.artifacts.colUpdated")}</TableHeader>
                    <TableHeader>{t("research.tw.pipeline.artifacts.colActions")}</TableHeader>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {rows.map((row) => {
                    const updatedAt = parseApiTimestamp(row.updatedAt);
                    const statusKey = row.status ? STATUS_LABEL_KEYS[row.status] : undefined;
                    return (
                      <TableRow key={row.stockId} data-testid={`tw-research-artifact-row-${row.stockId}`}>
                        <TableCell>{labelFor(row)}</TableCell>
                        <TableCell>{statusKey ? t(statusKey) : (row.status ?? "—")}</TableCell>
                        <TableCell>{updatedAt ? formatTaipeiDateTime(updatedAt, locale) : "—"}</TableCell>
                        <TableCell>
                          <Button
                            kind="ghost"
                            size="sm"
                            data-testid={`tw-research-artifact-view-${row.stockId}`}
                            onClick={() => setSelectedStockId(row.stockId)}
                          >
                            {t("research.tw.pipeline.artifacts.view")}
                          </Button>
                          <Button
                            kind="ghost"
                            size="sm"
                            data-testid={`tw-research-artifact-download-${row.stockId}`}
                            disabled={downloadingStockId === row.stockId}
                            onClick={() => void download(row.stockId)}
                          >
                            {t("research.tw.pipeline.artifacts.download")}
                          </Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
          </div>
          <Stack gap={3} orientation="horizontal">
            <p className="cds--helper-text-01" data-testid="tw-research-artifacts-range">
              {t("research.tw.pipeline.artifacts.range", {
                from: offset + 1,
                to: offset + rows.length,
                total,
              })}
            </p>
            <Button
              kind="ghost"
              size="sm"
              disabled={offset <= 0}
              onClick={() => setOffset((current) => Math.max(0, current - ARTIFACT_PAGE_SIZE))}
            >
              {t("research.tw.pipeline.artifacts.prevPage")}
            </Button>
            <Button
              kind="ghost"
              size="sm"
              disabled={offset + ARTIFACT_PAGE_SIZE >= total}
              onClick={() => setOffset((current) => current + ARTIFACT_PAGE_SIZE)}
            >
              {t("research.tw.pipeline.artifacts.nextPage")}
            </Button>
          </Stack>
        </>
      ) : null}
      {selectedStockId ? (
        <ArtifactViewer
          key={selectedStockId}
          source={source}
          stockId={selectedStockId}
          stockLabel={selectedRow ? labelFor(selectedRow) : shortStockCode(selectedStockId)}
          t={t}
          locale={locale}
          downloading={downloadingStockId === selectedStockId}
          onDownload={() => void download(selectedStockId)}
          onClose={() => setSelectedStockId(null)}
        />
      ) : null}
    </section>
  );
}
