# Blocked-outlet relay (residential-IP scrape → server ingest)

**Date:** 2026-07-01  **Status:** approved

## Problem

Production (`pressprism.com`) runs from an OVH datacenter IP. A handful of
publishers hard-block that IP on every cycle (HTTP 403/444, 100% failure),
so prod permanently loses those outlets — and, for single-outlet countries,
whole countries: **Armenia (Armenpress), Libya (Libya Observer), Myanmar
(Irrawaddy)**, plus Le Figaro (France, backed up by Le Monde) and El País
(Spain). The same sites load fine from a residential IP (the local machine).

## Goal

Let a residential-IP machine scrape *only* the blocked outlets and hand the
raw results to the server, which analyzes and stores them exactly like any
other outlet. The server stops wasting cycles on outlets it can't reach.

## Design

Separation of concerns: **the server owns all intelligence** (LLM analysis,
dedup, storage, clustering). **Local is a dumb scraper** — fetch raw headline
text, POST it. No LLM, no local DB writes for this flow.

```
SERVER cycle:  load_sources → split_blocked → scrape+analyze reachable only
                                              (never hits 403/444 outlets)

LOCAL relay:   load blocklist → fetch_candidates() per blocked outlet
                 → POST {outlet,code,country,url,candidates:[raw text…]}
                   to https://pressprism.com/api/ingest  (bearer token)

SERVER /api/ingest:  auth → ingest_candidates(source, candidates)
                       = filter_unseen → process_headlines (LLM)
                       → insert_headline → (pulse refresh in background)
```

An ingested outlet flows through the **same** `ingest_candidates()` path as a
locally-scraped one — it just enters via HTTP instead of a local fetch.

## Components

1. **Blocklist** — `headlines/blocked_outlets.json` (a JSON list of outlet
   names). Lives in the code tree (NOT `data/`, which is excluded from the
   rsync deploy), so it ships with the image; edit + redeploy to change prod's
   skip-list. Read by both sides via `headlines/blocklist.py`
   (`load_blocked`, `is_blocked`, `split_blocked`). Case-insensitive on name.

2. **Server — skip blocked:** `incremental.run_cycle` partitions
   `load_sources()` with `split_blocked()` and scrapes only the reachable set,
   logging how many were skipped.

3. **Server — shared analysis path:** refactor `incremental.process_outlet`
   to extract `ingest_candidates(source, candidates, max_new)` (everything
   after the fetch: dedup → LLM → insert → log). `process_outlet` = fetch +
   `ingest_candidates`.

4. **Server — ingest endpoint:** `headlines/ingest.py`, router `/api/ingest`.
   - `POST /api/ingest` `{outlet, code, country, url?, candidates:[str]}` with
     `Authorization: Bearer <token>` (or `X-Ingest-Token`). Calls
     `ingest_candidates`; on `accepted>0`, refreshes that country's pulse in a
     background thread (event clustering is left to the regular cycle, which
     clusters unassigned every pass). Returns `{received, accepted}`.
   - `GET /api/ingest/block-candidates` (same auth) — outlets prod is *still*
     scraping at ~100% error over the last 24h and not already in the
     blocklist (i.e. newly blocked, candidates to add).
   - Auth token: `INGEST_TOKEN` env or an `ingest.token` file at project root
     (mirrors `resend.api`). Missing/bad token → 401.
   - No nginx change: `/api/` already proxies to the app (api rate-limit zone).

5. **Local relay:** `headlines/relay.py` + CLI `python -m headlines
   scrape-blocked` — reads the blocklist, pulls those outlets' entries from
   `data/sources.json`, `fetch_candidates` each (threaded), POSTs raw. Target
   from `INGEST_URL` (default `https://pressprism.com`), token from
   `INGEST_TOKEN`/`ingest.token`. Also `blocked-report` → hits
   `/api/ingest/block-candidates` and prints the add-candidates.

6. **Schedule:** local cron/launchd every 20 min (matches prod cadence). Fires
   only while the machine is awake/online — acceptable; the relay is idempotent
   (prod's `seen` table dedups) so missed runs self-heal on the next one.

## Secrets & deploy

- `ingest.token` (root file, one line): add to `.gitignore` (secret), keep OUT
  of `.dockerignore` (must bake into the image, like `resend.api`). Same token
  value on local and prod. Add to the rsync `--exclude` list so a redeploy
  never clobbers it.
- Deploy: standard rsync-from-working-tree + `docker compose up -d --build`.
  Put `ingest.token` on the prod host once before building.

## Decisions / caveats

- Local sends **all** scraped candidates (not just new) — it doesn't track
  `seen`; prod's `filter_unseen` dedups. Keeps local dumb.
- **El País** is 100%-blocked on prod but also flaky from local; relaying it is
  neutral-to-positive (local succeeds far more often than prod's 0%). Watch it;
  removable by editing the blocklist. Le Figaro is safe (Le Monde backs up FR).
- Country **pulse** for ingest-only countries is refreshed by the endpoint's
  background thread; **events** fold in on prod's next cycle (already clusters
  unassigned). No schema changes.

## Testing

- Unit (LLM-free): `blocklist` load/split; `/api/ingest` token auth
  (401 on missing/bad, 200 + accepted count on good) with `ingest_candidates`
  stubbed.
- Integration: run a local server instance (`NO_SCHEDULER=1`), POST a sample
  payload, confirm a headline row lands. Then a real `scrape-blocked` against
  the local instance before deploying to prod.

## Out of scope

Auto-maintaining the blocklist (chosen: manual file + report helper); proxy
routing; translation. Removal of an unblocked outlet is manual.
