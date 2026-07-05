# Country Detail Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A server-rendered `/country/{code}` page — reached by clicking the country name in the drawer — showing a force-directed mention graph (twin directional arrows + partner-to-partner edges), top people, top topics, and headlines-by-day, all driven by one page-wide Day/Week/Month period control.

**Architecture:** New dependency-light module `headlines/country_detail.py` holds pure aggregation functions over a SQLite connection (`mention_graph`, `top_people`, `top_topics`) plus a small `APIRouter` with three read-only JSON endpoints that clamp the window via `auth.clamp_window` and delegate to those functions. `server.py` gains only `app.include_router(...)` and a `/country/{code}` page route serving a new self-contained `static/country.html`. Shared design tokens move to `static/theme.css`, linked by both pages. No schema change; all data comes from existing `headlines` rows via `json_each`/`json_extract`.

**Tech Stack:** Python 3 + FastAPI + SQLite (stdlib `sqlite3`), pytest, uv. Front end is vanilla JS with D3 v7 (already committed at `static/d3.v7.min.js`) — no build step, no new dependencies.

## Global Constraints

- **No new dependencies** — D3 v7 is already bundled at `static/d3.v7.min.js`; the backend uses only stdlib + FastAPI already in the project.
- **No schema change** — read only from the existing `headlines` table (`countries_mentioned` JSON, `entities` JSON, `category`, `first_seen`).
- **Every data endpoint clamps the window**: `since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))` with `user: dict = Depends(auth.current_user)`, exactly like existing routes in `server.py`.
- **Local-day → UTC** conversion is always via `db.local_day_to_utc(day)` / `db.local_day_to_utc(day, end=True)`; period bucketing that uses SQLite must use `strftime(..., 'localtime')` to match `/api/trends`.
- **`countries_mentioned` includes the outlet's own country** (`llm.py:91`) — outbound edges must exclude self (`j.value <> h.code`).
- **Tests** point `db.DB_FILE` at a `tmp_path` file via `monkeypatch` and reset the cached connection with `db._local.conn = None` before and after (see `tests/test_db_fingerprint.py`). Run with `uv run pytest`.
- **All user-supplied strings** (country name, person name/identity) are escaped before insertion into the DOM (`esc()` in the front end).
- **Commit messages** end with the trailer:
  `Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>`

## File structure

**Create:**
- `headlines/country_detail.py` — pure aggregation functions (`_bounds`, `_prev_period`, `mention_graph`, `top_people`, `top_topics`) + `APIRouter` with `/api/country/{code}/graph|people|topics`.
- `headlines/static/theme.css` — shared design tokens (`:root`) + base `*`/`body` rules, extracted from `index.html`.
- `headlines/static/country.html` — the self-contained country page (header, period control, graph, people, topics, headlines-by-day).
- `tests/test_country_detail.py` — unit tests for the aggregation functions + route tests.

**Modify:**
- `headlines/server.py` — add `import re`, `from . import country_detail` + `app.include_router(country_detail.router)` (next to the other `include_router` calls at `:23-24`), and a `@app.get("/country/{code}")` page route (next to `index()` at `:48-50`).
- `headlines/static/index.html` — link `theme.css` in `<head>` and delete the moved `:root`/`*`/`body` rules (`:9-16`); make the drawer title a link in `openDrawer` (`:427`); add `.ctry-link` CSS.

---

## Task 1: Extract shared theme tokens into theme.css

**Files:**
- Create: `headlines/static/theme.css`
- Modify: `headlines/static/index.html:8-16` (head `<style>` opening)

**Interfaces:**
- Produces: `/static/theme.css` defining CSS variables `--bg --panel --panel2 --line --text --dim --accent --pos --neg --neu` and base `*{box-sizing}` / `body{...}` rules. Consumed by both `index.html` (this task) and `country.html` (Task 5).

This is a pure refactor — the front page must look identical afterward. No automated test (no JS test runner); verify visually.

- [ ] **Step 1: Create `headlines/static/theme.css`**

```css
/* Shared design tokens + base rules for Press Prism pages (index.html, country.html). */
:root {
  --bg: #0e1116; --panel: #161b24; --panel2: #1d2430; --line: #2a3342;
  --text: #e6ebf2; --dim: #8b97a8; --accent: #4da3ff;
  --pos: #3fb96a; --neg: #e05555; --neu: #7a8699;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
       font: 15px/1.5 -apple-system, "Segoe UI", Roboto, sans-serif; }
```

- [ ] **Step 2: Link it from `index.html` and remove the now-duplicated rules**

In `headlines/static/index.html`, replace lines 7-16 (currently the `logo.svg` icon link, `<style>`, and the `:root`/`*`/`body` block) with the icon link, a stylesheet link, then `<style>` continuing at the first rule that stays inline (`header {`):

```html
<link rel="icon" type="image/svg+xml" href="/static/logo.svg">
<link rel="stylesheet" href="/static/theme.css">
<style>
  header { padding: 22px 28px 10px; display: flex; flex-wrap: wrap;
           align-items: center; gap: 14px; }
```

(Only the `:root`, `* { box-sizing }`, and `body { ... }` rules move out; every other rule in the `<style>` block stays exactly as-is.)

- [ ] **Step 3: Verify the server serves the new file**

Run: `cd /Users/bbtiger/cc/headlines && NO_SCHEDULER=1 uv run python -m headlines serve &` then `sleep 3 && curl -s -o /dev/null -w "%{http_code} %{content_type}\n" http://127.0.0.1:8400/static/theme.css && curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8400/ && kill %1`
Expected: `200 text/css; charset=utf-8` for theme.css and `200` for `/`.

- [ ] **Step 4: Visual check with the run skill + Playwright**

Launch the app (`NO_SCHEDULER=1`) and open `http://127.0.0.1:8400/`. Confirm the front page renders with the same dark theme, colors, and fonts as before (cards, header, tone bars all correctly colored). Nothing should look unstyled.

- [ ] **Step 5: Commit**

```bash
git add headlines/static/theme.css headlines/static/index.html
git commit -m "$(printf 'Extract shared theme tokens into theme.css\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Task 2: mention_graph aggregation + tests

**Files:**
- Create: `headlines/country_detail.py`
- Test: `tests/test_country_detail.py`

**Interfaces:**
- Consumes: `db.connect()`, `db.local_day_to_utc(day, end=False)`.
- Produces:
  - `_bounds(since, until) -> (str, list)` — SQL fragment filtering `first_seen` to the local-day window (references `first_seen` unqualified; resolves to the `headlines` row even when joined with `json_each`, which has no such column). Empty window → `("1=1", [])`.
  - `mention_graph(conn, code, since=None, until=None, limit=8, min_edge=2) -> dict` returning `{"code": str, "nodes": [{"code": str, "focus": bool, "weight": int}], "edges": [{"from": str, "to": str, "count": int}]}`. Node 0 is always the focus (`focus=True, weight=0`), pinned first; partners follow, ranked by combined outbound+inbound volume with the focus. Edges are directed pairs among `{focus} ∪ partners`; partner-to-partner edges with `count < min_edge` are dropped, focus spokes always kept; self-edges excluded.

- [ ] **Step 1: Write the failing test**

Create `tests/test_country_detail.py`:

```python
"""Country-detail aggregation: mention graph, top people, top topics.
All read from the existing headlines table via json_each/json_extract."""

