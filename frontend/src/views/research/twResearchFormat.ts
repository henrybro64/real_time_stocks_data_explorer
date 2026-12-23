import { toApiError } from "../../services/api/client";

export const PAGE_SIZE = 25;

/** Traditional Chinese name + canonical id; never invent missing names. */
export function formatTwStockLabel(
  stockId: string,
  stockName?: string | null,
  nameStatus?: string | null,
  unavailableLabel = "名稱不可用",
): string {
  const shortId = stockId.includes(":") ? stockId.split(":").slice(1).join(":") : stockId;
  const name = (stockName ?? "").trim();
  if (name && nameStatus !== "unavailable") {
    return `${name} (${shortId})`;
  }
  return `${unavailableLabel} (${shortId})`;
}

export function describeResearchFailure(error: unknown): string {
  const api = toApiError(error);
  const text = api.detail || api.message;
  return api.requestId ? `${text} · request ${api.requestId}` : text;
}
