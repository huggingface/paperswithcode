#!/bin/bash
# Rewrite one Postgres table with VACUUM FULL inside a quiet window, only while the VPS is healthy.
# Usage: guarded_vacuum_full.sh <schema.table> "<start, e.g. 2026-12-10 23:05 UTC>" "<stop, e.g. 2026-12-10 23:55 UTC>"
set -u
table=$1
start=$(date -d "$2" +%s)
stop=$(date -d "$3" +%s)
margin_gb=${MARGIN_GB:-1}
q() { sudo -n -u postgres psql -d paperswithcode_hf -Atc "$1"; }
log() { echo "$(date -u +%FT%TZ) $*"; }
size() { q "select pg_size_pretty(pg_total_relation_size('$table'))"; }
need() { echo $(( $(q "select ceil(pg_total_relation_size('$table') / 1073741824.0)") + margin_gb )); }

log "waiting until $2"
while [ "$(date +%s)" -lt "$start" ]; do sleep 60; done
log "before: $(size) disk $(df -h / | awk 'NR==2{print $4}') (rewrite needs $(need) GB free)"
while [ "$(date +%s)" -lt "$stop" ]; do
  load=$(awk '{print int($1)}' /proc/loadavg)
  mem=$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo)
  disk=$(df --output=avail -BG / | tail -1 | tr -dc '0-9-')
  need_gb=$(need)
  turns=$(q "select count(*) from public.chat_sessions where active_turn_id is not null and active_turn_expires_at > now()")
  if [ "$load" -lt 4 ] && [ "$mem" -ge 3 ] && [ "$disk" -ge "$need_gb" ] && [ "$turns" = "0" ]; then
    log "go: load=$load memGB=$mem diskGB=$disk needGB=$need_gb turns=$turns"
    out=$(mktemp)
    sudo -n -u postgres env PGAPPNAME=guarded_vacuum_full psql -d paperswithcode_hf -v ON_ERROR_STOP=1 \
      -c "set lock_timeout='2s'" -c "vacuum (full, analyze) $table" > "$out" 2>&1 &
    vpid=$!
    sleep 1
    bpid=$(q "select pid from pg_stat_activity where application_name='guarded_vacuum_full' and state='active' limit 1")
    if [ -n "$bpid" ] && sudo -n ionice -c3 -p "$bpid" && sudo -n renice -n 19 -p "$bpid" > /dev/null; then
      log "backend $bpid at idle io / nice 19"
    else
      log "warning: could not lower priority of backend '${bpid}'; vacuum continues at normal priority"
    fi
    if wait "$vpid"; then
      rm -f "$out"
      log "done; after: $(size) disk $(df -h / | awk 'NR==2{print $4}') load $(cut -d' ' -f1-3 /proc/loadavg)"
      exit 0
    fi
    log "attempt failed: $(cat "$out")"
    rm -f "$out"
  else
    log "skip: load=$load memGB=$mem diskGB=$disk needGB=$need_gb turns=$turns"
  fi
  sleep 30
done
log "gave up without a safe window"
exit 1