import itertools
import json

import pytest

from headlines import country_detail, db

_ids = itertools.count(1)


@pytest.fixture
def conn(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    c = db.connect()
    yield c
    db._local.conn = None


def _add(conn, code, mentioned=(), entities=(), category=None,
         first_seen="2026-06-15T12:00:00Z", country=None):
    """Insert one headline row with explicit first_seen and JSON aspect columns."""
    n = next(_ids)
    conn.execute(
        "INSERT INTO headlines (hash, code, country, outlet, original, category,"
        " countries_mentioned, entities, first_seen, last_seen)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (f"h{n}", code, country or code, "Outlet", f"t{n}", category,
         json.dumps(list(mentioned)), json.dumps(list(entities)),
         first_seen, first_seen),
    )
    conn.commit()


def test_graph_directions_ranking_and_self_exclusion(conn):
    # US mentions IR 3x (self 'US' is present in the array and must be ignored)
    for _ in range(3):
        _add(conn, "US", mentioned=["US", "IR"])
    _add(conn, "IR", mentioned=["US"])           # IR -> US : 1
    for _ in range(2):
        _add(conn, "US", mentioned=["CN"])       # US -> CN : 2
    _add(conn, "IR", mentioned=["CN"])           # IR -> CN : 1 (partner-partner)

    g = country_detail.mention_graph(conn, "US", limit=8, min_edge=1)

    assert g["code"] == "US"
    assert g["nodes"][0] == {"code": "US", "focus": True, "weight": 0}
    partners = {n["code"]: n["weight"] for n in g["nodes"] if not n["focus"]}
    assert partners == {"IR": 4, "CN": 2}        # IR: 3 out + 1 in; CN: 2 out
    edges = {(e["from"], e["to"]): e["count"] for e in g["edges"]}
    assert edges[("US", "IR")] == 3
    assert edges[("IR", "US")] == 1
    assert edges[("US", "CN")] == 2
    assert edges[("IR", "CN")] == 1              # partner-partner kept at min_edge=1
    assert ("US", "US") not in edges             # self-mention excluded


def test_graph_min_edge_drops_weak_partner_edges(conn):
    for _ in range(3):
        _add(conn, "US", mentioned=["IR"])
    for _ in range(2):
        _add(conn, "US", mentioned=["CN"])
    _add(conn, "IR", mentioned=["CN"])           # partner-partner count 1
    g = country_detail.mention_graph(conn, "US", min_edge=2)
    edges = {(e["from"], e["to"]) for e in g["edges"]}
    assert ("IR", "CN") not in edges             # 1 < min_edge=2, dropped


def test_graph_limit_restricts_partner_set(conn):
    for _ in range(3):
        _add(conn, "US", mentioned=["IR"])
    for _ in range(2):
        _add(conn, "US", mentioned=["CN"])
    g = country_detail.mention_graph(conn, "US", limit=1)
    codes = [n["code"] for n in g["nodes"]]
    assert codes == ["US", "IR"]                 # only the top partner
    assert all("CN" not in (e["from"], e["to"]) for e in g["edges"])


def test_graph_empty_country(conn):
    g = country_detail.mention_graph(conn, "ZZ")
    assert g == {"code": "ZZ",
                 "nodes": [{"code": "ZZ", "focus": True, "weight": 0}],
                 "edges": []}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /Users/bbtiger/cc/headlines && uv run pytest tests/test_country_detail.py -v`
Expected: FAIL / ERROR — `ModuleNotFoundError: No module named 'headlines.country_detail'`.

- [ ] **Step 3: Write the minimal implementation**

Create `headlines/country_detail.py`:

```python
"""Country-detail aggregations + JSON API for the /country/{code} page.

Pure functions read from the existing `headlines` table (no schema change,
no LLM): a directed country-mention neighborhood graph, top people, and top
topics — each scoped to a local-day window. The thin FastAPI routes clamp the
window through the paywall and delegate here.
"""

import datetime
from collections import defaultdict

from fastapi import APIRouter, Depends

from . import auth, db


def _bounds(since, until):
    """(where_sql, params) filtering headlines.first_seen to a local-day window.
    `first_seen` is unqualified so it resolves to the headlines row even when the
    query joins json_each (which exposes no `first_seen` column)."""
    clauses, params = ["1=1"], []
    if since:
        clauses.append("first_seen >= ?")
        params.append(db.local_day_to_utc(since))
    if until:
        clauses.append("first_seen <= ?")
        params.append(db.local_day_to_utc(until, end=True))
    return " AND ".join(clauses), params


def mention_graph(conn, code, since=None, until=None, limit=8, min_edge=2):
    """Directed mention neighborhood for `code`: focus node + top `limit`
    partners (ranked by combined outbound+inbound volume with the focus), and
    all directed edges among that set. Partner-to-partner edges below `min_edge`
    are dropped; self-mentions are excluded."""
    where, params = _bounds(since, until)

    weight = defaultdict(int)
    for r in conn.execute(
        f"""SELECT j.value AS other, COUNT(*) AS n
            FROM headlines h, json_each(h.countries_mentioned) j
            WHERE h.code = ? AND j.value <> ? AND {where}
            GROUP BY j.value""", [code, code] + params):
        weight[r["other"]] += r["n"]
    for r in conn.execute(
        f"""SELECT h.code AS other, COUNT(*) AS n
            FROM headlines h, json_each(h.countries_mentioned) j
            WHERE j.value = ? AND h.code <> ? AND {where}
            GROUP BY h.code""", [code, code] + params):
        weight[r["other"]] += r["n"]

    partners = sorted(weight, key=lambda c: (-weight[c], c))[:limit]
    nodes = [{"code": code, "focus": True, "weight": 0}]
    nodes += [{"code": p, "focus": False, "weight": weight[p]} for p in partners]

    edges = []
    if partners:
        s = [code] + partners
        ph = ",".join("?" * len(s))
        for r in conn.execute(
            f"""SELECT h.code AS frm, j.value AS dst, COUNT(*) AS n
                FROM headlines h, json_each(h.countries_mentioned) j
                WHERE h.code IN ({ph}) AND j.value IN ({ph})
                      AND h.code <> j.value AND {where}
                GROUP BY frm, dst""", s + s + params):
            touches_focus = code in (r["frm"], r["dst"])
            if not touches_focus and r["n"] < min_edge:
                continue
            edges.append({"from": r["frm"], "to": r["dst"], "count": r["n"]})

    return {"code": code, "nodes": nodes, "edges": edges}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd /Users/bbtiger/cc/headlines && uv run pytest tests/test_country_detail.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add headlines/country_detail.py tests/test_country_detail.py
