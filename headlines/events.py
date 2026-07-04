"""Event clustering: group headlines worldwide into shared events.

Hybrid big-data workflow:
1. Every unclustered headline is EMBEDDED locally (zero tokens).
2. If it is >= AUTO_ASSIGN similar to an existing event centroid, it is
   assigned by pure vector math — no LLM call.
3. Leftovers go to the LLM in batches, but each batch's prompt only lists
   the nearest candidate events (plus the current top storylines), so the
   prompt stays small no matter how many events history accumulates.
4. Merging is embedding-proposed (centroid pairs >= MERGE_PROPOSE) and
   LLM-confirmed, which protects stance-split events ("praise of X" vs
   "criticism of X" embed nearly identically but must stay separate).

event_id: NULL = not yet clustered, 0 = local one-off, >0 = event.
"""

import json

import numpy as np

from . import db
from .embed import embed_texts, to_blob, from_blob, running_mean
from .llm import assign_events, merge_events

BATCH = 60
AUTO_ASSIGN = 0.80     # cosine sim to a centroid that skips the LLM
CANDIDATE_SIM = 0.50   # nearest events offered to the LLM as candidates
CANDIDATES_PER_HEADLINE = 6
TOP_EVENTS_IN_PROMPT = 30
MERGE_PROPOSE = 0.82   # centroid pairs above this are proposed for merging


def _load_centroids(conn):
    rows = conn.execute(
        "SELECT id, title, centroid, n_members FROM events WHERE centroid IS NOT NULL"
    ).fetchall()
    if not rows:
        return [], np.zeros((0, 384), dtype=np.float32)
    matrix = np.stack([from_blob(r["centroid"]) for r in rows])
    return rows, matrix


def _top_event_titles(conn, limit=TOP_EVENTS_IN_PROMPT):
    return conn.execute("""
        SELECT e.id, e.title, COUNT(h.id) AS n FROM events e
        JOIN headlines h ON h.event_id = e.id
        GROUP BY e.id ORDER BY n DESC LIMIT ?
    """, (limit,)).fetchall()


def _assign(conn, headline_id, event_id, vec=None, event_rows=None):
    with db._lock:
        conn.execute("UPDATE headlines SET event_id = ? WHERE id = ?",
                     (event_id, headline_id))
        if event_id and vec is not None and event_rows is not None:
            row = event_rows.get(event_id)
            if row is not None:
                centroid, n = row
                new_c = running_mean(centroid, n, vec)
                conn.execute(
                    "UPDATE events SET centroid = ?, n_members = ?, updated = ? WHERE id = ?",
                    (to_blob(new_c), n + 1, db.now(), event_id))
                event_rows[event_id] = (new_c, n + 1)
        conn.commit()


def _get_or_create_event(conn, title, description, vec):
    ts = db.now()
    with db._lock:
        row = conn.execute(
            "SELECT id, centroid, n_members FROM events WHERE lower(title) = lower(?)",
            (title,)).fetchone()
        if row:
            return row["id"]
        cur = conn.execute(
            "INSERT INTO events (title, description, created, updated, centroid, n_members)"
            " VALUES (?,?,?,?,?,?)",
            (title.strip(), (description or "").strip(), ts, ts, to_blob(vec), 1))
        conn.commit()
        return cur.lastrowid


