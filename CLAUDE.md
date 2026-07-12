# Press Prism — operational rules

FastAPI + SQLite + vanilla-JS news-comparison site, live at pressprism.com.
Product/API/env-knob reference: `readme.md`. This file is dev-workflow discipline — read before running or editing anything.

## Map
- `headlines/` — package: `server.py` (routes + in-process scrape scheduler), `country_detail.py`, `worldgraph.py`, `ratelimit.py`, `auth.py`, `admin.py` (ADMIN_EMAILS-gated /api/admin + /admin page), `billing.py` (Stripe Payment Link + /api/stripe/webhook), `ingest.py`, `db.py`, `llm.py`, scrape pipeline (`scraper.py`, `pipeline.py`, `incremental.py`), `events.py`, `relay.py`, `config.py`.
- `headlines/static/` — no-build front end: `index.html` (front page), `country.html`, `about.html`, `theme.css` (design system), `continents.json`, vendored `d3`/`topojson`/`fingerprintjs`, self-hosted fonts in `fonts/`.
- `tests/` — pytest suite (117 tests; keep green).
- `data/headlines.db` — LIVE SQLite DB (~137k headline rows), written by the running server. Inspect read-only: `sqlite3 "file:data/headlines.db?mode=ro" "SELECT ..."`.
- `deploy/` — reference copies of the prod nginx site confs. `Dockerfile` + `docker-compose.yml` = prod runtime.

## Commands
- Tests: `uv run pytest -q` — must stay green.
- Server: `uv run python -m headlines serve`. Env knobs: `PORT` (default 8400), `NO_SCHEDULER=1` (serve without scraper), `HOST`, `SCRAPE_INTERVAL_MIN` (default 20), `RATE_LIMIT_DISABLED=1`.
- Throwaway instances / safe main restart: `./scripts/dev.sh` (see below).

## SERVER DISCIPLINE (critical)
- The long-lived dev server on **:8400** runs WITH the scraper scheduler (weeks of uptime, in-flight scrape cycles, writes the live DB). Never kill or restart it casually.
- Restart :8400 only in an idle window — `curl -s http://127.0.0.1:8400/api/stats` must show `scheduler.running == false` — then relaunch exactly, from repo root:
  `nohup .venv/bin/python3 -m headlines serve >> output/server.log 2>&1 &`
  `./scripts/dev.sh restart-main` does all of this with the idle-check built in.
