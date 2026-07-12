"""Stripe billing: Payment-Link checkout + webhook-driven subscriptions.

No Stripe SDK — the webhook signature is verified with stdlib HMAC (same
philosophy as auth.py's tokens). Settings load env-first, then keeees.ke,
then `stripe.keys` at the project root (gitignored; baked into the prod
image like resend.api / ingest.token, so a normal deploy ships it).

Flow: a signed-in unpaid user gets `upgrade_url` from /api/auth/me — the
Payment Link with client_reference_id=<their uid> and their email prefilled —
and checks out on Stripe's hosted page. Stripe then calls
`POST /api/stripe/webhook`: `checkout.session.completed` grants the
subscription and stores the customer id; `customer.subscription.*` events
(renewals, dunning, cancellation) keep status in sync, matched by that
stored customer id. Enforcement itself stays in auth.clamp_window — this
module only maintains the `users.is_subscribed` flag it reads. The manual
override / repair path is the CLI: `headlines sub <email> [--revoke]`.

STRIPE_API_KEY (a restricted key) is loaded but never called by this flow —
kept for future billing-portal/admin work.
"""

import datetime
import hashlib
import hmac
import json
import os
import time
import urllib.parse

from fastapi import APIRouter, HTTPException, Request

from . import db
from .config import PROJECT_ROOT, _load_key_file

_KEYS = _load_key_file()


def _read_stripe_file() -> dict:
    """`stripe.keys` at the project root: KEY=value per line, # comments."""
    path = PROJECT_ROOT / "stripe.keys"
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    return out


_FILE = _read_stripe_file()


def _setting(name):
    return os.environ.get(name) or _KEYS.get(name) or _FILE.get(name)


STRIPE_WEBHOOK_SECRET = _setting("STRIPE_WEBHOOK_SECRET")
STRIPE_API_KEY = _setting("STRIPE_API_KEY")
STRIPE_PAYMENT_LINK = _setting("STRIPE_PAYMENT_LINK")

# Stripe's default tolerance: an event whose signed timestamp is older than
# this is rejected, bounding replay of a captured delivery.
SIGNATURE_TOLERANCE = 300

# Subscription statuses that keep archive access. past_due keeps it while
# Stripe retries the card (dunning ends in active or canceled/unpaid anyway).
PAID_STATUSES = {"active", "trialing", "past_due"}


def upgrade_url(user: dict | None) -> str | None:
    """Personalized checkout URL, or None when Stripe isn't configured, the
    caller isn't signed in (a subscription must attach to an account), or
    they're already a member. client_reference_id round-trips the uid through
    checkout so the webhook can match the account exactly."""
    if not (STRIPE_PAYMENT_LINK and user) or user.get("is_subscribed"):
        return None
    q = urllib.parse.urlencode({"client_reference_id": user["id"],
                                "prefilled_email": user["email"]})
    sep = "&" if "?" in STRIPE_PAYMENT_LINK else "?"
    return f"{STRIPE_PAYMENT_LINK}{sep}{q}"


def verify_signature(payload: bytes, header: str, secret: str,
                     now: float | None = None) -> bool:
    """Stripe-Signature is `t=<unix>,v1=<hexmac>[,v1=…,v0=…]` where the mac is
    HMAC-SHA256(secret, f"{t}.{raw_body}"). Constant-time compare against
    every v1 (Stripe sends several during secret rotation)."""
    t, v1s = None, []
    for part in (header or "").split(","):
        k, _, v = part.strip().partition("=")
        if k == "t":
            t = v
        elif k == "v1":
            v1s.append(v)
    if not (t and t.isdigit() and v1s):
        return False
    now = time.time() if now is None else now
    if now - int(t) > SIGNATURE_TOLERANCE:
        return False
    expected = hmac.new(secret.encode(), f"{t}.".encode() + payload,
                        hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, v) for v in v1s)


# ----- event handlers ---------------------------------------------------------
def _find_checkout_user(session: dict) -> dict | None:
    ref = session.get("client_reference_id")
    if ref is not None and str(ref).isdigit():
        user = db.get_user(int(ref))
        if user:
            return user
    email = ((session.get("customer_details") or {}).get("email")
             or session.get("customer_email") or "")
    return db.get_user_by_email(email) if email.strip() else None


def _handle_checkout(session: dict) -> bool:
    if session.get("payment_status") not in ("paid", "no_payment_required"):
        return False
    user = _find_checkout_user(session)
    if not user:
        # Paid, but no account matches (e.g. checked out signed-out under a
        # different email). Log the customer id — never the email — so the
        # owner can repair by hand with `headlines sub`.
        print(f"[stripe] paid checkout matched no account "
              f"(customer={session.get('customer')})", flush=True)
        return False
    db.set_subscription(user["id"], is_subscribed=True, status="active",
                        stripe_customer_id=session.get("customer"))
    print(f"[stripe] subscription granted (user id {user['id']})", flush=True)
    return True


def _handle_subscription(sub: dict, *, deleted: bool) -> bool:
    """customer.subscription.created/updated/deleted — renewals, dunning,
    cancellation. Matched by the customer id stored at checkout; an event
    arriving before that id exists is skipped (the checkout grant and later
    renewal events carry the durable state)."""
    customer = sub.get("customer")
    user = db.get_user_by_stripe_customer(customer) if customer else None
    if not user:
        return False
    status = "canceled" if deleted else (sub.get("status") or "")
    period_end = sub.get("current_period_end")
    db.set_subscription(
        user["id"], status=status,
        is_subscribed=(not deleted) and status in PAID_STATUSES,
        current_period_end=(
            datetime.datetime.fromtimestamp(period_end, datetime.timezone.utc)
            .isoformat() if isinstance(period_end, (int, float)) else None),
    )
    print(f"[stripe] subscription {status} (user id {user['id']})", flush=True)
    return True


# ----- route --------------------------------------------------------------------
router = APIRouter(prefix="/api/stripe")


@router.post("/webhook")
async def webhook(request: Request):
    """Stripe's event sink (exempt from the rate limiter — signature-authed).
    Always 200s once the signature checks out: a non-2xx makes Stripe retry
    for days, and an event we can't match to an account won't match on the
    retry either — it's logged for manual repair instead."""
    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(503, "stripe not configured")
    payload = await request.body()
    if not verify_signature(payload, request.headers.get("stripe-signature", ""),
                            STRIPE_WEBHOOK_SECRET):
        raise HTTPException(400, "bad signature")
    try:
        event = json.loads(payload)
    except ValueError:
        raise HTTPException(400, "bad payload") from None
    etype = event.get("type") or ""
    obj = (event.get("data") or {}).get("object") or {}
    if etype == "checkout.session.completed":
        handled = _handle_checkout(obj)
    elif etype.startswith("customer.subscription."):
        handled = _handle_subscription(obj, deleted=etype.endswith(".deleted"))
    else:
        handled = False
    return {"received": True, "handled": handled}
