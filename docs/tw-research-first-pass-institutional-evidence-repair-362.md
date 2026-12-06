# First-Pass institutional evidence reconciliation (#362)

**Status:** historical repair tooling for independent review. Do **not** apply to
production, enable CronJobs, reopen the research run, or start Phase 2 from this
document alone. Both First-Pass CronJobs must remain paused.

## Findings

**No current-code defect reproduced.** Share→lot conversion
(`net_shares_to_lots` / `_institutional_point`) is correct for the seven
confirmed stock-days when fed verified `taiwan_institutional_daily` rows.

**ok-reuse explains persistence, not origin.** Once `institutional_5d.status=ok`,
collector reuse and `_merge_preserved_ok_fields` keep that payload; completed jobs
also short-circuit `_maybe_finalize` when `active_snapshot_id` is set. That explains
why healed store rows do not rewrite frozen First-Pass / snapshot evidence. It does
**not** identify how the wrong lots were first written. Historical repair only.

Confirmed share→lot expectations (helpers / fixtures only — not application hardcodes):

| Symbol | Date | trust lots | total lots |
|--------|------|------------|------------|
| 1303 | 2026-12-03 | 733.9 | 8649.117 |
| 2379 | 2026-12-03 | -61.995 | 336.658 |
| 3189 | 2026-11-17 | 107.402 | -91.338 |
| 3231 | 2026-12-03 | -2468.0 | 791.998 |
| 3529 | 2026-12-03 | 338.851 | 344.853 |
| 5274 | 2026-12-03 | 26.928 | -0.84 |
| 8046 | 2026-11-17 | -2484.012 | -780.065 |

P/B + dividend-yield gaps (TW:3081 / 3363 / 4979 / 6274) are covered by the
**separate** valuation repair path — see
`docs/tw-research-first-pass-valuation-evidence-repair-362.md`. Preserve genuine
blank PE (esp. TW:3363) and valid zero yield.

## Repair model

1. **Dry-run** builds a bound plan JSON: job id, active snapshot id + digest,
   `planSha256` (SHA-256 of canonical plan JSON excluding itself), and per target
   `symbolUpdatedAt`, before lots, store shares, after lots. Lists unrelated
   symbol↔snapshot drift and downstream dependents. Targets whose before lots
   already equal after lots are reported as `unchanged` at apply and are not
   rewritten or audited.
2. **`--apply`** requires `--plan`, `--expected-snapshot-id`, and
   `--i-understand` (plus `--acknowledge-supersession` when dependents exist).
   Refuses on `planSha256` mismatch, any live unrelated drift (recomputed across
   the whole job universe — plan.drift is not trusted), any skipped target, job
   status ≠ `completed`, or a fresh `list_downstream` that differs from
   `plan.downstream` (`downstream_changed`). Downstream is always re-listed at
   apply time (including inside the repo transaction after the job lock).
3. **New snapshot** = active snapshot `records` + allowlisted session/lot patches
   only for targets that actually change lots (finalize-shaped wrapper including
   `budgetStopped` / `releasedUnstarted` / `durationMs` / `leaseLost` and the
   “Not a Notion report list.” note).
4. **Atomic repo apply** locks the job, CAS-updates symbols, inserts the new
   snapshot with a `supersedes` block, retargets the job, appends a note — or
   rolls back. Identical digest → no job touch.
5. **Audit** on `fields.institutional_5d`: `repairedFrom` / `repairedAt`, plus an
   audit entry with before/after, store source/date, `repairId`, and original
   `captured_at`. Report key `newContentDigest` equals the first-pass snapshot
   `contentDigest` (and the first-pass manifest content digest).
6. **After apply:** candidate sets still pinned to the old snapshot are rejected
   with `candidate_set_first_pass_snapshot_mismatch` and must be **re-selected**.
   The research run is **not** reopened. Merging this PR does **not** authorize a
   production repair; CronJobs stay paused; the research run stays gated at
   analyst candidate selection.

## Dry-run / apply (operator)

Plan paths (`--plan` / `--plan-out`) must be **cwd-relative** or under the
**system temp directory** (`tempfile.gettempdir()`). On macOS that is typically
under `/var/folders/...`, **not** `/tmp`. Prefer running the CLI **from the
backend pod** (pod cwd + pod temp) so paths resolve consistently with the
production DB.

```bash
# Recommended: exec into the backend pod, then dry-run (writes bound plan)
python -m scripts.reconcile_first_pass_institutional_evidence \
  --job-id '<authoritative-fpj-id>' \
  --plan-out ./fp-institutional-plan.json \
  --target TW:1303@2026-12-03@TWSE \
  --target TW:2379@2026-12-03@TWSE \
  --target TW:3189@2026-11-17@TWSE \
  --target TW:3231@2026-12-03@TWSE \
  --target TW:3529@2026-12-03@TPEx \
  --target TW:5274@2026-12-03@TPEx \
  --target TW:8046@2026-11-17@TWSE

# Apply only after approval (not part of local stop / this review alone)
python -m scripts.reconcile_first_pass_institutional_evidence \
  --job-id '<authoritative-fpj-id>' \
  --apply --plan ./fp-institutional-plan.json \
  --expected-snapshot-id '<active-snapshot-id>' \
  --acknowledge-supersession \
  --i-understand
```

## Out of scope

- Replaying all 73 stocks, approving candidates, or starting Phase 2.
- Hardcoding valuation repairs for the four P/B/yield omissions
  (TW:3081, 3363, 4979, 6274) — separate valuation repair from dated official
  evidence.
- Disabling successful-field reuse / adding `forceRefetchFields`.
- Enabling CronJobs or unpausing collection.

Refs #362
