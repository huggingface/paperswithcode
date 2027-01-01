---
name: pwc-cron-health
description: Thoroughly audit the health of every Papers With Code production CRON job shown on the admin dashboard, including scheduler execution, logs, locks, durable data freshness, backlog completeness, semantic correctness, and bounded comparisons with upstream sources. Use this whenever a user asks whether PwC CRONs, scheduled imports, citations, GitHub stars, trending scores, leaderboard syncs, embeddings, thumbnails, daily paper enrichment, taxonomy linkers, or the admin CRON dashboard are healthy—even if they only mention one suspicious stale dataset. Do not use a green dashboard status or fresh timestamp as sufficient proof.
metadata:
  compatibility: Requires the paperswithcode repository, production read access, uv, pwc-status, pwc-cron, PostgreSQL read access, and provider CLIs/tokens only when a bounded upstream comparison needs them.
---

# Papers With Code CRON health audit

Audit the production automation as an independent verifier. The admin dashboard is useful control-plane evidence, but it is not the source of truth: a buggy job can exit successfully, update a timestamp, and still leave incorrect or incomplete data.

## Read before auditing

1. Read the repository `AGENTS.md`.
2. Read `docs/database.md` before any database access.
3. Read the CRON and admin sections of `docs/operations.md`.
4. For a full audit, read all of `references/job-probes.md`. For a focused audit, read the common rules and the requested job sections.

Use the exact active production release as the implementation and schedule contract. The developer checkout may be newer or dirtier.

## Outcome standard

Complete a full audit only after every dashboard entry has all four evidence planes classified:

| Plane | Question |
| --- | --- |
| Registration | Is the job represented consistently in the deployed registry, scheduler, launcher allowlist, and dashboard? |
| Execution | Did the expected scheduled slot run the correct release and terminate cleanly without a stuck process, lock, queue, or provider failure? |
| Durable output | Did the intended database rows, objects, files, or queue states actually reach fresh and complete state? |
| Correctness | Do deterministic recomputation, upstream comparison, invariants, or a public functional smoke test show that the values/content are right? |

Classify each plane as `healthy`, `degraded`, `unhealthy`, `unverified`, or `not_applicable`. A job is fully healthy only when all applicable planes are healthy. Preserve `unverified`; never turn missing evidence into green.

## Safety boundary

This skill is read-only. Inspection does not authorize remediation.

- Run `sudo pwc-cron status`, but never `sudo pwc-cron JOB`. Job invocations—including most dry runs—write launcher records, acquire locks, call providers, and commonly mutate shared data.
- Do not dispatch, rerun, or cancel GitHub workflows; restart services/timers; delete locks; edit configuration; rotate tokens; deploy; upload/sync/delete bucket objects; or write SQL.
- Use bounded `SELECT` queries inside an explicitly read-only transaction. Run repository Python/CLI code with `uv run --env-file backend/keys.env ...`.
- Bound logs, journals, external API comparisons, and object downloads. Redact tokens, database URLs, webhook URLs, private traces, and chat content.
- Prefer metadata and aggregate health for chat monitoring. Do not expose user content.
- If a check would be expensive, rate-limited, paid, or stateful, use a stratified sample and label the remaining scope `unverified`.

## Phase 1: pin the live scope

Capture a UTC audit timestamp and read-only release evidence:

```bash
pwc-status
sudo pwc-cron status
readlink -f /srv/paperswithcode/environments/production/current
```

Record the production release ID and exact 40-character SHA. Confirm launcher provenance points to the same release. If source and live release differ, inspect files under the resolved production release rather than assuming the checkout reflects production.

Build the inventory dynamically from the deployed registry (`backend/services/cron/registry.py`, which assembles the job rows in `backend/services/cron/jobs.py` and `leaderboard_jobs.py`); do not trust a remembered list or README. Record the discovered count; no fixed job count is a permanent contract.

Capture a fresh, uncached baseline from the repository backend CLI. Start in
the developer checkout with its existing environment. Do not run `uv` from an
immutable release: it can create a release-local `.venv` and build artifacts.
`--no-sync` prevents dependency installation; `-B` prevents bytecode writes.
The Python process below selects live source only after `uv` has started:

