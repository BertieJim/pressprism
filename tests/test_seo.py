"""Serve-time SEO layer: per-route heads, crawlable blocks, robots, sitemap.

Everything renders from the real shells in static/ against a tmp DB, through
the real app routes — the same path crawlers hit.
"""

import itertools
import json

import pytest
from fastapi.testclient import TestClient

from headlines import auth, db, seo

_ids = itertools.count(1)


def _add(conn, code, country, *, original="Ein Titel", english=None,
         outlet="Der Spiegel", source_url="https://example.com/a",
         first_seen="2026-07-14T12:00:00Z"):
    n = next(_ids)
    conn.execute(
        "INSERT INTO headlines (hash, code, country, outlet, source_url,"
        " original, english, first_seen, last_seen)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (f"h{n}", code, country, outlet, source_url, original,
         english, first_seen, first_seen))
    conn.commit()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_SCHEDULER", "1")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    seo._cache.clear()
    conn = db.connect()
    _add(conn, "DE", "Germany", english="A title about things",
         first_seen="2026-07-14T12:00:00Z")
    _add(conn, "DE", "Germany", original="Zweiter Titel",
         english="<script>alert(1)</script>",
         source_url="javascript:alert(1)", first_seen="2026-07-13T08:00:00Z")
    _add(conn, "JP", "Japan", outlet="Asahi", original="日本の見出し",
         english="A Japanese headline", first_seen="2026-07-10T02:00:00Z")
    db.save_pulse("DE", "Germany", "Germany is watching the <coalition> talks.",
                  ["politics"])
    from headlines import server
    yield TestClient(server.app)
    db._local.conn = None
    seo._cache.clear()


def test_robots_reopens_readonly_api_gets(client):
    r = client.get("/robots.txt")
    body = r.text
    assert r.status_code == 200
    # Renderer-critical GETs are allowed, the blanket /api/ disallow stays for
    # everything else (auth flows, admin, ingest, the Stripe webhook).
    for path in ("/api/overview", "/api/country/", "/api/events",
                 "/api/trends", "/api/graph/world", "/api/auth/me"):
        assert f"Allow: {path}" in body
    assert "Disallow: /api/" in body
    assert f"Sitemap: {auth.BASE_URL}/sitemap.xml" in body


def test_sitemap_lists_home_about_and_real_countries(client):
    r = client.get("/sitemap.xml")
    assert r.status_code == 200
    assert "application/xml" in r.headers["content-type"]
    assert f"<loc>{auth.BASE_URL}/</loc>" in r.text
    assert f"<loc>{auth.BASE_URL}/about</loc>" in r.text
    assert (f"<loc>{auth.BASE_URL}/country/DE</loc>"
            "<lastmod>2026-07-14</lastmod>") in r.text
    assert "/country/QQ" not in r.text


def test_index_gets_canonical_og_and_country_footer(client):
    body = client.get("/").text
    assert f'<link rel="canonical" href="{auth.BASE_URL}/">' in body
    assert "/static/og-card.png" in body
    assert '"@type": "Organization"' in body
    assert '<a href="/country/DE">Germany</a>' in body
    assert '<a href="/country/JP">Japan</a>' in body
    # The injected head/footer must never disturb the fingerprint wiring.
    assert '<script src="/static/fingerprintjs.min.js"></script>' in body
    assert "DEVICE_FINGERPRINT" in body


def test_country_page_head_and_crawlable_headlines(client):
    body = client.get("/country/DE").text
    assert "<title>Germany news" in body
    assert "<title>Country · Press Prism</title>" not in body
    assert '<h1 id="title">Germany</h1>' in body
    # Pulse doubles as the meta description, escaped everywhere it lands.
    assert "Germany is watching the &lt;coalition&gt; talks." in body
    assert f'<link rel="canonical" href="{auth.BASE_URL}/country/DE">' in body
    # Real links for no-JS crawlers, inside the container the JS hydrates.
    assert '<a href="https://example.com/a" rel="nofollow">A title about things</a>' in body
    assert "(Der Spiegel, 2026-07-14)" in body
    # Hostile DB text stays inert: escaped title, javascript: URL dropped.
    assert "<script>alert(1)</script>" not in body
    assert 'href="javascript:' not in body
    ld = json.loads(body.split('<script type="application/ld+json">')[1]
                    .split("</script>")[0].replace("<\\/", "</"))
    assert ld["@type"] == "CollectionPage"
    assert ld["mainEntity"]["itemListElement"][0]["url"] == "https://example.com/a"
    assert "isAccessibleForFree" not in ld  # paywall off → no paywall markup


def test_country_page_is_case_insensitive_and_404s_unknown(client):
    assert client.get("/country/de").status_code == 200
    assert client.get("/country/QQ").status_code == 404  # valid shape, no data
    assert client.get("/country/QQQ").status_code == 404


def test_paywall_markup_only_when_enabled(client, monkeypatch):
    monkeypatch.setattr(auth, "PAYWALL_ENABLED", True)
    body = client.get("/country/DE").text
    ld = json.loads(body.split('<script type="application/ld+json">')[1]
                    .split("</script>")[0].replace("<\\/", "</"))
    assert ld["isAccessibleForFree"] is False
    assert ld["hasPart"]["cssSelector"] == "#anview"


def test_about_gets_dataset_jsonld(client):
    body = client.get("/about").text
    assert f'<link rel="canonical" href="{auth.BASE_URL}/about">' in body
    assert '"@type": "Dataset"' in body


def test_copyright_takedown_notice_sitewide(client):
    about = client.get("/about").text
    assert 'id="copyright"' in about
    assert "contact@pressprism.com" in about
    assert "/about#copyright" in client.get("/").text        # front-page footer
    assert "/about#copyright" in client.get("/country/DE").text  # country footer


def test_atproto_did_for_bluesky_handle(client):
    r = client.get("/.well-known/atproto-did")
    assert r.status_code == 200 and "text/plain" in r.headers["content-type"]
    assert r.text == "did:plc:qw7c5otzar6jweo5ixc7vrfe"


def test_welcome_page_serves_and_stays_unindexed(client):
    r = client.get("/welcome")
    assert r.status_code == 200
    assert '<meta name="robots" content="noindex">' in r.text
    assert "/api/auth/me" in r.text  # activation poll wiring


def test_empty_db_still_serves(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_SCHEDULER", "1")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "empty.db")
    db._local.conn = None
    seo._cache.clear()
    from headlines import server
    client = TestClient(server.app)
    assert client.get("/").status_code == 200
    assert client.get("/sitemap.xml").status_code == 200
    assert client.get("/country/DE").status_code == 404
    db._local.conn = None
    seo._cache.clear()
