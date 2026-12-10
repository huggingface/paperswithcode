---
name: pwc-disk-cleanup
description: Free disk space on the Papers With Code VPS safely — measure where the space goes, clear regenerable caches and stale agent data, offload cold Postgres rows to a private Hugging Face bucket, move bulky local files to Hugging Face datasets, and reclaim table space with a guarded rewrite — without starving production of CPU, memory, or I/O. Use this whenever the user says the disk is full or nearly full, asks how much space is left, what uses the space, whether data can move to HF buckets or datasets, or asks to clean caches, logs, worktrees, agent sessions, legacy dumps, or bloated tables — even if they only mention one directory or one table. Not for release cleanup (use pwc-deploy) or CRON log retention.
metadata:
  compatibility: Requires the paperswithcode repository on the VPS, sudo, psql as postgres, uv, and an hf CLI token that can write buckets and datasets.
---

# Papers With Code disk cleanup

The VPS has an 80 GB disk shared by production, staging, Postgres, CRON jobs, and several coding agents. It also has only 16 GB of RAM, which is usually already swapping. **The cleanup itself is the main risk:** on 2026-12-10 a series of heavy export, upload, and delete steps pushed the load average to about 40 and 5 GB of swap, and the user lost SSH access. Do every step gently and one at a time.

## Read first

1. Read the repository `AGENTS.md` (guardrails, worktree and PR rules) and `docs/database.md`.
2. Look for memory notes about earlier cleanups (`db-archive-bucket`, `vps-resource-care`). They record what has already been archived and where.

## Resource rules (non-negotiable)

- Before each heavy step, check `uptime`, `free -m`, and `swapon --show`. Do not start a step while the 1-minute load is above 4, or while less than 3 GB of memory is available.
- Run local work under `nice -n 19 ionice -c3`. Run **one** heavy step at a time: an export, an upload, a large delete, or a table rewrite.
- Stream everything. Never load a large column into Python memory: iterate Parquet with `iter_batches`, and stream database exports with server-side cursors or `COPY … TO STDOUT`. A check script that held 3 GB of JSON in memory was killed and helped tip the box over.
- `earlyoom` runs with `--prefer (claude|codex|cursor-server|node)`, so agent processes die first under pressure. A killed command may show up only as `Terminated`.
- In this shell, `find` is replaced by `bfs`, which rejects `-newermt "30 days ago"`. Use `/usr/bin/find`.
- Use `sudo -n -u postgres psql` for heavy queries, and keep them bounded. When the disk is nearly full, Postgres sort and hash operations fail with `could not write to file "base/pgsql_tmp/…": No space left on device`. Free some non-database space before analysing large tables.

## 1. Measure

```bash
df -BM /
sudo -n du -xh --max-depth=1 / 2>/dev/null | sort -h | tail
sudo -n du -xh --max-depth=2 /root /var /srv 2>/dev/null | sort -h | tail -25
```

Postgres tables, split into heap, index, and TOAST:

```sql
select n.nspname||'.'||c.relname rel, pg_size_pretty(pg_total_relation_size(c.oid)) total,
       pg_size_pretty(pg_relation_size(c.oid)) heap, pg_size_pretty(pg_indexes_size(c.oid)) idx,
       pg_size_pretty(coalesce(pg_total_relation_size(c.reltoastrelid),0)) toast, s.n_live_tup, s.n_dead_tup
from pg_class c join pg_namespace n on n.oid=c.relnamespace left join pg_stat_user_tables s on s.relid=c.oid
where c.relkind='r' order by pg_total_relation_size(c.oid) desc limit 15;
```

Report sizes to the user, then propose cleanup in the order below. Ask before anything outside the "safe" tier.

## 2. Free regenerable space first (safe)

Deleting rows does not shrink Postgres files. Only a table rewrite does, and it needs free space about the size of the rewritten table. So free non-database space first.

