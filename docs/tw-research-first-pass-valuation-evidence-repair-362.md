# First-Pass TPEx valuation evidence reconciliation (#362)

**Status:** historical repair tooling for independent review. Do **not** apply to
production, enable CronJobs, reopen the research run, advance Phase 2, or close
#362 from this document alone. Both First-Pass CronJobs must remain paused; the
research run stays gated at analyst candidate selection.

## Findings

**No current-code defect reproduced for collection.** TPEx P/B and dividend-yield
parsing was absent in `991674d9` and added in `4b4ff40d`. Current
`_parse_tpex_pe_payload` + cold-quote valuation mapping + enrichment support
`official_pb` / `official_dividend_yield` with enrichment field shapes. Blank
official P/E (e.g. TW:3363) and valid zero yield remain authoritative.

**Deployment-version attribution:** unverified (no production deploy pin was
available for this write-up). Treat the frozen First-Pass gaps as a historical
capture window issue, not a license to change live collection unless a current
defect is reproduced.

Acceptance expectations (fixtures / operator evidence only — **not** application
constants):

| Stock | Source date | P/B | Dividend yield % |
|-------|-------------|----:|-----------------:|
| TW:3081 | 2026-11-18 | 29.01 | 0.24 |
| TW:3363 | 2026-11-18 | 6.28 | 0.00 |
| TW:4979 | 2026-11-18 | 9.79 | 0.66 |
| TW:6274 | 2026-11-17 | 8.41 | 0.95 |

TW:3363 official P/E is genuinely blank in the dated TPEx publication.

Broader ownership / MA / 52-week audits remain **separate** validation work unless
they reveal a concrete defect or are explicitly required by #362 acceptance.

## Repair model

1. **Evidence:** operator-supplied dated captured TPEx peQryDate JSON files.
   CLI verifies SHA-256 and parses with production `_parse_tpex_pe_payload`.
   No live fetch; no typed repair value constants in application code.
2. **Binding:** both the active-snapshot record and the live symbol payload must
   declare explicit **TPEx** board identity (`exchange` / board-valued `market`);
   catalog `market=TW` alone is not enough, and TPEx is never inferred from the
   evidence file. Evidence publication date must equal frozen
   `official_pe.source_as_of`. Evidence P/E must match the frozen P/E, including
   authoritative blank only for supported TPEx blank-cell shapes: current
   `TPEx official daily P/E` + `… (peStatus=missing).`, historical short
   `peStatus=missing` with that TPEx PE source, and the exact frozen production
   TW:3363 pair (`source=key_stats_service`,
   `reason=TPEx official daily P/E did not report a usable P/E value.`).
   Do **not** broadly accept `key_stats_service` or other unavailable reasons —
   refuse `official_pe_symbol_not_in_snapshot`, `official_pe_no_recent_snapshot`,
   malformed/provider failures, and missing/unknown reasons. Wrong board/date/hash,
   missing evidence P/B or yield, or targets already populated **outside** an exact
   prior valuation repair are refused.
3. **Dry-run** writes a bound plan JSON (`planSha256`, snapshot id/digest, per-target
   before/after field objects, dispositions `needs_repair` |
   `exact_prior_repair`, whole-universe unrelated drift, downstream dependents).
4. **`--apply`** requires `--plan`, `--expected-snapshot-id`, and `--i-understand`
   (plus `--acknowledge-supersession` when dependents exist). Refuses on plan hash
   mismatch, live unrelated drift (recomputed; plan.drift is not trusted), skipped
   targets, job ≠ `completed`, or fresh `list_downstream` ≠ `plan.downstream`.
   Downstream is always re-listed at apply time and again inside the repo
   transaction via `expected_downstream`.
5. **Patch surface:** only `official_pb` and `official_dividend_yield` with the
   **exact current enrichment field shape** (`status` / `source` / `source_as_of` /
   `captured_at` / `value`). Preserve P/E, source dates, original capture
   timestamps, symbol status, and unrelated fields. Recompute per-record
   completeness with existing semantics. PE-based coverage summary must stay
   unchanged. The repair is visible on the record via the
   `valuationEvidenceRepairs` audit list (repairId, evidenceSha256, evidenceDate,
   before/after PB+yield, preservedOfficialPe); repaired PB/yield fields themselves
   are not stamped with `repairedFrom` / `repairedAt` / `evidenceSha256` markers.
6. **Atomic apply** reuses `apply_first_pass_institutional_repair` (job lock, active
   snapshot CAS, symbol `updated_at` CAS, in-txn downstream check, replacement
   snapshot + supersession note). Institutional lot drift masking is **not**
   broadened; valuation drift allowlist is separate and limited to PB/yield,
   completeness, and `valuationEvidenceRepairs` for allowlisted stocks.
7. **Repeat-apply:** an exact completed repair (matching evidence hash + after
   field objects in `valuationEvidenceRepairs`) is idempotent — no new snapshot or
   audit entry. That is distinct from an unrelated already-ok target, which is
   refused as `already_populated_without_prior_repair`.
8. **Supersession:** prior snapshot retained; job retargeted; note appended. The
   supported reconcile operation updates the run’s active first-pass pointer only
   through that supersession chain — it does **not** edit research-run references
   in place. Candidate sets still pinned to the old snapshot must be **re-selected**.

## Operator checklist (production apply — separate approval)

1. Restore an **isolated backup** of production PostgreSQL and rehearse dry-run +
   apply there before any production apply.
2. Obtain **separate apply approval** (this PR merge is not approval).
3. Keep CronJobs paused; keep the research run gated.
4. Dry-run on the approved job with operator-captured TPEx JSON + verified SHA-256.
5. Apply only with bound plan + expected snapshot id + acknowledgements.
6. **Post-apply:** reconcile PostgreSQL symbol/snapshot payloads against the
   official dated TPEx publications for the four targets; confirm peers/P/E/status
   /PE coverage unchanged; confirm supersession note and retained prior snapshot.

## Dry-run / apply (operator)

Plan and evidence paths must be **cwd-relative** or under
`tempfile.gettempdir()` (on macOS typically `/var/folders/...`, not `/tmp`).
Prefer the backend pod.

```bash
python -m scripts.reconcile_first_pass_valuation_evidence \
  --job-id '<authoritative-fpj-id>' \
  --plan-out ./fp-valuation-plan.json \
  --evidence './tpex-2026-11-18.json@<SHA256>@2026-11-18' \
  --evidence './tpex-2026-11-17.json@<SHA256>@2026-11-17' \
  --target 'TW:3081@2026-11-18@<SHA256>' \
  --target 'TW:3363@2026-11-18@<SHA256>' \
  --target 'TW:4979@2026-11-18@<SHA256>' \
  --target 'TW:6274@2026-11-17@<SHA256>'

python -m scripts.reconcile_first_pass_valuation_evidence \
  --job-id '<authoritative-fpj-id>' \
  --apply --plan ./fp-valuation-plan.json \
  --expected-snapshot-id '<active-fps-id>' \
  --acknowledge-supersession --i-understand
```

Evidence CLI shape is `PATH@SHA256@YYYY-MM-DD`; target shape is
`STOCK_ID@YYYY-MM-DD@SHA256`.
