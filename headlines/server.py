"""FastAPI server: JSON API + front page, with a background scheduler that
re-scrapes all outlets on an interval (only new headlines cost LLM tokens).
"""

import json
import os
import re
import threading
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import admin, auth, billing, country_detail, db, ingest, ratelimit, seo, watchdog, worldgraph
from .incremental import run_cycle

STATIC_DIR = Path(__file__).parent / "static"
SCRAPE_INTERVAL_MIN = float(os.environ.get("SCRAPE_INTERVAL_MIN", "20"))

app = FastAPI(title="Press Prism")
app.add_middleware(ratelimit.RateLimitMiddleware)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(billing.router)
app.include_router(ingest.router)
app.include_router(country_detail.router)
app.include_router(worldgraph.router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
_scheduler_state = {"last_cycle": None, "running": False, "new_last_cycle": 0,
                    "cycle_started": None}


def _scheduler_loop():
    while True:
        _scheduler_state["cycle_started"] = db.now()
        _scheduler_state["running"] = True
        try:
            new = run_cycle(on_progress=lambda m: print(f"[scheduler] {m}", flush=True))
            _scheduler_state["new_last_cycle"] = new
        except Exception as e:  # noqa: BLE001 — keep the scheduler alive
            print(f"[scheduler] cycle failed: {e}", flush=True)
        try:
            # Rides the cycle cadence: emails ALERT_EMAIL if the residential
            # relay (the only source for IP-blocked outlets) has gone silent.
            ingest.check_relay_health()
        except Exception as e:  # noqa: BLE001
            print(f"[scheduler] relay health check failed: {e}", flush=True)
        _scheduler_state["running"] = False
        _scheduler_state["last_cycle"] = db.now()
        time.sleep(SCRAPE_INTERVAL_MIN * 60)


@app.on_event("startup")
def _start_scheduler():
    if os.environ.get("NO_SCHEDULER") != "1":
        threading.Thread(target=_scheduler_loop, daemon=True).start()
        # Separate thread on purpose: check_relay_health rides the scheduler
        # loop and dies with it when a cycle hangs (the 2026-07-12 lesson).
        threading.Thread(target=watchdog.watchdog_loop,
                         args=(_scheduler_state, SCRAPE_INTERVAL_MIN),
                         daemon=True).start()


@app.get("/")
def index():
    return HTMLResponse(seo.render_index())


@app.get("/about")
def about_page():
    return HTMLResponse(seo.render_about())


@app.get("/admin")
def admin_page(user: dict = Depends(auth.current_user)):
    # The shell itself holds no data (the API is what's gated), but 404-ing
    # non-admins keeps the URL indistinguishable from a route that doesn't exist.
    if not auth.user_is_admin(user):
        raise HTTPException(404, "Not Found")
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/robots.txt")
def robots():
    return PlainTextResponse(seo.robots_txt())


@app.get("/sitemap.xml")
def sitemap():
    return Response(seo.sitemap_xml(), media_type="application/xml")


@app.get("/BingSiteAuth.xml")
def bing_site_auth():
    # Bing Webmaster Tools ownership proof — must live at the site root.
    return FileResponse(STATIC_DIR / "BingSiteAuth.xml", media_type="application/xml")


@app.get("/.well-known/atproto-did")
def atproto_did():
    # Bluesky handle verification: makes @pressprism.com the account handle.
    # Exact DID, text/plain, no trailing newline.
    return PlainTextResponse("did:plc:qw7c5otzar6jweo5ixc7vrfe")


@app.get("/welcome")
def welcome_page():
    # Post-checkout landing (the Payment Link's after-payment redirect).
    # noindex'd; fulfillment itself is webhook-driven, the page only reflects it.
    return FileResponse(STATIC_DIR / "welcome.html")


_CODE_RE = re.compile(r"^[A-Za-z]{2}$")


@app.get("/country/{code}")
def country_page(code: str):
    if not _CODE_RE.match(code):
        raise HTTPException(404, "unknown country")
    page = seo.render_country(code)
    if page is None:  # a real code shape but no such country in the archive
        raise HTTPException(404, "unknown country")
    return HTMLResponse(page)


def _window_sql(since, until):
    clauses, params = ["1=1"], []
    if since:
        clauses.append("first_seen >= ?")
        params.append(db.local_day_to_utc(since))
    if until:
        clauses.append("first_seen <= ?")
        params.append(db.local_day_to_utc(until, end=True))
    return " AND ".join(clauses), params


@app.get("/api/overview")
def overview(since: str = None, until: str = None,
             user: dict = Depends(auth.current_user)):
    since, until, clamped = auth.clamp_window(since, until, auth.user_is_paid(user))
    conn = db.connect()
    where, params = _window_sql(since, until)
    countries = {}
    rows = conn.execute(f"""
        SELECT code, country, COUNT(*) AS n,
               SUM(tone = 'positive') AS pos,
               SUM(tone = 'negative') AS neg,
               SUM(scope = 'domestic') AS domestic,
               MAX(first_seen) AS latest
        FROM headlines WHERE {where} GROUP BY code
    """, params).fetchall()
    for r in rows:
        countries[r["code"]] = {
            "code": r["code"], "country": r["country"], "count": r["n"],
            "tones": {"positive": r["pos"] or 0, "negative": r["neg"] or 0,
                      "neutral": r["n"] - (r["pos"] or 0) - (r["neg"] or 0)},
            "domestic_share": round((r["domestic"] or 0) / r["n"], 2) if r["n"] else 0,
            "latest": r["latest"],
            "top_categories": [], "top_frames": [], "pulse": None, "themes": [],
        }
    # The scraper commits between these SELECTs: a country whose FIRST row of
    # the window lands mid-request shows up here but not in `countries` (bites
    # hardest just after local midnight, when every count restarts from zero).
    # Skip it — the next poll picks it up whole.
    for r in conn.execute(f"""
        SELECT code, category, COUNT(*) AS n FROM headlines
        WHERE category IS NOT NULL AND {where} GROUP BY code, category
    """, params):
        if r["code"] in countries:
            countries[r["code"]]["top_categories"].append([r["category"], r["n"]])
    for r in conn.execute(f"""
        SELECT code, frame, COUNT(*) AS n FROM headlines
        WHERE frame IS NOT NULL AND {where} GROUP BY code, frame
    """, params):
        if r["code"] in countries:
            countries[r["code"]]["top_frames"].append([r["frame"], r["n"]])
    for c in countries.values():
        c["top_categories"].sort(key=lambda x: -x[1])
        c["top_frames"].sort(key=lambda x: -x[1])
        c["top_categories"] = c["top_categories"][:3]
        c["top_frames"] = c["top_frames"][:3]
    if until:
        # Historical view: the latest pulse recorded within the window.
        pulse_rows = conn.execute("""
            SELECT p.* FROM pulse_history p JOIN (
                SELECT code, MAX(updated) AS u FROM pulse_history
                WHERE updated <= ? GROUP BY code
            ) latest ON latest.code = p.code AND latest.u = p.updated
        """, (db.local_day_to_utc(until, end=True),))
    else:
        pulse_rows = conn.execute("SELECT * FROM country_pulse")
    for r in pulse_rows:
        if r["code"] in countries:
            countries[r["code"]]["pulse"] = r["summary"]
            countries[r["code"]]["themes"] = json.loads(r["themes"] or "[]")
    return {
        "countries": sorted(countries.values(), key=lambda c: c["country"]),
        "scheduler": {**_scheduler_state, "interval_min": SCRAPE_INTERVAL_MIN,
                      "watchdog": watchdog.status()},
        "access": auth.access_dict(user, clamped),
    }


@app.get("/api/country/{code}")
def country(code: str, limit: int = 100, offset: int = 0, since: str = None, until: str = None,
            user: dict = Depends(auth.current_user)):
    since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))
    conn = db.connect()
    where, params = _window_sql(since, until)
    rows = [dict(r) for r in conn.execute(f"""
        SELECT * FROM headlines WHERE code = ? AND {where}
        ORDER BY first_seen DESC, id DESC LIMIT ? OFFSET ?
    """, [code.upper()] + params + [limit, offset])]
    if not rows and offset == 0:
        raise HTTPException(404, f"no headlines for {code}")
    for r in rows:
        r["entities"] = json.loads(r.get("entities") or "[]")
        r["countries_mentioned"] = json.loads(r.get("countries_mentioned") or "[]")
    return {"code": code.upper(), "headlines": rows}


