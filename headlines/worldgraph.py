"""World mention graph for the "world camps" and map-connections views: one
undirected edge per {reporter, mentioned} country pair, weighted by headline
volume and split by tone.

Same source data as the per-country neighborhood graph (countries_mentioned
JSON on each headline row) but aggregated globally in one pass over the
window: every headline by X mentioning Y (Y != X, Y a 2-letter code) adds 1
to the pair {X,Y} — stored with a < b canonical ordering — and bumps pos/neg
by the headline's tone. Direction is kept as `ab` (headlines written BY `a`
mentioning `b`; the b→a share is `count - ab`) so the UI can say who does the
talking without doubling the edge list. Node size is the country's TOTAL
headline volume in the window (not just mention-bearing rows), so prolific
reporters read big even when most of their output mentions nobody;
mentioned-only countries that never publish here have count 0 and no name.
"""

import datetime
import json
import re
from collections import defaultdict

from fastapi import APIRouter, Depends

from . import auth, db
from .country_detail import _bounds, _country_names

MIN_EDGE_COUNT = 2       # pairs seen once are noise and bloat the payload
MAX_EDGES = 1200         # keep only the strongest pairs by count
DEFAULT_WINDOW_DAYS = 7  # default window when no `since` — avoids full-table scans

_CODE_RE = re.compile(r"^[A-Z]{2}$")


def default_since(until: str | None = None) -> str:
    """First day of the default window: the last DEFAULT_WINDOW_DAYS local
    days ending at `until`, or at the server's local today when the window is
    fully open-ended (same day reckoning as the rest of the API)."""
    end = datetime.date.fromisoformat(until) if until else datetime.date.today()
    return (end - datetime.timedelta(days=DEFAULT_WINDOW_DAYS - 1)).isoformat()


def world_graph(conn, since=None, until=None,
                min_count=MIN_EDGE_COUNT, max_edges=MAX_EDGES):
    volume = defaultdict(int)          # reporter code -> total headlines in window
    pairs = {}                         # (a, b) with a < b -> [count, pos, neg, ab]
    where, params = _bounds(since, until)
    for row in conn.execute(
            f"SELECT code, tone, countries_mentioned FROM headlines WHERE {where}",
            params):
        x = row["code"]
        volume[x] += 1
        try:
            mentioned = json.loads(row["countries_mentioned"] or "[]")
        except ValueError:
            continue
        if not mentioned:
            continue
        tone = row["tone"]
        # Set-comprehension dedupes repeat mentions within one headline: a
        # single headline contributes at most 1 to any pair.
        for y in {m.upper() for m in mentioned if isinstance(m, str)}:
            if y == x or not _CODE_RE.match(y):
                continue
            key = (x, y) if x < y else (y, x)
            edge = pairs.get(key)
            if edge is None:
                edge = pairs[key] = [0, 0, 0, 0]
            edge[0] += 1
            if x == key[0]:            # the reporter is the canonical `a`
                edge[3] += 1
            if tone == "positive":
                edge[1] += 1
            elif tone == "negative":
                edge[2] += 1

    kept = sorted(((k, v) for k, v in pairs.items() if v[0] >= min_count),
                  key=lambda kv: (-kv[1][0], kv[0]))[:max_edges]
    edges = [{"a": a, "b": b, "count": v[0], "pos": v[1], "neg": v[2], "ab": v[3]}
             for (a, b), v in kept]
    codes = {c for (a, b), _ in kept for c in (a, b)}
    names = _country_names(conn, sorted(codes))
    nodes = [{"code": c, "name": names.get(c), "count": volume.get(c, 0)}
             for c in codes]
    nodes.sort(key=lambda n: (-n["count"], n["code"]))
    return {"nodes": nodes, "edges": edges}


router = APIRouter()


@router.get("/api/graph/world")
def world(since: str = None, until: str = None,
          user: dict = Depends(auth.current_user)):
    since, until, clamped = auth.clamp_window(since, until, auth.user_is_paid(user))
    if not since:
        since = default_since(until)
    graph = world_graph(db.connect(), since, until)
    return {**graph, "access": auth.access_dict(user, clamped), "clamped": clamped}
