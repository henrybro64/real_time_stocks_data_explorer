import { describe, expect, it } from "vitest";

import { ApiError } from "../../services/api/client";
import type { TwResearchRun } from "../../services/api/twResearch";
import {
  filterPickRows,
  industryKeysFromRows,
  isCandidateVersionConflict,
  parsePickSymbolRows,
  pickChipRows,
  pickChecklistJobId,
  pickReadOnly,
  pickStartDisabledReason,
  pickStartErrorMessage,
  pickStatusCopyKey,
  pickSubmittedSet,
  pickSymbolsTruncated,
  sameStockIdSet,
  seedPickSelection,
  shouldSkipCandidateSave,
  togglePickSelection,
  type PickSymbolRow,
} from "./pickStepModel";

const rows: PickSymbolRow[] = [
  {
    stockId: "TW:2330",
    displayLabel: "台積電 (2330)",
    code: "2330",
    sectorThemeKeys: ["tw-semiconductor"],
    status: "ok",
  },
  {
    stockId: "TW:2303",
    displayLabel: "聯華電子 (2303)",
    code: "2303",
    sectorThemeKeys: ["tw-semiconductor"],
    status: "partial",
  },
  {
    stockId: "TW:2454",
    displayLabel: "聯發科技 (2454)",
    code: "2454",
    sectorThemeKeys: ["tw-ic-design"],
    status: "ok",
  },
];

function run(partial: Partial<TwResearchRun>): TwResearchRun {
  return {
    researchRunId: "rr_1",
    userId: "u1",
    phase: "awaiting_analyst_candidate_selection",
    status: "gated",
    ...partial,
  };
}