git commit -m "$(printf 'Add mention_graph aggregation for country detail page\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Task 3: top_people + top_topics aggregation + tests

**Files:**
- Modify: `headlines/country_detail.py`
- Test: `tests/test_country_detail.py`

**Interfaces:**
- Consumes: `_bounds`, `db.connect()`.
- Produces:
  - `top_people(conn, code, since=None, until=None, limit=20) -> list[dict]` — `[{"name": str, "identity": str|None, "count": int}]`, persons only (`entities[].type == 'person'`), aggregated by name, `identity` = the most frequent identity string seen for that name, ordered by count desc.
  - `top_topics(conn, code, since=None, until=None) -> list[dict]` — `[{"category": str, "count": int, "badge": str}]` for all non-null categories, ordered by count desc; `badge ∈ {"new","up","down","same"}` comparing this period's count to the immediately preceding equal-length period (badges only computed when both `since` and `until` are given, else `"same"`).
  - `_prev_period(since, until) -> (str, str)` — the equal-length window immediately preceding `[since, until]` (local-day ISO strings).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_country_detail.py`:

```python
def test_top_people_aggregates_by_name_picks_frequent_identity(conn):
    _add(conn, "US", entities=[{"name": "Ann", "type": "person", "identity": "Senator"}])
    _add(conn, "US", entities=[{"name": "Ann", "type": "person", "identity": "Senator"}])
    _add(conn, "US", entities=[{"name": "Ann", "type": "person", "identity": "ex-Senator"}])
    _add(conn, "US", entities=[{"name": "Acme", "type": "organization", "identity": "a firm"}])
    _add(conn, "US", entities=[{"name": "Bob", "type": "person", "identity": "Mayor"}])

    people = country_detail.top_people(conn, "US")

    assert people[0] == {"name": "Ann", "identity": "Senator", "count": 3}
    names = [p["name"] for p in people]
    assert "Bob" in names and "Acme" not in names        # persons only
    assert people == sorted(people, key=lambda p: -p["count"])


def test_top_people_limit(conn):
    for i in range(5):
        _add(conn, "US", entities=[{"name": f"P{i}", "type": "person", "identity": "x"}])
    assert len(country_detail.top_people(conn, "US", limit=3)) == 3


def test_top_topics_counts_and_badges(conn):
    # current window 2026-06-15..2026-06-16
    for _ in range(3):
        _add(conn, "US", category="politics", first_seen="2026-06-15T12:00:00Z")
    _add(conn, "US", category="sport", first_seen="2026-06-15T12:00:00Z")
    # previous equal-length window 2026-06-13..2026-06-14
    _add(conn, "US", category="politics", first_seen="2026-06-13T12:00:00Z")
    _add(conn, "US", category="weather", first_seen="2026-06-13T12:00:00Z")

    topics = country_detail.top_topics(conn, "US",
                                       since="2026-06-15", until="2026-06-16")

    assert [t["category"] for t in topics] == ["politics", "sport"]  # desc, weather out of window
    by = {t["category"]: t for t in topics}
    assert by["politics"]["count"] == 3
    assert by["politics"]["badge"] == "up"     # 3 vs prev 1  (>= 1.5x)
    assert by["sport"]["badge"] == "new"       # absent in previous window


def test_prev_period_is_equal_length_and_immediately_before(conn):
    assert country_detail._prev_period("2026-06-15", "2026-06-16") == ("2026-06-13", "2026-06-14")
    assert country_detail._prev_period("2026-06-10", "2026-06-10") == ("2026-06-09", "2026-06-09")
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /Users/bbtiger/cc/headlines && uv run pytest tests/test_country_detail.py -k "people or topics or prev_period" -v`
Expected: FAIL — `AttributeError: module 'headlines.country_detail' has no attribute 'top_people'`.

- [ ] **Step 3: Implement**

Append to `headlines/country_detail.py`:

```python
def top_people(conn, code, since=None, until=None, limit=20):
    """Most-mentioned people in `code`'s headlines. Aggregated by name across
    identity-string variants; identity reported is the most frequent one."""
    where, params = _bounds(since, until)
    counts = defaultdict(int)
    id_counts = defaultdict(lambda: defaultdict(int))
    for r in conn.execute(
        f"""SELECT json_extract(j.value, '$.name') AS name,
                   json_extract(j.value, '$.identity') AS identity,
                   COUNT(*) AS n
            FROM headlines h, json_each(h.entities) j
            WHERE h.code = ? AND json_extract(j.value, '$.type') = 'person'
                  AND {where}
            GROUP BY name, identity""", [code] + params):
        if not r["name"]:
            continue
        counts[r["name"]] += r["n"]
        id_counts[r["name"]][r["identity"] or ""] += r["n"]
    out = []
    for name in sorted(counts, key=lambda n: (-counts[n], n))[:limit]:
        ident = max(id_counts[name], key=id_counts[name].get)
        out.append({"name": name, "identity": ident or None, "count": counts[name]})
    return out


def _cat_counts(conn, code, since, until):
    where, params = _bounds(since, until)
    return {r["category"]: r["n"] for r in conn.execute(
        f"""SELECT category, COUNT(*) AS n FROM headlines
            WHERE code = ? AND category IS NOT NULL AND {where}
            GROUP BY category""", [code] + params)}


def _prev_period(since, until):
    s = datetime.date.fromisoformat(since)
    u = datetime.date.fromisoformat(until)
    length = (u - s).days + 1
    prev_u = s - datetime.timedelta(days=1)
    prev_s = prev_u - datetime.timedelta(days=length - 1)
    return prev_s.isoformat(), prev_u.isoformat()


