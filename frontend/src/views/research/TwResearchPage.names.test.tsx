import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
}));

import { LanguageProvider, useLanguage } from "../../app/i18n";
import {
  ApiError,
  fetchCatalogStocks,
  fetchHistory,
  fetchQuotes,
  fetchThemes,
  type CatalogStocksResponse,
} from "../../services/api/client";
import * as research from "../../services/api/twResearch";
import { TwResearchPage } from "./TwResearchPage";

/** #384: names and industry labels independent of any scan; rendering them starts nothing. */

vi.mock("../../services/api/client", async () => {
  const actual = await vi.importActual<typeof import("../../services/api/client")>(
    "../../services/api/client",
  );
  return {
    ...actual,
    fetchCatalogStocks: vi.fn(),
    fetchThemes: vi.fn(),
    fetchQuotes: vi.fn(),
    fetchHistory: vi.fn(),
  };
});

vi.mock("../../services/api/twResearch", async () => {
  const actual = await vi.importActual<typeof import("../../services/api/twResearch")>(
    "../../services/api/twResearch",
  );
  const missing = (detail: string) => async () => {
    const { ApiError: Err } = await import("../../services/api/client");
    throw new Err("missing", { status: 404, detail, kind: "not_found" });
  };
  return {
    ...actual,
    fetchTwResearchMembership: vi.fn(),
    fetchTwResearchRunCurrent: vi.fn(missing("research_run_not_found")),
    fetchTwResearchLatestCandidateSet: vi.fn(missing("candidate_set_not_found")),
    fetchTwResearchCandidateSet: vi.fn(missing("candidate_set_not_found")),
    fetchTwResearchTechnicalResults: vi.fn(missing("technical_scan_not_found")),
    fetchTwResearchScans: vi.fn(async () => ({ scans: [] })),
    fetchTwResearchScan: vi.fn(missing("scan_not_found")),
    fetchTwResearchScanProgress: vi.fn(),
    fetchTwResearchLatestManifest: vi.fn(),
    fetchTwResearchSnapshotChunk: vi.fn(),
    listTwResearchFirstPassJobs: vi.fn(async () => []),
    fetchTwResearchFirstPassChipEvidence: vi.fn(async () => ({ snapshotId: "", total: 0, rows: [] })),
    fetchTwResearchFirstPassSnapshot: vi.fn(async () => ({ snapshotId: "", stockIds: [] })),
    fetchTwResearchReportEvidenceExampleZhTw: vi.fn(async () => ({ exampleOnly: true })),
    saveTwResearchMembership: vi.fn(),
    previewTwResearchMembership: vi.fn(),
    createTwResearchFirstPassJob: vi.fn(),
    runTwResearchFirstPassBatch: vi.fn(),
    submitTwResearchCandidateSet: vi.fn(),
    createTwResearchTechnicalScanFromCandidateSet: vi.fn(),
    startTwResearchRun: vi.fn(),
    adoptTwResearchFirstPassJob: vi.fn(),
    advanceTwResearchRunGate: vi.fn(),
    postTwResearchReportEvidence: vi.fn(),
  };
});

const MEMBERSHIP = {
  userId: "names",
  version: 2,
  themeKeys: [],
  disabledThemeKeys: ["tw-petrochemical"],
  resolvedStockIds: ["TW:3711", "TW:6239", "TW:3374", "TW:2454"],
  sectorMembership: {
    "tw-packaging-testing": ["TW:3711", "TW:6239", "TW:3374"],
    "tw-petrochemical": ["TW:1301"],
    "my-watch-sector": ["TW:2454"],
  },
  updatedAt: "2026-12-24T08:00:00+00:00",
};

const THEMES = [
  { key: "tw-packaging-testing", label: "封測", labelEn: "Packaging & Testing" },
  { key: "tw-petrochemical", label: "塑化", labelEn: "Plastics & Petrochemicals" },
];

const CATALOG: Record<string, { zh: string; en: string }> = {
  "TW:3711": { zh: "日月光投控", en: "ASE Technology Holding" },
  "TW:6239": { zh: "力成", en: "Powertech Technology" },
  "TW:1301": { zh: "台塑", en: "Formosa Plastics" },
  "TW:2454": { zh: "聯發科", en: "MediaTek" },
};

function catalogAnswer(ids: string[]): CatalogStocksResponse {
  return {
    stocks: ids
      .filter((id) => CATALOG[id])
      .map((id) => ({
        id,
        market: "TW",
        symbol: id.slice(3),
        name: CATALOG[id].zh,
        nameZhTw: CATALOG[id].zh,
        nameEn: CATALOG[id].en,
        exchange: "TWSE",
        currency: "TWD",
        timezone: "Asia/Taipei",
      })),
    missingIds: ids.filter((id) => !CATALOG[id]),
  };
}

function LanguageSwitch() {
  const { setLanguage } = useLanguage();
  return (
    <button type="button" onClick={() => setLanguage("en")}>
      switch-to-en
    </button>
  );
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <LanguageProvider>
        <LanguageSwitch />
        <TwResearchPage initialScanId={null} />
      </LanguageProvider>
    </QueryClientProvider>,
  );
}

function member(stockId: string) {
  return screen.findByTestId(`tw-research-sector-member-${stockId}`);
}

function sectorOptions() {
  const select = document.getElementById("tw-research-sector-select") as HTMLSelectElement;
  return [...select.options].map((option) => [option.value, option.textContent]);
}

