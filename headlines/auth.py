"""Accounts (magic-link login + signed-cookie sessions) and the paywall gate.

No third-party auth/JWT dependency: session and magic-link tokens are
plain `base64url(payload).base64url(hmac_sha256(secret, payload))` strings,
verified in constant time. Email delivery uses the Resend HTTP API or stdlib
SMTP when configured; otherwise the magic link is logged server-side and (in
dev mode) returned in the API response so the flow is testable before email
is wired up.

The paywall is OFF by default (PAYWALL_ENABLED). When on, anonymous/free
callers are clamped to the last FREE_WINDOW_DAYS; paid users see all of it.
`is_subscribed` is driven by Stripe's webhook (billing.py; checkout happens
on a Stripe Payment Link surfaced as access_dict's `upgrade_url`), with
`headlines sub <email>` (db.set_subscription) as the manual override.
"""

import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import time
import urllib.error
import urllib.request
from email.message import EmailMessage

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import billing, db
from .config import DATA_DIR, PROJECT_ROOT, _load_key_file

# ----- settings (env first, then keeees.ke, then default) -------------------
_KEYS = _load_key_file()


def _setting(name, default=None):
    return os.environ.get(name) or _KEYS.get(name) or default


def _bool(name, default=False):
    v = _setting(name)
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


PAYWALL_ENABLED = _bool("PAYWALL_ENABLED", False)   # OFF = whole site is free
FREE_WINDOW_DAYS = int(_setting("FREE_WINDOW_DAYS", "7"))
BASE_URL = _setting("BASE_URL", "http://127.0.0.1:8400").rstrip("/")

# Comma-separated allow-list of admin account emails. Empty (the default)
# means no admins anywhere — the /admin management surface is off. There is no
# way to become admin through the API: only this setting grants it.
ADMIN_EMAILS = {e.strip().lower()
                for e in (_setting("ADMIN_EMAILS") or "").split(",") if e.strip()}

COOKIE_NAME = _setting("SESSION_COOKIE", "wh_session")
COOKIE_SECURE = _bool("COOKIE_SECURE", False)        # set 1 behind HTTPS in prod
SESSION_TTL = int(_setting("SESSION_TTL_DAYS", "30")) * 86400
MAGIC_TTL = int(_setting("MAGIC_LINK_TTL_MIN", "30")) * 60
MAX_ACCOUNTS_PER_FINGERPRINT = int(_setting("MAX_ACCOUNTS_PER_FINGERPRINT", "5"))

SMTP_HOST = _setting("SMTP_HOST")
SMTP_PORT = int(_setting("SMTP_PORT", "587"))
SMTP_USER = _setting("SMTP_USER")
SMTP_PASS = _setting("SMTP_PASS", "")
SMTP_FROM = _setting("SMTP_FROM") or SMTP_USER or "no-reply@localhost"
SMTP_STARTTLS = _bool("SMTP_STARTTLS", True)


def _read_resend_file():
    """The Resend key may also live in a plain `resend.api` file at the project
    root (one non-comment line = the key), alongside env / keeees.ke."""
    path = PROJECT_ROOT / "resend.api"
    if not path.exists():
        return None
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return None


RESEND_API_KEY = _setting("RESEND_API_KEY") or _read_resend_file()
# Resend requires a verified sender. Fall back to an explicitly-set SMTP_FROM
# (prod already uses the verified login@pressprism.com there) before the
# onboarding@resend.dev test sender, which only delivers to the account owner.
RESEND_FROM = (_setting("RESEND_FROM") or _setting("MAIL_FROM")
               or _setting("SMTP_FROM")
               or "Press Prism <onboarding@resend.dev>")

# Any transport configured? SMTP takes precedence when set (prod's confirmed
# path); the Resend HTTP API is used when SMTP isn't configured (e.g. dev).
MAIL_ENABLED = bool(SMTP_HOST or RESEND_API_KEY)
# When email can't be delivered, returning the link in the response is the only
# way to use it — safe pre-launch, MUST be off once a transport is configured.
DEV_RETURN_LINK = _bool("AUTH_DEV_MODE", not MAIL_ENABLED)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ----- token signing --------------------------------------------------------
def _load_secret() -> bytes:
    s = _setting("SESSION_SECRET")
    if s:
        return s.encode()
    path = DATA_DIR / ".session_secret"
    if path.exists():
        return path.read_text().strip().encode()
    DATA_DIR.mkdir(exist_ok=True)
    secret = secrets.token_hex(32)
    path.write_text(secret)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return secret.encode()


