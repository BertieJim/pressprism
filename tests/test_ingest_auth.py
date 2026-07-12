"""Auth + payload handling for the /api/ingest endpoint.

`ingest_candidates` (the LLM/DB path) is stubbed so these stay fast and offline;
they exercise the token check and request shaping only.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import ingest, incremental

GOOD = {"outlet": "Armenpress", "code": "AM", "country": "Armenia",
        "candidates": ["A four word headline here", "Another headline of words"]}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(ingest, "INGEST_TOKEN", "secret-token")
    # Stub the analysis path: accept = number of candidates received.
    monkeypatch.setattr(incremental, "ingest_candidates",
                        lambda source, candidates, **kw: len(candidates))
    app = FastAPI()
    app.include_router(ingest.router)
    return TestClient(app)


def test_missing_token_is_rejected(client):
    assert client.post("/api/ingest", json=GOOD).status_code == 401


def test_bad_token_is_rejected(client):
    r = client.post("/api/ingest", json=GOOD,
                    headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_good_bearer_token_is_accepted(client):
    r = client.post("/api/ingest", json=GOOD,
                    headers={"Authorization": "Bearer secret-token"})
    assert r.status_code == 200
    body = r.json()
    assert body["accepted"] == 2 and body["received"] == 2


def test_x_ingest_token_header_also_works(client):
    r = client.post("/api/ingest", json=GOOD,
                    headers={"X-Ingest-Token": "secret-token"})
    assert r.status_code == 200


def test_blank_candidates_are_filtered(client):
    payload = {**GOOD, "candidates": ["real headline here now", "  ", "", "x"]}
    r = client.post("/api/ingest", json=payload,
                    headers={"Authorization": "Bearer secret-token"})
    # "  " and "" dropped; "x" kept (filtering by blank only, not length).
    assert r.json()["received"] == 2


def test_article_urls_are_forwarded(monkeypatch):
    monkeypatch.setattr(ingest, "INGEST_TOKEN", "secret-token")
    captured = {}
    monkeypatch.setattr(incremental, "ingest_candidates",
                        lambda source, candidates, **kw: captured.update(kw) or len(candidates))
    app = FastAPI()
    app.include_router(ingest.router)
    tc = TestClient(app)
    payload = {**GOOD, "urls": {"a four word headline here": "https://ex.com/a",
                                "junk": 123}}  # non-string value must be dropped
    r = tc.post("/api/ingest", json=payload,
                headers={"Authorization": "Bearer secret-token"})
    assert r.status_code == 200
    assert captured["urls"] == {"a four word headline here": "https://ex.com/a"}


def test_missing_required_fields_is_400(client):
    r = client.post("/api/ingest", json={"outlet": "", "code": "", "country": "",
                                         "candidates": ["x"]},
                    headers={"Authorization": "Bearer secret-token"})
    assert r.status_code == 400


@pytest.mark.parametrize("bad_code", [
    "'><img src=x onerror=alert(1)>",   # XSS payload aimed at the front-end code sinks
    "USA",                              # alpha-3, not the alpha-2 the UI trusts
    "U1",                              # digit
    "u",                              # too short
])
def test_non_alpha2_code_is_rejected(client, bad_code):
    r = client.post("/api/ingest", json={**GOOD, "code": bad_code},
                    headers={"Authorization": "Bearer secret-token"})
    assert r.status_code == 400


def test_lowercase_code_is_normalized_and_accepted(client):
    # Valid ISO code in the wrong case still gets in (upper()'d before the check).
    r = client.post("/api/ingest", json={**GOOD, "code": "am"},
                    headers={"Authorization": "Bearer secret-token"})
    assert r.status_code == 200
