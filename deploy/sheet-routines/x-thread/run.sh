#!/bin/sh
# X-thread import from the Drive sheet, four times a day; run by x-thread-sheet-import.timer.
set -eu
REPO=/root/python_projects/paperswithcode
HERE=$REPO/handoffs/x-thread-routine
RUN_DIR=$HERE/runs/$(date -u +%Y-%m-%dT%H%M%SZ)
mkdir -p "$RUN_DIR"
cd "$REPO"
find "$HERE/runs" -mindepth 1 -maxdepth 1 -type d -mtime +30 -exec rm -rf {} +

exec 9>"$REPO/handoffs/.x-sheet-routines.lock"
flock -w 2700 9
uv run --env-file backend/keys.env python handoffs/export_sheet.py \
  16EnW1ptSn5KqH4i6Dtul6JbrxAVFqII1dWbtf8xiaO4 "$RUN_DIR/book.xlsx" > "$RUN_DIR/export.log" 2>&1 ||
  { cat "$RUN_DIR/export.log" >&2; exit 1; }

{ cat "$HERE/prompt.md"; printf '\nRUN_DIR=%s\nNow (UTC): %s\n' "$RUN_DIR" "$(date -u +%Y-%m-%dT%HZ)"; } |
  timeout 40m claude -p \
    --model opus \
    --no-session-persistence \
    --permission-mode dontAsk \
    --allowedTools "Read" "Edit(/$HERE/**)" \
      "Bash(python3 -I handoffs/x-thread-routine/prepare.py *)" \
      "Bash(uv run --env-file backend/keys.env python handoffs/x-thread-routine/apply.py *)" \
      "Bash(curl -s -A curl/8.5.0 \"https://cdn.syndication.twimg.com/*)" \
      "Bash(curl -s -A paperswithcode-x-thread-import/1.0 \"https://api.fxtwitter.com/*)" \
    > "$RUN_DIR/claude.log" 2>&1

# claude -p exits 0 even when a denied tool call left nothing applied; fail the unit instead.
# Rows whose post could not be fetched are left out on purpose and retried by the next run.
[ -f "$RUN_DIR/candidates.json" ] || { echo "not applied: no candidates.json" >&2; exit 1; }
if [ "$(python3 -I -c 'import json,sys; print(sum(not c["post"]["fetch_failed"] for c in json.load(open(sys.argv[1]))))' "$RUN_DIR/candidates.json")" != 0 ] &&
   [ ! "$HERE/ledger.json" -nt "$RUN_DIR/candidates.json" ]; then
  echo "not applied: ledger.json not updated" >&2; exit 1
fi