def cluster_unassigned(max_batches=None, on_progress=print):
    """Cluster all not-yet-assigned headlines: vectors first, LLM for the rest."""
    conn = db.connect()
    rows = conn.execute("""
        SELECT id, code, english, original FROM headlines
        WHERE event_id IS NULL ORDER BY id
    """).fetchall()
    if not rows:
        return 0

    texts = [r["english"] or r["original"] for r in rows]
    vecs = embed_texts(texts)
    event_list, centroids = _load_centroids(conn)
    event_rows = {r["id"]: (from_blob(r["centroid"]), r["n_members"] or 1)
                  for r in event_list}
    titles = {r["id"]: r["title"] for r in event_list}

    auto_assigned = 0
    leftovers = []  # (row, vec, [candidate event ids])
    if len(event_list):
        sims = vecs @ centroids.T
        for i, row in enumerate(rows):
            order = np.argsort(-sims[i])[:CANDIDATES_PER_HEADLINE]
            best = order[0]
            if sims[i][best] >= AUTO_ASSIGN:
                _assign(conn, row["id"], event_list[best]["id"], vecs[i], event_rows)
                auto_assigned += 1
            else:
                cands = [event_list[j]["id"] for j in order
                         if sims[i][j] >= CANDIDATE_SIM]
                leftovers.append((row, vecs[i], cands))
    else:
        leftovers = [(row, vecs[i], []) for i, row in enumerate(rows)]
    if auto_assigned:
        on_progress(f"  events: {auto_assigned} headlines auto-assigned by embeddings (no LLM)")

    done_batches = 0
    while leftovers and (max_batches is None or done_batches < max_batches):
        batch, leftovers = leftovers[:BATCH], leftovers[BATCH:]
        cand_ids = {c for _, _, cands in batch for c in cands}
        cand_ids.update(r["id"] for r in _top_event_titles(conn))
        known = [(i, titles.get(i) or _title_of(conn, i, titles)) for i in cand_ids]
        known = [(i, t) for i, t in known if t]
        payload = [(r["code"], r["english"] or r["original"]) for r, _, _ in batch]
        try:
            assignments = assign_events(known, payload)
        except Exception as e:  # noqa: BLE001
            on_progress(f"  ✗ event clustering failed: {e}")
            break
        known_ids = {i for i, _ in known}
        by_n = {}
        for a in assignments:
            try:
                by_n[int(a["n"])] = a
            except (KeyError, TypeError, ValueError):
                continue
        for n, (row, vec, _) in enumerate(batch, start=1):
            a = by_n.get(n)
            if a and a.get("new_event"):
                event_id = _get_or_create_event(conn, a["new_event"],
                                                a.get("description"), vec)
                titles[event_id] = a["new_event"]
                if event_id not in event_rows:
                    event_rows[event_id] = (vec, 1)
                else:
                    _assign(conn, row["id"], event_id, vec, event_rows)
                    continue
                _assign(conn, row["id"], event_id)
            elif a and a.get("event_id") in known_ids:
                _assign(conn, row["id"], a["event_id"], vec, event_rows)
            else:
                _assign(conn, row["id"], 0)
        done_batches += 1
        on_progress(f"  events: LLM batch {done_batches}, {len(batch)} headlines")
    return auto_assigned + done_batches * BATCH


def _title_of(conn, event_id, cache):
    row = conn.execute("SELECT title FROM events WHERE id = ?", (event_id,)).fetchone()
    if row:
        cache[event_id] = row["title"]
        return row["title"]
    return None


def backfill_centroids(on_progress=print):
    """Compute centroids for events created before embeddings existed."""
    conn = db.connect()
    rows = conn.execute("SELECT id FROM events WHERE centroid IS NULL").fetchall()
    on_progress(f"backfilling centroids for {len(rows)} events")
    for r in rows:
        members = conn.execute(
            "SELECT english, original FROM headlines WHERE event_id = ? LIMIT 20",
            (r["id"],)).fetchall()
        texts = [m["english"] or m["original"] for m in members]
        if not texts:
            continue
        vecs = embed_texts(texts)
        centroid = vecs.mean(axis=0)
        centroid /= max(np.linalg.norm(centroid), 1e-9)
        with db._lock:
            conn.execute("UPDATE events SET centroid = ?, n_members = ? WHERE id = ?",
                         (to_blob(centroid), len(texts), r["id"]))
            conn.commit()
    return len(rows)