def top_topics(conn, code, since=None, until=None):
    """Top IPTC categories for `code`, with a change badge vs the immediately
    preceding equal-length period (new / up / down / same)."""
    cur = _cat_counts(conn, code, since, until)
    prev = {}
    if since and until:
        ps, pu = _prev_period(since, until)
        prev = _cat_counts(conn, code, ps, pu)
    out = []
    for cat in sorted(cur, key=lambda c: (-cur[c], c)):
        n, p = cur[cat], prev.get(cat, 0)
        if not (since and until) or p == n:
            badge = "same"
        elif p == 0:
            badge = "new"
        elif n >= p * 1.5:
            badge = "up"
        elif n <= p * 0.67:
            badge = "down"
        else:
            badge = "same"
        out.append({"category": cat, "count": n, "badge": badge})
    return out
```

- [ ] **Step 4: Run to verify pass**

Run: `cd /Users/bbtiger/cc/headlines && uv run pytest tests/test_country_detail.py -v`
Expected: PASS (all tests, ~8).

- [ ] **Step 5: Commit**

```bash
git add headlines/country_detail.py tests/test_country_detail.py
git commit -m "$(printf 'Add top_people and top_topics aggregation for country detail\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Task 4: API routes + page route + server wiring + tests

**Files:**
- Modify: `headlines/country_detail.py` (add `router` + 3 handlers)
- Modify: `headlines/server.py` (import + include_router + page route)
- Create: `headlines/static/country.html` (minimal stub; fleshed out in Tasks 5-7)
- Test: `tests/test_country_detail.py`

**Interfaces:**
- Consumes: `auth.current_user`, `auth.user_is_paid`, `auth.clamp_window`, `db.connect()`, and the Task 2-3 functions.
- Produces (JSON):
  - `GET /api/country/{code}/graph?since&until&limit=8&min_edge=2` → `mention_graph(...)` output.
  - `GET /api/country/{code}/people?since&until&limit=20` → `{"code": str, "people": [...]}`.
  - `GET /api/country/{code}/topics?since&until` → `{"code": str, "topics": [...]}`.
  - `GET /country/{code}` → `country.html` (200) for a 2-letter code; `404` otherwise.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_country_detail.py`:

```python
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    db.connect()                       # create schema
    app = FastAPI()
    app.include_router(country_detail.router)
    yield TestClient(app)
    db._local.conn = None


def test_graph_route_shape(api):
    c = db.connect()
    for _ in range(2):
        _add(c, "US", mentioned=["IR"])
    r = api.get("/api/country/us/graph")           # lower-case code is upcased
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == "US"
    assert body["nodes"][0]["code"] == "US"
    assert any(e["from"] == "US" and e["to"] == "IR" for e in body["edges"])


def test_people_and_topics_routes(api):
    c = db.connect()
    _add(c, "US", entities=[{"name": "Ann", "type": "person", "identity": "Senator"}],
         category="politics")
    assert api.get("/api/country/US/people").json()["people"][0]["name"] == "Ann"
    assert api.get("/api/country/US/topics").json()["topics"][0]["category"] == "politics"


def test_routes_clamp_window_for_free_users(api, monkeypatch):
    monkeypatch.setattr(auth, "PAYWALL_ENABLED", True)
    monkeypatch.setattr(auth, "FREE_WINDOW_DAYS", 7)
    c = db.connect()
    _add(c, "US", mentioned=["IR"], first_seen="2020-01-01T12:00:00Z")   # ancient
    # Anonymous (unpaid) caller asking for the old day is clamped to the free floor,
    # so the ancient row is excluded and the graph has no partners.
    r = api.get("/api/country/US/graph", params={"since": "2020-01-01", "until": "2020-01-02"})
    assert r.json()["nodes"] == [{"code": "US", "focus": True, "weight": 0}]
```

Also add a page-route test that uses the real app (scheduler suppressed):

```python
def test_country_page_route(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_SCHEDULER", "1")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    from headlines import server
    client = TestClient(server.app)
    ok = client.get("/country/JP")
    assert ok.status_code == 200 and "text/html" in ok.headers["content-type"]
    assert client.get("/country/XXX").status_code == 404   # not 2 letters
    db._local.conn = None
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /Users/bbtiger/cc/headlines && uv run pytest tests/test_country_detail.py -k "route or page" -v`
Expected: FAIL — `country_detail` has no attribute `router` (and no `/country/{code}` route yet).

- [ ] **Step 3: Add the router to `country_detail.py`**

Append to `headlines/country_detail.py`:

```python
router = APIRouter()


@router.get("/api/country/{code}/graph")
def country_graph(code: str, since: str = None, until: str = None,
                  limit: int = 8, min_edge: int = 2,
                  user: dict = Depends(auth.current_user)):
    since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))
    return mention_graph(db.connect(), code.upper(), since, until, limit, min_edge)


@router.get("/api/country/{code}/people")
def country_people(code: str, since: str = None, until: str = None,
                   limit: int = 20, user: dict = Depends(auth.current_user)):
    since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))
    return {"code": code.upper(),
            "people": top_people(db.connect(), code.upper(), since, until, limit)}


@router.get("/api/country/{code}/topics")
def country_topics(code: str, since: str = None, until: str = None,
                   user: dict = Depends(auth.current_user)):
    since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))
    return {"code": code.upper(),
            "topics": top_topics(db.connect(), code.upper(), since, until)}
```

- [ ] **Step 4: Wire into `server.py` and add the page route**

In `headlines/server.py`, add `import re` to the stdlib imports (near `import os`), and change the import + router registration:

```python
from . import auth, country_detail, db, ingest
```

```python
app.include_router(auth.router)
app.include_router(ingest.router)
app.include_router(country_detail.router)
```

Add the page route just below `index()` (after `server.py:50`):

```python
_CODE_RE = re.compile(r"^[A-Za-z]{2}$")


@app.get("/country/{code}")
def country_page(code: str):
    if not _CODE_RE.match(code):
        raise HTTPException(404, "unknown country")
    return FileResponse(STATIC_DIR / "country.html")
```

- [ ] **Step 5: Create the minimal `country.html` stub**

Create `headlines/static/country.html` (replaced with the full page in Tasks 5-7):

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Country · Press Prism</title>
<link rel="icon" type="image/svg+xml" href="/static/logo.svg">
<link rel="stylesheet" href="/static/theme.css">
</head>
<body>
<h1>Country detail</h1>
</body>
</html>
```

- [ ] **Step 6: Run to verify pass**

Run: `cd /Users/bbtiger/cc/headlines && uv run pytest tests/test_country_detail.py -v`
Expected: PASS (all tests).

- [ ] **Step 7: Commit**