```bash
PWC_CRON_LOG_DIR=/var/lib/paperswithcode/production/cron-logs \
PWC_THUMBNAIL_CACHE_DIR=/var/lib/paperswithcode/shared/thumbnails \
uv run --no-sync --env-file backend/keys.env python -B - <<'PYTHON' > /tmp/pwc-cron-health.json
import os
import runpy
import sys
from pathlib import Path

release = Path("/srv/paperswithcode/environments/production/current").resolve()
os.chdir(release)
sys.path.insert(0, str(release))
sys.argv = ["backend.cli", "cron", "health", "--strict", "--json"]
runpy.run_module("backend.cli", run_name="__main__")
PYTHON
```

Confirm these log/cache paths against the active environment without printing
credentials. If checkout dependencies cannot load live code, use an isolated
temporary environment; never install into or edit the release. Treat any local
configuration mismatch as missing audit evidence, not a production failure.

`backend/keys.env` is not the production configuration, so this baseline
misreads production enablement flags. A job gated by `enablement_settings`
(for example `send_research_digests`, whose `PWC_RESEARCH_EMAIL_ENABLED` is
set only in `/etc/paperswithcode/production.env`) shows a false "timer is
active while disabled by configuration" finding. Before reporting such a
finding, check the flag with `sudo grep -c '^FLAG_NAME=true'
/etc/paperswithcode/production.env` (never print secret values) or compare
with the admin dashboard `/status`, which the production backend builds.

The public catalog `pwc` executable may not expose the repository-only `cron` command. When `pwc cron health` and the source parser disagree, use `python -m backend.cli` from code matching the active release and report the mismatch.

Save launcher status separately and run the bundled inventory check:

```bash
sudo pwc-cron status > /tmp/pwc-cron-launcher.json
uv run --env-file backend/keys.env \
  python .agents/skills/pwc-cron-health/scripts/check_inventory.py \
  --repo-root /srv/paperswithcode/environments/production/current \
  --dashboard-json /tmp/pwc-cron-health.json \
  --launcher-json /tmp/pwc-cron-launcher.json
```

Also enumerate all scheduled automation, because dashboard coverage discovery only recognizes `cron-*.yml` workflows and systemd services invoking `pwc-cron`:

```bash
rg -n "schedule:|cron:" /srv/paperswithcode/environments/production/current/.github/workflows/*.yml
# Every timer whose service runs repo code, whatever the unit is named (x-*-sheet-import, x-post-schedule, ...).
for s in $(systemctl list-timers --all --no-legend --plain | awk '{print $NF}'); do
  systemctl cat "$s" 2>/dev/null | rg -qi 'paperswithcode|pwc|autonomous|submission' && echo "$s"
done
```

Report scheduled duties outside the dashboard separately. Do not silently redefine them as dashboard jobs, but audit each one's durable effect like a dashboard job. Never treat `Result=success` as proof for them.

`x-post-schedule` and `x-post-watch` (the X growth agent, which also mirrors every X post to LinkedIn) are audited by the `pwc-social-health` skill: run its `scripts/social_report.py` and report its `broken` findings here.

### Headless-Claude Drive-sheet routines

`x-trending-sheet-import` (hourly at :20 UTC, "AI Papers on X" sheet → `paper_x_trending` and the curation priority queue) and `x-thread-sheet-import` (03, 09, 15 and 21 UTC, "PwC X threads" sheet → paper X threads) run `handoffs/<name>-routine/run.sh` in the main checkout. Their source is `deploy/sheet-routines/` (see its README). That script starts `claude -p` in `dontAsk` mode, which exits 0 even when a tool call is denied and nothing gets applied. A run counts as applied only when:

- **x-trending:** the newest `handoffs/x-trending-routine/runs/<UTC stamp>/result.json` exists (not only `dry-run.json`; `"unchanged": true` is a healthy run), and `max(shared_on)` in `paper_x_trending` is within about two days of today. An unchanged sheet also means the Grok Bot may have stopped: if `changed_at` in `/var/lib/paperswithcode/production/cron-logs/x-trending-sheet-health.json` is more than 12 hours old, report the feed as `broken` at the top of the report and ask the maintainer to check the Grok Bot (overnight pauses of up to 10 hours are normal);
- **x-thread:** the newest run dir (one per run, four a day) has `candidates.json`, and `handoffs/x-thread-routine/ledger.json` was modified after it whenever there were candidates. Its reports are `reports/<date>T<HH>Z.md`; a growing "rows still waiting" count or invalid rows in every run means the import is not keeping up with the Grok bots.

