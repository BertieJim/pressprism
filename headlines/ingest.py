"""Ingest endpoint: accept raw scraped candidates for IP-blocked outlets from
the local residential-IP relay and run them through the normal analysis path.

The server never scrapes the blocked outlets itself (its datacenter IP is
403/444'd — see `blocklist`); this endpoint is how their headlines get in. An
ingested outlet flows through the exact same `ingest_candidates()` code as a
locally-scraped one, so dedup / LLM analysis / storage behave identically.

Auth is a shared bearer token: `INGEST_TOKEN` env or a one-line `ingest.token`
file at the project root (mirrors `resend.api`). Missing/bad token -> 401.
"""

import hmac
import os
import re
import threading

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from . import db
from .config import PROJECT_ROOT

router = APIRouter(prefix="/api/ingest")

MAX_CANDIDATES = 60          # cap payload work per outlet (matches scraper output)
HIGH_ERROR_MIN_TRIES = 5     # need this many attempts before calling an outlet blocked

# ISO 3166-1 alpha-2 — the only `code` shape the rest of the system trusts. The
# front end interpolates codes straight into HTML/JS sinks (onclick, href), so a
# token-holder must not be able to smuggle a non-2-letter code through here.
_CODE_RE = re.compile(r"^[A-Z]{2}$")


def _load_token() -> str:
    tok = os.environ.get("INGEST_TOKEN")
    if tok:
        return tok.strip()
    path = PROJECT_ROOT / "ingest.token"
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line
    return ""


INGEST_TOKEN = _load_token()


def _check_auth(authorization: str | None, x_ingest_token: str | None):
    provided = ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    elif x_ingest_token:
        provided = x_ingest_token.strip()
    # Constant-time compare; a missing server token always fails closed.
    if not INGEST_TOKEN or not provided or not hmac.compare_digest(provided, INGEST_TOKEN):
        raise HTTPException(401, "invalid ingest token")


class IngestReq(BaseModel):
    outlet: str
    code: str
    country: str
    url: str | None = None
    candidates: list
    urls: dict | None = None      # {headline text -> article URL}, from the relay scrape


def _refresh_country_pulse(code: str, country: str):
    """Ingest-only countries never get a pulse refresh from the normal cycle
    (it only refreshes countries the server itself scraped). Do it here, off
    the request path, so Trends/pulse stay fresh for Armenia/Libya/etc."""
    try:
        from .incremental import refresh_pulse
        refresh_pulse(code, country)
    except Exception as e:  # noqa: BLE001 — best effort; ingest already succeeded
        print(f"[ingest] pulse refresh failed for {code}: {e}", flush=True)


@router.post("")
def ingest(req: IngestReq, authorization: str | None = Header(None),
           x_ingest_token: str | None = Header(None)):
    _check_auth(authorization, x_ingest_token)
    outlet = (req.outlet or "").strip()
    code = (req.code or "").strip().upper()
    country = (req.country or "").strip()
    if not (outlet and code and country):
        raise HTTPException(400, "outlet, code and country are required")
    if not _CODE_RE.match(code):
        raise HTTPException(400, "code must be a 2-letter ISO country code")
    candidates = [c.strip() for c in (req.candidates or [])
                  if isinstance(c, str) and c.strip()][:MAX_CANDIDATES]
    urls = {str(k): str(v) for k, v in (req.urls or {}).items()
            if isinstance(v, str) and v.strip()}

    from .incremental import ingest_candidates
    source = {"outlet": outlet, "code": code, "country": country, "url": req.url}
    accepted = ingest_candidates(source, candidates, urls=urls)
    if accepted:
        threading.Thread(target=_refresh_country_pulse, args=(code, country),
                         daemon=True).start()
    print(f"[ingest] {outlet} ({code}): received {len(candidates)}, "
          f"accepted {accepted}", flush=True)
    return {"ok": True, "outlet": outlet, "received": len(candidates),
            "accepted": accepted}


@router.get("/blocklist")
def blocklist_for_relay(authorization: str | None = Header(None),
                        x_ingest_token: str | None = Header(None)):
    """The server's authoritative blocklist, for the relay to mirror. The relay
    used to read its own local copy of blocked_outlets.json; when the two
    drifted, an outlet was either scraped twice (double LLM spend) or by nobody
    (silent coverage gap). Serving the list makes the server's file the single
    source of truth — the relay's local copy is only an offline fallback."""
    _check_auth(authorization, x_ingest_token)
    from .blocklist import load_blocked_entries
    return {"blocked": load_blocked_entries()}


class HeartbeatReq(BaseModel):
    outlets: int = 0        # blocked outlets the relay attempted this run
    sent: int = 0           # candidate headlines POSTed
    accepted: int = 0       # new headlines the server accepted
    errors: list = []       # per-outlet failure strings (truncated server-side)


