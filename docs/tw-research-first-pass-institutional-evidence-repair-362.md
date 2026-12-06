# First-Pass institutional evidence reconciliation (#362)

**Status:** code + dry-run repair path for independent review. Do **not** apply to
production, enable CronJobs, reopen the research run, or start Phase 2 from this
document alone. Both First-Pass CronJobs must remain paused.

Companion: Post-D1 valuation reclaim
(`docs/tw-research-first-pass-post-d1-data-quality-362.md`).

## Root cause (confirmed vs hypothesis)

| Finding | Verdict |
|---------|---------|
| Share→lot conversion (`net_shares_to_lots`) for common equities (1000 shares/lot) | **Correct** for the seven confirmed stock-days when fed verified store shares. |
| Field mapping `investment_trust_net_shares` → `trustNetLots`, `total_net_shares` → `totalNetLots` | **Correct** in `_institutional_point`. |
| Once `institutional_5d.status=ok`, collector reuses the prior value verbatim and `_merge_preserved_ok_fields` re-freezes it across retries / `revalidatePartial` | **Reproduced in code** — explains PE/margin matching current store while institutional sessions disagree. |
| Chip UI / export reads the **immutable** First-Pass snapshot, not live symbol rows after finalize | **Reproduced in code**. |
| Capture-time live merge overwrote store, later scheduler healed `taiwan_institutional_daily`, FP kept stale ok lots | **Plausible mechanism**; not proven without payload-vs-store timestamps. Do **not** assume the parser is broken. |
| Historical P/B + dividend-yield gaps (TW:3081 / 3363 / 4979 / 6274) | **Separate** valuation-path issue. Do **not** hardcode those symbols into institutional repair. Preserve genuine blank PE (esp. TW:3363) and valid zero yield. |

Confirmed share→lot expectations (helpers only; not application hardcodes):

| Symbol | Date | trust lots | total lots |
|--------|------|------------|------------|
| 1303 | 2026-12-03 | 733.9 | 8649.117 |
| 2379 | 2026-12-03 | -61.995 | 336.658 |
| 3189 | 2026-11-17 | 107.402 | -91.338 |
| 3231 | 2026-12-03 | -2468.0 | 791.998 |
| 3529 | 2026-12-03 | 338.851 | 344.853 |
| 5274 | 2026-12-03 | 26.928 | -0.84 |
| 8046 | 2026-11-17 | -2484.012 | -780.065 |

## Narrow code fix

1. **`forceRefetchFields`** on a symbol payload (e.g. `["institutional_5d"]`) bypasses
   ok-reuse for listed fields only and is cleared after one collect (same one-shot
   pattern as `revalidatePartial`). Default successful-field reuse is unchanged.
2. Store-backed **repair library + script** rewrite only the listed lot keys for
   listed stock/date pairs from `taiwan_institutional_daily`, then **supersede**
   the job’s active snapshot (prior snapshot row kept; new content digest).

## Dry-run repair procedure (operator)

Precondition (all required):

- Job `reserve_expires_at` null or expired (no live lease).
- Both First-Pass CronJobs still `suspend=true` (confirm via preflight).
- Independently confirm store rows for the seven dates still match official reports.

```bash
# From backend/ with DATABASE_URL configured (read-only dry-run):
python -m scripts.reconcile_first_pass_institutional_evidence \
  --job-id '<authoritative-fpj-id>' \
  --target TW:1303@2026-12-03@TWSE \
  --target TW:2379@2026-12-03@TWSE \
  --target TW:3189@2026-11-17@TWSE \
  --target TW:3231@2026-12-03@TWSE \
  --target TW:3529@2026-12-03@TPEx \
  --target TW:5274@2026-12-03@TPEx \
  --target TW:8046@2026-11-17@TWSE
```

Review JSON `diffs` (before First-Pass lots vs expected lots from store shares).
Optional: pass `expected_old_lots` via a follow-up typed API/tests when locking
before-state; the library rejects unexpected old values when provided.

Apply (only after approval; **not** part of this PR’s local stop):

```bash
python -m scripts.reconcile_first_pass_institutional_evidence \
  --job-id '<authoritative-fpj-id>' \
  --target ... \
  --apply --i-understand
```

Guards: active lease → refuse; unexpected old lots → skip/refuse; concurrent
`updated_at` change → refuse; unrelated fields preserved; original snapshot row
not mutated; job `active_snapshot_id` retargeted to the new digest.

## Minimal read-only production diagnostics (if still needed)

Do **not** inspect node source. In-cluster Postgres only:

1. For each of the seven `(symbol, date)` pairs, select
   `investment_trust_net_shares`, `total_net_shares` from
   `taiwan_institutional_daily` and confirm they match the share table above.
2. From `tw_research_first_pass_symbol_results.payload_json`, extract the matching
   `fields.institutional_5d.value[]` session and compare `trustNetLots` /
   `totalNetLots` to `net_shares_to_lots(store_shares)`.
3. Compare the same sessions inside the job’s `active_snapshot_id` payload
   (chip/export path) — snapshot may still disagree after symbol-only edits
   until supersession.

## Out of scope

- Replaying all 73 stocks, approving candidates, or starting Phase 2.
- Hardcoding valuation repairs for the four P/B/yield omissions.
- Disabling all successful-field reuse.
- Enabling CronJobs or unpausing collection.
