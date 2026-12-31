# Press Prism — Monetization & Growth Proposal

*Prepared 2026-07-13. Numbers from prod (`pressprism.com/api/stats`) and the codebase as of this date.*

---

## TL;DR

1. **Nothing can be paid for today.** The Stripe flow is fully built and tested in the repo, but it is not deployed: `POST /api/stripe/webhook` returns 404 on prod and `PAYWALL_ENABLED` is off. Launching payments is a deploy + a Stripe-dashboard setting + one env flag.
2. **What's for sale is the archive, and it compounds.** Free users get the last 7 days; members get everything back to mid-June 2026. The archive grows ~5–8k analyzed headlines/day across 161 countries, so the paid tier literally gets more valuable every day — a genuine "appreciating asset" subscription. No competitor gates by time-depth (Ground News gates features), so this is differentiated and defensible.
3. **Recommended price: one Member tier at $49/yr (~$4/mo), annual-first**, monthly at $6 if offered, 7–14-day trial plus a launch promo. This sits in the niche's proven utility cluster (Particle $2.99, Ground News Premium ≈$3.33 effective, NewsGuard $4.95) and matches the BBC's mass-market $49.99/yr anchor.
4. **Search visibility is currently near zero, and two of the causes are cheap to fix.** Cloudflare is 403-blocking GPTBot/ClaudeBot/PerplexityBot at the edge (verified today); robots.txt disallows `/api/`, which blocks Google's renderer from the JSON that populates every page; and all ~160 country pages serve an identical `<title>Country · Press Prism</title>` shell. Fixes are ranked below — the keystone is server-rendering each page's head + a small content block.
5. **Promotion should sell the instrument, not "fixing media bias."** HN history is unambiguous: ~15 "unbiased news" launches scored 1–5 points; Kagi News (calm reading of world news) got 942 and a bill-traceability data tool got 219. The winning frame: *"I scrape 100+ countries' front pages every 20 minutes and compare how they cover the same story."*

---

## 1. Where the payment part is

### What exists (in the repo, tested, committed)

- **Checkout**: Stripe **Payment Link**. A signed-in, unpaid user gets `upgrade_url` from `/api/auth/me` — the link carries `client_reference_id=<uid>` and prefills their email. Paywall banners on the front page and country pages surface it.
- **Fulfillment**: `POST /api/stripe/webhook` (`headlines/billing.py`, stdlib-HMAC signature verification, no Stripe SDK). `checkout.session.completed` grants `users.is_subscribed` and stores the customer id; `customer.subscription.*` events keep status in sync through renewals, dunning (`past_due` keeps access), and cancellation.
- **Enforcement**: `auth.clamp_window` server-side on every time-windowed route — overview, country pages/paging/day-counts/mention-graph, world graph, events, event detail, trends. Free callers are clamped to `FREE_WINDOW_DAYS` (7); it cannot be bypassed from the browser.
- **Repair path**: `uv run python -m headlines sub <email> [--revoke]`.

### What is NOT live (verified today)

| Check | Result |
|---|---|
| `POST https://pressprism.com/api/stripe/webhook` | **404** — billing.py not in the deployed image |
| `paywall_enabled` in prod `/api/auth/me` | **false** |
| Stripe dashboard webhook endpoint | not yet pointed at `https://pressprism.com/api/stripe/webhook` |
| Paying customers | 0 (pre-revenue) |

### Payments launch checklist (about an hour, in order)

1. Deploy the working tree (`scripts/deploy.sh`) — bakes `stripe.keys` and `billing.py` into the image.
2. In the Stripe dashboard: create the webhook endpoint → `https://pressprism.com/api/stripe/webhook`, subscribe to `checkout.session.completed` + `customer.subscription.*`, confirm the signing secret matches `stripe.keys`.
3. Test end-to-end in Stripe test mode: checkout → webhook grant → `is_paid: true` → archive unclamps; then cancel → access revoked at period end.
4. Flip `PAYWALL_ENABLED=1` (+ confirm `BASE_URL=https://pressprism.com`, `COOKIE_SECURE=1`) — **but only after the SEO paywall markup (§4, P7) is in place**, and ideally after the launch push (§5) has run while the site is fully free.

