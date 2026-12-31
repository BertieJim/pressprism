"""Country-detail aggregation: mention graph, top people, top topics.
All read from the existing headlines table via json_each/json_extract."""

import itertools
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import auth, country_detail, db

_ids = itertools.count(1)


@pytest.fixture
def conn(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    c = db.connect()
    yield c
    db._local.conn = None


def _add(conn, code, mentioned=(), entities=(), category=None,
         first_seen="2026-06-15T12:00:00Z", country=None, tone=None):
    """Insert one headline row with explicit first_seen and JSON aspect columns."""
    n = next(_ids)
    conn.execute(
        "INSERT INTO headlines (hash, code, country, outlet, original, category,"
        " countries_mentioned, entities, first_seen, last_seen, tone)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (f"h{n}", code, country or code, "Outlet", f"t{n}", category,
         json.dumps(list(mentioned)), json.dumps(list(entities)),
         first_seen, first_seen, tone),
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
    assert g["nodes"][0] == {"code": "US", "focus": True, "weight": 0, "name": "US"}
    partners = {n["code"]: n["weight"] for n in g["nodes"] if not n["focus"]}
    assert partners == {"IR": 4, "CN": 2}        # IR: 3 out + 1 in; CN: 2 out
    edges = {(e["from"], e["to"]): e["count"] for e in g["edges"]}
    assert edges[("US", "IR")] == 3
    assert edges[("IR", "US")] == 1
    assert edges[("US", "CN")] == 2
    assert edges[("IR", "CN")] == 1              # partner-partner kept at min_edge=1
    assert ("US", "US") not in edges             # self-mention excluded


def test_graph_edges_carry_tone_split(conn):
    _add(conn, "US", mentioned=["IR"], tone="positive")
    _add(conn, "US", mentioned=["IR"], tone="positive")
    _add(conn, "US", mentioned=["IR"], tone="negative")
    _add(conn, "US", mentioned=["IR"], tone="neutral")
    _add(conn, "US", mentioned=["IR"])                   # NULL tone counts toward neither
    _add(conn, "IR", mentioned=["US"], tone="negative")

    g = country_detail.mention_graph(conn, "US", min_edge=1)

    edges = {(e["from"], e["to"]): e for e in g["edges"]}
    assert edges[("US", "IR")] == {"from": "US", "to": "IR",
                                   "count": 5, "pos": 2, "neg": 1}
    assert edges[("IR", "US")] == {"from": "IR", "to": "US",
                                   "count": 1, "pos": 0, "neg": 1}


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
                 "nodes": [{"code": "ZZ", "focus": True, "weight": 0, "name": None}],
                 "edges": []}


def test_graph_nodes_carry_country_names(conn):
    _add(conn, "US", mentioned=["IR", "XX"], country="United States")
    _add(conn, "IR", mentioned=["US"], country="Iran")

    g = country_detail.mention_graph(conn, "US", min_edge=1)

    names = {n["code"]: n["name"] for n in g["nodes"]}
    assert names["US"] == "United States"
    assert names["IR"] == "Iran"
    assert names["XX"] is None                   # mentioned-only, never publishes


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


def test_daily_counts_groups_days_with_tone_split(conn):
    _add(conn, "US", first_seen="2026-06-15T12:00:00Z", tone="positive")
    _add(conn, "US", first_seen="2026-06-15T12:30:00Z", tone="negative")
    _add(conn, "US", first_seen="2026-06-15T13:00:00Z", tone="neutral")
    _add(conn, "US", first_seen="2026-06-13T12:00:00Z", tone="negative")
    _add(conn, "FR", first_seen="2026-06-15T12:00:00Z", tone="positive")  # other country

    days = country_detail.daily_counts(conn, "US")

    assert [d["day"][:10] for d in days] == sorted(
        (d["day"] for d in days), reverse=True)          # newest first
    assert len(days) == 2
    d15 = next(d for d in days if d["count"] == 3)
    assert d15 == {"day": d15["day"], "count": 3, "pos": 1, "neg": 1}
    d13 = next(d for d in days if d["count"] == 1)
    assert (d13["pos"], d13["neg"]) == (0, 1)


def test_daily_counts_window_and_empty(conn):
    _add(conn, "US", first_seen="2026-06-15T12:00:00Z")
    _add(conn, "US", first_seen="2026-06-10T12:00:00Z")
    days = country_detail.daily_counts(conn, "US",
                                       since="2026-06-14", until="2026-06-16")
    assert len(days) == 1 and days[0]["count"] == 1
    assert country_detail.daily_counts(conn, "ZZ") == []