| Target | Command | Check first |
|---|---|---|
| uv cache (≈4 GB) | `uv cache clean` | No `uv` process running (`pgrep -af "uv (run\|sync\|pip)"`). Production runtimes in `/srv` do not link into it: `find /srv/paperswithcode/runtimes -maxdepth 6 -type l -lname '/root/*'` returns nothing. |
| npm / pnpm caches | `npm cache clean --force`; `pnpm store prune` | — |
| Old Cursor server builds | `rm -rf ~/.cursor-server/bin/linux-x64/<old hash>` | Keep the newest hash, and any hash a running process uses. |
| Cursor agent CLI downloads (≈1 GB) | `rm -rf ~/.cursor-server/data/User/globalStorage/anysphere.cursor-agent-worker/agent-cli` and its `*.log` files | No `cursor-server` process is running. Cursor downloads the CLI again on demand. |
| Stale agent scratch folders | `/usr/bin/find /tmp/claude-0 -mindepth 2 -maxdepth 2 -mtime +3 -exec rm -rf {} +` | Only folders older than 3 days; other sessions may still be using newer ones. |
| Claude Code CLI binaries | `~/.claude/remote/ccd-cli/<version>` | Only delete a version no process runs (`pgrep -af ccd-cli/<version>`). |

## 3. Agent data (ask the user)

- **Claude session logs** live in `~/.claude/projects/<project>/<id>.jsonl`, plus an `<id>/` folder. Delete a session only when the `.jsonl` file and every file in its folder are older than 30 days. Never touch `memory/` or the current session.
- **Codex** keeps only small logs (`~/.codex/sessions`, `archived_sessions`). Its size is mostly `packages`, `state/plugins`, and `thread_history_1.sqlite`; leave those.
- **Worktrees** of other tasks: AGENTS.md forbids deleting another task's worktree without the user's explicit OK. With approval, remove one only if all of these hold:
  - it is clean (`git status --porcelain`);
  - its HEAD is in `origin/main` (`git merge-base --is-ancestor <head> origin/main`), or its PR is merged (`gh pr list --head <branch> --state merged` returns it; `--state all` also lists open and unmerged PRs);
  - no process has its working directory there (`sudo ls -l /proc/*/cwd`).

  Check ignored files (`git status --ignored`) for notes before you `git worktree remove`. A shared virtual environment means a removed worktree frees less space than `du` showed.

## 4. Offload cold Postgres rows to a private HF bucket (ask the user)

Use the private archive bucket recorded in the `db-archive-bucket` memory note (ask the user if there is none), with one prefix per table. Run `hf auth whoami` and `hf auth list` first: not every stored token can create or write buckets, and a 403 means you need another one. Switch tokens with `hf auth switch` only with the user's OK, and never read tokens out of `backend/keys.env`.

Pattern (it worked for 12.8M rows and for 2.9 GB of JSONB):

1. **Choose a fixed cutoff** (for example, midnight 30 days ago) and selection criteria. Check every code path that reads the table (`grep` the table name and its model class, in both `backend/` and `.github/workflows/scripts/`) before deciding what may go.
2. **Export to Parquet** in the session scratchpad, one file per month or about 50k rows each, compressed with zstd. Stream through `COPY (…) TO STDOUT WITH (FORMAT csv)` into `pyarrow.csv.open_csv`, or use a SQLAlchemy `stream_results` cursor inside a `repeatable read` transaction. Export timestamps as epoch microseconds (`(extract(epoch from ts)*1000000)::bigint`) and cast to `timestamp[us, tz=UTC]`: pyarrow will not parse Postgres `+00` offsets into a time-zone-aware column. Export JSONB as text.
3. **Verify before uploading.** Compare the row count, a `sum()` of a numeric column, and `sum(id)` between Postgres and Parquet. For grouped data, also compare per-group counts and byte sizes, and check that ordinals are contiguous.
4. **Upload at low priority** with `HF_XET_HIGH_PERFORMANCE=0 nice -n 19 ionice -c3 hf buckets sync <dir> hf://buckets/…/<table>`, plus a README describing the cutoff, columns, and how to restore. Verify that the remote file sizes match local, and that `hf buckets info` reports `private: true`.
5. **Delete in a single transaction that re-checks the criteria.** Load the exported ID manifest into a temp table. The `postgres` user cannot read the scratchpad, so stream it inline: `\copy m from stdin` followed by the data and `\.`. Lock the parent rows, re-apply every criterion (no new activity, unchanged counts), and delete only rows that still qualify. Batch large deletes by month.
6. **Reclaim the space** with a guarded `VACUUM FULL`. The repository ships no `pg_repack`, and `VACUUM FULL` takes an exclusive lock, so never run it while chats or CRON jobs write to the table. Use `scripts/guarded_vacuum_full.sh <table> <start UTC> <stop UTC>` in a quiet window. It waits until load and memory are low, free disk covers the table's current size plus a margin, and no chat turn holds an unexpired lease (`active_turn_expires_at > now()`; expired leases can linger on `active_turn_id`), sets `lock_timeout = '2s'`, and drops the backend to idle I/O priority. On the 2026-12-10 survey, 23:00 UTC was the quietest chat hour; the Postgres backup runs at 03:15.
7. Delete the local Parquet copies once the bucket copy is verified. Record what was archived in memory.

