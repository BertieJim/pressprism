"""Rate limiting for the public /api/ surface + robots.txt.

Middleware tests run against purpose-built tiny apps with low explicit limits,
so they stay fast and never touch the shared server.app limiter bucket that
other test files' requests land in.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import db, ratelimit
from headlines.ratelimit import RateLimitMiddleware, SlidingWindowLimiter, client_key


def _build_app(**mw_kwargs):
    app = FastAPI()

    @app.get("/api/thing")
    def thing():
        return {"ok": True}

    @app.post("/api/ingest")
    def ingest_stub():
        return {"ok": True}

    @app.get("/api/ingest/block-candidates")
    def block_candidates_stub():
        return {"ok": True}

    @app.post("/api/stripe/webhook")
    def stripe_webhook_stub():
        return {"ok": True}

    @app.get("/page")
    def page():
        return {"ok": True}

    app.add_middleware(RateLimitMiddleware, **mw_kwargs)
    return app


def _app(**mw_kwargs):
    return TestClient(_build_app(**mw_kwargs))


# ----- middleware ------------------------------------------------------------
def test_over_limit_gets_429_with_retry_after():
    client = _app(per_min=3, per_hour=100)
    for _ in range(3):
        assert client.get("/api/thing").status_code == 200
    r = client.get("/api/thing")
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    assert "rate limit" in r.json()["detail"]


def test_authed_surfaces_are_exempt():
    # /api/ingest (bearer token) and the Stripe webhook (HMAC signature).
    client = _app(per_min=1, per_hour=100)
    for _ in range(4):
        assert client.post("/api/ingest").status_code == 200
        assert client.get("/api/ingest/block-candidates").status_code == 200
        assert client.post("/api/stripe/webhook").status_code == 200
    assert client.get("/api/thing").status_code == 200
    assert client.get("/api/thing").status_code == 429   # limiter still live


def test_non_api_paths_are_never_limited():
    client = _app(per_min=1, per_hour=100)
    for _ in range(4):
        assert client.get("/page").status_code == 200


def test_rate_limit_disabled_env(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_DISABLED", "1")
    client = _app(per_min=1, per_hour=2)
    for _ in range(6):
        assert client.get("/api/thing").status_code == 200


def test_limit_env_overrides(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "2")
    monkeypatch.setenv("RATE_LIMIT_PER_HOUR", "50")
    client = _app()                                      # no explicit args → env
    assert client.get("/api/thing").status_code == 200
    assert client.get("/api/thing").status_code == 200
    assert client.get("/api/thing").status_code == 429


def test_xff_trusted_only_from_private_peer():
    # Behind the nginx gateway the peer is loopback/private: the forwarded
    # client is the bucket, so distinct clients don't share a limit.
    client = TestClient(_build_app(per_min=1, per_hour=100),
                        client=("127.0.0.1", 40000))
    assert client.get("/api/thing", headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 200
    assert client.get("/api/thing", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 200
    assert client.get("/api/thing", headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 429


def test_xff_ignored_from_public_peer():
    # A direct public peer forging rotating XFF headers must not mint fresh
    # buckets — the socket peer is the bucket. (Peer must be genuinely public:
    # ipaddress treats the 203.0.113.0/24 doc range as private.)
    client = TestClient(_build_app(per_min=1, per_hour=100),
                        client=("8.8.8.8", 40000))
    assert client.get("/api/thing", headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 200
    assert client.get("/api/thing", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 429


def test_client_key_trust_matrix():
    assert client_key(None, "9.9.9.9") == "unknown"              # peerless transport
    assert client_key("testclient", "9.9.9.9") == "testclient"   # non-IP peer, one bucket
    assert client_key("8.8.8.8", "9.9.9.9") == "8.8.8.8"         # public peer, XFF untrusted
    assert client_key("127.0.0.1", "9.9.9.9, 10.0.0.1") == "9.9.9.9"  # first XFF entry
    assert client_key("10.1.2.3", "9.9.9.9") == "9.9.9.9"        # private gateway trusted too
    assert client_key("127.0.0.1", None) == "127.0.0.1"
    assert client_key("127.0.0.1", "not-an-ip") == "127.0.0.1"   # junk XFF → peer


# ----- limiter internals ------------------------------------------------------
def test_limiter_minute_window_slides():
    lim = SlidingWindowLimiter(per_min=2, per_hour=100)
    assert lim.allow("a", now=0.0) is None
    assert lim.allow("a", now=1.0) is None
    assert lim.allow("a", now=2.0) == 58     # slot frees when the t=0 hit ages out
    assert lim.allow("a", now=60.5) is None  # ...and it has
    assert lim.allow("b", now=2.0) is None   # other clients unaffected


def test_limiter_hour_limit_and_retry():
    lim = SlidingWindowLimiter(per_min=1000, per_hour=3)
    for t in (0.0, 1.0, 2.0):
        assert lim.allow("a", now=t) is None
    assert lim.allow("a", now=100.0) == 3500   # t=0 hit leaves the window at t=3600


def test_sweep_drops_idle_clients_but_keeps_active_counters():
    lim = SlidingWindowLimiter(per_min=10, per_hour=3)
    assert lim.allow("idle", now=0.0) is None
    for t in (3000.0, 3200.0, 3650.0):         # allow() sweeps as time advances
        assert lim.allow("busy", now=t) is None
    assert "idle" not in lim._hits             # newest idle hit left the hour window
    assert len(lim._hits["busy"]) == 3         # active counters survive the sweep...
    assert lim.allow("busy", now=3700.0) is not None   # ...and still enforce the cap


# ----- server wiring ----------------------------------------------------------
def test_server_defaults_and_robots(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_SCHEDULER", "1")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    from headlines import server
    assert any(m.cls is RateLimitMiddleware for m in server.app.user_middleware)
    assert (ratelimit.DEFAULT_PER_MIN, ratelimit.DEFAULT_PER_HOUR) == (150, 2500)
    client = TestClient(server.app)
    r = client.get("/robots.txt")
    assert r.status_code == 200 and "text/plain" in r.headers["content-type"]
    assert "User-agent: *" in r.text and "Disallow: /api/" in r.text
    db._local.conn = None
