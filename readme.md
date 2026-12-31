# Press Prism

Countries' mainstream media often tell very different stories about each other, and it's hard to judge what's true. This project continuously collects the headlines from mainstream media of every country — so you can compare them side by side, in English, with unfamiliar people and organizations explained, and see at a glance what each country cares about right now.

## How it works

1. **Sources** — `data/sources.json` is a curated list of 180+ mainstream outlets (government-led or independent) covering ~160 countries, each with homepage URL and language.
2. **Scrape** — [Scrapling](https://github.com/D4Vinci/Scrapling) fetches each homepage and heuristics extract candidate headlines. Sites that block bots (403/Cloudflare) are automatically retried with a stealth headless browser (run `uv run scrapling install` once to set it up).
3. **Analyze** — a free FactLab-hosted DeepSeek model, with MiniMax as fallback, processes each outlet's new candidates in one batched call:
   - filters out navigation/ads, keeping genuine headlines
   - classifies into IPTC Media Topics categories (the standard news classification)
   - recognizes people/organizations/places and explains their identity ("RN" → "Rassemblement National, far-right French political party")
   - translates to English, rewritten so identities are explicit ("Macron meets Xi" → "French President Emmanuel Macron meets Chinese President Xi Jinping")
   - scores extra aspects: **tone** (positive/neutral/negative), **scope** (domestic/foreign), **frame** (national pride & achievement, conflict & threat, criticism & blame, …), and **countries mentioned**
4. **Store** — everything goes into SQLite (`data/headlines.db`): headlines with all aspects, per-country "pulse" summaries, a scrape log, and a `seen` table of every candidate ever scraped.
5. **Serve** — a FastAPI server re-scrapes all outlets every 20 minutes (configurable) and serves a front page of country cards: pulse summary ("what this country cares about right now"), theme tags, tone bar, dominant frames; click a country for its full headlines.
6. **World events map** 🗺️ — headlines from different countries reporting the same story are clustered into umbrella *events* ("2026 FIFA World Cup", "US-Iran nuclear deal talks"; opposite opinion-waves are kept as separate events). The map view ranks events by coverage — most reported on top — and tapping one lights up every country covering it, colored by the tone of that country's coverage (who cheers, who scowls). A mode switch repaints the map as a choropleth of any value axis, so you can see the countries' values directly. A **connections** lens 🕸️ draws the strongest who-mentions-whom ties as visible arcs between countries — width is mention volume, color the dominant tone; hovering an arc shows both directions ("FR→RU 96 · RU→FR 51"), and clicking a country isolates its ties.
7. **History** 🕰️ — everything is timestamped, and the whole UI (country cards, events, map, drill-downs) can be filtered to today, any single day, the last 7 days, or 30 days. Country pulses are archived in `pulse_history` each time they refresh, so historical views show the pulse as it was then. All day boundaries are local time.
8. **Trends** 📈 — what they cared about, period by period: day-by-day, week-by-week, or month-by-month columns (whole world or one country), each listing the period's top events and categories with change badges — 🆕 new obsession, ▲ rising, ▼ fading vs the previous period. Click any event to open it on the map.
9. **Find my soul country** 💞 — a just-for-fun quiz on the front page. Seven questions probe your news taste (favorite sections, storylines) and your **values** — is it OK to roast the leader? individual lives or collective glory? tradition or skyscrapers? — and match you against each country's media-projected value profile. Every country is scored by the LLM on five 0–10 value axes (critical voice, individualism, openness, tradition, optimism), judged from its actual headlines *and* its press-freedom reality, so state-mandated cheerfulness doesn't pass for optimism and freedom-lovers don't get matched to propaganda states. Matching itself is pure database math — zero LLM tokens per quiz.

**Token saving:** a scraped candidate is sent to the LLM at most once ever — its hash is recorded in the `seen` table, so re-scraping an unchanged homepage costs zero tokens. Pulses are regenerated only for countries that received new headlines.

**Big-data clustering (hybrid embeddings + LLM):** every headline gets a local embedding (fastembed/bge-small, zero tokens, no API). A new headline that lands ≥0.80 cosine-similar to an existing event centroid is auto-assigned by pure vector math; only the leftovers go to the LLM, and each prompt lists just that batch's nearest-neighbor candidate events (not the whole event catalog), so prompts stay small even with months of history. Event merging is embedding-proposed (centroid pairs ≥0.82) and LLM-confirmed, which keeps stance-split events ("praise of X" vs "criticism of X") from collapsing — they embed nearly identically but mean opposite things.

## Setup

API keys are read from `keeees.ke` (one `KEY=value` per line) or environment
variables. `FACTLAB_API_KEY` selects the free OpenAI-compatible FactLab endpoint
(`https://gpt.fact-lab.work/v1`, model `deepseek-v4-flash`); MiniMax remains the
fallback. The original `api.deepseek.com` provider is intentionally not present
and cannot be selected even if an old key remains in the environment. Override the
new defaults with `FACTLAB_BASE_URL` and `FACTLAB_MODEL`. If that model is no
longer in the free account pool, the adapter reads `/v1/models`, caches the
first advertised replacement, and retries automatically. MiniMax uses
`MINIMAX_API_KEY` and defaults to
`https://studyhuyu.com/llm/v1` / `minimax-m3`.

```sh
uv sync
uv run scrapling install   # once, for the stealth browser fallback
```

## Usage

```sh
# Run the server + background scraper, then open http://127.0.0.1:8400
uv run python -m headlines serve

# One incremental scrape cycle into the database (no server)
uv run python -m headlines cycle
uv run python -m headlines cycle -c CN -c RU

# Legacy one-off run to a JSON file in output/
uv run python -m headlines scrape -c CN -c "United States"

# Import a legacy JSON file into the database (backfills aspects + pulses)
uv run python -m headlines seed output/headlines_<stamp>.json

# Cluster any not-yet-clustered headlines into events (one-off backfill;
# the server does this automatically each cycle)
uv run python -m headlines events
```

Environment knobs: `SCRAPE_INTERVAL_MIN` (default 20), `PORT` (default 8400), `NO_SCHEDULER=1` (serve without background scraping). LLM resilience: `LLM_MAX_RETRIES` (default 5 — rounds, each trying every provider once), `LLM_BACKOFF_BASE` (default 2s), `LLM_BACKOFF_MAX` (default 60s) — transient failures (rate-limit/429 "engine overloaded", 5xx, timeouts) are retried with exponential backoff + jitter; auth/bad-request errors fail fast. A failed FactLab call opens a process-wide circuit for `FACTLAB_FAILURE_COOLDOWN` seconds (default 600), so subsequent batches go straight to MiniMax before FactLab is probed again.

## Accounts & paywall

Sign-in is passwordless **magic-link**: enter an email, get a one-time link, receive a signed-cookie session (`wh_session`). No third-party auth dependency — tokens are HMAC-signed (stdlib).

A **paywall** can gate the historical archive: free callers see the last `FREE_WINDOW_DAYS` (default 7), paid users see all of it. Enforcement is server-side — every data route clamps its time window — so it can't be bypassed from the browser.

- `PAYWALL_ENABLED` — default **off** (the whole site is free). Set `1` to turn the archive paywall on.
- `FREE_WINDOW_DAYS` (default 7) — how much recent history free callers get.
- `BASE_URL` (default `http://127.0.0.1:8400`) — used to build magic links; set to your domain in prod.
- `SESSION_SECRET` — signing key. If unset, a random one is generated and persisted to `data/.session_secret` (gitignored).
- `SESSION_TTL_DAYS` (default 30), `MAGIC_LINK_TTL_MIN` (default 30), `SESSION_COOKIE` (default `wh_session`), `COOKIE_SECURE` (set `1` behind HTTPS).
- Email delivery (optional): `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`, `SMTP_STARTTLS` (default on). If no `SMTP_HOST` is set, the magic link is logged server-side and returned in the API response (`AUTH_DEV_MODE`, auto-on without SMTP) so the flow is testable before email is wired — **turn this off in production.**

Subscriptions are stored on the `users` table (`is_subscribed`) and driven by **Stripe** (`headlines/billing.py` — no Stripe SDK, stdlib HMAC + urllib only):

- Checkout is a Stripe **Payment Link**. Signed-in unpaid users get it as `upgrade_url` in `/api/auth/me` (and the paywall banners link it), with `client_reference_id=<user id>` and their email prefilled so the webhook can match the account.
- `POST /api/stripe/webhook` (signature-verified, exempt from the rate limiter) handles `checkout.session.completed` (grants + stores the Stripe customer id) and `customer.subscription.created/updated/deleted` (renewals, dunning, cancellation — `active`/`trialing`/`past_due` keep access). The Stripe dashboard's webhook endpoint must point at `https://pressprism.com/api/stripe/webhook`.
- Settings load env-first, then `keeees.ke`, then `stripe.keys` at the project root (gitignored; KEY=value lines): `STRIPE_WEBHOOK_SECRET`, `STRIPE_PAYMENT_LINK`, and `STRIPE_API_KEY` (a restricted key, stored for future API work — the webhook flow never calls Stripe).

Manual override — also the repair path when a paid checkout matches no account (the webhook logs the customer id):

```sh
uv run python -m headlines sub you@example.com            # grant
uv run python -m headlines sub you@example.com --revoke    # revoke
```

## Admin management page

`ADMIN_EMAILS` (env or `keeees.ke`, comma-separated) names the accounts that count as administrators — empty (the default) means no admins and the whole surface is off. Admins sign in like anyone else; their account menu then shows a **Management** link to `/admin`: all accounts (created date, verified, member, password set, language, favorited countries) plus backend health — scheduler, relay, database size, and the rate limiter's busiest API clients of the last hour with their 429 counts. Non-admins get a 404 for `/admin` and a 401/403 from `/api/admin/*`; admin status can only come from the setting, never from the API.

## Data model (SQLite)

- **headlines** — hash (dedupe key), country/code/outlet, original text + language, English identity-aware rewrite, IPTC category, tone, scope, frame, countries_mentioned (JSON), entities (JSON: name/type/identity), first/last seen.
- **seen** — hash of every candidate ever scraped; the LLM token-saving filter.
- **country_pulse** — per country: one-line summary of what its media cares about now, theme tags, a worldview sentence, and 0–10 scores on five value axes (critical_voice, individualism, openness, tradition, optimism). Refreshed together with the pulse, only when a country gets new headlines.
- **scrape_log** — per outlet per cycle: candidates found, new ones, accepted, errors.

## API

- `GET /api/overview` — all countries with counts, tone distribution, top categories/frames, pulse, themes.
- `GET /api/country/{code}` — latest headlines for one country, full detail.
- `GET /api/stats` — global totals and scheduler state.
- `GET /api/events` — ranked events with per-country coverage counts and tone; `GET /api/event/{id}` — one event's headlines grouped by country.
- `GET /api/values` — every country's value-axis scores and worldview (powers the map choropleth).
- `GET /api/trends?unit=day|week|month&code=XX` — per-period top events (with new/up/down change badges) and categories, for the world or one country.
- Most endpoints accept `since`/`until` (`YYYY-MM-DD`, local days) for time filtering.
- `POST /api/match` — quiz matching: `{categories: [...], frames: [...], values: {critical_voice: 0-10, ...}}` → ranked countries with match %, shared-value reasons, and worldview.
- `GET /api/admin/overview` — admin only (`ADMIN_EMAILS`): all accounts with favorites, DB size, rate-limiter state.
