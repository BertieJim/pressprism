# Country detail page

## Motivation

Today, clicking a country (on the map at `index.html:1031-1034`, or a grid card at `index.html:376`) opens a slide-over **drawer** (`openDrawer`, `index.html:425-447`) showing the country's pulse and recent headlines. The country's name in that drawer is plain text and the drawer is the end of the road.

We want the drawer name to become a **link to a dedicated country page** — a deeper view of one country's media world: who it talks about, who talks about it, which people and topics dominate, and how all of that moves over time. The drawer stays as the quick look; the new page is the deep dive.

Everything the page needs is already in the `headlines` table (`db.py:21-40`) — `countries_mentioned` (JSON ISO codes), `entities` (JSON `{name,type,identity}`), `category`, timestamps. **No schema changes.** This is new read-only aggregation endpoints plus one new front-end page.

## What we're building

A country page at **`/country/{CODE}`** with, top to bottom:

1. **Header** — flag + country name, its pulse one-liner, a link back to the front page, and the same sign-in/account control the front page uses.
2. **Period control** — `[Day] [Week] [Month]` toggle + `◀ ▶` stepper + current-period label. **This single control drives sections 3–5 together.**
3. **Mention graph** (hero) — a force-directed neighborhood: this country plus its top mention-partners, with two directional arrows per pair.
4. **Top people** and **Top topics** — side by side, for the selected period.
5. **Headlines by day** — the raw headline feed, grouped by day, for the selected period.

Clicking a partner node in the graph navigates to *that* country's page, so the network is walkable hop by hop.

## Decisions locked during brainstorming

- **Layout:** single-column, graph-as-hero (option A of the layout mockups).
- **Graph:** force-directed neighborhood (option C) — spokes *and* faint partner-to-partner edges — not a fixed hub-and-spoke.
- **Directions are the graph:** "countries this country mentions" (outbound) and "countries that mention this country" (inbound) are **not** separate lists; they are the two arrow directions on the graph edges.
- **One page-wide period:** the Day/Week/Month control drives the graph, people, and topics together (not just people/topics).
- **"Summary by day/week/month" = top topics per period** — the topics section, re-aggregated as you step through periods, *is* the per-period summary. No new LLM summarization.
- **Navigation:** a real, server-rendered page at `/country/{code}` (shareable URL, back button returns to the front page) — not an in-page SPA view.
- **Shared styling:** extract the theme tokens into `/static/theme.css`, linked by both pages.
- **Default period on load:** the current **week**.

## Current state (relevant code)

- **Front end** is one self-contained file, `headlines/static/index.html` (vanilla JS, no framework/build; D3 + topojson committed under `static/`). Views are toggled by `switchView()` (`index.html:856-866`), not URL-routed — there is no client router today.
- **Drawer:** markup `index.html:287-292` (`#drawer`, `#dtitle`, `#dpulse`, `#dlist`); `openDrawer(code)` at `index.html:425-447` sets `#dtitle` = `flag(code)+country` at **line 427** and fetches `/api/country/${code}` at line 432. This `#dtitle` is the element that becomes a link.
- **Server:** FastAPI in `headlines/server.py` — `app` at `:22`, `/static` mount at `:25`, front page `@app.get("/")` returning `index.html` at **`:48-50`** (the pattern the new route mirrors), the `_window_sql` window helper at `:53-61`, `/api/country/{code}` at **`:124-139`**, `/api/trends` (day/week/month bucketing + change badges) at **`:273-332`** with formats `_TREND_FMT` at `:270`.
- **Auth/paywall:** `auth.current_user`, `auth.clamp_window`, `auth.access_dict` — every data route already clamps free callers to `FREE_WINDOW_DAYS`. The new endpoints reuse this unchanged.
- **Time:** timestamps stored UTC (`db.now()`, `db.py:103-104`); local-day→UTC bounds via `db.local_day_to_utc()` (`db.py:107-111`); period bucketing uses `strftime(..., 'localtime')` (server local time), matching `/api/trends`.
- **Self-mention caveat:** `countries_mentioned` includes the outlet's own country when the story is about it (`llm.py:91`) — must be filtered from outbound edges.

## Architecture & navigation

**New route.** `@app.get("/country/{code}")` in `server.py` returns `FileResponse("headlines/static/country.html")`, mirroring the front-page route at `server.py:48-50`. The route validates `code` is two ASCII letters and upper-cases it; otherwise `404`. The page is static and code-agnostic — `country.html`'s JS reads the code from `location.pathname` and drives everything through the JSON API. (Whether the country exists is left to the API, which returns empty sections for an unknown code; the page shows its empty state.)

