#!/bin/sh
# Hourly "AI Papers on X" import from the Drive sheet; run by x-trending-sheet-import.timer.
set -eu
REPO=/root/python_projects/paperswithcode
HERE=$REPO/handoffs/x-trending-routine
RUN_DIR=$HERE/runs/$(date -u +%Y-%m-%dT%H%M%SZ)
mkdir -p "$RUN_DIR"
cd "$REPO"
find "$HERE/runs" -mindepth 1 -maxdepth 1 -type d -mtime +30 -exec rm -rf {} +

exec 9>"$REPO/handoffs/.x-sheet-routines.lock"
flock -w 2700 9
uv run --env-file backend/keys.env python handoffs/export_sheet.py \
  1Lq1d0UqsdW7Yz5zolK9QHQAJ49pgmDPR7W7lJ-IH42w "$RUN_DIR/book.xlsx" > "$RUN_DIR/export.log" 2>&1 ||
  { cat "$RUN_DIR/export.log" >&2; exit 1; }

{ cat "$HERE/prompt.md"; printf '\nRUN_DIR=%s\nNow (UTC): %s\n' "$RUN_DIR" "$(date -u +%Y-%m-%dT%HZ)"; } |
  timeout 30m claude -p \
    --model sonnet \
    --no-session-persistence \
    --permission-mode dontAsk \
    --allowedTools "Read" "Edit(/$HERE/**)" \
      "Bash(uv run --env-file backend/keys.env python handoffs/x-trending-routine/apply.py *)" \
    > "$RUN_DIR/claude.log" 2>&1

# claude -p exits 0 even when a denied tool call left nothing applied; fail the unit instead.
[ -f "$RUN_DIR/result.json" ] || { echo "not applied: no $RUN_DIR/result.json" >&2; exit 1; }
