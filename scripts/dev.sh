#!/usr/bin/env bash
# Press Prism dev-server helper (see CLAUDE.md "SERVER DISCIPLINE").
#
#   ./scripts/dev.sh start  [port]   throwaway verify instance, NO_SCHEDULER=1 (default 8401)
#   ./scripts/dev.sh status [port]   listening pids + /api/stats summary (any port, incl. 8400)
#   ./scripts/dev.sh stop   [port]   stop the throwaway on that port (refuses :8400)
#   ./scripts/dev.sh restart-main    safe restart of the long-lived :8400 — aborts unless
#                                    /api/stats shows scheduler.running == false
#
# Conventions: :8400 = long-lived main server (scraper ON — hands off),
# :8401 = owner's verify instance, agents pick 8402+ and stop them when done.
# Extra env (e.g. TZ=America/Anchorage for day-gap testing) passes through to start.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python3"
MAIN_PORT=8400

cmd="${1:-help}"
port="${2:-8401}"

[ -x "$PY" ] || { echo "error: $PY not found — run 'uv sync' first" >&2; exit 1; }
case "$port" in *[!0-9]* | '') echo "error: port must be numeric, got '$port'" >&2; exit 1 ;; esac

pids_on() {  # every pid LISTENING on tcp:$1
  lsof -ti "tcp:$1" -sTCP:LISTEN 2>/dev/null || true
}

serve_pids_on() {  # only listeners that are actually `... -m headlines serve`
  local p
  for p in $(pids_on "$1"); do
    ps -p "$p" -o command= 2>/dev/null | grep -q -- "-m headlines" && echo "$p" || true
  done
}

wait_http() {  # wait_http PORT TRIES(x0.5s) — poll /api/stats
  local i
  for i in $(seq 1 "$2"); do
    curl -s --max-time 2 "http://127.0.0.1:$1/api/stats" >/dev/null 2>&1 && return 0
    sleep 0.5
  done
  return 1
}

stats_line() {  # one-line /api/stats summary for PORT (best effort)
  curl -s --max-time 3 "http://127.0.0.1:$1/api/stats" | "$PY" -c '
import json, sys
d = json.load(sys.stdin); s = d.get("scheduler") or {}
print("headlines=%s latest=%s scheduler.running=%s last_cycle=%s"
      % (d.get("headlines"), d.get("latest"), s.get("running"), s.get("last_cycle")))
' 2>/dev/null || echo "(/api/stats not answering)"
}

forbid_main() {
  if [ "$port" = "$MAIN_PORT" ]; then
    echo "error: :$MAIN_PORT is the long-lived main server (scraper ON)." >&2
    echo "       Use './scripts/dev.sh restart-main' — or leave it alone." >&2
    exit 1
  fi
}

case "$cmd" in
  start)
    forbid_main
    if [ -n "$(pids_on "$port")" ]; then
      echo "error: :$port already in use (pids: $(pids_on "$port" | tr '\n' ' '))" >&2
      exit 1
    fi
    log="/tmp/pressprism-dev-$port.log"
    NO_SCHEDULER=1 PORT="$port" nohup "$PY" -m headlines serve >> "$log" 2>&1 &
    if wait_http "$port" 30; then
      echo "up: http://127.0.0.1:$port  (NO_SCHEDULER=1, log: $log)"
    else
      echo "error: no answer on :$port after 15s — check $log" >&2
      exit 1
    fi
    ;;

  status)
    pids="$(pids_on "$port")"
    if [ -z "$pids" ]; then
      echo "down: nothing listening on :$port"
      exit 1
    fi
    tag=""; [ "$port" = "$MAIN_PORT" ] && tag=" (MAIN — hands off)"
    echo "up: :$port$tag  pids: $(echo $pids | tr '\n' ' ')"
    stats_line "$port"
    ;;

  stop)
    forbid_main
    all="$(pids_on "$port")"
    if [ -z "$all" ]; then
      echo "nothing listening on :$port"
      exit 0
    fi
    pids="$(serve_pids_on "$port")"
    if [ -z "$pids" ]; then
      echo "error: listener(s) on :$port ($(echo $all | tr '\n' ' ')) are not 'headlines serve' — refusing to kill" >&2
      exit 1
    fi
    kill $pids
    for i in $(seq 1 20); do
      [ -z "$(pids_on "$port")" ] && { echo "stopped :$port"; exit 0; }
      sleep 0.25
    done
    echo "warning: :$port still listening after 5s — inspect: ps -p $(echo $pids | tr '\n' ' ')" >&2
    exit 1
    ;;

  restart-main)
    port="$MAIN_PORT"
    stats="$(curl -s --max-time 5 "http://127.0.0.1:$MAIN_PORT/api/stats" || true)"
    pids="$(pids_on "$MAIN_PORT")"
    if [ -n "$stats" ]; then
      running="$(printf '%s' "$stats" | "$PY" -c \
        'import json,sys; print(json.load(sys.stdin)["scheduler"]["running"])' \
        2>/dev/null || echo parse-error)"
      if [ "$running" != "False" ]; then
        echo "abort: scheduler.running=$running — scrape cycle in flight (or stats unreadable); retry when idle" >&2
        exit 1
      fi
      echo "scheduler idle — stopping :$MAIN_PORT (pids: $(echo $pids | tr '\n' ' '))"
      kill $pids
      for i in $(seq 1 30); do
        [ -z "$(pids_on "$MAIN_PORT")" ] && break
        sleep 0.5
      done
      if [ -n "$(pids_on "$MAIN_PORT")" ]; then
        echo "error: old server still alive after 15s — NOT relaunching; investigate manually" >&2
        exit 1
      fi
    elif [ -n "$pids" ]; then
      echo "error: :$MAIN_PORT has listeners ($(echo $pids | tr '\n' ' ')) but /api/stats is not answering — investigate manually" >&2
      exit 1
    else
      echo ":$MAIN_PORT not running — launching fresh"
    fi
    mkdir -p output
    nohup "$PY" -m headlines serve >> output/server.log 2>&1 &
    if wait_http "$MAIN_PORT" 40; then
      echo "main server up: http://127.0.0.1:$MAIN_PORT  (scheduler ON, log: output/server.log)"
      stats_line "$MAIN_PORT"
    else
      echo "error: relaunched but no /api/stats answer after 20s — check output/server.log" >&2
      exit 1
    fi
    ;;

  *)
    sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
