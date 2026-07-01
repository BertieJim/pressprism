"""End-to-end wiring for /api/ingest: a POST really lands analyzed rows in the
DB and re-POSTing is idempotent. Only the LLM call and the background pulse
refresh are stubbed; everything else (auth, ingest_candidates, seen-dedup,
insert_headline) is the real code. Uses a temp DB so the live one is untouched.
"""

import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import db, ingest, incremental

PAYLOAD = {"outlet": "Armenpress", "code": "AM", "country": "Armenia",
           "url": "https://armenpress.am",
           "candidates": ["Parliament passes budget for the coming year",
                          "Capital hosts regional trade summit this week"]}


def _fake_analyze(outlet, country, fresh):
    # Mimic the LLM stage: one analyzed item per fresh candidate.
    return [{"original": t, "english": t, "category": "politics",
             "tone": "neutral", "scope": "domestic"} for t in fresh]


@pytest.fixture
def client(monkeypatch, tmp_path):
    dbfile = tmp_path / "headlines.db"
    monkeypatch.setattr(db, "DB_FILE", dbfile)
    db._local.conn = None                     # force a fresh connect to the temp DB
    monkeypatch.setattr(incremental, "process_headlines", _fake_analyze)
    monkeypatch.setattr(incremental, "refresh_pulse", lambda *a, **k: None)
    monkeypatch.setattr(ingest, "INGEST_TOKEN", "secret-token")
    app = FastAPI()
    app.include_router(ingest.router)
    yield TestClient(app), dbfile
    db._local.conn = None                     # don't leak the temp conn to other tests


def _count(dbfile, outlet):
    con = sqlite3.connect(dbfile)
    try:
        return con.execute("SELECT COUNT(*) FROM headlines WHERE outlet=?",
                           (outlet,)).fetchone()[0]
    finally:
        con.close()


def test_post_lands_rows_and_is_idempotent(client):
    tc, dbfile = client
    hdr = {"Authorization": "Bearer secret-token"}

    r = tc.post("/api/ingest", json=PAYLOAD, headers=hdr)
    assert r.status_code == 200
    assert r.json()["accepted"] == 2
    assert _count(dbfile, "Armenpress") == 2

    # Re-POST the same candidates: seen-dedup means nothing new is accepted.
    r2 = tc.post("/api/ingest", json=PAYLOAD, headers=hdr)
    assert r2.status_code == 200
    assert r2.json()["accepted"] == 0
    assert _count(dbfile, "Armenpress") == 2
