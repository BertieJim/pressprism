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


def _country_names(conn, codes):
    """Display names for codes, from this DB's own headline rows. Codes that
    never publish here (mentioned-only) simply have no name."""
    if not codes:
        return {}
    ph = ",".join("?" * len(codes))
    return {r["code"]: r["country"] for r in conn.execute(
        f"""SELECT code, MIN(country) AS country FROM headlines
            WHERE code IN ({ph}) GROUP BY code""", list(codes))}


def mention_graph(conn, code, since=None, until=None, limit=8, min_edge=2):
    """Directed mention neighborhood for `code`: focus node + top `limit`
    partners (ranked by combined outbound+inbound volume with the focus), and
    all directed edges among that set. Partner-to-partner edges below `min_edge`
    are dropped; self-mentions are excluded. Nodes carry the country's display
    name when this DB knows it (name is None for mentioned-only codes). Each
    edge also splits its count by tone (`pos`/`neg` headline counts) so the UI
    can color friction vs friendliness."""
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
    names = _country_names(conn, [n["code"] for n in nodes])
    for n in nodes:
        n["name"] = names.get(n["code"])

    edges = []
    if partners:
        s = [code] + partners
        ph = ",".join("?" * len(s))
        for r in conn.execute(
            f"""SELECT h.code AS frm, j.value AS dst, COUNT(*) AS n,
                       SUM(h.tone = 'positive') AS pos,
                       SUM(h.tone = 'negative') AS neg
                FROM headlines h, json_each(h.countries_mentioned) j
                WHERE h.code IN ({ph}) AND j.value IN ({ph})
                      AND h.code <> j.value AND {where}
                GROUP BY frm, dst""", s + s + params):
            touches_focus = code in (r["frm"], r["dst"])
            if not touches_focus and r["n"] < min_edge:
                continue
            edges.append({"from": r["frm"], "to": r["dst"], "count": r["n"],
                          "pos": r["pos"] or 0, "neg": r["neg"] or 0})

    return {"code": code, "nodes": nodes, "edges": edges}


def daily_counts(conn, code, since=None, until=None):
    """Headline volume per local calendar day for the day strip, newest first:
    [{day, count, pos, neg}]. Grouping uses SQLite 'localtime' so a chip's
    count matches exactly what /api/country/{code}?since=day&until=day returns
    (both sides interpret days in the server's timezone). Clients must label
    and anchor these days with auth.access_dict()'s `today` — not the browser
    date — so "Today"/"Yesterday" share the same reckoning as the counts."""
    where, params = _bounds(since, until)
    return [{"day": r["day"], "count": r["n"],
             "pos": r["pos"] or 0, "neg": r["neg"] or 0}
            for r in conn.execute(
                f"""SELECT strftime('%Y-%m-%d', first_seen, 'localtime') AS day,
                           COUNT(*) AS n,
                           SUM(tone = 'positive') AS pos,
                           SUM(tone = 'negative') AS neg
                    FROM headlines
                    WHERE code = ? AND {where}
                    GROUP BY day ORDER BY day DESC""", [code] + params)]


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


router = APIRouter()


@router.get("/api/country/{code}/graph")
def country_graph(code: str, since: str = None, until: str = None,
                  limit: int = 8, min_edge: int = 2,
                  user: dict = Depends(auth.current_user)):
    since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))
    return mention_graph(db.connect(), code.upper(), since, until, limit, min_edge)


@router.get("/api/country/{code}/days")
def country_days(code: str, since: str = None, until: str = None,
                 user: dict = Depends(auth.current_user)):
    since, until, clamped = auth.clamp_window(since, until, auth.user_is_paid(user))
    return {"code": code.upper(),
            "days": daily_counts(db.connect(), code.upper(), since, until),
            "clamped": clamped}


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
