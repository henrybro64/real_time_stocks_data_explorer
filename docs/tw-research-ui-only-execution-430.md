# UI-only research execution (#430)

Git keeps the First-Pass drain CronJob at **`suspend: true`**. This document
does **not** enable production. Enabling, verifying, pausing, and rolling back
are owner-approved steps after this change is deployed.

Related: `docs/tw-research-first-pass-cronjob-stage-d-362.md`,
`k8s/backend-tw-research-first-pass-drain-cronjob.yaml`.

## Chosen executor

**Every-minute CronJob, with several bounded batches per Job.**

The previous tick was `*/5 * * * *` with `maxBatches: 1`, `batchSize: 5`, and
`timeBudgetSeconds: 60`. Phase 1 for 73 stocks is 16–19 batches, so that path
takes about 80–95 minutes.

| Option | Why it was not chosen alone |
|---|---|
| Every minute, one batch per Job | Meets ~20 minutes only when every batch finishes before the next minute. A batch that uses the full 60s makes `concurrencyPolicy: Forbid` skip the next tick, and the run can miss the target. |
| Several batches on the old 5-minute schedule | Five worst-case 60s batches cannot fit in a curl window that stays inside the Job deadline. |
| In-worker executor | Avoids idle CronJob polls, but adds a new process lifecycle and a new single-flight problem across API replicas. The leased CronJob drain already exists. |

The implemented combination keeps the existing safety rails:

- `concurrencyPolicy: Forbid`
- batch lease, renewed per symbol
- `timeBudgetSeconds: 60` < job wall clock 80s < curl `--max-time 90` < `activeDeadlineSeconds: 120` < lease 300s
- Invariant: curl max-time + 30s margin <= activeDeadlineSeconds
- A drain tick is treated as fresh for 5 minutes (`DRAIN_TICK_FRESH_MS`)
- host-slot throttling and the Phase-2 daily budget cap of 24 windows
- Git `suspend: true`

Each Job may start up to `maxBatches: 3`. It does not start another batch when
elapsed time plus the batch budget would exceed 80s. A follow-up batch starts
only when the previous batch finished quickly enough to leave a full 60s budget
inside that wall clock. Worst-case 60s batches therefore advance one batch per
Job. With a one-minute schedule and Forbid, Phase 1 for 73 stocks stays near or
under 20 minutes, and a typical approved Phase-2 set stays near or under 5
minutes, without raising upstream batch size.

## Idle cost

When no run is authorized, a tick:

1. Authenticates the drain token.
2. Reads the owner research-run row (and, only if Phase 2 might apply, the attached scan row).
3. Returns a `skipped_*` or `idle_no_work` outcome.
4. Does **not** call quote, history, or other upstream providers.
5. Does **not** write drain tick telemetry for those idle skips.

Expected load after an owner enables the CronJob, with no active run:

- 1,440 HTTP ticks per day
- about 1,440 research-run reads per day
- one info log per idle tick: `event=tw_research.first_pass.drain_idle`, `upstream=none`
- no provider requests

Git remains suspended, so this idle load does not start until the owner enables
the live CronJob.

## Auto-pause

Three consecutive systemic drain failures (`failed_batch`, `failed_phase2_batch`,
store/job lookup failures, or `job_failed`) disarm Phase 1 and Phase 2 for that
run. The UI shows that automatic collection paused after repeated failures.
The drain logs `event=tw_research.drain.auto_paused`. Issue #422 owner alerting
is still open; this log is the hook for that later work, not a claim that #422
is implemented.

Start / resume clears the auto-pause flags when drain is re-armed.

## Runbook (owner-approved only)

Do not run these steps as part of implementing #430. Production enablement is a
separate explicit owner action. Do not unsuspend
`stock-ticker-tw-research-schedule`. Do not publish Notion.

### Enable

1. Confirm Git still has `suspend: true` on
   `stock-ticker-tw-research-first-pass-drain`.
2. Confirm Secret `stock-ticker-backend-auth` has the drain token, and the
   backend has `TW_RESEARCH_FIRST_PASS_DRAIN_ENABLED=true` and the owner user id.
3. After explicit owner approval, unsuspend **only**
   `stock-ticker-tw-research-first-pass-drain`.
4. Leave the technical schedule CronJob suspended.

### Verify

1. With no active research run, confirm a tick logs idle and makes no upstream
   request.
2. From the UI, start research for the intended stock set. The page should show
   `資料收集中…（n/73）` while a batch lease is held, then stop at candidate
   selection. Phase 1 should finish in about 20 minutes.
3. Approve candidates and start technical analysis. The page should show
   `技術分析中…（n/m）`. Phase 2 should finish in about 5 minutes for a typical
   approved set.
4. If the CronJob is suspended or ticks stop for more than 5 minutes
   (`DRAIN_TICK_FRESH_MS`), the page should say that automatic collection or
   technical analysis is not running.
5. Confirm a second overlapping drain does not run (`Forbid` plus the lease).
6. After owner approval of a live run, results can be checked with
   `verify_phase2_vs_official.py` as in #413. That production check is outside
   this implementation task.

### Pause

1. Suspend `stock-ticker-tw-research-first-pass-drain`.
2. Optionally pause the active run from the operator drain control.
3. Confirm later ticks no longer start batches. The UI should say the executor
   is not running, or that collection is paused.

### Rollback

1. Suspend the First-Pass drain CronJob.
2. Redeploy the previous revision if the new schedule or payload must be undone.
3. Keep Git `suspend: true`. Do not delete research rows, leases, or Alembic
   migrations as part of rollback.
4. `FORCE_FIRST_PASS_DRAIN_CRON_SUSPEND=1` forces suspend on deploy if a live
   unsuspend must not be preserved.