Also read the first lines of the newest report in each routine's `reports/` dir. `x-post-schedule`, `x-post-watch`, `cron-health-audit` and both sheet routines must list `/etc/paperswithcode/claude-oauth.env` in `systemctl show -p EnvironmentFiles` (root's interactive login expires every four weeks and must not be what they run on). The sheet routines export their sheet before Claude starts with the service-account key `/etc/paperswithcode/google-sheets-sa.json`; a failed export fails the unit and is in the run's `export.log` (HTTP 403/404 means the sheet is no longer shared with `pwc-sheet-reader@pwc-sheet-routines.iam.gserviceaccount.com`). "OAuth session expired" or "401" in a recent `claude.log` is `broken`. The setup-token lasts a year (created 2026-12-03); report it as due for renewal from 2027-11-15. "not applied" or "blocked" for more than one day in a row is a `broken` job, even when systemd shows success. Each `run.sh` exits non-zero when the run did not apply, so a red unit is real. A green unit still needs the checks above.

## Phase 2: challenge the dashboard baseline

Inspect every job object, not only the summary, `critical_issues`, health score, or `/cron/health` boolean.

- Treat `degraded`, `unknown`, `broken`, and `stuck` as findings even when the score is at least 80% or the endpoint says healthy.
- Separate `execution_health` from `output_health`; either can fail independently.
- `execution_health.recent_runs` summarizes the last 24 hours of launcher `exit` and `lock_skipped` records in `cron-logs/launcher.jsonl` (`runs`, `failures`, `consecutive_failures`, `lock_skips`). Two or more consecutive failures mark a job broken even while a run is active, and a failure rate of 10% (at least three failures) degrades it even when the latest exit succeeded. Without the key (no launcher history yet), check `journalctl -u SERVICE --since '24 hours ago' | grep -c 'Failed with result'` yourself: systemd keeps only the latest exit.
- `failure_alert` is set on jobs that opt into failure alerts (`failure_alert_after` in the registry; today `refresh_paper_embeddings` after 3 consecutive failures). It is computed from `recent_runs` on every dashboard build; nothing is pushed to Slack or email, so this audit and the dashboard are the only places an alert surfaces. Open every report with each job where `alerting: true`, its streak, and `last_failure_at`, and probe its external dependency (for embeddings, the Inference Endpoint) before anything else. Alerting jobs are also listed in `summary.critical_issues`. A job that is broken on `recent_runs` without `alerting` is below its threshold or not opted in: report it, and propose opting it in when a silent failure would hurt users.
- Inspect `db_metrics`, `work_metrics`, workflow/systemd evidence, lock state, process state, and diagnostics.
- The admin `/status` response is cached stale-while-revalidate for about a minute. Prefer the fresh CLI build; use `force_refresh=true` only as corroboration.
- Treat the paused/manual URL extraction entry as `not_applicable` for schedule cadence. Audit its last manual run only when one is claimed.
- Validate expected schedule slots against workflow YAML/timers. Inspect several consecutive runs and queue age, not only the newest success—long jobs can accumulate queued scheduled runs.
- A systemd job whose execution reason is `timer enabled after the last scheduled slot; first systemd invocation pending` is reported `healthy` because the timer has never triggered and its last slot predates its `ActiveEnterTimestamp`. Manual `pwc-cron` runs do not count as invocations. Confirm the timer's `NEXT` in `systemctl list-timers` matches the registry schedule, then re-check after that slot.

Useful bounded scheduler evidence:

```bash
gh run list --workflow WORKFLOW.yml --event schedule --limit 10 \
  --json databaseId,status,conclusion,createdAt,updatedAt,event,headBranch,url
gh run view RUN_ID --json status,conclusion,createdAt,updatedAt,event,headBranch,jobs
systemctl show TIMER_OR_SERVICE --property=ActiveState,SubState,Result,ExecMainStatus,LastTriggerUSec,NextElapseUSecRealtime
journalctl -u SERVICE --since '24 hours ago' --no-pager -n 200
```

Use failed logs only when needed, and sanitize before reporting.

## Phase 3: verify the data plane independently

Follow `references/job-probes.md` for every dynamically discovered dashboard ID. The reference gives the durable effect, likely dashboard blind spot, and strongest independent checks.

Apply these rules across all jobs:

