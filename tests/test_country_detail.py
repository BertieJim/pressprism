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