**Drawer link.** In `openDrawer` (`index.html:427`), render `#dtitle` as an anchor: `<a href="/country/${code}" class="ctry-link">${flag(code)} ${escapeHtml(country)} <span class="ext">↗</span></a>`. Full-page navigation — no SPA plumbing. Back button returns to a fresh front page (accepted trade-off of a separate page).

**Shared theme.** Extract the `:root` design-token block (colors, fonts) and the base `body`/font rules from `index.html`'s inline `<style>` into a new `headlines/static/theme.css`, and `<link>` it from both `index.html` and `country.html` (served by the existing `/static` mount). This is a small, low-risk edit to `index.html` (swap the inline token block for a `<link>`), and guarantees the two pages share a palette. Everything else in `country.html` is its own self-contained file, matching the repo's one-file-per-page style. The page deliberately omits front-page-only features (quiz, events map, match).

## Page layout & interactions

Single column, one vertical scroll, max-width container consistent with the front page.

- **Header:** `flag + name` and pulse summary — read from a one-time `/api/overview` fetch keyed by `code` (the same source the front page grid uses); a "← Press Prism" link to `/`; and a minimal sign-in/account control built on the same `/api/auth/me` + magic-link modal endpoints as the front page (reads the same `wh_session`). The front page's map view isn't hash-addressable today, so the header links to `/`, not to a specific view — deep-linking into the map is out of scope.
- **Period control:** three-way toggle `Day | Week | Month`, a `◀ ▶` stepper, and a label ("Week of Jun 29 – Jul 5"). Selecting a unit or stepping recomputes a concrete `{since, until}` (local calendar days) and re-fetches sections 3–5 **in parallel**. Steppers are disabled past the available data range. Default on load: the current week.
- **Graph / People / Topics / Headlines:** each renders from its own endpoint (below) so they load and fail independently. A section with no data shows a friendly empty state.

**Period → `{since, until}` (client-side), aligned to `/api/trends` unit boundaries:**
- *Day:* `since = until = selectedDay`.
- *Week:* the Monday–Sunday week containing `selectedDay` (matching `%W` bucketing used by trends).
- *Month:* the calendar month containing `selectedDay`.
- Stepper moves by exactly one unit. `since`/`until` are `YYYY-MM-DD` local days; the server converts with `local_day_to_utc()`.

## The mention graph (force-directed neighborhood)

- **Nodes:** the focus country (pinned to center) + its **top N mention-partners** for the period (default **N = 8**, configurable). Node radius ∝ the partner's total mention volume *with the focus* (outbound + inbound).
- **Focus spokes — twin directional arrows:** for each partner, two edges — `focus → partner` (blue = "we mention them") and `partner → focus` (amber = "they mention us"), bowed to opposite sides so they never overlap. Stroke width ∝ headline count. Hover a spoke → exact counts ("JP→US 42 · US→JP 18").
- **Partner-to-partner edges (the neighborhood):** directional edges among the N partners, rendered thinner and lower-opacity, hidden below a small threshold (`min_edge`, default 2) to control clutter. These make the graph a neighborhood, not a star.
- **Interaction:** clicking a partner node navigates to `/country/{partner}`. Clicking the focus node does nothing.
- **Rendering:** D3 force simulation (`d3.v7.min.js`, already bundled) — `forceLink` on edges, `forceManyBody`, `forceCenter`, focus node `fx/fy`-pinned. Arrowheads via SVG `marker` defs (blue/amber), one marker per direction.

## New API endpoints

