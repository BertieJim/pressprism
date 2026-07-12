"""Relay heartbeat, server-served blocklist, and the staleness alert.

The residential relay is the ONLY source of headlines for IP-blocked outlets;
these tests pin the machinery that notices when it goes quiet."""

import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import auth, db, ingest

AUTH = {"Authorization": "Bearer secret-token"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    monkeypatch.setattr(ingest, "INGEST_TOKEN", "secret-token")
    app = FastAPI()
    app.include_router(ingest.router)
    yield TestClient(app)
    db._local.conn = None


def _age_last_beat(hours):
    """Rewrite the newest beat's timestamp to `hours` ago."""
    t = (datetime.datetime.now(datetime.timezone.utc)
         - datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = db.connect()
    conn.execute("UPDATE relay_heartbeat SET ts = ? WHERE id ="
                 " (SELECT MAX(id) FROM relay_heartbeat)", (t,))
    conn.commit()


def test_heartbeat_requires_token(client):
    assert client.post("/api/ingest/heartbeat", json={}).status_code == 401
    assert client.get("/api/ingest/blocklist").status_code == 401


def test_heartbeat_recorded_and_fresh(client):
    r = client.post("/api/ingest/heartbeat", headers=AUTH,
                    json={"outlets": 5, "sent": 200, "accepted": 9,
                          "errors": ["El País (ES): POST HTTP 500"]})
    assert r.status_code == 200
    row = db.last_heartbeat()
    assert row["outlets"] == 5 and row["accepted"] == 9
    status = ingest.relay_status()
    assert status and status["stale"] is False


def test_relay_status_none_without_beats(client):
    assert ingest.relay_status() is None          # local dev: nothing to watch


def test_relay_status_goes_stale_then_ages_out(client):
    client.post("/api/ingest/heartbeat", headers=AUTH, json={})
    _age_last_beat(ingest.RELAY_STALE_HOURS + 1)
    assert ingest.relay_status()["stale"] is True
    _age_last_beat(ingest.RELAY_RECENT_DAYS * 24 + 1)
    assert ingest.relay_status() is None          # decommissioned: stop watching


def test_blocklist_endpoint_serves_server_list(client):
    r = client.get("/api/ingest/blocklist", headers=AUTH)
    assert r.status_code == 200
    entries = r.json()["blocked"]
    assert {"outlet": "Armenpress", "code": "AM"} in entries


def test_stale_relay_emails_once_per_cooldown(client, monkeypatch):
    sent = []
    monkeypatch.setattr(auth, "send_email",
                        lambda to, subject, body: sent.append((to, subject)))
    monkeypatch.setenv("ALERT_EMAIL", "ops@example.com")
    client.post("/api/ingest/heartbeat", headers=AUTH, json={})

    ingest.check_relay_health()                   # fresh: no alert
    assert sent == []

    _age_last_beat(ingest.RELAY_STALE_HOURS + 1)
    ingest.check_relay_health()                   # stale: one alert
    ingest.check_relay_health()                   # within cooldown: still one
    assert len(sent) == 1
    assert sent[0][0] == "ops@example.com" and "relay silent" in sent[0][1]


def test_no_email_without_alert_address(client, monkeypatch):
    sent = []
    monkeypatch.setattr(auth, "send_email",
                        lambda *a, **k: sent.append(a))
    monkeypatch.delenv("ALERT_EMAIL", raising=False)
    client.post("/api/ingest/heartbeat", headers=AUTH, json={})
    _age_last_beat(ingest.RELAY_STALE_HOURS + 1)
    status = ingest.check_relay_health()
    assert status["stale"] is True and sent == []  # surfaced, never emailed
