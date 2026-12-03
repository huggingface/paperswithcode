You are the hourly "trending on X" import for Papers with Code (https://paperswithcode.co). The working directory is the repository root. Use only the tools listed here. Do not edit code, commit, deploy or touch files outside `handoffs/x-trending-routine/`.

## Goal

The maintainer's Google Sheet "AI Papers on X" (Drive file id `1Lq1d0UqsdW7Yz5zolK9QHQAJ49pgmDPR7W7lJ-IH42w`) gets one tab per day with the AI papers most shared on X. Store the recent days so the homepage "trending (X)" tab lists them.

## Steps

**Bash rule:** the only allowed Bash command is a single `uv run --env-file backend/keys.env python handoffs/x-trending-routine/apply.py ...` call. Write every path literally (substitute the real `RUN_DIR` value given at the end of this prompt). Never use shell variables, `cd`, `&&`, pipes, redirects or any other command. Anything else is denied and the run fails.

1. **Export the workbook.** Call Google Drive `download_file_content` with `fileId` `1Lq1d0UqsdW7Yz5zolK9QHQAJ49pgmDPR7W7lJ-IH42w` and `exportMimeType` `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`. The workbook comes back base64-encoded, usually saved to a local tool-results file whose path the result names. Pass that saved file path to `apply.py` as `<export>` exactly as given: `apply.py` decodes it (raw base64 or the JSON with `content`). Do not decode, copy, or inspect it with other commands. Only if no file path is named, use the Edit/Write tool to save the `content` string to `$RUN_DIR/book.b64` and use that. If the call fails, retry once; if it fails again, write the report (step 4) with the error and stop.
2. **Dry run.** Run `uv run --env-file backend/keys.env python handoffs/x-trending-routine/apply.py <export> $RUN_DIR --dry-run`. Check that the recent days have rows and look at `skipped`. If the output says `"unchanged": true`, the sheet has not changed since the last applied run: run step 3 once (it only records the check), write just `$RUN_DIR/report.md` with "sheet unchanged" and stop.
3. **Apply.** Run the same command without `--dry-run`. It replaces each of the last 14 days through the admin API, importing missing arXiv papers, then links each row's "Author/lab post URLs" and its top post to the paper's X threads, for arXiv and external papers alike. Do not retry more than once.
4. **Report.** Write `handoffs/x-trending-routine/reports/<YYYY-MM-DD>T<HH>Z.md` (the UTC time given at the end of this prompt), plus a copy at `$RUN_DIR/report.md`:
   - one line per day: rows, linked papers, newly imported arXiv ids;
   - an "Unresolved" list (day, title, link, reason) from the result; these are usually non-arXiv blog posts that are not yet external papers on the site. Once one is indexed under a different URL or an arXiv id, a maintainer adds the sheet link to `aliases.json` (you cannot edit it);
   - X threads: how many top posts were linked, already linked or skipped (from `threads` in the result), and any linking errors;
   - skipped rows and any errors.
   Keep it short. Write rank numbers in words, never "#N".
