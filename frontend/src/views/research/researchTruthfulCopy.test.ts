import { describe, expect, it } from "vitest";

import {
  candidateSaveErrorKey,
  dailyNotRunReasonKey,
  digestForApprove,
  ledgerMonthlyComputedUnverified,
  localizedStatusCode,
  resultMonthlyComputedUnverified,
  researchRunSnapshotId,
  seedSnapshotFromCandidateSet,
  snapshotIdForApprove,
  statusCodeKey,
} from "./researchTruthfulCopy";
import { twResearchMessages } from "./twResearchI18n";

const zh = twResearchMessages("zh-TW");
const t = (key: keyof typeof zh) => zh[key];

describe("candidate save error mapping (#428)", () => {
  it("maps the snapshot mismatch from a FastAPI object detail", () => {
    expect(
      candidateSaveErrorKey({
        detail: { error: "candidate_set_first_pass_snapshot_mismatch" },
      }),
    ).toBe("research.tw.candidateSaveError.snapshotMismatch");
    expect(zh["research.tw.candidateSaveError.snapshotMismatch"]).toBe(
      "候選清單對應的是舊的第一輪資料，請重新整理頁面後再核准。",
    );
  });

  it("maps version_mismatch from the 409 reason field", () => {
    expect(
      candidateSaveErrorKey({
        detail: { reason: "version_mismatch", currentVersion: 2, expectedVersion: 1 },
      }),
    ).toBe("research.tw.candidateSaveError.versionMismatch");
    expect(zh["research.tw.candidateSaveError.versionMismatch"]).toMatch(/重新整理頁面/);
  });

  it("maps the digest mismatch from a string detail", () => {
    expect(candidateSaveErrorKey("first_pass_digest_mismatch")).toBe(
      "research.tw.candidateSaveError.digestMismatch",
    );
    expect(zh["research.tw.candidateSaveError.digestMismatch"]).toMatch(/第一輪資料已更新/);
  });

  it("reads the JSON text the API client stores for an object detail", () => {
    expect(
      candidateSaveErrorKey(JSON.stringify({ error: "candidate_set_first_pass_snapshot_mismatch" })),
    ).toBe("research.tw.candidateSaveError.snapshotMismatch");
  });

  it("falls back to a generic reload message", () => {
    expect(candidateSaveErrorKey({ detail: "something_else" })).toBe(
      "research.tw.candidateSaveError.generic",
    );
  });
});

describe("status and daily-skip copy (#408)", () => {
  it("localizes the raw watchlist and run codes", () => {
    expect(statusCodeKey("gated")).toBe("research.tw.code.gated");
    expect(localizedStatusCode("gated", t)).toBe("等待您的操作");
    expect(localizedStatusCode("pass", t)).toBe("通過");
    expect(localizedStatusCode("fail", t)).toBe("未通過");
    expect(localizedStatusCode("not_run_by_design", t)).toBe("未執行（依設計略過）");
    expect(localizedStatusCode("daily_not_run_by_design", t)).toBe("未執行（依設計略過）");
    expect(localizedStatusCode("queued", t)).toBe("queued");
  });

  it("says monthly data was unverified instead of claiming monthly failed", () => {
    expect(dailyNotRunReasonKey("monthly_coverage_unverified")).toBe(
      "research.tw.technicalResults.dailyNotRunCoverageUnverified",
    );
    expect(zh["research.tw.technicalResults.dailyNotRunCoverageUnverified"]).toBe(
      "月線資料未驗證，日線未執行",
    );
    expect(zh[dailyNotRunReasonKey("monthly_gate_failed")]).toBe("未執行：月線未通過");
  });

  it("marks a computed monthly result as unverified", () => {
    expect(
      ledgerMonthlyComputedUnverified({
        readiness: "source_incomplete",
        monthly: { quality: "ok", passStatus: "pass" },
      }),
    ).toBe(true);
    expect(
      ledgerMonthlyComputedUnverified({
        coverage: { monthly: { ok: false } },
        monthly: { passStatus: "pass" },
      }),
    ).toBe(true);
    expect(
      resultMonthlyComputedUnverified({
        dailyNotRunReason: "monthly_coverage_unverified",
        monthly: { quality: "ok", passStatus: "pass" },
      }),
    ).toBe(true);
    expect(zh["research.tw.monthlyComputedUnverified"]).toBe("已計算但未驗證");
  });
});

describe("approve snapshot source (#428)", () => {
  it("uses the run snapshot when a run exists, and the page snapshot only for legacy flows", () => {
    expect(researchRunSnapshotId({ firstPassSnapshotId: "fp_new" })).toBe("fp_new");
    expect(snapshotIdForApprove("fp_new", "fp_old")).toBe("fp_new");
    expect(snapshotIdForApprove(null, "fp_old")).toBe("fp_old");
  });

  it("takes the digest from the run manifest, not a leftover page digest", () => {
    expect(
      digestForApprove({
        runSnapshotId: "fp_new",
        pageDigest: "old-digest",
        manifestDigest: "new-digest",
      }),
    ).toBe("new-digest");
    expect(
      digestForApprove({
        runSnapshotId: null,
        pageDigest: "legacy-digest",
        manifestDigest: "manifest-digest",
      }),
    ).toBe("legacy-digest");
  });

  it("seeds the candidate-set snapshot only when there is no research run", () => {
    expect(
      seedSnapshotFromCandidateSet({
        firstPassJobId: null,
        runQuerySettled: true,
        hasResearchRun: false,
      }),
    ).toBe(true);
    expect(
      seedSnapshotFromCandidateSet({
        firstPassJobId: null,
        runQuerySettled: true,
        hasResearchRun: true,
      }),
    ).toBe(false);
  });
});