All live in `server.py`, all take `Depends(auth.current_user)`, accept `since`/`until` (default = the front page's window logic), and pass through `clamp_window` + the `_window_sql` helper exactly like existing routes. All are read-only.

### `GET /api/country/{code}/graph?since=&until=&limit=8&min_edge=2`
Returns the neighborhood for the force layout.
```json
{
  "code": "JP",
  "nodes": [{"code": "JP", "focus": true, "weight": 0},
            {"code": "US", "focus": false, "weight": 60}],
  "edges": [{"from": "JP", "to": "US", "count": 42},
            {"from": "US", "to": "JP", "count": 18},
            {"from": "US", "to": "CN", "count": 7}]
}
```
Computation:
1. **Partner ranking** — combined outbound+inbound volume with `code` over the window:
   - outbound: `headlines h, json_each(h.countries_mentioned) j WHERE h.code=:code AND j.value<>:code` → count by `j.value`.
   - inbound: `json_each(h.countries_mentioned) j WHERE j.value=:code AND h.code<>:code` → count by `h.code`.
   - Sum per partner, rank desc, take top `limit` → partner set `P`. `weight` = that sum.
2. **Edges** over `S = {code} ∪ P` — one grouped query yields all directed pairs (focus↔partner and partner↔partner):
   `SELECT h.code AS frm, j.value AS dst, COUNT(*) FROM headlines h, json_each(h.countries_mentioned) j WHERE h.code IN S AND j.value IN S AND h.code<>j.value AND <window> GROUP BY frm, dst`.
   Partner-to-partner edges with `count < min_edge` are dropped; focus spokes are always kept.

### `GET /api/country/{code}/people?since=&until=&limit=20`
Top persons mentioned in this country's headlines.
```json
{"code": "JP", "people": [{"name": "Shigeru Ishiba", "identity": "Prime Minister of Japan", "count": 37}]}
```
`headlines h, json_each(h.entities) j WHERE h.code=:code AND json_extract(j.value,'$.type')='person' AND <window>`, group by `json_extract(j.value,'$.name')`, order by count desc, limit. Identity = the most frequent identity string seen for that name in the window (ties broken arbitrarily). Names are not normalized across spellings — accepted for v1.

### `GET /api/country/{code}/topics?since=&until=`
Top IPTC categories for this country, with change badges vs the previous equal-length period (mirrors the `/api/trends` comparison at `server.py:273-332`).
```json
{"code": "JP",
 "topics": [{"category": "politics", "count": 88, "badge": "up"},
            {"category": "sport", "count": 40, "badge": "new"}]}
```
`badge ∈ {new, up, down, null}`, computed by comparing this period's per-category counts to the immediately preceding period of the same length.

### Headlines by day — reuse `GET /api/country/{code}` (`server.py:124-139`)
The page calls the existing endpoint with the period's `since`/`until` and groups rows by local day in JS (day-header + list). To bound payloads, request with a generous `limit` (e.g. 200) and show a "load more" control when the period holds more; grouping and empty-day handling are client-side. (No change to the existing endpoint beyond confirming it honors `since`/`until`, which it already does.)

## Edge cases

- **Paywall:** when `clamp_window` shortens the requested range (free user picks Month), sections show only the clamped data and the page renders the same quiet paywall/sign-in note the front page uses. Enforcement is server-side (can't be bypassed from the browser).
- **Self-mention** excluded from all outbound edges (`j.value <> h.code`).
- **Empty period:** each section shows its own empty state; the graph shows just the focus node; steppers won't advance past available data.
- **Unknown / malformed code:** route 404s on non-two-letter codes; a valid-format code with no data renders empty sections.
- **Timezone:** all bucketing uses `strftime(..., 'localtime')` like `/api/trends`, so day/week/month boundaries match the rest of the app.
- **XSS:** country name, person names, and identities are escaped before insertion into the DOM.

## Out of scope (v1)

- Normalizing/deduping people across spelling or transliteration variants.
- Making people or topics clickable (e.g. filtering the feed to one person) — the sections are read-only rankings for now.
- Any new LLM/summarization work, any materialized rollup tables, any schema change.
- Reworking the front page beyond the `#dtitle` link and the `theme.css` extraction.
- Remembering front-page state across the round trip (Back returns to a fresh front page).

## Testing

**Python (pytest, mirroring existing endpoint tests):**
- `graph`: directed counts correct; self-mention excluded; partner ranking = outbound+inbound; `min_edge` drops weak partner-partner edges; focus spokes always present; window filtering.
- `people`: person-type filter; per-name aggregation; identity selection; limit.
- `topics`: category counts; `new/up/down` badges vs previous period.
- Paywall clamp applied to all three (free vs subscribed).
- Route: `/country/{code}` serves the page; malformed code 404s.

**Manual (via the `run` skill + Playwright):**
- Drawer name is a link → `/country/JP` loads.
- Period toggle + stepper re-drive graph, people, topics together; label updates.
- Graph: twin arrows render, hover shows counts, partner-node click → that country's page.
- Signed-out Month view shows clamped data + sign-in note.
- Empty period shows friendly states; back button returns to the front page.
