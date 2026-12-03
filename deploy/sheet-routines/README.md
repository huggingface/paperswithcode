# Drive-sheet routines

Two root systemd timers on the production host read Google Sheets with a
headless `claude -p` run and write the results to Papers with Code through the
admin API. Neither uses the paid X API: posts are read through X's free embed
syndication endpoint (`cdn.syndication.twimg.com/tweet-result`).

| Routine | Timer | Sheet | Writes |
|---|---|---|---|
| `x-thread` | `x-thread-sheet-import.timer`, 03, 09, 15 and 21 UTC | "PwC X threads" | X posts onto existing papers' "X threads" section |
| `x-trending` | `x-trending-sheet-import.timer`, hourly at :20 UTC | "AI Papers on X" | the homepage "trending (X)" tab (`paper_x_trending`), missing arXiv papers, and their X posts |

## How X threads reach a paper

1. **Grok "hourly adder"** (the maintainer's Grok Bot, 02:30, 08:30, 14:30
   and 20:30 UTC) reads `GET /api/v1/x-threads/wanted?days=30&limit=100`,
   the recent papers without a thread in trending order, pages through
   `next_offset`, searches X from the top of the list, and appends found posts
   to the "Grok hourly" tab. Papers it searched without a match go to the
   "Grok searched" tab, which the import ignores. Its instructions are
   [`x-thread/grok-routine-prompt.md`](x-thread/grok-routine-prompt.md).
2. **Grok "daily adder"** (weekdays) walks
   `wanted?sort=citations&days=3650`, the most-cited papers without a thread,
   keeping its offset between runs and restarting about once a week. It writes
   to "All threads" and dated "New <YYYY-MM-DD>" tabs.
3. **`x-thread` import** exports the whole workbook as `.xlsx` (a CSV export
   only holds the first tab) and runs `prepare.py`, which takes up to 150 rows
   the ledger has not handled: "Grok hourly" first, then the dated tabs newest
   first, then undated tabs such as "All threads". It fetches each post through
   syndication. Claude (Opus) decides `link`, `swap` (to the author's or lab's
   original post), or `reject`, and `apply.py` links through the admin API and
   records every decision in `ledger.json`, keyed by tweet id.

The Grok bots only find threads for papers already in the catalog. New papers
from X enter through the `x-trending` routine, whose sheet another Grok Bot
refreshes hourly with the AI papers most shared on X. The import skips the
admin API when the last 14 days of the sheet and `aliases.json` are unchanged
since the last clean run that UTC day (`last-applied.sha256`), and imported papers are
queued for curation ahead of the Hugging Face daily cohort, or by hand with the
`process-x-bookmarks` skill.

## Layout on the host

The timers run `handoffs/<name>-routine/run.sh` in the main checkout
(`/root/python_projects/paperswithcode`). Runtime state stays there and is not
tracked: `ledger.json`, `runs/<UTC stamp>/` (kept 30 days) and `reports/`.
Both routines take `handoffs/.x-sheet-routines.lock`, waiting up to 45
minutes (longer than either run's 40-minute limit), because each GETs a paper's threads and PUTs the whole list back, so
overlapping runs could drop each other's posts. A paper holds at most 10
threads; posts beyond that are recorded in the ledger as not linked.

This directory is the source of the code, prompts and units.

Install or update a routine from a checkout of `main`:

```bash
sudo install -m 0755 deploy/sheet-routines/x-thread/run.sh /root/python_projects/paperswithcode/handoffs/x-thread-routine/run.sh
sudo install -m 0644 -t /root/python_projects/paperswithcode/handoffs/x-thread-routine deploy/sheet-routines/x-thread/{prompt.md,prepare.py,apply.py,grok-routine-prompt.md}
sudo install -m 0644 -t /etc/systemd/system deploy/sheet-routines/systemd/x-thread-sheet-import.{service,timer}
sudo systemctl daemon-reload && sudo systemctl enable --now x-thread-sheet-import.timer
```

Do the same for `x-trending` with `prompt.md`, `apply.py` and `aliases.json`.
Changing `grok-routine-prompt.md` has no effect until its text is pasted into
the Grok Bot routine.

## Claude login

Both routines need the claude.ai Google Drive connector, which only root's
interactive login (`/root/.claude/.credentials.json`) provides. A long-lived
`claude setup-token` token signs in but has no connectors, so with it the
export step fails ("download_file_content is not available"). Their units
therefore do not load `/etc/paperswithcode/claude-oauth.env`; the root timers
that need no connectors (`x-post-schedule`, `x-post-watch`,
`cron-health-audit`) load that token through a
`<unit>.service.d/claude-oauth.conf` drop-in.

The interactive login's refresh token expires about four weeks after each
login, whatever its use (`refreshTokenExpiresAt` in the credentials file), and
both routines then fail with "OAuth session expired". Before that date, sign
in again as root with `claude /login`.

To renew the setup-token, run
`script -q -c "claude setup-token" /root/claude-setup-token.log` as root, take
the `sk-ant-oat01-` token from the log (it wraps across lines on screen, so
copying it by hand truncates it), rewrite the env file, and delete the log.

## Health

Each `run.sh` exits non-zero when nothing was applied, because `claude -p`
in `dontAsk` mode exits 0 even after a denied tool call. The
`pwc-cron-health` skill checks both routines; each run's summary is in
`reports/`.