```bash
git add headlines/country_detail.py headlines/server.py headlines/static/country.html tests/test_country_detail.py
git commit -m "$(printf 'Add country-detail API routes and /country/{code} page route\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Task 5: country.html scaffold — header, auth box, period control

**Files:**
- Modify: `headlines/static/country.html` (replace the stub with the real page shell)

**Interfaces:**
- Consumes: `/static/theme.css`, `/api/overview`, `/api/auth/me`, `/api/auth/logout`.
- Produces (JS globals used by later tasks):
  - `CODE` — the 2-letter code parsed from `location.pathname` (upper-cased).
  - `PERIOD` — `{unit: 'day'|'week'|'month', anchor: Date}`, default `{unit:'week', anchor: today}`.
  - `periodRange()` → `{since: 'YYYY-MM-DD', until: 'YYYY-MM-DD', label: string}` for the current `PERIOD`.
  - `refresh()` — called after any period change; Tasks 6-7 extend it to reload their sections. In this task it updates the period label and calls the (initially empty) section loaders.
  - Helpers `esc(s)`, `flag(code)`, `isoDay(d)` (copied — country.html is self-contained).

This task's verification is manual (Playwright): the header shows the country, the period control toggles and steps, and the label updates.

- [ ] **Step 1: Replace `country.html` with the scaffold**

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Country · Press Prism</title>
<link rel="icon" type="image/svg+xml" href="/static/logo.svg">
<link rel="stylesheet" href="/static/theme.css">
<style>
  a { color: var(--accent); }
  header { padding: 20px 28px 10px; display: flex; align-items: center;
           gap: 14px; flex-wrap: wrap; border-bottom: 1px solid var(--line); }
  header .back { text-decoration: none; color: var(--dim); font-size: 14px; }
  header .back:hover { color: var(--accent); }
  h1 { font-size: 22px; margin: 0; display: flex; align-items: center; gap: 10px; }
  #pulse { color: var(--dim); font-size: 13.5px; margin: 2px 0 0; width: 100%; }
  #authbox { margin-left: auto; font-size: 13px; color: var(--dim); }
  #authbox a, #authbox button { color: var(--accent); background: none; border: none;
    cursor: pointer; font: inherit; }
  main { max-width: 1040px; margin: 0 auto; padding: 18px 28px 60px; }
  .period { display: flex; align-items: center; gap: 10px; margin: 6px 0 22px;
            flex-wrap: wrap; }
  .period .units button { background: var(--panel); color: var(--text);
    border: 1px solid var(--line); padding: 6px 14px; cursor: pointer; font-size: 14px; }
  .period .units button:first-child { border-radius: 8px 0 0 8px; }
  .period .units button:last-child { border-radius: 0 8px 8px 0; }
  .period .units button.active { background: var(--accent); color: #08111d;
    border-color: var(--accent); font-weight: 600; }
  .period .step { background: var(--panel); color: var(--text); border: 1px solid var(--line);
    border-radius: 8px; width: 34px; height: 34px; cursor: pointer; font-size: 16px; }
  .period .step:disabled { opacity: .4; cursor: default; }
  #plabel { font-size: 14px; min-width: 190px; }
  section { margin-bottom: 34px; }
  section > h2 { font-size: 15px; color: var(--dim); text-transform: uppercase;
    letter-spacing: .4px; margin: 0 0 12px; font-weight: 600; }
  .empty { color: var(--dim); font-style: italic; }
  .paynote { background: var(--panel); border: 1px solid var(--line); border-radius: 8px;
    padding: 8px 12px; color: var(--dim); font-size: 13px; margin-bottom: 16px; display: none; }
</style>
</head>
<body>
<header>
  <a class="back" href="/">← Press Prism</a>
  <h1 id="title">…</h1>
  <div id="pulse"></div>
  <div id="authbox"></div>
</header>

<main>
  <div class="period">
    <div class="units" id="units">
      <button data-u="day">Day</button>
      <button data-u="week">Week</button>
      <button data-u="month">Month</button>
    </div>
    <button class="step" id="prev" title="Previous period">◀</button>
    <span id="plabel"></span>
    <button class="step" id="next" title="Next period">▶</button>
  </div>

  <div class="paynote" id="paynote"></div>

  <section id="graphsec"><h2>Mention graph</h2><div id="graph"></div></section>
  <section id="peoplesec"><h2>Top people</h2><div id="people"></div></section>
  <section id="topicsec"><h2>Top topics</h2><div id="topics"></div></section>
  <section id="hlsec"><h2>Headlines by day</h2><div id="headlines"></div></section>
</main>

<script src="/static/d3.v7.min.js"></script>
<script>
const CODE = (location.pathname.split('/').pop() || '').toUpperCase();
let PERIOD = {unit: 'week', anchor: new Date()};
let ACCESS = null;      // from /api/auth/me
let OVERVIEW = null;    // this country's row from /api/overview

function esc(s) {
  return (s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}
function flag(code) {
  if (!/^[A-Z]{2}$/.test(code) || code === 'XK') return '🏳️';
  return String.fromCodePoint(...[...code].map(c => 0x1F1A5 + c.charCodeAt(0)));
}
function isoDay(d) {
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

// ---- period math (week is Monday-based, matching /api/trends %W) ----
function mondayOf(d) {
  const x = new Date(d); const dow = (x.getDay() + 6) % 7;   // Mon=0..Sun=6
  x.setDate(x.getDate() - dow); return x;
}
function periodRange() {
  const a = PERIOD.anchor;
  if (PERIOD.unit === 'day') {
    const s = isoDay(a);
    return {since: s, until: s, label: a.toLocaleDateString(undefined,
      {year: 'numeric', month: 'short', day: 'numeric'})};
  }
  if (PERIOD.unit === 'week') {
    const mon = mondayOf(a), sun = new Date(mon); sun.setDate(mon.getDate() + 6);
    return {since: isoDay(mon), until: isoDay(sun),
      label: 'Week of ' + mon.toLocaleDateString(undefined, {month: 'short', day: 'numeric'}) +
             ' – ' + sun.toLocaleDateString(undefined, {month: 'short', day: 'numeric'})};
  }
  const first = new Date(a.getFullYear(), a.getMonth(), 1);
  const last = new Date(a.getFullYear(), a.getMonth() + 1, 0);
  return {since: isoDay(first), until: isoDay(last),
    label: a.toLocaleDateString(undefined, {year: 'numeric', month: 'long'})};
}
function step(delta) {
  const a = PERIOD.anchor;
  if (PERIOD.unit === 'day') a.setDate(a.getDate() + delta);
  else if (PERIOD.unit === 'week') a.setDate(a.getDate() + 7 * delta);
  else a.setMonth(a.getMonth() + delta);
  PERIOD.anchor = new Date(a);
  refresh();
}
function setUnit(u) {
  PERIOD.unit = u;
  document.querySelectorAll('#units button').forEach(b =>
    b.classList.toggle('active', b.dataset.u === u));
  refresh();
}

function qs() {
  const r = periodRange();
  return `since=${r.since}&until=${r.until}`;
}

// Informational paywall note (server still enforces the clamp regardless).
function renderPayNote() {
  const el = document.getElementById('paynote');
  const r = periodRange();
  if (ACCESS && ACCESS.paywall_enabled && !ACCESS.is_paid && !ACCESS.logged_in) {
    const floor = new Date(Date.now() - (ACCESS.free_window_days - 1) * 86400000);
    if (r.since < isoDay(floor)) {
      el.style.display = 'block';
      el.innerHTML = `Showing only the last ${ACCESS.free_window_days} days. ` +
        `<a href="/">Sign in</a> to see the full history.`;
      return;
    }
  }
  el.style.display = 'none';
}

// Section loaders — Tasks 6-7 replace these bodies.
function loadGraph() {}
function loadPeople() {}
function loadTopics() {}
function loadHeadlines() {}

function refresh() {
  document.getElementById('plabel').textContent = periodRange().label;
  const today = isoDay(new Date());
  document.getElementById('next').disabled = periodRange().until >= today;
  renderPayNote();
  loadGraph(); loadPeople(); loadTopics(); loadHeadlines();
}

async function renderAuth() {
  try { ACCESS = await fetch('/api/auth/me').then(r => r.json()); }
  catch (e) { ACCESS = {logged_in: false}; }
  const box = document.getElementById('authbox');
  if (ACCESS.logged_in) {
    box.innerHTML = `${esc(ACCESS.email)} · <button id="logout">Log out</button>`;
    document.getElementById('logout').onclick = async () => {
      await fetch('/api/auth/logout', {method: 'POST'}); location.reload();
    };
  } else {
    box.innerHTML = `<a href="/">Sign in ↗</a>`;
  }
  renderPayNote();
}

async function loadHeader() {
  document.getElementById('title').innerHTML = `${flag(CODE)} <span id="cname">${CODE}</span>`;
  try {
    const data = await fetch('/api/overview').then(r => r.json());
    OVERVIEW = (data.countries || []).find(c => c.code === CODE);
    if (OVERVIEW) {
      document.getElementById('cname').textContent = OVERVIEW.country;
      document.title = `${OVERVIEW.country} · Press Prism`;
      document.getElementById('pulse').textContent = OVERVIEW.pulse || '';
    }
  } catch (e) { /* header still shows the code */ }
}

// ---- wire up ----
document.querySelectorAll('#units button').forEach(b =>
  b.onclick = () => setUnit(b.dataset.u));
document.getElementById('prev').onclick = () => step(-1);
document.getElementById('next').onclick = () => step(1);
setUnit('week');
loadHeader();
renderAuth();
</script>
</body>
</html>
```