SECRET = _load_secret()


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(uid: int, typ: str, ttl: int) -> str:
    payload = {"uid": uid, "typ": typ, "exp": int(time.time()) + ttl}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64e(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_token(token: str, expected_typ: str) -> dict | None:
    try:
        body, sig = token.split(".", 1)
    except (ValueError, AttributeError):
        return None
    expected = _b64e(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(_b64d(body))
    except Exception:  # noqa: BLE001 — any decode failure = invalid token
        return None
    if data.get("typ") != expected_typ:
        return None
    if int(data.get("exp", 0)) < int(time.time()):
        return None
    return data


# ----- session / paywall helpers (used as FastAPI dependencies) -------------
def current_user(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    data = verify_token(token, "session")
    if not data:
        return None
    return db.get_user(data["uid"])


def user_is_paid(user: dict | None) -> bool:
    return bool(user and user.get("is_subscribed"))


def user_is_admin(user: dict | None) -> bool:
    # Sessions are only ever issued on magic-link verify or password login,
    # so holding one proves control of the email — no extra verified check.
    return bool(user and user.get("email") in ADMIN_EMAILS)


def free_floor_day() -> str:
    """First local calendar day a free caller may see (inclusive)."""
    floor = datetime.date.today() - datetime.timedelta(days=FREE_WINDOW_DAYS - 1)
    return floor.isoformat()


_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _valid_day(day) -> bool:
    """True if `day` is absent (None) or a real YYYY-MM-DD calendar date.
    Rejects junk here, at the request edge, before it reaches
    datetime.fromisoformat() deeper in the query builders where it would
    otherwise surface as an unhandled 500."""
    if day is None:
        return True
    if not isinstance(day, str) or not _DAY_RE.match(day):
        return False
    try:
        datetime.date.fromisoformat(day)
        return True
    except ValueError:
        return False


def clamp_window(since, until, is_paid):
    """Force `since` no earlier than the free-window floor for unpaid callers
    when the paywall is on. Returns (since, until, clamped)."""
    if not (_valid_day(since) and _valid_day(until)):
        raise HTTPException(400, "since/until must be YYYY-MM-DD dates")
    if not PAYWALL_ENABLED or is_paid:
        return since, until, False
    floor = free_floor_day()
    if not since or since < floor:
        return floor, until, True
    return since, until, False


def access_dict(user, clamped=False) -> dict:
    trend_scopes = None
    if user and user.get("trend_scopes"):
        try:
            trend_scopes = json.loads(user["trend_scopes"])
        except Exception:  # noqa: BLE001 — bad/legacy value = treat as unset
            trend_scopes = None
    favorites = []
    if user and user.get("favorite_countries"):
        try:
            favorites = json.loads(user["favorite_countries"]) or []
        except Exception:  # noqa: BLE001 — bad/legacy value = empty
            favorites = []
    return {
        "logged_in": bool(user),
        "email": user["email"] if user else None,
        "is_paid": user_is_paid(user),
        "is_admin": user_is_admin(user),
        "has_password": bool(user and user.get("password_hash")),
        "preferred_lang": (user.get("preferred_lang") if user else None) or "en",
        "trend_scopes": trend_scopes,
        "favorites": favorites,
        "paywall_enabled": PAYWALL_ENABLED,
        "free_window_days": FREE_WINDOW_DAYS,
        "clamped": clamped,
        # Stripe Payment Link personalized to this account (billing.py); null
        # for signed-out callers, existing members, or when Stripe is off.
        "upgrade_url": billing.upgrade_url(user),
        # The server's current local calendar day. Every day window on the API
        # (local_day_to_utc bounds, SQLite 'localtime' grouping, the free-window
        # floor) reckons days in the server's timezone, so clients must anchor
        # "Today" on this value rather than the browser clock — otherwise a
        # viewer a few hours ahead sees an empty not-yet-started day at the top
        # of every day strip while fresh headlines sit under "Yesterday".
        "today": datetime.date.today().isoformat(),
    }


# ----- passwords + languages ------------------------------------------------
PASSWORD_MIN = 8

# Content languages a user may request. Magic link / password login are the same
# regardless; this only records which language the user wants headlines in.
# (Translated content itself is a separate pipeline — English-only for now.)
LANGUAGES = {
    "en": "English", "ja": "日本語", "zh": "中文", "es": "Español",
    "fr": "Français", "de": "Deutsch", "ko": "한국어", "pt": "Português",
    "ar": "العربية", "ru": "Русский", "hi": "हिन्दी", "it": "Italiano",
}


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
    return f"pbkdf2_sha256$200000${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _algo, iters, salt_hex, hash_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(),
                                 bytes.fromhex(salt_hex), int(iters))
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(dk.hex(), hash_hex)


# Hashed once at import so a login for an unknown email still runs one PBKDF2
# pass — equalises timing so the response can't be used to enumerate accounts.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


# ----- email ----------------------------------------------------------------
def send_email(to: str, subject: str, body: str):
    """Deliver one message via the first configured transport — stdlib SMTP when
    SMTP_HOST is set (prod's confirmed path), otherwise the Resend HTTP API.
    Raises on failure."""
    if SMTP_HOST:
        _send_via_smtp(to, subject, body)
    elif RESEND_API_KEY:
        _send_via_resend(to, subject, body)
    else:
        raise RuntimeError("no email transport configured")


def _send_via_resend(to: str, subject: str, body: str):
    payload = json.dumps({
        "from": RESEND_FROM,
        "to": [to],
        "subject": subject,
        "text": body,
    }).encode()
    req = urllib.request.Request(
        "https://api.resend.com/emails", data=payload, method="POST",
        # Custom UA is required: Resend is behind Cloudflare, which 403s the
        # default "Python-urllib/x.y" agent (error 1010).
        headers={"Authorization": f"Bearer {RESEND_API_KEY}",
                 "Content-Type": "application/json",
                 "User-Agent": "PressPrism/1.0 (+https://pressprism.com)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"resend HTTP {e.code}: {detail}") from e


def _send_via_smtp(to: str, subject: str, body: str):
    msg = EmailMessage()
    msg["From"] = SMTP_FROM
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as s:
        if SMTP_STARTTLS:
            s.starttls()
        if SMTP_USER:
            s.login(SMTP_USER, SMTP_PASS)
        s.send_message(msg)


# ----- routes ---------------------------------------------------------------
router = APIRouter(prefix="/api/auth")


class LinkReq(BaseModel):
    email: str
    purpose: str = "auto"   # auto | signup | reset — drives the email copy only
    fingerprint: str | None = None   # browser/device fingerprint (FingerprintJS)


class LoginReq(BaseModel):
    email: str
    password: str


class PasswordReq(BaseModel):
    password: str


class LangReq(BaseModel):
    lang: str


class TrendScopesReq(BaseModel):
    scopes: list   # ordered scopes: '' = whole world, else 2-letter country code


class FavoritesReq(BaseModel):
    favorites: list   # country codes to pin to the front of the grid


MAX_TREND_SCOPES = 25
MAX_FAVORITES = 200
_SCOPE_CODE_RE = re.compile(r"^[A-Z]{2}$")


def _set_cookie(resp, token: str):
    resp.set_cookie(COOKIE_NAME, token, max_age=SESSION_TTL, httponly=True,
                    samesite="lax", secure=COOKIE_SECURE, path="/")


def _link_copy(purpose: str, is_new: bool):
    """(subject, opening line) for the magic-link email, by intent. Only the
    recipient sees this, so tailoring it by account existence doesn't leak."""
    if purpose == "reset":
        return ("Reset your Press Prism password",
                "Click to sign in, then set a new password from your account menu:")
    if is_new:
        return ("Confirm your Press Prism sign-up",
                "Welcome to Press Prism! Confirm your email to finish creating your account:")
    if purpose == "signup":  # used the sign-up form but already registered
        return ("You already have a Press Prism account",
                "Looks like you're already signed up — here's a link to sign in:")
    return ("Your Press Prism sign-in link", "Click to sign in:")


@router.post("/request-link")
def request_link(req: LinkReq):
    email = (req.email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "invalid email")
    existing = db.get_user_by_email(email)
    fingerprint = (req.fingerprint or "").strip() or None
    if existing is None and fingerprint:
        if db.count_verified_by_fingerprint(fingerprint) >= MAX_ACCOUNTS_PER_FINGERPRINT:
            raise HTTPException(
                429, "Too many accounts have already been created from this device.")
    user = existing or db.get_or_create_user(email, fingerprint)
    is_new = existing is None
    token = make_token(user["id"], "magic", MAGIC_TTL)
    link = f"{BASE_URL}/api/auth/verify?token={token}"
    subject, intro = _link_copy((req.purpose or "auto").lower(), is_new)
    sent = False
    if MAIL_ENABLED:
        try:
            send_email(email, subject,
                       f"{intro}\n\n{link}\n\n"
                       f"This link expires in {MAGIC_TTL // 60} minutes. "
                       f"If you didn't request it, you can ignore this email.")
            sent = True
            print(f"[auth] {'sign-up' if is_new else 'sign-in'} link sent",
                  flush=True)  # no email/link in logs
        except Exception as e:  # noqa: BLE001 — surface, don't crash
            print(f"[auth] email send failed: {e}", flush=True)
    if not sent:
        if DEV_RETURN_LINK:
            # Pre-launch/dev only: there's no transport and the link is also
            # returned in the response, so logging it is convenient and low-risk.
            print(f"[auth] magic link (undelivered) for {email}: {link}", flush=True)
        else:
            # Prod: a configured transport failed. The link alone grants account
            # access, so never write it to logs — record the failure only.
            print(f"[auth] email delivery failed for {email}; link withheld from logs",
                  flush=True)
    out = {"sent": sent}
    if not sent and DEV_RETURN_LINK:
        out["dev_magic_link"] = link
    return out


@router.get("/verify")
def verify(token: str = ""):
    data = verify_token(token, "magic")
    if not data:
        return RedirectResponse(url="/?auth=invalid", status_code=303)
    user = db.get_user(data["uid"])
    if not user:
        return RedirectResponse(url="/?auth=invalid", status_code=303)
    if not user["email_verified"]:
        if not db.try_mark_verified_under_cap(user["id"], user["fingerprint"], MAX_ACCOUNTS_PER_FINGERPRINT):
            return RedirectResponse(url="/?auth=limit", status_code=303)
    session = make_token(data["uid"], "session", SESSION_TTL)
    resp = RedirectResponse(url="/?auth=ok", status_code=303)
    _set_cookie(resp, session)
    return resp


@router.post("/login")
def login(req: LoginReq):
    """Password sign-in. Always runs one PBKDF2 pass (real hash or the dummy)
    and returns the same error on any failure, so it can't enumerate accounts."""
    email = (req.email or "").strip().lower()
    user = db.get_user_by_email(email) if EMAIL_RE.match(email) else None
    stored = (user.get("password_hash") if user else None) or _DUMMY_HASH
    if not (user and verify_password(req.password or "", stored)):
        raise HTTPException(401, "invalid email or password")
    resp = JSONResponse({"ok": True})
    _set_cookie(resp, make_token(user["id"], "session", SESSION_TTL))
    return resp


@router.post("/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@router.get("/me")
def me(request: Request):
    return access_dict(current_user(request))


@router.post("/set-password")
def set_password(req: PasswordReq, request: Request):
    user = current_user(request)
    if not user:
        raise HTTPException(401, "sign in first")
    pw = req.password or ""
    if len(pw) < PASSWORD_MIN:
        raise HTTPException(400, f"password must be at least {PASSWORD_MIN} characters")
    db.set_password_hash(user["id"], hash_password(pw))
    return {"ok": True}


@router.post("/set-language")
def set_language(req: LangReq, request: Request):
    user = current_user(request)
    if not user:
        raise HTTPException(401, "sign in first")
    lang = (req.lang or "").strip().lower()
    if lang not in LANGUAGES:
        raise HTTPException(400, "unsupported language")
    db.set_preferred_lang(user["id"], lang)
    return {"ok": True, "preferred_lang": lang}


@router.post("/set-trend-scopes")
def set_trend_scopes(req: TrendScopesReq, request: Request):
    """Persist the user's Trends comparison list (order preserved). Each entry
    is '' (whole world) or a 2-letter country code; anything else is dropped."""
    user = current_user(request)
    if not user:
        raise HTTPException(401, "sign in first")
    clean = []
    for s in (req.scopes or [])[:MAX_TREND_SCOPES]:
        if not isinstance(s, str):
            continue
        s = s.strip().upper()
        if (s == "" or _SCOPE_CODE_RE.match(s)) and s not in clean:
            clean.append(s)
    db.set_trend_scopes(user["id"], json.dumps(clean))
    return {"ok": True, "trend_scopes": clean}


@router.post("/set-favorites")
def set_favorites(req: FavoritesReq, request: Request):
    """Persist the user's favourited countries (pinned to the front of the grid).
    Each entry must be a 2-letter country code; anything else is dropped."""
    user = current_user(request)
    if not user:
        raise HTTPException(401, "sign in first")
    clean = []
    for s in (req.favorites or [])[:MAX_FAVORITES]:
        if not isinstance(s, str):
            continue
        s = s.strip().upper()
        if _SCOPE_CODE_RE.match(s) and s not in clean:
            clean.append(s)
    db.set_favorite_countries(user["id"], json.dumps(clean))
    return {"ok": True, "favorites": clean}
