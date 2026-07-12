"""World mention graph: undirected tone-split country pairs + /api/graph/world.
Reads the same headlines fixture DB pattern as the country-detail tests."""

import datetime
import itertools
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import auth, db, worldgraph

_ids = itertools.count(1)


@pytest.fixture
def conn(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    c = db.connect()
    yield c
    db._local.conn = None


def _add(conn, code, mentioned=(), tone=None,
         first_seen="2026-06-15T12:00:00Z", country=None):
    n = next(_ids)
    conn.execute(
        "INSERT INTO headlines (hash, code, country, outlet, original,"
        " countries_mentioned, first_seen, last_seen, tone)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (f"w{n}", code, country or code, "Outlet", f"t{n}",
         json.dumps(list(mentioned)), first_seen, first_seen, tone),
    )
    conn.commit()


def test_pairs_are_undirected_with_canonical_order_and_tone_split(conn):
    _add(conn, "US", mentioned=["CN"], tone="positive")
    _add(conn, "US", mentioned=["CN"], tone="negative")
    _add(conn, "CN", mentioned=["US"], tone="neutral")   # merges into the same pair

    g = worldgraph.world_graph(conn)

    assert g["edges"] == [{"a": "CN", "b": "US", "count": 3, "pos": 1, "neg": 1,
                           "ab": 1}]                     # 1 of the 3 written by CN


def test_direction_split_counts_reporter_side(conn):
    for _ in range(3):
        _add(conn, "FR", mentioned=["RU"])               # F < R: reporter is `a`
    _add(conn, "RU", mentioned=["FR"])

    (edge,) = worldgraph.world_graph(conn)["edges"]
    assert (edge["a"], edge["b"]) == ("FR", "RU")
    assert edge["count"] == 4 and edge["ab"] == 3        # b->a share = count - ab


def test_node_counts_are_total_volume_and_names_from_db(conn):
    _add(conn, "US", mentioned=["CN"], country="United States")
    _add(conn, "US", mentioned=["CN"], country="United States")
    _add(conn, "US", country="United States")            # no mentions, still volume
    _add(conn, "CN", country="China")                     # volume without edges
    _add(conn, "US", mentioned=["TV", "TV"], country="United States")
    _add(conn, "US", mentioned=["TV"], country="United States")

    g = worldgraph.world_graph(conn)

    nodes = {n["code"]: n for n in g["nodes"]}
    assert set(nodes) == {"US", "CN", "TV"}
    assert nodes["US"] == {"code": "US", "name": "United States", "count": 5}
    assert nodes["CN"]["count"] == 1                      # total volume, not edge weight
    assert nodes["TV"] == {"code": "TV", "name": None, "count": 0}  # mentioned-only
    # duplicate mentions within one headline count once
    assert {e["count"] for e in g["edges"] if e["a"] == "TV"} == {2}


def test_min_count_filter_drops_singletons(conn):
    _add(conn, "US", mentioned=["CN"])
    _add(conn, "US", mentioned=["CN"])
    _add(conn, "US", mentioned=["RU"])                    # pair seen once

    g = worldgraph.world_graph(conn)
    assert [(e["a"], e["b"]) for e in g["edges"]] == [("CN", "US")]
    assert all(n["code"] != "RU" for n in g["nodes"])     # nodes only from kept edges

    g1 = worldgraph.world_graph(conn, min_count=1)
    assert {(e["a"], e["b"]) for e in g1["edges"]} == {("CN", "US"), ("RU", "US")}


def test_edge_cap_keeps_strongest_pairs(conn):
    for _ in range(3):
        _add(conn, "US", mentioned=["CN"])
    for _ in range(2):
        _add(conn, "RU", mentioned=["UA"])

    g = worldgraph.world_graph(conn, max_edges=1)

    assert [(e["a"], e["b"]) for e in g["edges"]] == [("CN", "US")]
    assert {n["code"] for n in g["nodes"]} == {"CN", "US"}


