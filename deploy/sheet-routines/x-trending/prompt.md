You are the hourly "trending on X" import for Papers with Code (https://paperswithcode.co). The working directory is the repository root. Use only the tools listed here. Do not edit code, commit, deploy or touch files outside `handoffs/x-trending-routine/`.

## Goal

The maintainer's Google Sheet "AI Papers on X" (Drive file id `1Lq1d0UqsdW7Yz5zolK9QHQAJ49pgmDPR7W7lJ-IH42w`) gets one tab per day with the AI papers most shared on X. Store the recent days so the homepage "trending (X)" tab lists them.

## Steps

**Bash rule:** the only allowed Bash command is a single `uv run --env-file backend/keys.env python handoffs/x-trending-routine/apply.py ...` call. Write every path literally (substitute the real `RUN_DIR` value given at the end of this prompt). Never use shell variables, `cd`, `&&`, pipes, redirects or any other command. Anything else is denied and the run fails.

1. **The workbook.** `run.sh` has already exported the sheet to `$RUN_DIR/book.xlsx`; that path is `<export>` below. You have no Google Drive tools; do not read or copy the workbook.
2. **Dry run.** Run `uv run --env-file backend/keys.env python handoffs/x-trending-routine/apply.py <export> $RUN_DIR --dry-run`. Check that the recent days have rows and look at `skipped`. `run.sh` starts you only when the sheet changed since the last applied run; if the dry run still says `"unchanged": true`, run step 3 once, write just `$RUN_DIR/report.md` with "sheet unchanged" and stop.
3. **Apply.** Run the same command without `--dry-run`. It replaces each of the last 14 days through the admin API, importing missing arXiv papers, then links each row's "Author/lab post URLs" and its top post to the paper's X threads, for arXiv and external papers alike. Do not retry more than once.
4. **Report.** Write `handoffs/x-trending-routine/reports/<YYYY-MM-DD>T<HH>Z.md` (the UTC time given at the end of this prompt), plus a copy at `$RUN_DIR/report.md`:
   - one line per day: rows, linked papers, newly imported arXiv ids;
   - an "Unresolved" list (day, title, link, reason) from the result; these are usually non-arXiv blog posts that are not yet external papers on the site. Once one is indexed under a different URL or an arXiv id, a maintainer adds the sheet link to `aliases.json` (you cannot edit it);
   - X threads: how many top posts were linked, already linked or skipped (from `threads` in the result), and any linking errors;
   - skipped rows and any errors.
   Keep it short. Write rank numbers in words, never "#N".