### Table-specific decisions already made

- **`repository_star_history`**: hourly snapshots. Trending reads only the newest 10 snapshots per repository, and the freshness query uses `min(snapshot_at)` and `count`. For snapshots older than 30 days, keep the **earliest** snapshot per repository per UTC day, which preserves `first_snapshot_at`. On 2026-12-10 this took the table from 2.95 GB to 611 MB.
- **`chat_pi_transcript_entries`**: needed only to resume or fork a chat; viewing uses `chat_messages`. `load_session` raises "summary is inconsistent" if entries are missing, so mark archived chats with `chat_sessions.transcript_status = 'degraded'`, which gives a clean 409 ("cannot be resumed") before any compute is spent. Keep the `chat_pi_sessions` rows so a chat can be restored. Only archive chats where `active_turn_id is null`, `transcript_status = 'ready'`, `sdk_session_id` matches the session, there are no `chat_pi_prepared_forks`, and there is no entry newer than the cutoff. Treat this as chat data: get explicit user approval every time. Chat health audits will then count the archived chats as degraded.
- **Keep**: `chat_messages` (old chats must stay viewable), `papers`, embeddings, and indexes with scans in `pg_stat_user_indexes`.

## 5. Move bulky local files to HF datasets (ask the user)

- The legacy PwC dumps are already public in `pwc-archive/files` (gzipped JSON). Before deleting a local copy, stream-hash both versions: `curl -sL <resolve url> | gunzip | sha256sum` against the local `sha256sum`. On 2026-12-10, four of the five dumps were identical, but `evaluation-tables.json` was not.
- Local-only files go to the private dataset recorded in the `db-archive-bucket` memory note, uploaded with `hf upload … --include` under `nice`. Verify each file's LFS SHA-256 (`HfApi().list_repo_tree(..., expand=True)`) before deleting the local copy.
- Keep small files that skills read locally (`data/legacy_pwc_data/evaluation-tables.json`, `jul-28-datasets.json`, `jul-28-methods.json`). Leave a `RESTORE.md` beside any data you remove.

## Leave alone

- `/srv/paperswithcode/runtimes` and `releases`: there is one chat runtime per retained release, and rollback needs them. Remove unreferenced releases only through `pwc-cleanup` (see `pwc-deploy`).
- `/var/lib/paperswithcode/shared/thumbnails`: this is a deliberate full mirror of the private `huggingface/pwc-thumbnail` bucket. Over 15 days, nginx logs showed 94k of the ~100k thumbnails requested past Cloudflare. A size-capped on-demand cache of 0.9–1.8 GB would have served only 42–62% of human requests from disk, so the mirror stays.
- The swapfile (it is in use), nginx, journal, and CRON logs (they already have retention), and the Postgres WAL.
- `papers` table bloat: reclaiming it needs an online rewrite (`pg_repack`), not `VACUUM FULL` on the site's main table.

## Report

Give the user: free space before and after (`df -BM /`); what was removed or offloaded and where it now lives (bucket or dataset paths); what each verification compared; any behaviour change (for example, archived chats can no longer be resumed); and anything scheduled or deferred, such as a pending `VACUUM FULL` and how to run it manually.
