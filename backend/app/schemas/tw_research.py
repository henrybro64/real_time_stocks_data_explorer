"""Versioned Taiwan research request/response schemas (#310–#312)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class FieldProvenance(BaseModel):
    field: str
    source: str
    source_as_of: str | None = None
    captured_at: str | None = None
    stale: bool = False
    missing: bool = False
    validation: str | None = None
    error: str | None = None
    freshness_class: Literal[
        "quote_or_eod_day",
        "monthly_closed_month",
        "tdcc_weekly",
        "earnings_quarterly",
        "computed",
        "config",
    ]
    # #335 contract audit extensions (optional so older rows remain valid).
    status: (
        Literal["implemented", "partial", "unavailable", "not_implemented", "deferred"] | None
    ) = None
    unit: str | None = None
    required: bool = False
    sector_applicability: str | None = None
    implementation_notes: str | None = None


class ResearchContractResponse(BaseModel):
    contractVersion: str
    schemaVersion: str
    calculationVersion: str
    universePresetVersion: str
    priceBasis: str
    firstPassVersion: str | None = None
    relativePriceBasisVersion: str | None = None
    industryAgnostic: bool = True
    starterPresetIsOptional: bool = True
    noHardUniverseCap: bool = True
    fieldMap: list[FieldProvenance]
    feasibilityMatrix: list[dict[str, Any]] = Field(default_factory=list)
    notes: list[str]


class UniverseSelectorRequest(BaseModel):
    mode: Literal["starter_preset", "theme_keys", "stock_ids"] = "starter_preset"
    themeKeys: list[str] = Field(default_factory=list)
    stockIds: list[str] = Field(default_factory=list)


class RejectedStockResponse(BaseModel):
    stockId: str
    reason: str


class ResolvedUniverseResponse(BaseModel):
    universeVersion: str
    mode: str
    stockIds: list[str]
    uniqueCount: int
    rejected: list[RejectedStockResponse]
    themeKeysApplied: list[str]
    notes: list[str]


class CreateScanRequest(BaseModel):
    universe: UniverseSelectorRequest = Field(default_factory=UniverseSelectorRequest)
    targetCount: Literal[10, 20] = 10
    tradingDay: str | None = None
    # Omitted → sized from the universe (41 fetches per cold symbol, #413).
    maxUpstreamMonthFetches: int | None = Field(default=None, ge=0, le=200)
    maxEnrichmentsPerRun: int = Field(default=20, ge=0, le=200)


class RunBatchRequest(BaseModel):
    scanId: str
    batchSize: int = Field(default=10, ge=1, le=10)
    timeoutSeconds: int = Field(default=120, ge=1, le=600)


class RunEnrichmentBatchRequest(BaseModel):
    scanId: str
    batchSize: int = Field(default=10, ge=1, le=10)


class ResumeBudgetWindowRequest(BaseModel):
    """Open another bounded history-fetch window for unresolved symbols (#329)."""

    scanId: str
    additionalMonthFetches: int = Field(default=40, ge=1, le=40)


class ScheduleRunRequest(BaseModel):
    """Internal post-market schedule tick (#330). Requires capture token auth."""

    dryRun: bool = False
    maxBatches: int = Field(default=5, ge=1, le=20)
    targetCount: Literal[10, 20] = 10
    tradingDay: str | None = None
    resumeIfExhausted: bool = True


class ScheduleRunResponse(BaseModel):
    outcome: str
    tradingDay: str
    scanId: str | None = None
    status: str | None = None
    qualityStatus: str | None = None
    batchesRun: int = 0
    enrichBatchesRun: int = 0
    resumed: bool = False
    notes: list[str] = Field(default_factory=list)
    dryRun: bool = False


class FirstPassDrainRequest(BaseModel):
    """Internal durable first-pass drain tick (#349). Token auth; disabled by default."""

    dryRun: bool = False
    maxBatches: int = Field(default=1, ge=1, le=8)
    batchSize: int = Field(default=5, ge=1, le=25)
    # Per-batch budget 60s. A tick may run several batches while the job stays
    # under budget 60s < wall 90s (+45s overrun) < curl 150s < deadline 180s < lease 300s.
    timeBudgetSeconds: float = Field(default=60, ge=30, le=120)
    jobId: str | None = None


class FirstPassDrainResponse(BaseModel):
    outcome: str
    userId: str
    researchRunId: str | None = None
    jobId: str | None = None
    technicalScanId: str | None = None
    phase: str | None = None
    status: str | None = None
    scheduleEnabled: bool = False
    batchesRun: int = 0
    symbolsProcessed: int = 0
    waitingForRetry: bool = False
    leaseHeld: bool = False
    alreadyComplete: bool = False
    dryRun: bool = False
    notes: list[str] = Field(default_factory=list)
    # Per-batch observability (#360); bounded to <=25 entries per tick.
    batches: list[dict[str, Any]] = Field(default_factory=list)
    stopsAtAnalystGate: bool = True
    notionWrites: bool = False
    phase2AutoStart: bool = False
    # Read-only preflight payload when dryRun=true (#362). Never includes secrets.
    preflight: dict[str, Any] | None = None


class ResearchRunDrainControlRequest(BaseModel):
    """Operator pause/resume for durable first-pass drain (#349)."""

    enabled: bool
    notes: list[str] = Field(default_factory=list)


class ScanSnapshotResponse(BaseModel):
    scan: dict[str, Any]


class ScanSummaryResponse(BaseModel):
    scanId: str
    tradingDay: str
    universeVersion: str
    status: str
    qualityStatus: str
    targetCount: int
    universeSize: int
    cursor: int
    remainingCount: int
    updatedAt: str
    activeSnapshotId: str | None = None
    workerActivity: Literal["active", "unknown", "idle"]
    selectorMode: str
    themeKeys: list[str] = Field(default_factory=list)
    stockIds: list[str] = Field(default_factory=list)


class ScanListResponse(BaseModel):
    scans: list[ScanSummaryResponse]


class ScanProgressResponse(BaseModel):
    """Counters-only progress. Does not include the symbol ledger (#327)."""

    progress: dict[str, Any]


class ExportManifestResponse(BaseModel):
    manifest: dict[str, Any]


class ExportChunkResponse(BaseModel):
    chunk: dict[str, Any]


class FirstPassBatchRequest(BaseModel):
    """Bounded first-pass evidence collection (#335/#336). No CronJob/deploy."""

    universe: UniverseSelectorRequest = Field(default_factory=UniverseSelectorRequest)
    stockIds: list[str] = Field(default_factory=list)
    batchLimit: int = Field(default=10, ge=1, le=25)
    includeNonofficialMargins: bool = False
    # Default True: persist immutable snapshot (fail closed if DB unavailable).
    persist: bool = True


class FirstPassBatchResponse(BaseModel):
    result: dict[str, Any]


class ResearchMembershipSaveRequest(BaseModel):
    expectedVersion: int = Field(ge=0)
    themeKeys: list[str] | None = None
    disabledThemeKeys: list[str] | None = None
    sectorAdditions: dict[str, list[str]] | None = None
    sectorRemovals: dict[str, list[str]] | None = None
    customSectors: list[dict[str, Any]] | None = None
    extraStockIds: list[str] | None = None
    computeSubsetIds: list[str] | None = None
    resetToStarter: bool = False


class ResearchMembershipPreviewRequest(BaseModel):
    themeKeys: list[str] | None = None
    disabledThemeKeys: list[str] | None = None
    sectorAdditions: dict[str, list[str]] | None = None
    sectorRemovals: dict[str, list[str]] | None = None
    customSectors: list[dict[str, Any]] | None = None
    extraStockIds: list[str] | None = None
    computeSubsetIds: list[str] | None = None


class ResearchMembershipResponse(BaseModel):
    membership: dict[str, Any]


class FirstPassJobCreateRequest(BaseModel):
    stockIds: list[str] = Field(default_factory=list)
    useMembership: bool = True


class FirstPassJobBatchRequest(BaseModel):
    batchSize: int = Field(default=5, ge=1, le=25)
    includeNonofficialMargins: bool = False
    # Same default as drain — sits behind the ~150s frontend proxy.
    timeBudgetSeconds: float = Field(default=60, ge=30, le=120)


class FirstPassJobResponse(BaseModel):
    job: dict[str, Any]


class FirstPassJobProgressResponse(BaseModel):
    progress: dict[str, Any]


class FirstPassJobSymbolsResponse(BaseModel):
    result: dict[str, Any]


class RelativePriceBasisRequest(BaseModel):
    stockId: str
    officialPe: float | None = None


class RelativePriceBasisResponse(BaseModel):
    evidence: dict[str, Any]


class CandidateSetSubmitRequest(BaseModel):
    """Analyst/manual technical compute subset pinned to a first-pass digest (#336)."""

    firstPassSnapshotId: str
    firstPassDigest: str
    stockIds: list[str] = Field(default_factory=list)
    origin: Literal["manual", "analyst"] = "analyst"
    expectedVersion: int = Field(default=0, ge=0)
    selectionReasons: dict[str, Any] = Field(default_factory=dict)
    # Optional bounded daily MACD/KD even when monthly gate fails (#338).
    dailyOverrideIds: list[str] = Field(default_factory=list)
    decisionDate: str | None = None
    notes: list[str] = Field(default_factory=list)


class CandidateSetResponse(BaseModel):
    candidateSet: dict[str, Any]


class CandidateTechnicalScanRequest(BaseModel):
    """Start monthly/daily technical scan from an approved candidate set (#336)."""

    expectedVersion: int | None = Field(default=None, ge=0)
    candidateSetId: str | None = None
    targetCount: Literal[10, 20] = 10
    tradingDay: str | None = None
    maxUpstreamMonthFetches: int | None = Field(default=None, ge=0)
    maxEnrichmentsPerRun: int | None = Field(default=None, ge=0)
    # Bounded analyst override: compute daily despite monthly fail (#338).
    dailyOverrideIds: list[str] = Field(default_factory=list)


class ResearchRunStartRequest(BaseModel):
    """Manual full-research orchestration start (#341). Never auto-publishes."""

    phase: Literal["phase1_first_pass", "phase2_technical"] = "phase1_first_pass"
    tradingDay: str | None = None
    notes: list[str] = Field(default_factory=list)


class ResearchRunAdoptFirstPassRequest(BaseModel):
    """Explicit safe adoption of an eligible standalone first-pass job (#359)."""

    jobId: str = Field(min_length=1, max_length=64)
    confirmUniverseDigest: str = Field(
        min_length=1,
        max_length=128,
        description="Required expected universe digest; rejects on mismatch.",
    )


class ResearchRunResponse(BaseModel):
    researchRun: dict[str, Any]
    # Additive honesty block: distinguishes job created vs execution authorized (#359).
    execution: dict[str, Any] | None = None
    # Phase-2 technical honesty: scan attach ≠ analysis running (#361).
    phase2Execution: dict[str, Any] | None = None
    # Present on Start/Resume responses only (#362): new job vs existing job resumed.
    startOutcome: str | None = None


class TechnicalIndicatorSnapshot(BaseModel):
    """Persisted MACD/KD snapshot fields from a symbol record (#361)."""

    asOf: str | None = None
    dif: float | None = None
    signal: float | None = None
    osc: float | None = None
    k: float | None = None
    d: float | None = None
    barCount: int | None = None
    quality: str | None = None
    passStatus: str | None = None
    executionStatus: str | None = None
    priceBasis: str | None = None
    calculationVersion: str | None = None
    timeframe: str | None = None
    reason: str | None = None
    sourceProvider: str | None = None
    historyCacheLocation: str | None = None
    historyOrigin: str | None = None
    firstBarAsOf: str | None = None
    lastBarAsOf: str | None = None
    calculatedAt: str | None = None
    sourceProviderStatus: str | None = None
    historyRangeStatus: str | None = None
    historyCacheStatus: str | None = None


class TechnicalInsufficientHistory(BaseModel):
    reason: str
    requiredBars: int
    availableBars: int | None = None
    timeframe: str


class TechnicalPassComponent(BaseModel):
    component: str
    value: float | None = None
    threshold: str
    passed: bool | None = None
    missing: bool = False


class TechnicalPassEvaluation(BaseModel):
    passStatus: str | None = None
    quality: str | None = None
    components: list[TechnicalPassComponent] = Field(default_factory=list)


class TechnicalResultCandidate(BaseModel):
    stockId: str
    name: str | None = None
    monthly: TechnicalIndicatorSnapshot | None = None
    daily: TechnicalIndicatorSnapshot | None = None
    overallStageResult: str
    technicalStage: str | None = None
    insufficientHistory: TechnicalInsufficientHistory | None = None
    rejectionReason: str | None = None
    dailyNotRunReason: str | None = None
    monthlyPassEvaluation: TechnicalPassEvaluation | None = None
    dailyPassEvaluation: TechnicalPassEvaluation | None = None


class TechnicalResultsResponse(BaseModel):
    """Stage-4 read model for a user-owned technical scan (#361)."""

    researchRunId: str | None = None
    technicalScanId: str
    scanStatus: str
    tradingDay: str | None = None
    calculationVersion: str | None = None
    priceBasis: str | None = None
    scanUpdatedAt: str | None = None
    universeSize: int = 0
    processedCount: int = 0
    remainingCount: int = 0
    analyzedCount: int = 0
    calculatedCount: int = 0
    verifiedCount: int = 0
    dailySkippedCount: int = 0
    errorCount: int = 0
    pendingCount: int = 0
    deferredCount: int = 0
    unknownCount: int = 0
    insufficientHistoryCount: int = 0
    waitingForHistoryCount: int = 0
    viewingHistorical: bool = False
    isCurrentRunScan: bool = True
    phase2Execution: dict[str, Any] | None = None
    passRule: dict[str, Any] | None = None
    candidates: list[TechnicalResultCandidate] = Field(default_factory=list)
    requiredBars: dict[str, int] = Field(default_factory=dict)


class ReportEvidenceRequest(BaseModel):
    """Build analyst-ready evidence pack for external ChatGPT (#340)."""

    firstPassSnapshotId: str | None = None
    scanId: str | None = None
    tradingDay: str | None = None


class ReportEvidenceResponse(BaseModel):
    evidence: dict[str, Any]


class FirstPassJobListResponse(BaseModel):
    jobs: list[dict[str, Any]]