class MatchAnswers(BaseModel):
    categories: list  # up to 3 IPTC categories the user picked
    frames: list      # up to 2 frames
    values: dict      # axis -> 0-10 (critical_voice, individualism, ...)


MIN_HEADLINES_FOR_MATCH = 8

# Phrasing for shared values shown in the result, [low-end, high-end].
_VALUE_PHRASES = {
    "critical_voice": ["leaders deserve respect, not roasting",
                       "power exists to be questioned — out loud"],
    "individualism": ["the community comes before the self",
                      "individual lives matter more than collective glory"],
    "openness": ["home is what matters most",
                 "eyes on the whole world"],
    "tradition": ["modern, secular, future-facing",
                  "heritage and tradition run deep"],
    "optimism": ["clear-eyed about hard times",
                 "the future genuinely looks bright"],
}


@app.post("/api/match")
def match(answers: MatchAnswers):
    """Entertainment: rank countries by how much their media's projected
    values and current obsessions resemble the user. Values dominate (60%),
    taste in topics/storylines is the rest. Pure DB math, no LLM tokens."""
    conn = db.connect()
    profiles = {}
    for r in conn.execute("""
        SELECT code, country, COUNT(*) AS n FROM headlines
        GROUP BY code HAVING n >= ?
    """, (MIN_HEADLINES_FOR_MATCH,)):
        profiles[r["code"]] = {
            "code": r["code"], "country": r["country"], "n": r["n"],
            "cat": {}, "frame": {},
        }
    for field, key in (("category", "cat"), ("frame", "frame")):
        for r in conn.execute(f"""
            SELECT code, {field} AS v, COUNT(*) AS n FROM headlines
            WHERE {field} IS NOT NULL GROUP BY code, {field}
        """):
            if r["code"] in profiles:
                profiles[r["code"]][key][r["v"]] = r["n"] / profiles[r["code"]]["n"]
    pulses = {r["code"]: dict(r) for r in conn.execute("SELECT * FROM country_pulse")}

    scored = []
    for p in profiles.values():
        pulse = pulses.get(p["code"], {})
        cvalues = json.loads(pulse.get("values_json") or "{}")
        # Values: mean closeness across axes the user answered (60%).
        diffs = {axis: abs(float(u) - cvalues.get(axis, 5))
                 for axis, u in answers.values.items()}
        value_score = (sum(1 - d / 10 for d in diffs.values()) / len(diffs)
                       if diffs else 0.5)
        # Taste: topic + storyline overlap (40%).
        cat = (sum(p["cat"].get(c, 0) for c in answers.categories)
               / max(len(answers.categories), 1))
        frame = (sum(p["frame"].get(f, 0) for f in answers.frames)
                 / max(len(answers.frames), 1))
        total = 0.6 * value_score + 0.2 * min(1, 3 * cat) + 0.2 * min(1, 3 * frame)

        reasons = []
        for axis in sorted(diffs, key=diffs.get)[:2]:
            if diffs[axis] <= 3:
                side = 1 if float(answers.values[axis]) >= 5 else 0
                reasons.append(f"shared value: {_VALUE_PHRASES[axis][side]}")
        for axis in sorted(diffs, key=diffs.get, reverse=True)[:1]:
            if diffs[axis] >= 5:
                reasons.append(f"you'd argue about: {axis.replace('_', ' ')} "
                               f"(its media scores {round(cvalues.get(axis, 5))}/10, you {answers.values[axis]}/10)")
        best_cat = max(answers.categories, key=lambda c: p["cat"].get(c, 0), default=None)
        if best_cat and p["cat"].get(best_cat, 0) >= 0.05:
            reasons.append(f"{round(100 * p['cat'][best_cat])}% of its headlines are {best_cat}")
        best_frame = max(answers.frames, key=lambda f: p["frame"].get(f, 0), default=None)
        if best_frame and p["frame"].get(best_frame, 0) >= 0.05:
            reasons.append(f"loves a “{best_frame}” story ({round(100 * p['frame'][best_frame])}%)")
        scored.append({"code": p["code"], "country": p["country"],
                       "raw": total, "reasons": reasons})

    scored.sort(key=lambda s: -s["raw"])
    low_raw = scored[-1]["raw"]
    span = (scored[0]["raw"] - low_raw) or 1
    for s in scored:
        # Entertainment scaling: best match ~98%, worst ~40%.
        s["match"] = round(40 + 58 * (s["raw"] - low_raw) / span)
        del s["raw"]

    for s in scored[:6]:
        pulse = pulses.get(s["code"])
        s["pulse"] = pulse["summary"] if pulse else None
        s["themes"] = json.loads(pulse["themes"]) if pulse else []
        s["worldview"] = pulse.get("worldview") if pulse else None
    return {"results": scored[:6], "countries_considered": len(scored)}