def test_self_mentions_and_non_codes_are_ignored(conn):
    for _ in range(2):
        _add(conn, "US", mentioned=["US", "XYZ", "", 42, "cn"])

    g = worldgraph.world_graph(conn)

    # lower-case mention is normalised; self/junk contribute nothing
    assert g["edges"] == [{"a": "CN", "b": "US", "count": 2, "pos": 0, "neg": 0,
                           "ab": 0}]


def test_window_filtering(conn):
    for _ in range(2):
        _add(conn, "US", mentioned=["CN"], first_seen="2026-06-15T12:00:00Z")
    for _ in range(2):
        _add(conn, "US", mentioned=["RU"], first_seen="2026-06-01T12:00:00Z")

    g = worldgraph.world_graph(conn, since="2026-06-14", until="2026-06-16")

    assert [(e["a"], e["b"]) for e in g["edges"]] == [("CN", "US")]
    assert {n["code"]: n["count"] for n in g["nodes"]} == {"US": 2, "CN": 0}


def test_default_since_is_last_seven_local_days():
    today = datetime.date.today()
    assert worldgraph.default_since() == (today - datetime.timedelta(days=6)).isoformat()
    assert worldgraph.default_since("2026-06-10") == "2026-06-04"


# ----- route -----------------------------------------------------------------
@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    db.connect()                       # create schema
    app = FastAPI()
    app.include_router(worldgraph.router)
    yield TestClient(app)
    db._local.conn = None


def test_route_contract_shape(api):
    c = db.connect()
    for _ in range(2):
        _add(c, "US", mentioned=["CN"], tone="negative",
             first_seen=db.now(), country="United States")
    body = api.get("/api/graph/world").json()
    assert set(body) == {"nodes", "edges", "access", "clamped"}
    assert body["clamped"] is False
    assert body["access"]["logged_in"] is False and "today" in body["access"]
    assert body["edges"] == [{"a": "CN", "b": "US", "count": 2, "pos": 0, "neg": 2,
                              "ab": 0}]
    assert all(e["a"] < e["b"] for e in body["edges"])
    assert {"code", "name", "count"} == set(body["nodes"][0])


def test_route_defaults_to_recent_window_but_allows_wider(api):
    c = db.connect()
    old = (datetime.date.today() - datetime.timedelta(days=20)).isoformat()
    for _ in range(2):
        _add(c, "US", mentioned=["CN"], first_seen=db.now())
        _add(c, "US", mentioned=["RU"], first_seen=f"{old}T12:00:00Z")
    body = api.get("/api/graph/world").json()
    assert {(e["a"], e["b"]) for e in body["edges"]} == {("CN", "US")}
    # explicit wider window still reaches the old rows
    wide = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    body = api.get("/api/graph/world", params={"since": wide}).json()
    assert {(e["a"], e["b"]) for e in body["edges"]} == {("CN", "US"), ("RU", "US")}


def test_route_clamps_free_users(api, monkeypatch):
    monkeypatch.setattr(auth, "PAYWALL_ENABLED", True)
    monkeypatch.setattr(auth, "FREE_WINDOW_DAYS", 7)
    c = db.connect()
    for _ in range(2):
        _add(c, "US", mentioned=["CN"], first_seen="2020-01-01T12:00:00Z")
    body = api.get("/api/graph/world",
                   params={"since": "2020-01-01", "until": "2020-01-02"}).json()
    assert body["clamped"] is True and body["access"]["clamped"] is True
    assert body["edges"] == [] and body["nodes"] == []


@pytest.mark.parametrize("params", [
    {"since": "not-a-date"},
    {"until": "2026-02-31"},
    {"since": "2026-06-15T12:00:00"},
])
def test_route_malformed_day_window_is_400(api, params):
    assert api.get("/api/graph/world", params=params).status_code == 400