1. **Prove cohort completeness.** Reconstruct the eligible population or upstream cohort and anti-join it against the output. `MAX(updated_at)` proves only that one row was touched.
2. **Inspect distributions.** Measure oldest wait, percentiles, missing/stale counts, failures, and consecutive-run deltas. A recent average or maximum can hide a starved partition.
3. **Check semantics.** Recompute deterministic scores/hashes/ranks or compare a bounded stratified sample to GitHub, Semantic Scholar, Hugging Face, or the live leaderboard source.
4. **Check invariants.** Look for duplicates, orphans, non-finite vectors, impossible values, stale owned rows, rank direction errors, and mismatched junction tables.
5. **Exercise a public read path.** When appropriate, verify the production API/page/search/thumbnail endpoint exposes plausible current output—not merely that storage rows exist.
6. **Prove no-work.** A successful no-op is healthy only if an independent eligible-cohort/backlog check shows there was no work. Natural upstream stability is not itself a failure.
7. **Avoid circular proof.** Do not reuse only the registry's `db_freshness_query` or the same summary counter that powered the dashboard. Add a logically independent check.

For database work, keep the transaction read-only and bounded. Prefer a short repository script or SQL file that begins a read-only transaction, emits aggregates/samples, and rolls back. Never paste credentials into commands or reports.

## Phase 4: cross-job invariants

Check producer/consumer chains after individual probes:

- GitHub star snapshots → repository trending → paper trending → organization trending.
- HF daily cohort → paper import → curation workflows/jobs → enrichment/evaluations → curation thumbnails.
- Thumbnail preload bucket → local mirror → public thumbnail endpoint.
- Paper catalog/content hashes → active embedding generation → semantic search.
- Method keyword/reference backfills → paper-method evidence and links.
- Live leaderboard sources → owned evaluations → recomputed ranks → public benchmark API.

A downstream fresh timestamp cannot compensate for stale or incorrect upstream inputs. Report the earliest broken edge and affected consumers.

## Reporting

Lead with the outcome and audit timestamp. Use this structure:

### Executive summary

- Production release ID and SHA
- Dashboard entries audited / registry entries / launcher mappings / gaps
- Fully healthy, degraded, unhealthy, unverified, paused counts
- Earliest broken producer and likely user-visible impact
- Explicit statement that no state was changed

### Every-job matrix

Include one row for every dynamically discovered dashboard entry:

| Job | Registration | Execution | Durable output | Correctness | Key evidence | Finding |
| --- | --- | --- | --- | --- | --- | --- |

Do not collapse healthy jobs into “the rest looked fine.” Exhaustiveness is part of the audit.

### Cross-job findings

Describe broken producer/consumer chains, scheduler drift, launcher/release drift, and dashboard false positives.

### Unverified scope

List checks not completed, why, and the precise read-only evidence still needed.

### Recommended remediation

Propose the smallest corrective or diagnostic action, ordered by impact. Do not perform it without separate authorization.

## Known blind spots and gotchas

- `scan_model_releases` shows `unknown`: its output goes to a different journal unit than the dashboard reads. Check its own unit with `journalctl -u` before calling them broken or healthy.
- A red job whose only evidence is an old systemd failure with fresh data (for example `link_papers_by_task_keywords` after one failed weekly run) needs `reset-failed`, not a code fix. Propose it; do not run it.
- `sync_artificial_analysis` and the model-release radar share one Artificial Analysis key limited to 100 requests/day (resets about 04:48 UTC). Nightly 429s mean the budget is exhausted, not that the sync is broken.
- Timer changes ship via `sudo python3 deploy/install_deploy_tools.py <sha>` run from the git checkout, not the release directory (`python` is not on root's PATH).
- Hourly jobs that call an external endpoint fail quietly while the site falls back: from 2026-11-16 to 11-19 the query-embedding Inference Endpoint was in error, `refresh_paper_embeddings` failed every hour and search served keyword-only results with no visible error. Probe the endpoint itself (and, for search, `applied_mode` in `/api/v1/papers/search/feed?q=…`) instead of trusting a `success_no_work` output.
- Never use `git stash` while auditing; the stash stack is shared across worktrees and sessions.
- Accepting the dashboard's status for green jobs is not an audit. If any job is not independently verified, name it under "Unverified scope".

## Completion gate

Before finishing, confirm:

- every deployed registry entry appears exactly once in the report;
- every dashboard entry maps to the registry or is explained;
- every scheduled registry job maps to scheduler and launcher evidence;
- every job has an independent durable-output or correctness probe, or is explicitly unverified;
- paused/manual work is separated from scheduled health;
- out-of-dashboard scheduled automation is listed and has a durable-effect verdict (including both Drive-sheet routines);
- no mutating command or external message was sent.