def test_access_dict_today_matches_day_grouping(conn):
    """Clients label day chips with access_dict()'s `today` and fill them from
    daily_counts(); both must reckon "today" identically or a just-seen
    headline lands under a chip that isn't labeled Today."""
    _add(conn, "US", first_seen=db.now())
    today = auth.access_dict(None)["today"]
    assert country_detail.daily_counts(conn, "US")[0]["day"] == today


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
        _add(c, "US", mentioned=["IR"], tone="positive")
    r = api.get("/api/country/us/graph")           # lower-case code is upcased
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == "US"
    assert body["nodes"][0]["code"] == "US"
    edge = next(e for e in body["edges"] if e["from"] == "US" and e["to"] == "IR")
    assert (edge["count"], edge["pos"], edge["neg"]) == (2, 2, 0)


def test_people_and_topics_routes(api):
    c = db.connect()
    _add(c, "US", entities=[{"name": "Ann", "type": "person", "identity": "Senator"}],
         category="politics")
    assert api.get("/api/country/US/people").json()["people"][0]["name"] == "Ann"
    assert api.get("/api/country/US/topics").json()["topics"][0]["category"] == "politics"


def test_days_route_shape_and_clamp(api, monkeypatch):
    c = db.connect()
    _add(c, "US", first_seen="2026-06-15T12:00:00Z", tone="positive")
    body = api.get("/api/country/us/days").json()          # lower-case code upcased
    assert body["code"] == "US" and body["clamped"] is False
    assert body["days"][0]["count"] == 1 and body["days"][0]["pos"] == 1
    # Paywall on: anonymous caller is clamped and the old day disappears.
    monkeypatch.setattr(auth, "PAYWALL_ENABLED", True)
    monkeypatch.setattr(auth, "FREE_WINDOW_DAYS", 7)
    body = api.get("/api/country/us/days").json()
    assert body["clamped"] is True and body["days"] == []


@pytest.mark.parametrize("params", [
    {"since": "not-a-date"},
    {"until": "2026-02-31"},          # right shape, impossible calendar day
    {"since": "2026-06-15T12:00:00"}, # timestamps are not day windows
])
def test_malformed_day_window_is_400(api, params):
    for route in ("graph", "days", "people", "topics"):
        assert api.get(f"/api/country/US/{route}", params=params).status_code == 400


def test_routes_clamp_window_for_free_users(api, monkeypatch):
    monkeypatch.setattr(auth, "PAYWALL_ENABLED", True)
    monkeypatch.setattr(auth, "FREE_WINDOW_DAYS", 7)
    c = db.connect()
    _add(c, "US", mentioned=["IR"], first_seen="2020-01-01T12:00:00Z")   # ancient
    # Anonymous (unpaid) caller asking for the old day is clamped to the free floor,
    # so the ancient row is excluded and the graph has no partners.
    r = api.get("/api/country/US/graph", params={"since": "2020-01-01", "until": "2020-01-02"})
    assert r.json()["nodes"] == [{"code": "US", "focus": True, "weight": 0, "name": "US"}]


def test_country_page_route(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_SCHEDULER", "1")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    c = db.connect()
    _add(c, "JP")
    from headlines import server
    client = TestClient(server.app)
    ok = client.get("/country/JP")
    assert ok.status_code == 200 and "text/html" in ok.headers["content-type"]
    assert client.get("/country/XXX").status_code == 404   # not 2 letters
    assert client.get("/country/QQ").status_code == 404    # 2 letters, no data
    db._local.conn = None


def test_country_offset_paging(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_SCHEDULER", "1")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    c = db.connect()
    for i in range(5):
        _add(c, "US", first_seen=f"2026-06-15T12:00:0{i}Z")
    from headlines import server
    client = TestClient(server.app)
    p1 = client.get("/api/country/US", params={"limit": 2, "offset": 0}).json()
    p2 = client.get("/api/country/US", params={"limit": 2, "offset": 2}).json()
    assert len(p1["headlines"]) == 2 and len(p2["headlines"]) == 2
    assert {h["id"] for h in p1["headlines"]}.isdisjoint({h["id"] for h in p2["headlines"]})
    # offset past the end → 200 with empty list (NOT 404), so "load more" can stop cleanly
    past = client.get("/api/country/US", params={"limit": 2, "offset": 99})
    assert past.status_code == 200 and past.json()["headlines"] == []
    # first page empty for an unknown country still 404 (unchanged drawer contract)
    assert client.get("/api/country/ZZ", params={"offset": 0}).status_code == 404
    db._local.conn = None