- For ANY verification, use a throwaway instance instead: `./scripts/dev.sh start <port>` (= `NO_SCHEDULER=1 PORT=<port> .venv/bin/python3 -m headlines serve`, logs to `/tmp/pressprism-dev-<port>.log`). Agents pick **8402+** (:8401 is the owner's verify instance) and `./scripts/dev.sh stop <port>` when done.
- Static files are served from disk per request (StaticFiles mount + FileResponse) → HTML/CSS/JS edits are live immediately on every running instance. **Python edits need a process restart** — a running server predates routes added after it started (this caused a prod-visible 404 once). Frontend-live + backend-stale makes a half-deployed change look like a backend bug; check process start time vs `.py` mtimes before trusting live behavior.

## Cache rule (theme.css)
Pages link `/static/theme.css?v=N`. On EVERY theme.css edit, bump N in **index.html, country.html AND about.html together**, or browsers (and Playwright) keep stale CSS — StaticFiles sends no Cache-Control. Inline `<style>` blocks never have this problem.

## Design system
- `theme.css` is the single source of tokens/components. `--sans` Inter = UI and ALL numbers/heroes/stats; `--serif` Spectral = editorial accents only, never numerals.
- Fonts are self-hosted in `static/fonts/` (Inter 400–700, Spectral roman+italic) — no external font/CDN requests anywhere.
- Chart/tone colors are dataviz-validated: tone `--pos #26ac80` / `--neu #6e7a92` / `--neg #e0596b` (theme.css), continent ring palette = `CONTINENT_COLOR` in index.html. Any NEW chart hue must pass the dataviz skill's validator before shipping.

## Front-end discipline (no framework — these conventions are the framework)
- All dynamic text through `esc()`; country codes interpolated into onclick/href only via `safeCode()` (index.html; the `/country/{code}` route is regex-gated server-side).
- Day math anchors on server-reported `access_dict.today`, never the browser clock (dev host is JST, DB timestamps are UTC `Z`, prod viewers can sit a calendar day away from the server).
- Loading states: skeleton rows on first paint only; `.stale` opacity-hold on refetch — never re-flash skeletons over existing data.
- z-layer ladder (index.html styles + theme.css): camps overlay 28 < drawer scrim/panel 31/32 < `.scrim` (auth/quiz modals) 44 < `.tip` tooltips 50. Slot new layers into this ladder, don't invent values.
- `tests/test_static_fingerprint_wiring.py` greps index.html for the literal `<script src="/static/fingerprintjs.min.js"></script>` and `DEVICE_FINGERPRINT` wiring — don't remove or reformat those lines.

## Rate limiter
`headlines/ratelimit.py`: `/api/*` at 150/min + 2500/hr per client IP; `/api/ingest` (authed relay) and `/api/stripe/webhook` (signature-authed) exempt. `RATE_LIMIT_DISABLED=1` for load-ish local testing. Binding trusts the FIRST `X-Forwarded-For` entry only when the direct peer is loopback/private.

## Playwright verification recipe
- Drive a throwaway :84xx instance; never point tests at :8400/:8401.
- `page.goto()` to an identical or hash-only-different URL is a same-document navigation — NO reload, old JS and state persist (the phantom-state trap). Call `page.reload()` whenever a fresh boot matters.
- Wait on real DOM signals (card/row counts appearing), never sleeps.
- To reproduce prod's server-vs-viewer day gap: start the instance with a lagging TZ, e.g. `TZ=America/Anchorage ./scripts/dev.sh start 8402` — server day logic follows process TZ, browser stays JST.

## Deploy (pointer level — full details in memory note `headlines-deployment.md`)
- Prod deploys from the LOCAL WORKING TREE, not GitHub:
  `rsync -az --exclude .git --exclude .venv --exclude data --exclude output --exclude '*.log' --exclude keeees.ke --exclude resend.api ./ wh-deploy:/home/cc/pressprism/`
  then `ssh wh-deploy 'cd /home/cc/pressprism && docker compose up -d --build'`.
- The two secret excludes are MANDATORY: both files also exist on the server with prod values; rsync ignores .gitignore, so a plain sync overwrites prod secrets.
- pressprism.com is Cloudflare-PROXIED, so the gateway's `$remote_addr` is a CF edge IP. The pending gateway XFF fix must therefore come from `CF-Connecting-IP` (realip module trusting CF ranges, or `proxy_set_header X-Forwarded-For $http_cf_connecting_ip`) — NOT plain `$remote_addr`, which would collapse every visitor into shared CF-edge rate-limit buckets. The current `$proxy_add_x_forwarded_for` append lets clients forge their bucket (first-entry trust).
- `pytest.ini` stays out of `pyproject.toml` on purpose (editing pyproject busts the Dockerfile's slow browser-install layer) — don't merge it.

## Multi-agent etiquette
- Parallel agents must have file-disjoint scopes; `index.html`/`theme.css` are hot files — confirm ownership before editing.
- Agents use ports 8402+; never touch :8400/:8401; kill your throwaway instance when done.
- No git mutations (add/commit/push/branch) unless explicitly asked.

## Secrets — never commit, print, or rsync-overwrite
`keeees.ke` (LLM keys), `resend.api` (email key), `ingest.token` (relay bearer), `stripe.keys` (Stripe webhook secret + restricted key + payment link), `data/` (live DB + `.session_secret`) — all gitignored. `resend.api`, `ingest.token` and `stripe.keys` are intentionally NOT in `.dockerignore` (baked into the prod image); `keeees.ke` and `data/` are host-mounted in prod. Project memory notes (deploy topology, outage history, health-check recipes) live in `~/.claude/projects/-Users-bbtiger-cc-headlines/memory/`.