const COLLECTION_OR_ANALYSIS = [
  "createTwResearchFirstPassJob",
  "runTwResearchFirstPassBatch",
  "startTwResearchRun",
  "adoptTwResearchFirstPassJob",
  "advanceTwResearchRunGate",
  "submitTwResearchCandidateSet",
  "createTwResearchTechnicalScanFromCandidateSet",
  "saveTwResearchMembership",
] as const;

beforeEach(() => {
  window.localStorage.setItem("stock-ticker-language", "zh-TW");
  vi.mocked(research.fetchTwResearchMembership).mockResolvedValue(structuredClone(MEMBERSHIP));
  vi.mocked(fetchThemes).mockResolvedValue(THEMES);
  vi.mocked(fetchCatalogStocks).mockImplementation(async (ids) => catalogAnswer(ids));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("TW research names and industry labels (#384)", () => {
  it("resolves member names from the catalog with no scan and starts no collection or analysis", async () => {
    renderPage();

    expect(await member("TW:3711")).toHaveTextContent(/^日月光投控 \(3711\)$/);
    expect(await member("TW:6239")).toHaveTextContent(/^力成 \(6239\)$/);
    expect(await member("TW:3374")).toHaveTextContent(/^名稱不可用 \(3374\)$/);

    // One batched, catalog-only request for every displayed id (all sectors).
    expect(fetchCatalogStocks).toHaveBeenCalledTimes(1);
    expect(fetchCatalogStocks).toHaveBeenCalledWith([
      "TW:1301",
      "TW:2454",
      "TW:3374",
      "TW:3711",
      "TW:6239",
    ]);
    expect(research.fetchTwResearchScan).not.toHaveBeenCalled();
    for (const name of COLLECTION_OR_ANALYSIS) {
      expect(research[name], name).not.toHaveBeenCalled();
    }
    expect(fetchQuotes).not.toHaveBeenCalled();
    expect(fetchHistory).not.toHaveBeenCalled();
  });

  it("labels industries from the theme definitions with a localized disabled suffix and custom marker", async () => {
    renderPage();
    await member("TW:3711");
    await waitFor(() =>
      expect(sectorOptions()).toEqual([
        ["tw-packaging-testing", "封測"],
        ["tw-petrochemical", "塑化（已停用）"],
        ["my-watch-sector", "my-watch-sector（自訂）"],
      ]),
    );
  });

  it("switches stock names and industry labels with the language", async () => {
    const user = userEvent.setup();
    renderPage();
    await member("TW:3711");

    await user.click(screen.getByRole("button", { name: "switch-to-en" }));

    expect(await member("TW:3711")).toHaveTextContent(/^ASE Technology Holding \(3711\)$/);
    expect(await member("TW:3374")).toHaveTextContent(/^Name unavailable \(3374\)$/);
    const select = screen.getByLabelText("Sector", { selector: "select" }) as HTMLSelectElement;
    expect([...select.options].map((option) => option.textContent)).toEqual([
      "Packaging & Testing",
      "Plastics & Petrochemicals (disabled)",
      "my-watch-sector (custom)",
    ]);
    // Language switch re-labels cached data; no new catalog request.
    expect(fetchCatalogStocks).toHaveBeenCalledTimes(1);
  });

  it("disabling a sector updates its label and keeps the stable key", async () => {
    const user = userEvent.setup();
    renderPage();
    await member("TW:3711");

    await user.click(screen.getByRole("button", { name: "停用產業" }));

    await waitFor(() => expect(sectorOptions()[0]).toEqual(["tw-packaging-testing", "封測（已停用）"]));
    expect(research.saveTwResearchMembership).not.toHaveBeenCalled();
  });

  it("shows a loading label, not 「名稱不可用」, while the catalog request is in flight", async () => {
    vi.mocked(fetchCatalogStocks).mockReturnValue(new Promise(() => {}));
    renderPage();

    expect(await member("TW:3711")).toHaveTextContent(/^名稱載入中… \(3711\)$/);
    expect(screen.queryByTestId("tw-research-stock-names-error-step1")).toBeNull();
  });

  it("distinguishes a catalog outage from a missing name and recovers on retry", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchCatalogStocks).mockRejectedValueOnce(
      new ApiError("down", { status: 503, detail: "catalog_unavailable", kind: "server" }),
    );
    renderPage();

    expect(await member("TW:3711")).toHaveTextContent(/^名稱暫時無法載入 \(3711\)$/);
    const notice = await screen.findByTestId("tw-research-stock-names-error-step1");
    expect(notice).toHaveTextContent("暫時無法從股票清單載入名稱");

    await user.click(within(notice).getByRole("button", { name: "重試" }));

    expect(await member("TW:3711")).toHaveTextContent(/^日月光投控 \(3711\)$/);
    expect(await member("TW:3374")).toHaveTextContent(/^名稱不可用 \(3374\)$/);
    expect(screen.queryByTestId("tw-research-stock-names-error-step1")).toBeNull();
  });

  it("shows plain keys with a notice when theme definitions are unavailable", async () => {
    vi.mocked(fetchThemes).mockRejectedValue(
      new ApiError("down", { status: 503, detail: "themes_unavailable", kind: "server" }),
    );
    renderPage();

    expect(await screen.findByTestId("tw-research-sector-labels-error", {}, { timeout: 5000 })).toHaveTextContent(
      "暫時無法載入產業名稱",
    );
    expect(sectorOptions()).toEqual([
      ["tw-packaging-testing", "tw-packaging-testing"],
      ["tw-petrochemical", "tw-petrochemical（已停用）"],
      ["my-watch-sector", "my-watch-sector"],
    ]);
  });
});