@app.get("/api/events")
def events(limit: int = 40, since: str = None, until: str = None,
           user: dict = Depends(auth.current_user)):
    since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))
    from .events import event_overview
    return {"events": event_overview(limit=limit, since=since, until=until)}


@app.get("/api/event/{event_id}")
def event(event_id: int, since: str = None, until: str = None,
          user: dict = Depends(auth.current_user)):
    since, until, _ = auth.clamp_window(since, until, auth.user_is_paid(user))
    from .events import event_detail
    detail = event_detail(event_id, since=since, until=until)
    if not detail:
        raise HTTPException(404, f"no event {event_id}")
    return detail


@app.get("/api/values")
def values():
    conn = db.connect()
    out = {}
    for r in conn.execute("SELECT code, country, values_json, worldview FROM country_pulse"):
        v = json.loads(r["values_json"] or "{}")
        if v:
            out[r["code"]] = {"country": r["country"], "values": v,
                              "worldview": r["worldview"]}
    return {"countries": out}


_TREND_FMT = {"day": "%Y-%m-%d", "week": "%Y-W%W", "month": "%Y-%m"}


@app.get("/api/trends")
def trends(unit: str = "day", code: str = None, periods: int = 12,
           user: dict = Depends(auth.current_user)):
    """What the world (or one country) cared about, per period, with
    change badges vs the previous period."""
    fmt = _TREND_FMT.get(unit)
    if not fmt:
        raise HTTPException(400, f"unit must be one of {list(_TREND_FMT)}")
    conn = db.connect()
    code_sql = " AND h.code = ?" if code else ""
    code_params = [code.upper()] if code else []

    # Paywall: free callers see only the free window of history.
    floor_sql, floor_params = "", []
    if auth.PAYWALL_ENABLED and not auth.user_is_paid(user):
        floor_sql = " AND h.first_seen >= ?"
        floor_params = [db.local_day_to_utc(auth.free_floor_day())]

    period_rows = conn.execute(f"""
        SELECT strftime('{fmt}', h.first_seen, 'localtime') AS p, COUNT(*) AS n
        FROM headlines h WHERE 1=1 {code_sql}{floor_sql}
        GROUP BY p ORDER BY p DESC LIMIT ?
    """, code_params + floor_params + [periods]).fetchall()

    out = []
    for pr in period_rows:
        events = [dict(r) for r in conn.execute(f"""
            SELECT e.id, e.title, COUNT(*) AS n, COUNT(DISTINCT h.code) AS countries
            FROM headlines h JOIN events e ON e.id = h.event_id
            WHERE strftime('{fmt}', h.first_seen, 'localtime') = ? {code_sql}{floor_sql}
            GROUP BY e.id ORDER BY n DESC LIMIT 10
        """, [pr["p"]] + code_params + floor_params)]
        categories = [[r["category"], r["n"]] for r in conn.execute(f"""
            SELECT h.category, COUNT(*) AS n FROM headlines h
            WHERE strftime('{fmt}', h.first_seen, 'localtime') = ? AND h.category IS NOT NULL {code_sql}{floor_sql}
            GROUP BY h.category ORDER BY n DESC LIMIT 5
        """, [pr["p"]] + code_params + floor_params)]
        out.append({"period": pr["p"], "headlines": pr["n"],
                    "events": events, "categories": categories})

    # Change badges: compare each period's event share to the previous
    # (older) period. new = wasn't reported then; up/down = share moved.
    for i, period in enumerate(out):
        prev = out[i + 1] if i + 1 < len(out) else None
        prev_share = {}
        if prev and prev["headlines"]:
            prev_share = {e["id"]: e["n"] / prev["headlines"] for e in prev["events"]}
        for e in period["events"]:
            share = e["n"] / period["headlines"] if period["headlines"] else 0
            if prev is None:
                e["change"] = "same"
            elif e["id"] not in prev_share:
                e["change"] = "new"
            elif share >= prev_share[e["id"]] * 1.5:
                e["change"] = "up"
            elif share <= prev_share[e["id"]] * 0.67:
                e["change"] = "down"
            else:
                e["change"] = "same"
    return {"unit": unit, "code": code, "periods": out, "clamped": bool(floor_sql)}


@app.get("/api/stats")
def stats():
    conn = db.connect()
    h = conn.execute("SELECT COUNT(*) AS n, COUNT(DISTINCT code) AS c,"
                     " COUNT(DISTINCT outlet) AS o, MAX(first_seen) AS latest"
                     " FROM headlines").fetchone()
    seen = conn.execute("SELECT COUNT(*) AS n FROM seen").fetchone()["n"]
    return {
        "headlines": h["n"], "countries": h["c"], "outlets": h["o"],
        "latest": h["latest"], "seen_candidates": seen,
        "scheduler": {**_scheduler_state, "interval_min": SCRAPE_INTERVAL_MIN,
                      "watchdog": watchdog.status()},
        # None = no relay feeding this server (local dev); see ingest.relay_status
        "relay": ingest.relay_status(),
    }


def main():
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"),
                port=int(os.environ.get("PORT", "8400")))


if __name__ == "__main__":
    main()
