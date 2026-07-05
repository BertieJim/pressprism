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