---

## 2. What's being sold — and does it compound?

**The asset**: the analyzed archive. As of today: **~240k headlines, 161 countries, ~180 outlets** (5 IP-blocked outlets arrive via the residential relay), every 20 minutes, each headline translated, tone/frame/scope-scored, and entity/country-linked. Archive starts mid-June 2026 and grows ~5–8k headlines/day.

**Yes, it compounds — by construction.** The free window is a *rolling* 7 days; everything older accrues to members only. Concretely, each passing month makes these member-only views deeper:

- day-by-day time travel (any past day's map, cards, and headlines as they were);
- week/month **trends** ("what did Japan obsess over in June?") — meaningless without depth;
- long-range country-relationship graphs (who warmed to whom over a quarter);
- historical pulses (`pulse_history` keeps each country's snapshot at refresh time).

**The honest weakness**: the archive is one month old. At launch the member tier is "7 days vs 5 weeks" — real, but thin. That argues for launching the paywall *soon and cheap* rather than later and expensive: the price buys a stake in an archive that will be 6 months deep by January, and early members can be grandfathered at the launch price (a classic loyalty lever). The alternative — waiting until the archive is "worth it" — forfeits months of habit-building and list-building.

**Competitive context** (full research in appendix sources): Ground News gates *features* (ownership data, self-analytics) at $9.99–$99.99/yr; Tangle gates its 2,000-edition *archive* at $59/yr (71k payers, $4.15M/yr — the proof that archive-gating converts); AllSides/Verity/Kagi News are free-or-subsidized. Nobody in the compare-coverage niche gates by *time window* — Press Prism would own that position. Raw-data alternatives (GDELT, Media Cloud) are free, so the pitch must be curation + comparability + UI, never "data access."

---

## 3. Reliable value categories

A stable, plain-language taxonomy of what users get — usable verbatim on a pricing page, the about page, and the paywall banners. The free tier is the habit; the member tier is the memory.

| Category | What it is | Free | Member |
|---|---|---|---|
| **Today's world, live** | The map, events, country cards & pulses, connections lens — refreshed every 20 minutes from ~180 outlets in 161 countries | ✅ full, always | ✅ |
| **The soul-country quiz** | The just-for-fun values quiz (top of the acquisition funnel — keep free forever) | ✅ | ✅ |
| **The time machine** | Any past day, replayed: that day's map, events, headlines, pulses | last 7 days | ✅ back to June 2026, growing daily |
| **Trends & trajectories** | Week-by-week / month-by-month columns of each country's (or the world's) obsessions, with rising/fading badges | 7-day slice | ✅ full range |
| **Relationship history** | Who-mentions-whom graphs and tone between countries, over any window | 7-day slice | ✅ full range |
| **(Later) The workbench** | CSV/API export, saved views, weekly email digest | — | future "Analyst" tier |

**Pricing recommendation** (from competitor + willingness-to-pay research):

- **One tier: "Member" — $49/yr, quoted as ~$4/mo billed annually.** Monthly, if offered, $6/mo so annual is obviously better (the Ground News/Tangle/Kagi pattern). Reuters Institute DNR 2025: only 18% pay for any news; the one proposition non-payers find attractive is "multiple news providers for a reasonable price" — which is almost literally this product's pitch.
- **7–14-day free trial + a launch promo** (e.g., founding-member $39/yr, price locked). API/Poynter data: 45% of news-sub conversions are promotion-triggered; the industry's real average acquisition price is ~$3/mo.
- **Hold a ~$99/yr "Analyst" tier in reserve** (export/API/digest) — mirrors Ground News Vantage as the power-user ceiling; don't build it until members ask.
- **Copy framing**: agency, not ideology. "160 countries' front pages, for the price of none of them." "Watch a year of framing shift." Avoid "unbiased/fight misinformation" — it underperforms everywhere (HN data, and every free competitor uses purity rhetoric without revenue to show for it).

---

## 4. Search visibility: audit and proposals

### Audit — verified 2026-07-13

| # | Finding | Severity |
|---|---|---|
| A1 | **Cloudflare 403-blocks AI crawlers at the edge**: GPTBot, ClaudeBot, PerplexityBot all get 403 on `/` (Googlebot gets 200). Likely the July-2025 CF default AI-crawler block. ChatGPT/Claude/Perplexity cannot see the site at all. | Critical |
| A2 | **robots.txt disallows `/api/`** — but every page's content is fetched from `/api/*` by JS, so Google's renderer is barred from the data and renders every page as an **empty shell**. Identical empty shells → Google dedups them → country pages go unindexed. The rule meant to protect the API quietly defeats indexing. | Critical |
| A3 | **Client-side rendering only.** Even unblocked, AI crawlers (GPTBot/ClaudeBot/PerplexityBot — none execute JS) see an empty `<div>`. Bing renders JS unreliably, and ChatGPT search leans on Bing's index. | Critical |
| A4 | **All country pages are one page to a crawler**: static `<title>Country · Press Prism</title>`, no meta description, no canonical; the real title is set by JS after data loads. | High |
| A5 | **No sitemap.xml** (404), no Search Console/Bing WMT submission trail, no structured data, and **no `og:image`** — shares on any social platform render bare. | High |
| A6 | `/country/{code}` returns 200 for *any* two letters (`/country/QQ` = valid page shell) — soft-404 / duplicate risk. | Medium |

### Proposals, ranked by impact-for-effort

> **Status 2026-07-15**: P0b, P1, P2, P3, P5, P6 (static og-card), P7 and P8
> are implemented (`headlines/seo.py` + route wiring, covered by
> `tests/test_seo.py`) and **DEPLOYED to prod** — verified live: sitemap.xml,
> rich country titles, robots allows, og-card, 404 on unknown codes, and
> `/api/stripe/webhook` now answers 400 (was 404) so §1's Stripe dashboard
> steps are unblocked. Still open: P0a (Cloudflare AI-crawler unblock) and
> P4 (Crawler Hints) — owner dashboard toggles.

| Prio | Proposal | Effort |
|---|---|---|
| **P0a** | **Cloudflare dashboard: allow AI crawlers.** Check AI Crawl Control / Bot settings; unblock GPTBot, OAI-SearchBot, ClaudeBot, Claude-SearchBot, PerplexityBot; confirm no CF-managed robots.txt injection and no SBFM challenges on verified bots. | minutes |
| **P0b** | **robots.txt: allow the read-only GET API routes pages fetch during render** (`/api/overview`, `/api/country/`, `/api/events`, `/api/stats`, `/api/values`, `/api/trends`, `/api/worldgraph`…), keep POST/auth/admin/ingest disallowed. Becomes belt-and-braces once P1 ships. | minutes |
| **P1** | **Server-render each page's head + a content block** (the keystone; nothing else fully works without it). FastAPI already has all data locally. Per route, inject into the shell before serving: unique `<title>` and meta description **with live numbers** ("Germany news today: 214 headlines from 3 outlets, tone & framing — Press Prism"), self-canonical, OG tags, JSON-LD, plus a minimal crawlable block — `<h1>`, one data-driven intro sentence, the current top ~20 headlines as real `<a>` links, and a country link index. Existing JS hydrates over it unchanged. Fixes Google dedup + Bing + AI crawlers in one move. | ~1 day |
| **P2** | **Crawlable internal links**: a server-rendered country index (front-page footer or `/countries`), breadcrumbs on country pages, neighbor/continent cross-links. The d3 map's click handlers are invisible to every crawler. | hours |
| **P3** | **sitemap.xml** (index + per-country entries, honest per-country `lastmod` = last significant change, daily granularity; no changefreq/priority) + submit to Google Search Console and Bing Webmaster Tools. | hours |
| **P4** | **Enable Cloudflare Crawler Hints** (free IndexNow → Bing → ChatGPT's index). Don't touch Google's Indexing API (restricted; 2025 crackdown). | one toggle |
| **P5** | **Structured data** (ride along with P1): `Organization` + `WebSite` (home), per-country `CollectionPage` with `about` → `Country` (+ Wikidata `sameAs`), `BreadcrumbList`, `ItemList` of visible headlines, `dateModified`; `Dataset` markup on /about for the archive. **No** `NewsArticle` (not our content), no FAQPage/SearchAction (dead). | ~½ day |
| **P6** | **og:image**: static branded card sitewide now; later generate per-country/per-event cards (this powers §5's share loop). Visible "Updated {time}" on pages, consistent with `dateModified`/`lastmod`. | ½–1 day |
| **P7** | **Before flipping PAYWALL_ENABLED**: paywalled-content markup (`isAccessibleForFree: false` + `hasPart`/`cssSelector` on gated sections), serve full content to verified Googlebot, keep the current-day view free. This is the sanctioned way to index a paywalled archive without cloaking penalties (WSJ lost ~44% of search traffic skipping it). | ½ day |
| **P8** | Hygiene: 404 unknown country codes (validate against real codes, not just `[A-Za-z]{2}`); make JS empty/error states return real 404s or `noindex` for data-less countries. | hours |

**Why this matters doubly in 2026**: AI answers now carry 12–18% of informational queries, AI-cited content skews fresh (recently-updated pages cited ~3.2× more), and "how did country X's media cover Y" is a query class with almost no competition beyond GDELT. A stat-dense, server-rendered country page updated every 20 minutes is close to the ideal AI-citation target — once the crawlers can actually see it (A1–A3).

---

## 5. Promotion plan

### The framing rule (strongest single research finding)

HN's archive: ~15 "unbiased news aggregator / bias fixer" Show HNs scored 1–5 points. What scored: **Kagi News, 942 points** (calm, structured world-news reading), **Govbase, 219** (traceability data instrument). Sell the *instrument and the dataset*, never the ideology. Titles that fit:

> "Show HN: I scrape 100+ countries' front pages every 20 minutes and compare how they cover the same story"
> "Show HN: A live map of what every country's newspapers are cheering and scowling at"

Avoid: "unbiased," "fight misinformation," "AI-powered."

### Sequence

**Phase 0 — prerequisites (this week, before any launch):**
- SEO P0–P3 + og:image (P6) shipped — launch traffic must land on shareable, indexable pages.
- Reliability: the scraper-hang watchdog (§6) and an external freshness alert. A frozen pipeline during the launch spike would be fatal to first impressions.
- Stripe live in test mode (§1 checklist), paywall still **off** — launch while everything is free.

**Phase 1 — launch week (Tue–Thu, 9:00–12:00 ET):**
1. **Show HN** with the title formula above; first-person maker comment: why, the scraping/LLM/SQLite pipeline, one honest limitation. If it stalls, email hn@ycombinator.com for a second-chance pool slot (routinely granted — effectively 2–3 shots).
2. **r/InternetIsBeautiful** (17M members) — the no-signup free map qualifies today; one shot per site, so fire it **before** the paywall visibly hardens.
3. **Product Hunt** same day (expect badge + backlinks more than users) + free directories (Uneed, Peerlist, Microlaunch, Fazier, Indie Hackers).

**Phase 2 — repeatable loops (ongoing, ~2–4 hrs/week):**
- **Event screenshot packs**: during each big news moment, "how N countries' front pages covered this" — Bluesky (OSINT community lives there now; ask starter-pack curators for inclusion), manual X, and the relevant country subreddits ("here's how the world's papers covered [your country's event]"). Ground News built its entire brand on the left/right version of this; the *international* version is unclaimed at indie scale.
- **[OC] r/dataisbeautiful + r/MapPorn** one finding per major event (plain descriptive titles; source+tool in a top comment; US-politics only on Thursdays ET on DIB).
- **Self-labeled Bluesky bot**: daily "most divergent story of the day" with tone map (free API, explicitly allowed; skip X automation — $0.20/URL post).
- **Blog the engineering war stories** (Cloudflare TLS-fingerprint relay, scraping 180 outlets, SQLite at 240k rows) → HN/lobste.rs as normal posts; these are repeatable non-launch shots.

**Phase 3 — earned media & institutions (weeks 2–6):**
- **Open daily dataset** (GitHub/HF: country × story × tone CSV, aggregate teaser while the archive stays paid) → pitch **Data Is Plural** (jsvine@gmail.com — the dataset newsletter every data journalist reads). This also makes Press Prism the *citable source*, the GDELT play.
- **IJNet pitch** (ijnet.org/en/pitch-to-ijnet): they explicitly solicit "journalism tools we haven't covered" and pay $200 — the single highest-probability earned-media hit.
- **Nieman Lab**: pitch a *finding* ("we measured which countries' front pages ignored X"), not the product.
- **FlowingData** (short personal email to Nathan Yau with one arresting graphic) + **Sidebar** (sidebar.io/submit) + a "how I built it" piece for **Nightingale** (DVS).
- Diarize the **Information is Beautiful Awards** 2026/27 entry window.

**Phase 4 — slow moats:**
- **Educator kit**: one free "compare two countries' front pages" lesson plan + permanent free educator access (the AllSides-for-Schools / Ground News Education playbook) → .edu backlinks and durable word-of-mouth.
- **Quiz share loop**: per-result OG image ("My soul country is Uruguay") linking back to that country's pulse page — the general-audience viral asset.
- Small geopolitics YouTubers/streamers: free member accounts in lieu of Ground News-style paid sponsorships.

### Top 10 actions, $0 budget, ranked

1. Fix A1+A2 (Cloudflare AI-crawler block + robots.txt) — minutes, unblocks everything downstream.
2. Ship P1 server-rendered pages + og:image — the keystone for both SEO and every share loop.
3. Show HN with the instrument framing.
4. r/InternetIsBeautiful while free & no-signup.
5. Per-event share pages with OG images (turns every news moment into distribution).
6. Open daily dataset → Data Is Plural pitch.
7. IJNet pitch.
8. Bluesky presence + daily divergence bot + event screenshot packs.
9. [OC] r/dataisbeautiful / r/MapPorn per major event.
10. Sitemap + GSC/Bing WMT + Crawler Hints (compounding background gains).

---

## 6. Reliability prerequisites (found during this review)

The scrape pipeline froze in **three places within 24 hours**, all in the same stealth-browser Cloudflare-solve path (`headlines/scraper.py:87` — Scrapling's `solve_cloudflare` loop can deadlock; its 90s timeout doesn't bound the solver): the local dev scheduler hung **~21h** (from 2026-07-11 22:47Z), the residential relay hung **~20h** mid-scrape (stuck patchright browser), and prod's 2026-07-12 19:16Z cycle entered the same loop on `sudantribune.com`/`addisstandard.com` Cloudflare challenges and was restarted ~16 minutes in. Because `check_relay_health` rides the same scheduler thread, **the alerting dies with the thing it monitors**. All three are restarted and healthy, but the trigger outlets still challenge every cycle, so a re-hang is possible any day. Before any promotion push:

1. **Bound the stealthy fetch** — run `StealthyFetcher.fetch` in a subprocess with a hard deadline + terminate (threads can't be killed; a leaked hung browser per cycle would OOM the box), or drop `solve_cloudflare=True` and treat unsolved challenges as a normal fast failure + blocklist the outlet onto the relay path (this is exactly what the relay exists for).
2. **Blocklist Sudan Tribune + Addis Standard now** (both 403 from the datacenter IP) so the relay covers them.
3. **A scheduler watchdog**: if a cycle exceeds ~3× the interval, log loudly and email `ALERT_EMAIL` from a separate thread — the health check must not ride the thread it's checking.
4. **External freshness probe** (free UptimeRobot/cron elsewhere): alert when `/api/stats.latest` is older than ~2h. Two independent eyes: one inside, one outside.

---

*Research appendices: three deep-dive digests (SEO/JS-rendering & AI crawlers; promotion channels & comparable-project launch histories; competitor pricing & willingness-to-pay) with full source URL lists are preserved in the session transcript that produced this document.*
