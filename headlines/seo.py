"""Serve-time SEO layer: unique per-route heads + crawlable content blocks.

The site is a no-build SPA, so to a crawler every page used to be the same
empty shell (growth proposal §4: A2–A5). This module renders what crawlers
need *into* the shells at serve time — the static HTML files stay the single
source of the UI and are re-read on every request, so the "HTML edits are
live immediately" property survives. The existing JS hydrates straight over
everything injected here (same ids, same content), which is Google's
sanctioned pre-render pattern, not cloaking.

DB aggregates are memoized for _TTL seconds (well inside the 20-minute
scrape cadence); the shells themselves are never cached.
"""

import datetime
import html
import json
import time
from pathlib import Path

from . import auth, db

STATIC_DIR = Path(__file__).parent / "static"

_TTL = 300
_cache: dict = {}


def _cached(key, fn):
    key = (str(db.DB_FILE), key)  # tests (and dev tooling) swap DB_FILE around
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _TTL:
        return hit[1]
    val = fn()
    _cache[key] = (now, val)
    return val


def _e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def _jsonld(data: dict) -> str:
    # `</` would let DB text (a headline containing "</script>") break out of
    # the tag; JSON strings are happy with the \/ escape.
    body = json.dumps(data).replace("</", "<\\/")
    return f'<script type="application/ld+json">{body}</script>'


def _day(ts: str | None) -> str | None:
    return ts[:10] if ts else None


# ----- cached aggregates ------------------------------------------------------
def site_stats() -> dict:
    def q():
        r = db.connect().execute(
            "SELECT COUNT(*) AS n, COUNT(DISTINCT code) AS codes,"
            " COUNT(DISTINCT outlet) AS outlets, MAX(first_seen) AS latest"
            " FROM headlines").fetchone()
        return {"headlines": r["n"], "countries": r["codes"],
                "outlets": r["outlets"], "latest": r["latest"]}
    return _cached("site_stats", q)


def countries() -> dict:
    """code -> {name, count, latest} for every country with headlines,
    i.e. the set of country pages that really exist (P8: anything else 404s)."""
    def q():
        rows = db.connect().execute(
            "SELECT code, country, COUNT(*) AS n, MAX(first_seen) AS latest"
            " FROM headlines GROUP BY code").fetchall()
        return {r["code"]: {"name": r["country"], "count": r["n"],
                            "latest": r["latest"]} for r in rows}
    return _cached("countries", q)


def _country_week(code: str) -> dict:
    cutoff = (datetime.datetime.now(datetime.timezone.utc)
              - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = db.connect().execute(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT outlet) AS outlets"
        " FROM headlines WHERE code = ? AND first_seen >= ?",
        (code, cutoff)).fetchone()
    return {"n": r["n"], "outlets": r["outlets"]}


def _country_data(code: str) -> dict | None:
    info = countries().get(code)
    if not info:
        return None

    def q():
        conn = db.connect()
        pulse = conn.execute("SELECT summary FROM country_pulse WHERE code = ?",
                             (code,)).fetchone()
        return {**info, "code": code, "week": _country_week(code),
                "pulse": pulse["summary"] if pulse else None,
                "recent": db.recent_headlines(code, limit=20)}
    return _cached(f"country:{code}", q)


