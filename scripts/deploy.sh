#!/usr/bin/env bash
# One-command prod deploy for pressprism.com — the secret-file excludes are
# baked in so a hand-typed rsync can never clobber prod's keeees.ke/resend.api
# again. (ingest.token and stripe.keys are deliberately NOT excluded: rsync is
# how those shared-value secrets reach the server.)
#
#   ./scripts/deploy.sh            # sanity checks -> rsync -> rebuild -> health
#   ./scripts/deploy.sh --dry-run  # show what would sync, change nothing
#
# Assumes the ssh alias `wh-deploy` (see CLAUDE.md / deploy notes).
set -euo pipefail
cd "$(dirname "$0")/.."

HOST="${DEPLOY_HOST:-wh-deploy}"
DEST="$HOST:/home/cc/pressprism/"
SITE="${DEPLOY_SITE:-https://pressprism.com}"
EXCLUDES=(
  --exclude .git --exclude .venv --exclude data --exclude output
  --exclude '*.log' --exclude keeees.ke --exclude resend.api
  --exclude .claude --exclude .playwright-mcp --exclude .pytest_cache
  --exclude .DS_Store --exclude '__pycache__' --exclude .superpowers
  # Huyu-project live credentials that sit in this working tree — never ship.
  --exclude DEPLOYMENT.md
)

# ---- pre-flight ------------------------------------------------------------
# 1) the three pages must agree on the theme.css cache-buster
versions=$(grep -ho 'theme\.css?v=[0-9]*' \
  headlines/static/index.html headlines/static/country.html \
  headlines/static/about.html | sort -u)
if [ "$(echo "$versions" | wc -l)" -ne 1 ]; then
  echo "ABORT: theme.css ?v= mismatch across pages:" >&2
  echo "$versions" >&2
  exit 1
fi
echo "pre-flight: css version ok ($versions)"

# 2) tests
echo "pre-flight: running tests…"
uv run pytest -q

if [[ "${1:-}" == "--dry-run" ]]; then
  echo "---- DRY RUN (nothing will change) ----"
  rsync -azn --itemize-changes "${EXCLUDES[@]}" ./ "$DEST" | head -60
  echo "---- (truncated) ----"
  exit 0
fi

# ---- deploy ----------------------------------------------------------------
echo "rsync -> $DEST"
rsync -az "${EXCLUDES[@]}" ./ "$DEST"
echo "rebuilding container…"
ssh "$HOST" 'cd /home/cc/pressprism && docker compose up -d --build'

# ---- post-deploy health ------------------------------------------------------
echo "waiting for the app…"
for i in $(seq 1 20); do
  sleep 3
  if curl -sf -o /dev/null "$SITE/api/stats"; then break; fi
  [ "$i" -eq 20 ] && { echo "ABORT: $SITE/api/stats not answering" >&2; exit 1; }
done
for p in / /about /country/FR /robots.txt; do
  code=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$p")
  echo "  $SITE$p -> $code"
  [ "$code" = "200" ] || { echo "ABORT: $p returned $code" >&2; exit 1; }
done
curl -s "$SITE/api/stats" | python3 -c \
  'import json,sys; d=json.load(sys.stdin); print("  healthy: %s headlines · relay: %s" % (format(d["headlines"], ","), d.get("relay")))'
echo "deployed."
echo "reminders: set ALERT_EMAIL in docker-compose env for relay-outage emails;"
echo "gateway nginx XFF fix must use CF-Connecting-IP (site is Cloudflare-proxied;"
echo "plain \$remote_addr would bucket everyone as CF edge IPs — see CLAUDE.md)."
