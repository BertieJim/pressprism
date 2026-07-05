"""Per-fingerprint signup cap: request-link rejects new emails once the
fingerprint already has MAX_ACCOUNTS_PER_FINGERPRINT verified accounts;
verify is the authoritative gate that closes the race where several emails
are requested before any of them are verified."""

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import auth, db


@pytest.fixture
def client(monkeypatch, tmp_path):
    dbfile = tmp_path / "headlines.db"
    monkeypatch.setattr(db, "DB_FILE", dbfile)
    db._local.conn = None
    monkeypatch.setattr(auth, "MAX_ACCOUNTS_PER_FINGERPRINT", 2)
    monkeypatch.setattr(auth, "MAIL_ENABLED", False)
    monkeypatch.setattr(auth, "DEV_RETURN_LINK", True)
    app = FastAPI()
    app.include_router(auth.router)
    yield TestClient(app)
    db._local.conn = None


def _request_link(client, email, fingerprint):
    return client.post("/api/auth/request-link",
                        json={"email": email, "purpose": "signup",
                              "fingerprint": fingerprint})


def _verify_email(client, email, fingerprint):
    r = _request_link(client, email, fingerprint)
    assert r.status_code == 200
    token = r.json()["dev_magic_link"].split("token=")[1]
    return client.get("/api/auth/verify", params={"token": token},
                       follow_redirects=False)


def test_request_link_allows_new_email_under_cap(client):
    r = _request_link(client, "a@example.com", "fp1")
    assert r.status_code == 200
    assert "dev_magic_link" in r.json()


def test_request_link_rejects_new_email_at_cap(client):
    _verify_email(client, "a@example.com", "fp1")
    _verify_email(client, "b@example.com", "fp1")
    r = _request_link(client, "c@example.com", "fp1")
    assert r.status_code == 429


def test_request_link_ignores_cap_for_existing_email(client):
    _verify_email(client, "a@example.com", "fp1")
    _verify_email(client, "b@example.com", "fp1")
    # existing user re-requesting a link (login) must not be capped
    r = _request_link(client, "a@example.com", "fp1")
    assert r.status_code == 200


def test_verify_blocks_race_where_all_requested_before_any_verified(client):
    # Fixture caps at 2 verified per fingerprint. Request all three BEFORE any
    # of them verify (all succeed — 0 verified so far each time), then verify
    # them in order: the first two fit under the cap, the third is the one
    # the race would otherwise let through if verify didn't re-check.
    r1 = _request_link(client, "a@example.com", "fp1")
    r2 = _request_link(client, "b@example.com", "fp1")
    r3 = _request_link(client, "c@example.com", "fp1")
    token1 = r1.json()["dev_magic_link"].split("token=")[1]
    token2 = r2.json()["dev_magic_link"].split("token=")[1]
    token3 = r3.json()["dev_magic_link"].split("token=")[1]
    resp1 = client.get("/api/auth/verify", params={"token": token1}, follow_redirects=False)
    resp2 = client.get("/api/auth/verify", params={"token": token2}, follow_redirects=False)
    resp3 = client.get("/api/auth/verify", params={"token": token3}, follow_redirects=False)
    assert resp1.headers["location"] == "/?auth=ok"
    assert resp2.headers["location"] == "/?auth=ok"
    assert resp3.headers["location"] == "/?auth=limit"


def test_concurrent_verifies_cannot_exceed_cap(client):
    # Closes the TOCTOU the serial race test above can't detect: N signups on
    # one fingerprint, all requested (none verified yet, so all pass
    # request-time), then all fired at verify simultaneously. Without an
    # atomic check-and-mark, concurrent threads can each read a stale
    # pre-mark count and all pass, blowing past the cap.
    n = 8
    tokens = []
    for i in range(n):
        r = _request_link(client, f"race{i}@example.com", "fp-race")
        tokens.append(r.json()["dev_magic_link"].split("token=")[1])

    results = [None] * n
    barrier = threading.Barrier(n)

    def verify_one(i):
        barrier.wait()
        resp = client.get("/api/auth/verify", params={"token": tokens[i]}, follow_redirects=False)
        results[i] = resp.headers["location"]

    threads = [threading.Thread(target=verify_one, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("/?auth=ok") == 2          # MAX_ACCOUNTS_PER_FINGERPRINT fixture value
    assert results.count("/?auth=limit") == n - 2


@pytest.mark.parametrize("fingerprint,label", [(None, "none"), ("", "empty"), ("   ", "blank")])
def test_missing_or_blank_fingerprint_is_uncapped(client, fingerprint, label):
    for i in range(5):
        r = _verify_email(client, f"u{label}{i}@example.com", fingerprint)
        assert r.headers["location"] == "/?auth=ok"