# ----- shared head fragment ---------------------------------------------------
def _head_extras(path: str, jsonld: list[dict], description: str | None = None,
                 title: str | None = None) -> str:
    url = auth.BASE_URL + path
    parts = []
    if title:
        parts.append(f"<title>{_e(title)}</title>")
    if description:
        parts.append(f'<meta name="description" content="{_e(description)}">')
        parts.append(f'<meta property="og:description" content="{_e(description)}">')
    if title:
        parts.append(f'<meta property="og:title" content="{_e(title)}">')
    parts += [
        f'<link rel="canonical" href="{_e(url)}">',
        f'<meta property="og:url" content="{_e(url)}">',
        '<meta property="og:type" content="website">',
        '<meta property="og:site_name" content="Press Prism">',
        f'<meta property="og:image" content="{_e(auth.BASE_URL)}/static/og-card.png">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    parts += [_jsonld(d) for d in jsonld]
    return "\n".join(parts) + "\n"


def _safe_url(u) -> str | None:
    u = (u or "").strip()
    return u if u.startswith(("http://", "https://")) else None


# ----- front page -------------------------------------------------------------
def render_index() -> str:
    shell = (STATIC_DIR / "index.html").read_text()
    stats = site_stats()
    cs = sorted(countries().items(), key=lambda kv: kv[1]["name"])
    head = _head_extras("/", [
        {"@context": "https://schema.org", "@type": "Organization",
         "name": "Press Prism", "url": auth.BASE_URL,
         "logo": f"{auth.BASE_URL}/static/logo.svg"},
        {"@context": "https://schema.org", "@type": "WebSite",
         "name": "Press Prism", "url": auth.BASE_URL,
         "dateModified": stats["latest"]},
    ])
    links = " ".join(
        f'<a href="/country/{_e(code)}">{_e(c["name"])}</a>'
        for code, c in cs)
    footer = f"""
<footer id="atlas">
  <style>
    #atlas {{ margin: 46px 30px 34px; padding-top: 22px;
             border-top: 1px solid var(--line); }}
    #atlas h2 {{ font: 500 15px/1.3 var(--serif); color: var(--dim); margin: 0 0 6px; }}
    #atlas p {{ color: var(--faint); font-size: 12px; margin: 0 0 12px; max-width: 84ch; }}
    #atlas nav {{ display: flex; flex-wrap: wrap; gap: 4px 14px; }}
    #atlas nav a {{ color: var(--faint); font-size: 12px; text-decoration: none;
                   transition: color .15s var(--ease); }}
    #atlas nav a:hover {{ color: var(--accent-2); }}
    #atlas .foot {{ margin-top: 16px; }}
    #atlas .foot a {{ color: var(--dim); text-decoration: none; }}
    #atlas .foot a:hover {{ color: var(--accent-2); }}
  </style>
  <h2>Every country, side by side</h2>
  <p>{stats["headlines"]:,} headlines from {stats["outlets"]} outlets in
     {stats["countries"]} countries — translated, tone-scored and compared,
     refreshed every 20 minutes.{f' Updated {_e(_day(stats["latest"]))}.' if stats["latest"] else ''}</p>
  <nav aria-label="Countries">{links}</nav>
  <p class="foot">Headlines remain © their outlets — we show titles only, attributed
     and linked. <a href="/about#copyright">Copyright &amp; takedown</a>
     · <a href="/about">About Press Prism</a></p>
</footer>
"""
    shell = shell.replace("</head>", head + "</head>", 1)
    return shell.replace("</body>", footer + "</body>", 1)


# ----- country pages ----------------------------------------------------------
def render_country(code: str) -> str | None:
    """The rendered shell for /country/{code}, or None for a code with no
    headlines (the route 404s — soft-404 shells got country pages deduped
    out of the index entirely)."""
    code = code.upper()
    data = _country_data(code)
    if not data:
        return None
    shell = (STATIC_DIR / "country.html").read_text()
    name, week = data["name"], data["week"]

    if week["n"]:
        title = (f"{name} news today: {week['n']} headlines from "
                 f"{week['outlets']} outlet{'s' if week['outlets'] != 1 else ''} · Press Prism")
    else:
        title = f"{name} news — headlines, tone & framing · Press Prism"
    desc = (data["pulse"] or
            f"What {name}'s mainstream media is reporting right now — "
            f"headlines translated to English, tone-scored and compared with "
            f"the rest of the world.")[:300]

    items = []
    for i, h in enumerate(data["recent"], 1):
        item = {"@type": "ListItem", "position": i,
                "name": h.get("english") or h["original"]}
        if _safe_url(h.get("source_url")):
            item["url"] = h["source_url"]
        items.append(item)
    page_ld = {
        "@context": "https://schema.org", "@type": "CollectionPage",
        "name": title,
        "url": f"{auth.BASE_URL}/country/{code}",
        "description": desc,
        "dateModified": data["latest"],
        "about": {"@type": "Country", "name": name},
        "mainEntity": {"@type": "ItemList", "itemListElement": items},
    }
    if auth.PAYWALL_ENABLED:
        # Sanctioned paywall markup (P7): the archive/analysis surfaces are
        # member-gated once the paywall is on; declaring them keeps Google
        # indexing the page instead of treating the gate as cloaking. #anview
        # is coarse (the free 7-day slice renders there too) — over-declaring
        # free content as gated is safe, the reverse is not.
        page_ld["isAccessibleForFree"] = False
        page_ld["hasPart"] = {"@type": "WebPageElement",
                              "isAccessibleForFree": False,
                              "cssSelector": "#anview"}
    head = _head_extras(f"/country/{code}", [
        page_ld,
        {"@context": "https://schema.org", "@type": "BreadcrumbList",
         "itemListElement": [
             {"@type": "ListItem", "position": 1, "name": "Press Prism",
              "item": auth.BASE_URL + "/"},
             {"@type": "ListItem", "position": 2, "name": name,
              "item": f"{auth.BASE_URL}/country/{code}"}]},
    ], description=desc, title=title)

    # The shell's static <title> goes away so the injected one is the only one.
    shell = shell.replace("<title>Country · Press Prism</title>", "", 1)
    shell = shell.replace("</head>", head + "</head>", 1)
    # Crawlable body: h1 + pulse + the latest headlines as real links, in the
    # exact containers the JS re-renders into (hydration replaces, never adds).
    shell = shell.replace('<h1 id="title">…</h1>',
                          f'<h1 id="title">{_e(name)}</h1>', 1)
    if data["pulse"]:
        shell = shell.replace('<div id="pulse"></div>',
                              f'<div id="pulse">{_e(data["pulse"])}</div>', 1)
    rows = []
    for h in data["recent"]:
        text = _e(h.get("english") or h["original"])
        url = _safe_url(h.get("source_url"))
        text = f'<a href="{_e(url)}" rel="nofollow">{text}</a>' if url else text
        rows.append(f"<li>{text} <small>({_e(h['outlet'])}, "
                    f"{_e(_day(h['first_seen']))})</small></li>")
    ssr = ('<ol class="ssr-headlines" style="color:var(--dim);font-size:13.5px;'
           'line-height:1.7;padding-left:20px">' + "".join(rows) + "</ol>")
    return shell.replace('<div id="headlines"></div>',
                         f'<div id="headlines">{ssr}</div>', 1)


# ----- about ------------------------------------------------------------------
def render_about() -> str:
    shell = (STATIC_DIR / "about.html").read_text()
    stats = site_stats()
    head = _head_extras("/about", [
        {"@context": "https://schema.org", "@type": "Dataset",
         "name": "Press Prism — the world's front pages, analyzed",
         "description": f"{stats['headlines']:,} headlines from "
                        f"{stats['outlets']} outlets in {stats['countries']} "
                        "countries, collected every 20 minutes since June "
                        "2026; each translated to English and scored for "
                        "tone, framing and scope.",
         "url": f"{auth.BASE_URL}/about",
         "creator": {"@type": "Organization", "name": "Press Prism"},
         "temporalCoverage": f"2026-06-15/{_day(stats['latest']) or '..'}",
         "isAccessibleForFree": not auth.PAYWALL_ENABLED},
    ])
    return shell.replace("</head>", head + "</head>", 1)


# ----- robots + sitemap -------------------------------------------------------
def robots_txt() -> str:
    # The blanket Disallow:/api/ used to bar Google's renderer from the very
    # JSON that fills every page (A2). Longest-match Allows re-open exactly
    # the read-only GETs the pages fetch while auth flows, admin, ingest and
    # the Stripe webhook stay off limits.
    return (
        "User-agent: *\n"
        "Allow: /api/overview\n"
        "Allow: /api/country/\n"
        "Allow: /api/events\n"
        "Allow: /api/event/\n"
        "Allow: /api/stats\n"
        "Allow: /api/values\n"
        "Allow: /api/trends\n"
        "Allow: /api/graph/world\n"
        "Allow: /api/auth/me\n"
        "Disallow: /api/\n"
        "Allow: /\n"
        f"\nSitemap: {auth.BASE_URL}/sitemap.xml\n"
    )


def sitemap_xml() -> str:
    stats = site_stats()
    urls = [(auth.BASE_URL + "/", _day(stats["latest"])),
            (auth.BASE_URL + "/about", None)]
    urls += [(f"{auth.BASE_URL}/country/{code}", _day(c["latest"]))
             for code, c in sorted(countries().items())]
    body = "".join(
        f"<url><loc>{_e(loc)}</loc>"
        + (f"<lastmod>{_e(lastmod)}</lastmod>" if lastmod else "")
        + "</url>"
        for loc, lastmod in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"{body}</urlset>\n")
