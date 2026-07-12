"""Admin management surface: the ADMIN_EMAILS allow-list gates both
/api/admin/* and the /admin page; the overview reports accounts (with
favorites parsed, never password hashes) plus backend info.

Runs against the full server app so the page route and middleware wiring are
exercised too (NO_SCHEDULER=1 keeps the scraper out of it).
"""

import json

import pytest
from fastapi.testclient import TestClient

from headlines import auth, db


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("NO_SCHEDULER", "1")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    monkeypatch.setattr(auth, "ADMIN_EMAILS", {"owner@example.com"})
    from headlines import server
    with TestClient(server.app) as tc:
        yield tc
    db._local.conn = None


def _sign_in(client, email):
    """Mint a session cookie directly — token signing is the real code path;
    only email delivery is skipped."""
    user = db.get_or_create_user(email)
    client.cookies.set(auth.COOKIE_NAME, auth.make_token(user["id"], "session", 3600))
    return user


def test_overview_requires_sign_in(client):
    assert client.get("/api/admin/overview").status_code == 401


def test_overview_rejects_non_admin(client):
    _sign_in(client, "visitor@example.com")
    assert client.get("/api/admin/overview").status_code == 403


def test_overview_lists_users_with_favorites(client):
    fan = _sign_in(client, "fan@example.com")
    db.set_favorite_countries(fan["id"], json.dumps(["JP", "FR"]))
    _sign_in(client, "owner@example.com")
    r = client.get("/api/admin/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["user_count"] == 2
    by_email = {u["email"]: u for u in body["users"]}
    assert by_email["fan@example.com"]["favorites"] == ["JP", "FR"]
    assert by_email["owner@example.com"]["favorites"] == []
    assert "backend" in body and "rate_limit" in body["backend"]
    assert body["backend"]["db_size_bytes"] > 0


def test_overview_never_leaks_password_hashes(client):
    user = _sign_in(client, "owner@example.com")
    db.set_password_hash(user["id"], auth.hash_password("hunter2secret"))
    body = client.get("/api/admin/overview").json()
    assert "password_hash" not in json.dumps(body)
    assert body["users"][0]["has_password"] is True


def test_admin_page_is_404_unless_admin(client):
    assert client.get("/admin").status_code == 404          # anonymous
    _sign_in(client, "visitor@example.com")
    assert client.get("/admin").status_code == 404          # signed in, not admin
    _sign_in(client, "owner@example.com")
    r = client.get("/admin")
    assert r.status_code == 200
    assert "Management" in r.text


def test_me_reports_is_admin_flag(client):
    _sign_in(client, "visitor@example.com")
    assert client.get("/api/auth/me").json()["is_admin"] is False
    _sign_in(client, "owner@example.com")
    assert client.get("/api/auth/me").json()["is_admin"] is True


def test_anonymous_me_is_not_admin(client):
    client.cookies.clear()
    body = client.get("/api/auth/me").json()
    assert body["logged_in"] is False and body["is_admin"] is False