describe("pickStepModel", () => {
  it("parses checklist rows without keeping the raw evidence payload", () => {
    const parsed = parsePickSymbolRows({
      total: 3,
      records: [
        {
          stockId: "TW:2330",
          displayLabel: "台積電 (2330)",
          status: "ok",
          sectorThemeKeys: ["tw-semiconductor"],
          evidence: { stockName: "台積電", secret: "nope" },
        },
      ],
    });
    expect(parsed.total).toBe(3);
    expect(parsed.rows).toEqual([
      {
        stockId: "TW:2330",
        displayLabel: "台積電 (2330)",
        code: "2330",
        sectorThemeKeys: ["tw-semiconductor"],
        status: "ok",
      },
    ]);
    expect(JSON.stringify(parsed.rows)).not.toMatch(/evidence|secret/);
  });

  it("filters by name, code, and industry", () => {
    expect(filterPickRows(rows, "台積", "").map((row) => row.stockId)).toEqual(["TW:2330"]);
    expect(filterPickRows(rows, "2303", "").map((row) => row.stockId)).toEqual(["TW:2303"]);
    expect(filterPickRows(rows, "", "tw-ic-design").map((row) => row.stockId)).toEqual(["TW:2454"]);
    expect(industryKeysFromRows(rows)).toEqual(["tw-ic-design", "tw-semiconductor"]);
  });

  it("builds removable chips and counts N from the selection", () => {
    const selected = togglePickSelection(["TW:2330"], "2303", true);
    expect(selected).toEqual(["TW:2330", "TW:2303"]);
    expect(pickChipRows(selected, rows).map((row) => row.displayLabel)).toEqual([
      "台積電 (2330)",
      "聯華電子 (2303)",
    ]);
    expect(togglePickSelection(selected, "TW:2330", false)).toEqual(["TW:2303"]);
  });

  it("disables start when N is 0 or a snapshot reason is set", () => {
    expect(pickStartDisabledReason({ selectedCount: 0, snapshotReason: null })).toBe(
      "research.tw.approveReason.needStock",
    );
    expect(
      pickStartDisabledReason({
        selectedCount: 2,
        snapshotReason: "research.tw.approveReason.firstPassIncomplete",
      }),
    ).toBe("research.tw.approveReason.firstPassIncomplete");
    expect(pickStartDisabledReason({ selectedCount: 2, snapshotReason: null })).toBeNull();
  });

  it("treats phase 2, results, and an approved gate with a scan as read-only", () => {
    expect(pickReadOnly(run({ phase: "awaiting_analyst_candidate_selection" }))).toBe(false);
    expect(
      pickReadOnly(
        run({
          gates: { candidateSelection: "approved" },
        }),
      ),
    ).toBe(false);
    expect(
      pickReadOnly(
        run({
          phase: "awaiting_analyst_candidate_selection",
          gates: { candidateSelection: "approved" },
          technicalScanId: "scan_1",
        }),
      ),
    ).toBe(true);
    expect(pickReadOnly(run({ phase: "phase2_technical", status: "running" }))).toBe(true);
    expect(pickReadOnly(run({ phase: "complete_evidence_ready", status: "evidence_ready" }))).toBe(
      true,
    );
  });

  it("skips save when the selection matches the latest approved set for the same snapshot", () => {
    const latest = {
      stockIds: ["TW:2303", "TW:2330"],
      firstPassSnapshotId: "snap_a",
      version: 4,
    };
    expect(
      shouldSkipCandidateSave({
        selectedIds: ["2330", "TW:2303"],
        latest,
        snapshotId: "snap_a",
        candidateApproved: true,
      }),
    ).toBe(true);
    expect(
      shouldSkipCandidateSave({
        selectedIds: ["TW:2330"],
        latest,
        snapshotId: "snap_a",
        candidateApproved: true,
      }),
    ).toBe(false);
    expect(
      shouldSkipCandidateSave({
        selectedIds: ["TW:2303", "TW:2330"],
        latest,
        snapshotId: "snap_b",
        candidateApproved: true,
      }),
    ).toBe(false);
    expect(
      shouldSkipCandidateSave({
        selectedIds: ["TW:2303", "TW:2330"],
        latest,
        snapshotId: "snap_a",
        candidateApproved: false,
      }),
    ).toBe(false);
  });

  it("uses the run-owned job even when another job is selected", () => {
    expect(
      pickChecklistJobId({
        runOwnedJobId: "fpj_run",
        hasResearchRun: true,
        selectedJobId: "fpj_hist",
      }),
    ).toBe("fpj_run");
    expect(
      pickChecklistJobId({
        runOwnedJobId: null,
        hasResearchRun: false,
        selectedJobId: "fpj_legacy",
      }),
    ).toBe("fpj_legacy");
  });

  it("flags truncation and maps known data-status codes", () => {
    expect(pickSymbolsTruncated(73, 73)).toBe(false);
    expect(pickSymbolsTruncated(80, 73)).toBe(true);
    expect(pickStatusCopyKey("ok")).toBe("research.tw.evidenceStatusOk");
    expect(pickStatusCopyKey("partial")).toBe("research.tw.evidenceStatusPartial");
    expect(pickStatusCopyKey("weird")).toBeNull();
  });

  it("labels only version-mismatch 409s as version conflicts", () => {
    expect(isCandidateVersionConflict({ detail: "version_mismatch" }, 409)).toBe(true);
    expect(
      isCandidateVersionConflict(
        { detail: { error: "candidate_set_first_pass_snapshot_mismatch" } },
        409,
      ),
    ).toBe(false);
    expect(isCandidateVersionConflict({ detail: "version_mismatch" }, 400)).toBe(false);
  });

  it("seeds an empty selection from the latest set for the same snapshot", () => {
    expect(
      seedPickSelection({
        current: [],
        latest: { stockIds: ["TW:2330"], firstPassSnapshotId: "snap_a" },
        snapshotId: "snap_a",
      }),
    ).toEqual(["TW:2330"]);
    expect(
      seedPickSelection({
        current: ["TW:2303"],
        latest: { stockIds: ["TW:2330"], firstPassSnapshotId: "snap_a" },
        snapshotId: "snap_a",
      }),
    ).toEqual(["TW:2303"]);
    expect(sameStockIdSet(["2330", "TW:2303"], ["TW:2303", "TW:2330"])).toBe(true);
    expect(industryKeysFromRows(rows)).toEqual(["tw-ic-design", "tw-semiconductor"]);
  });

  it("does not seed when either snapshot id is missing or the ids differ", () => {
    expect(
      seedPickSelection({
        current: [],
        latest: { stockIds: ["TW:2330"], firstPassSnapshotId: "snap_a" },
        snapshotId: null,
      }),
    ).toEqual([]);
    expect(
      seedPickSelection({
        current: [],
        latest: { stockIds: ["TW:2330"] },
        snapshotId: "snap_a",
      }),
    ).toEqual([]);
    expect(
      seedPickSelection({
        current: [],
        latest: { stockIds: ["TW:2330"], firstPassSnapshotId: "snap_b" },
        snapshotId: "snap_a",
      }),
    ).toEqual([]);
  });

  it("prefers the candidate set the run used over the latest set", () => {
    const latest = { stockIds: ["TW:2330"], version: 9 };
    const runSet = { stockIds: ["TW:2303"], version: 2 };
    expect(
      pickSubmittedSet({
        runSetRef: { id: "cs_run", version: 2 },
        runCandidateSet: runSet,
        latest,
      }),
    ).toEqual(runSet);
    expect(
      pickSubmittedSet({
        runSetRef: null,
        runCandidateSet: runSet,
        latest,
      }),
    ).toEqual(latest);
    expect(
      pickSubmittedSet({
        runSetRef: { id: "cs_run", version: 2 },
        runCandidateSet: null,
        latest,
      }),
    ).toEqual(latest);
  });

  it("maps a research-run version mismatch start error to the plain reason", () => {
    const translate = (key: string) =>
      key === "research.tw.pick.startVersionMismatch"
        ? "核准版本不同"
        : "技術分析尚未開始";
    expect(
      pickStartErrorMessage(
        new ApiError("conflict", {
          status: 409,
          detail: JSON.stringify({
            error: "candidate_set_version_mismatch_with_research_run",
          }),
          kind: "validation",
          body: {
            detail: { error: "candidate_set_version_mismatch_with_research_run" },
          },
        }),
        "zh-TW",
        translate,
      ),
    ).toBe("核准版本不同");
  });
});