- [ ] **Step 2: Manual verification (run skill + Playwright)**

Launch `NO_SCHEDULER=1 uv run python -m headlines serve`, open `http://127.0.0.1:8400/country/JP`. Confirm:
- Header shows `🇯🇵 Japan` (or the code if `/api/overview` has no row for JP) and its pulse line.
- The three unit buttons work; **Week** is active on load and `#plabel` reads "Week of …".
- `◀`/`▶` change the label; `▶` is disabled once the period reaches the current one.
- Auth box shows "Sign in ↗" when logged out.

- [ ] **Step 3: Commit**

```bash
git add headlines/static/country.html
git commit -m "$(printf 'Build country page scaffold: header, auth, period control\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Task 6: Mention graph rendering (D3 force, twin arrows)

**Files:**
- Modify: `headlines/static/country.html` (implement `loadGraph`, add graph CSS)

**Interfaces:**
- Consumes: `GET /api/country/{CODE}/graph?since&until`, D3 v7 (`d3` global), `CODE`, `qs()`, `#graph` container.
- Produces: a rendered SVG force graph inside `#graph`; clicking a partner node sets `location.href = '/country/{code}'`.

- [ ] **Step 1: Add graph styles**

Add to the `<style>` block in `country.html`:

```css
  #graph svg { width: 100%; height: 460px; display: block; }
  #graph .node circle { stroke: var(--line); cursor: pointer; }
  #graph .node.focus circle { stroke: var(--accent); stroke-width: 2; cursor: default; }
  #graph .node text { fill: var(--text); font-size: 12px; text-anchor: middle;
    pointer-events: none; font-weight: 600; }
  #graph .edge { fill: none; }
  .glegend { display: flex; gap: 18px; font-size: 12px; color: var(--dim);
    margin-bottom: 8px; flex-wrap: wrap; }
  .glegend i { display: inline-block; width: 16px; height: 3px; vertical-align: middle;
    margin-right: 5px; border-radius: 2px; }
```

- [ ] **Step 2: Implement `loadGraph`**

Replace the empty `function loadGraph() {}` in `country.html` with:

```javascript
const OUT_COLOR = '#4da3ff', IN_COLOR = '#f5b942', NBR_COLOR = '#5a6678';

async function loadGraph() {
  const host = document.getElementById('graph');
  host.innerHTML = '<div class="empty">loading…</div>';
  let g;
  try { g = await fetch(`/api/country/${CODE}/graph?${qs()}`).then(r => r.json()); }
  catch (e) { host.innerHTML = '<div class="empty">could not load graph</div>'; return; }

  if (!g.nodes || g.nodes.length <= 1) {
    host.innerHTML = '<div class="empty">No mentions in this period.</div>';
    return;
  }

  const W = host.clientWidth || 900, H = 460;
  const maxW = Math.max(1, ...g.edges.map(e => e.count));
  const maxWeight = Math.max(1, ...g.nodes.filter(n => !n.focus).map(n => n.weight));
  const nodeById = {};
  g.nodes.forEach(n => {
    n.r = n.focus ? 30 : 14 + 16 * Math.sqrt(n.weight / maxWeight);
    nodeById[n.code] = n;
  });
  const links = g.edges.map(e => ({
    source: e.from, target: e.to, count: e.count,
    kind: e.from === CODE ? 'out' : (e.to === CODE ? 'in' : 'nbr'),
  }));

  host.innerHTML =
    '<div class="glegend">' +
    `<span><i style="background:${OUT_COLOR}"></i>${esc(CODE)} mentions them</span>` +
    `<span><i style="background:${IN_COLOR}"></i>they mention ${esc(CODE)}</span>` +
    '<span>thickness ∝ number of headlines</span></div>';

  const svg = d3.select(host).append('svg').attr('viewBox', `0 0 ${W} ${H}`);
  const defs = svg.append('defs');
  [['ah-out', OUT_COLOR], ['ah-in', IN_COLOR], ['ah-nbr', NBR_COLOR]].forEach(([id, col]) => {
    defs.append('marker').attr('id', id).attr('viewBox', '0 0 8 8')
      .attr('refX', 7).attr('refY', 4).attr('markerWidth', 7).attr('markerHeight', 7)
      .attr('orient', 'auto')
      .append('path').attr('d', 'M0,0 L8,4 L0,8 Z').attr('fill', col);
  });

  const link = svg.append('g').selectAll('path').data(links).join('path')
    .attr('class', 'edge')
    .attr('stroke', d => d.kind === 'out' ? OUT_COLOR : d.kind === 'in' ? IN_COLOR : NBR_COLOR)
    .attr('stroke-opacity', d => d.kind === 'nbr' ? 0.35 : 0.85)
    .attr('stroke-width', d => (d.kind === 'nbr' ? 1 : 1.5) + 5 * d.count / maxW)
    .attr('marker-end', d => `url(#ah-${d.kind})`);
  link.append('title').text(d => `${d.source} → ${d.target}: ${d.count}`);

  const node = svg.append('g').selectAll('g').data(g.nodes).join('g')
    .attr('class', d => 'node' + (d.focus ? ' focus' : ''))
    .on('click', (e, d) => { if (!d.focus) location.href = '/country/' + d.code; });
  node.append('circle').attr('r', d => d.r)
    .attr('fill', d => d.focus ? 'rgba(77,163,255,.30)' : 'rgba(77,163,255,.14)');
  node.append('text').attr('dy', 4).text(d => d.code);

  const focus = nodeById[CODE];
  focus.fx = W / 2; focus.fy = H / 2;

  const sim = d3.forceSimulation(g.nodes)
    .force('link', d3.forceLink(links).id(d => d.code).distance(150).strength(0.4))
    .force('charge', d3.forceManyBody().strength(-600))
    .force('collide', d3.forceCollide().radius(d => d.r + 8))
    .force('center', d3.forceCenter(W / 2, H / 2))
    .on('tick', () => {
      link.attr('d', d => edgePath(d.source, d.target, d.kind === 'nbr' ? 6 : 16));
      node.attr('transform', d => `translate(${d.x},${d.y})`);
    });

  function edgePath(a, b, off) {
    const dx = b.x - a.x, dy = b.y - a.y, dr = Math.hypot(dx, dy) || 1;
    const ux = dx / dr, uy = dy / dr;
    const ax = a.x + ux * a.r, ay = a.y + uy * a.r;
    const bx = b.x - ux * b.r, by = b.y - uy * b.r;
    const mx = (ax + bx) / 2 - uy * off, my = (ay + by) / 2 + ux * off;
    return `M${ax},${ay} Q${mx},${my} ${bx},${by}`;
  }
}
```

- [ ] **Step 3: Manual verification (run skill + Playwright)**

Reload `http://127.0.0.1:8400/country/US` (pick a country with data — check `/api/stats` or the front page for one with many headlines). Confirm:
- A force graph renders with the focus country pinned centrally and partner nodes around it.
- Each partner has a blue arrow (outbound) and an amber arrow (inbound) bowed to opposite sides; thicker = more headlines.
- Hovering an edge shows a "A → B: N" tooltip.
- Faint grey partner-to-partner edges appear where they exist.
- Clicking a partner node navigates to that country's page.
- Switching Day/Week/Month re-renders the graph for the new window.

- [ ] **Step 4: Commit**

```bash
git add headlines/static/country.html
git commit -m "$(printf 'Render force-directed mention graph with twin directional arrows\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Task 7: People, topics, and headlines-by-day sections

**Files:**
- Modify: `headlines/static/country.html` (implement `loadPeople`, `loadTopics`, `loadHeadlines`, add CSS; put people+topics side by side)

**Interfaces:**
- Consumes: `GET /api/country/{CODE}/people?since&until`, `/topics?since&until`, and the existing `GET /api/country/{CODE}?since&until&limit=200`; containers `#people`, `#topics`, `#headlines`.
- Produces: rendered rankings and a day-grouped headline feed.

- [ ] **Step 1: Put people + topics side by side and add styles**

In `country.html`, replace the two `<section>` lines for people and topics with a single row wrapper:

```html
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:24px">
    <section id="peoplesec"><h2>Top people</h2><div id="people"></div></section>
    <section id="topicsec"><h2>Top topics</h2><div id="topics"></div></section>
  </div>
```

Add to `<style>`:

```css
  .rowitem { display: flex; align-items: baseline; gap: 8px; padding: 5px 0;
    border-bottom: 1px solid var(--line); }
  .rowitem .n { margin-left: auto; color: var(--dim); font-size: 12px; }
  .rowitem .who { font-weight: 600; }
  .rowitem .id { color: var(--dim); font-size: 12.5px; }
  .badge { font-size: 11px; padding: 0 6px; border-radius: 999px; border: 1px solid var(--line); }
  .badge.new { color: #f5b942; border-color: #6a5320; }
  .badge.up { color: var(--pos); border-color: #245c37; }
  .badge.down { color: var(--neg); border-color: #6a2a2a; }
  .badge.same { display: none; }
  .day h3 { font-size: 13px; color: var(--dim); margin: 18px 0 6px; }
  .hl { padding: 7px 0; border-bottom: 1px solid var(--line); }
  .hl .orig { color: var(--dim); font-size: 12.5px; margin-top: 2px; }
  .hl .tags { display: flex; gap: 6px; margin-top: 4px; flex-wrap: wrap; align-items: center; }
  .hl .chip { background: var(--panel2); border: 1px solid var(--line); color: var(--dim);
    border-radius: 999px; padding: 1px 9px; font-size: 11.5px; }
  .hl .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
```

- [ ] **Step 2: Implement the three loaders**

Replace the empty `loadPeople`, `loadTopics`, `loadHeadlines` in `country.html` with:

```javascript
const TONE_COLOR = {positive: 'var(--pos)', neutral: 'var(--neu)', negative: 'var(--neg)'};
const BADGE_LABEL = {new: '🆕', up: '▲', down: '▼', same: ''};

async function loadPeople() {
  const host = document.getElementById('people');
  host.innerHTML = '<div class="empty">loading…</div>';
  const d = await fetch(`/api/country/${CODE}/people?${qs()}`).then(r => r.json());
  if (!d.people.length) { host.innerHTML = '<div class="empty">No people this period.</div>'; return; }
  host.innerHTML = d.people.map(p => `
    <div class="rowitem">
      <span class="who">${esc(p.name)}</span>
      ${p.identity ? `<span class="id">${esc(p.identity)}</span>` : ''}
      <span class="n">${p.count}</span>
    </div>`).join('');
}

async function loadTopics() {
  const host = document.getElementById('topics');
  host.innerHTML = '<div class="empty">loading…</div>';
  const d = await fetch(`/api/country/${CODE}/topics?${qs()}`).then(r => r.json());
  if (!d.topics.length) { host.innerHTML = '<div class="empty">No topics this period.</div>'; return; }
  host.innerHTML = d.topics.map(t => `
    <div class="rowitem">
      <span class="who">${esc(t.category)}</span>
      <span class="badge ${t.badge}">${BADGE_LABEL[t.badge]}</span>
      <span class="n">${t.count}</span>
    </div>`).join('');
}

async function loadHeadlines() {
  const host = document.getElementById('headlines');
  host.innerHTML = '<div class="empty">loading…</div>';
  let d;
  try { d = await fetch(`/api/country/${CODE}?${qs()}&limit=200`).then(r => r.json()); }
  catch (e) { host.innerHTML = '<div class="empty">No headlines this period.</div>'; return; }
  const byDay = {};
  (d.headlines || []).forEach(h => {
    // Group by LOCAL day so headers line up with the (local) period math above,
    // not the UTC date embedded in first_seen.
    const day = h.first_seen ? isoDay(new Date(h.first_seen)) : '—';
    (byDay[day] = byDay[day] || []).push(h);
  });
  const days = Object.keys(byDay).sort().reverse();
  if (!days.length) { host.innerHTML = '<div class="empty">No headlines this period.</div>'; return; }
  host.innerHTML = days.map(day => `
    <div class="day"><h3>${day}</h3>${byDay[day].map(h => `
      <div class="hl">
        <div>${esc(h.english || h.original)}</div>
        ${h.english && h.original !== h.english ? `<div class="orig">${esc(h.original)}</div>` : ''}
        <div class="tags">
          <span class="dot" style="background:${TONE_COLOR[h.tone] || 'var(--neu)'}"></span>
          <span class="chip">${esc(h.category || '?')}</span>
          ${h.frame ? `<span class="chip">${esc(h.frame)}</span>` : ''}
          ${h.source_url ? `<a class="chip" href="${esc(h.source_url)}" target="_blank" rel="noopener">${esc(h.outlet)} ↗</a>`
                         : `<span class="chip">${esc(h.outlet)}</span>`}
        </div>
      </div>`).join('')}</div>`).join('');
}
```

(Note: `/api/country/{code}` returns 404 with no rows in the window — the `catch` renders the empty state.)

- [ ] **Step 3: Manual verification (run skill + Playwright)**

Reload a data-rich country page. Confirm:
- Top people list shows name + identity + count, most-mentioned first.
- Top topics list shows category + count, with 🆕/▲/▼ badges appearing when a period differs from the one before it (step back a period to see them change; "same" shows no badge).
- Headlines are grouped under day headers (newest day first) with tone dot, category/frame chips, and an outlet link.
- Changing the period reloads all three sections together.
- An empty period (step far into the past) shows the friendly empty states, not errors.

- [ ] **Step 4: Commit**

```bash
git add headlines/static/country.html
git commit -m "$(printf 'Add people, topics, and headlines-by-day sections to country page\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Task 8: Drawer country-name link (the entry point) + end-to-end check

**Files:**
- Modify: `headlines/static/index.html` (`openDrawer` at `:427`, add `.ctry-link` CSS near the drawer rules around `:53-60`)

**Interfaces:**
- Consumes: existing `openDrawer(code)`, `flag`, `esc`.
- Produces: the drawer `#dtitle` renders the country name as a link to `/country/{code}`.

- [ ] **Step 1: Add `.ctry-link` styles**

In `headlines/static/index.html`, add near the drawer CSS (after the `#drawer header` rule around line 59):

```css
  #dtitle a.ctry-link { color: inherit; text-decoration: none;
    border-bottom: 1px dashed var(--line); }
  #dtitle a.ctry-link:hover { color: var(--accent); border-color: var(--accent); }
  #dtitle .ext { font-size: .8em; color: var(--dim); }
```

- [ ] **Step 2: Make the drawer title a link**

In `headlines/static/index.html`, change the `#dtitle` assignment in `openDrawer` (line 427) from:

```javascript
  document.getElementById('dtitle').innerHTML = `${flag(code)} ${esc(c.country)}`;
```

to:

```javascript
  document.getElementById('dtitle').innerHTML =
    `<a class="ctry-link" href="/country/${code}">${flag(code)} ${esc(c.country)} <span class="ext">↗</span></a>`;
```

- [ ] **Step 3: End-to-end verification (run skill + Playwright)**

Launch `NO_SCHEDULER=1 uv run python -m headlines serve`. Then:
- On `http://127.0.0.1:8400/`, click a country card → drawer opens; its title is now an underlined link with a ↗.
- Click the title → browser navigates to `/country/{code}`; the full page loads (header, period control defaulting to Week, graph, people, topics, headlines).
- Switch to the Map view, click a country → drawer → title link → same page.
- On the country page, click a partner graph node → navigates to that partner's page.
- Browser Back returns to the front page.

- [ ] **Step 4: Run the full backend test suite**

Run: `cd /Users/bbtiger/cc/headlines && uv run pytest -q`
Expected: all tests pass (existing suite + `tests/test_country_detail.py`).

- [ ] **Step 5: Commit**

```bash
git add headlines/static/index.html
git commit -m "$(printf 'Link drawer country name to the country detail page\n\nCo-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>')"
```

---

## Notes for the implementer

- **Why a separate module (`country_detail.py`) rather than adding to `server.py`:** the aggregation functions are pure (connection in, dict out) so they unit-test directly against a temp DB — no TestClient, no scheduler — exactly like `tests/test_db_fingerprint.py`. `server.py` only gains the router include + page route. This mirrors how `auth.py` and `ingest.py` are already structured.
- **`_bounds` and unqualified `first_seen`:** safe because `json_each` exposes no `first_seen` column, so it resolves to the `headlines` row. `code` and `value` are always qualified (`h.code`, `j.value`) in the join queries to avoid any ambiguity.
- **Paywall:** OFF by default in prod (`PAYWALL_ENABLED=False`). The server still clamps authoritatively when it's on; the front-end `#paynote` is purely informational and computed from `/api/auth/me` access flags — no endpoint returns a per-request `clamped` flag, by design.
- **Week boundaries:** Monday-based on the client (`mondayOf`) to line up with `/api/trends`' `%W` bucketing. The graph/people/topics endpoints receive concrete `since`/`until` days, so they don't depend on SQLite's week formatting.
- **`json_each` safety:** every row's `countries_mentioned`/`entities` is written by `db.insert_headline` as `json.dumps(...)` (valid JSON, `"[]"` at worst), so the joins never hit malformed/NULL JSON.