def consolidate(on_progress=print, max_pairs=40):
    """Embedding-proposed, LLM-confirmed merge of duplicate storylines."""
    conn = db.connect()
    event_list, centroids = _load_centroids(conn)
    if len(event_list) < 2:
        return 0
    sims = centroids @ centroids.T
    np.fill_diagonal(sims, 0)
    pairs = []
    for i, j in zip(*np.where(sims >= MERGE_PROPOSE)):
        if i < j:
            pairs.append((float(sims[i][j]), event_list[i], event_list[j]))
    if not pairs:
        return 0
    pairs.sort(key=lambda p: -p[0])
    pairs = pairs[:max_pairs]
    involved = {}
    for _, a, b in pairs:
        involved[a["id"]] = a["title"]
        involved[b["id"]] = b["title"]
    try:
        merges = merge_events(sorted(involved.items()))
    except Exception as e:  # noqa: BLE001
        on_progress(f"  ✗ event merge failed: {e}")
        return 0
    valid_ids = set(involved)
    merged = 0
    kept = []
    with db._lock:
        for m in merges:
            into = m.get("into")
            victims = [v for v in m.get("merge", []) if v in valid_ids and v != into]
            if into not in valid_ids or not victims:
                continue
            placeholders = ",".join("?" * len(victims))
            conn.execute(f"UPDATE headlines SET event_id = ? WHERE event_id IN ({placeholders})",
                         [into] + victims)
            conn.execute(f"DELETE FROM events WHERE id IN ({placeholders})", victims)
            merged += len(victims)
            kept.append(into)
        if kept:  # force centroid recompute over the enlarged membership
            placeholders = ",".join("?" * len(kept))
            conn.execute(f"UPDATE events SET centroid = NULL WHERE id IN ({placeholders})", kept)
        conn.commit()
    if merged:
        backfill_centroids(on_progress=lambda m: None)
        on_progress(f"  events: merged {merged} duplicate storylines")
    return merged


def _window(since=None, until=None):
    clauses, params = [], []
    if since:
        clauses.append("h.first_seen >= ?")
        params.append(db.local_day_to_utc(since))
    if until:
        clauses.append("h.first_seen <= ?")
        params.append(db.local_day_to_utc(until, end=True))
    return (" AND " + " AND ".join(clauses) if clauses else ""), params


def event_overview(limit=40, min_headlines=2, since=None, until=None):
    """Ranked events with per-country coverage and tone, optionally windowed."""
    conn = db.connect()
    where, params = _window(since, until)
    events = {}
    for r in conn.execute(f"""
        SELECT e.id, e.title, e.description,
               COUNT(h.id) AS n, COUNT(DISTINCT h.code) AS countries,
               MAX(h.first_seen) AS latest
        FROM events e JOIN headlines h ON h.event_id = e.id {where}
        GROUP BY e.id HAVING n >= ?
        ORDER BY n DESC, latest DESC LIMIT ?
    """, params + [min_headlines, limit]):
        events[r["id"]] = {
            "id": r["id"], "title": r["title"], "description": r["description"],
            "headlines": r["n"], "countries": r["countries"], "latest": r["latest"],
            "coverage": {},
        }
    if events:
        ids = ",".join(str(i) for i in events)
        for r in conn.execute(f"""
            SELECT h.event_id, h.code, COUNT(*) AS n,
                   AVG(CASE h.tone WHEN 'positive' THEN 1 WHEN 'negative' THEN -1 ELSE 0 END) AS tone
            FROM headlines h WHERE h.event_id IN ({ids}) {where}
            GROUP BY h.event_id, h.code
        """, params):
            events[r["event_id"]]["coverage"][r["code"]] = {
                "count": r["n"], "tone": round(r["tone"] or 0, 2),
            }
    return list(events.values())


def event_detail(event_id: int, since=None, until=None):
    conn = db.connect()
    event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if not event:
        return None
    where, params = _window(since, until)
    rows = conn.execute(f"""
        SELECT h.code, h.country, h.outlet, h.original, h.english, h.tone,
               h.category, h.first_seen, h.source_url
        FROM headlines h WHERE h.event_id = ? {where}
        ORDER BY h.code, h.first_seen DESC
    """, [event_id] + params).fetchall()
    by_country = {}
    for r in rows:
        by_country.setdefault(r["code"], {"code": r["code"], "country": r["country"],
                                          "headlines": []})
        by_country[r["code"]]["headlines"].append(dict(r))
    return {"id": event["id"], "title": event["title"],
            "description": event["description"],
            "countries": sorted(by_country.values(),
                                key=lambda c: -len(c["headlines"]))}
