"""Stripe webhook: signature verification and the subscription lifecycle.

No Stripe SDK exists in this project, so the signing helper below doubles as
the spec billing.verify_signature is tested against. Runs on a temp DB (the
test_admin.py pattern) — never the live one.
"""

import hashlib
import hmac
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from headlines import billing, db

SECRET = "whsec_test_secret"
LINK = "https://buy.stripe.com/test_abc123"


def signed(event: dict, secret=SECRET, t=None) -> tuple[bytes, dict]:
    body = json.dumps(event).encode()
    t = int(time.time()) if t is None else t
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body,
                   hashlib.sha256).hexdigest()
    return body, {"Stripe-Signature": f"t={t},v1={mac}"}


def post(client, event, **sign_kw):
    body, headers = signed(event, **sign_kw)
    return client.post("/api/stripe/webhook", content=body, headers=headers)


def checkout_event(**session):
    return {"type": "checkout.session.completed",
            "data": {"object": {"payment_status": "paid",
                                "customer": "cus_123", **session}}}


def subscription_event(kind="updated", **sub):
    return {"type": f"customer.subscription.{kind}",
            "data": {"object": {"customer": "cus_123", **sub}}}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "headlines.db")
    db._local.conn = None
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(billing, "STRIPE_PAYMENT_LINK", LINK)
    app = FastAPI()
    app.include_router(billing.router)
    yield TestClient(app)
    db._local.conn = None


# ----- signature ---------------------------------------------------------------
def test_missing_signature_is_rejected(client):
    r = client.post("/api/stripe/webhook", content=b"{}")
    assert r.status_code == 400


def test_wrong_secret_is_rejected(client):
    assert post(client, {"type": "ping"}, secret="whsec_other").status_code == 400


def test_stale_timestamp_is_rejected(client):
    r = post(client, {"type": "ping"},
             t=int(time.time()) - billing.SIGNATURE_TOLERANCE - 60)
    assert r.status_code == 400


def test_tampered_body_is_rejected(client):
    _, headers = signed({"type": "ping"})
    r = client.post("/api/stripe/webhook",
                    content=json.dumps({"type": "evil"}).encode(), headers=headers)
    assert r.status_code == 400


def test_extra_signature_schemes_are_tolerated(client):
    # Stripe sends v0 entries (and multiple v1s during secret rotation);
    # any one matching v1 must be enough.
    body, headers = signed({"type": "ping"})
    headers["Stripe-Signature"] += ",v0=deadbeef"
    r = client.post("/api/stripe/webhook", content=body, headers=headers)
    assert r.status_code == 200


def test_unconfigured_stripe_is_503(client, monkeypatch):
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", None)
    assert post(client, {"type": "ping"}).status_code == 503


# ----- events --------------------------------------------------------------------
def test_unhandled_event_is_acked_not_handled(client):
    r = post(client, {"type": "invoice.finalized", "data": {"object": {}}})
    assert r.status_code == 200
    assert r.json() == {"received": True, "handled": False}


def test_checkout_grants_by_client_reference_id(client):
    user = db.get_or_create_user("payer@example.com")
    r = post(client, checkout_event(client_reference_id=str(user["id"])))
    assert r.json()["handled"] is True
    u = db.get_user(user["id"])
    assert u["is_subscribed"] == 1
    assert u["subscription_status"] == "active"
    assert u["stripe_customer_id"] == "cus_123"


def test_checkout_falls_back_to_email_match(client):
    user = db.get_or_create_user("payer@example.com")
    r = post(client, checkout_event(
        customer_details={"email": "Payer@Example.com"}))
    assert r.json()["handled"] is True
    assert db.get_user(user["id"])["is_subscribed"] == 1


def test_unpaid_checkout_grants_nothing(client):
    user = db.get_or_create_user("payer@example.com")
    r = post(client, checkout_event(payment_status="unpaid",
                                    client_reference_id=str(user["id"])))
    assert r.json()["handled"] is False
    assert db.get_user(user["id"])["is_subscribed"] == 0


def test_checkout_matching_no_account_is_acked(client):
    # 200 (not an error) so Stripe doesn't retry for days; logged for manual
    # repair via `headlines sub`.
    r = post(client, checkout_event(
        customer_details={"email": "stranger@example.com"}))
    assert r.status_code == 200
    assert r.json()["handled"] is False


def _subscribed_user(client):
    user = db.get_or_create_user("payer@example.com")
    post(client, checkout_event(client_reference_id=str(user["id"])))
    return user


def test_subscription_update_syncs_status_and_period_end(client):
    user = _subscribed_user(client)
    post(client, subscription_event(status="past_due",
                                    current_period_end=1893456000))
    u = db.get_user(user["id"])
    assert u["subscription_status"] == "past_due"
    assert u["is_subscribed"] == 1            # dunning keeps access
    assert u["current_period_end"].startswith("2030-01-01")


def test_subscription_unpaid_revokes(client):
    user = _subscribed_user(client)
    post(client, subscription_event(status="unpaid"))
    assert db.get_user(user["id"])["is_subscribed"] == 0


def test_subscription_deleted_revokes(client):
    user = _subscribed_user(client)
    post(client, subscription_event(kind="deleted", status="active"))
    u = db.get_user(user["id"])
    assert u["is_subscribed"] == 0
    assert u["subscription_status"] == "canceled"


def test_subscription_for_unknown_customer_is_acked(client):
    r = post(client, subscription_event(customer="cus_stranger", status="active"))
    assert r.status_code == 200
    assert r.json()["handled"] is False


# ----- upgrade_url ---------------------------------------------------------------
def test_upgrade_url_personalizes_the_payment_link(client):
    user = db.get_or_create_user("payer@example.com")
    url = billing.upgrade_url(db.get_user(user["id"]))
    assert url.startswith(LINK + "?")
    assert f"client_reference_id={user['id']}" in url
    assert "payer%40example.com" in url


def test_upgrade_url_absent_when_not_applicable(client):
    user = db.get_or_create_user("payer@example.com")
    assert billing.upgrade_url(None) is None                   # signed out
    db.set_subscription(user["id"], is_subscribed=True)
    assert billing.upgrade_url(db.get_user(user["id"])) is None  # already paid