# The relay beats every ~20 min while the Mac is awake. Overnight sleep is
# normal, so the staleness threshold is hours, not minutes; the alert email
# also says "this may just be the machine asleep".
RELAY_STALE_HOURS = float(os.environ.get("RELAY_STALE_HOURS", "6"))
ALERT_COOLDOWN_HOURS = float(os.environ.get("ALERT_COOLDOWN_HOURS", "24"))
RELAY_RECENT_DAYS = 7       # beats older than this: relay decommissioned, stop watching


@router.post("/heartbeat")
def heartbeat(req: HeartbeatReq, authorization: str | None = Header(None),
              x_ingest_token: str | None = Header(None)):
    """Relay check-in after every run (even an all-error one). The absence of
    these is the outage signal — see relay_status()/check_relay_health()."""
    _check_auth(authorization, x_ingest_token)
    db.record_heartbeat(req.outlets, req.sent, req.accepted,
                        [str(e)[:200] for e in req.errors][:10])
    return {"ok": True}


def _hours_since(ts: str) -> float:
    import datetime
    t = datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")
    t = t.replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() / 3600


def relay_status():
    """None when there's nothing to watch (no relay ever, or its last beat is
    over RELAY_RECENT_DAYS old — e.g. a dev DB that once saw a test beat);
    else {last, age_hours, stale} for /api/stats and the alerting check."""
    row = db.last_heartbeat()
    if not row:
        return None
    age_h = _hours_since(row["ts"])
    if age_h > RELAY_RECENT_DAYS * 24:
        return None
    return {"last": row["ts"], "age_hours": round(age_h, 1),
            "stale": age_h > RELAY_STALE_HOURS}


def check_relay_health():
    """Called by the scheduler after each cycle. Emails ALERT_EMAIL (if set)
    when the relay has gone silent, at most once per ALERT_COOLDOWN_HOURS.
    Without ALERT_EMAIL this is a no-op beyond the /api/stats surface."""
    status = relay_status()
    if not status or not status["stale"]:
        return status
    alert_to = os.environ.get("ALERT_EMAIL", "").strip()
    if not alert_to:
        return status
    last_alert = db.get_meta("relay_last_alert")
    if last_alert and _hours_since(last_alert) < ALERT_COOLDOWN_HOURS:
        return status
    from . import auth
    from .blocklist import load_blocked_entries
    outlets = ", ".join(f"{e['outlet']} ({e['code']})" for e in load_blocked_entries())
    try:
        auth.send_email(
            alert_to,
            f"Press Prism: relay silent for {status['age_hours']:.0f}h",
            f"The residential relay last checked in at {status['last']} "
            f"({status['age_hours']:.1f} hours ago).\n\n"
            f"Until it resumes, these IP-blocked outlets get no new headlines:\n"
            f"  {outlets or '(blocklist is empty)'}\n\n"
            f"Common causes: the Mac is asleep or off, the launchd job "
            f"com.pressprism.relay was unloaded, the ingest token changed, or "
            f"the relay's TLS client is being blocked again (see relay.py).\n\n"
            f"Next alert in {ALERT_COOLDOWN_HOURS:.0f}h at the earliest.")
        db.set_meta("relay_last_alert", db.now())
        print(f"[relay-health] alert emailed to {alert_to} "
              f"(silent {status['age_hours']:.1f}h)", flush=True)
    except Exception as e:  # noqa: BLE001 — alerting must never hurt the cycle
        print(f"[relay-health] alert email failed: {e}", flush=True)
    return status


@router.get("/block-candidates")
def block_candidates(authorization: str | None = Header(None),
                     x_ingest_token: str | None = Header(None)):
    """Outlets the server is *still* scraping that erred on 100% of attempts in
    the last 24h — newly IP-blocked, candidates to add to the blocklist.
    Already-blocked outlets aren't scraped, so they won't show up here."""
    _check_auth(authorization, x_ingest_token)
    from .blocklist import load_blocked, source_key
    blocked = load_blocked()
    conn = db.connect()
    rows = conn.execute(
        """SELECT outlet, code, COUNT(*) AS tries,
                  SUM(CASE WHEN error IS NOT NULL AND error<>'' THEN 1 ELSE 0 END) AS errs
           FROM scrape_log WHERE ts > datetime('now','-1 day')
           GROUP BY outlet, code HAVING tries >= ? AND errs = tries
           ORDER BY tries DESC""", (HIGH_ERROR_MIN_TRIES,)).fetchall()
    out = [{"outlet": r["outlet"], "code": r["code"],
            "tries": r["tries"], "errors": r["errs"]}
           for r in rows if source_key(dict(r)) not in blocked]
    return {"block_candidates": out}
