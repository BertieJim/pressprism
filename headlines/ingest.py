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
import threading

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from . import db
from .config import PROJECT_ROOT

router = APIRouter(prefix="/api/ingest")

MAX_CANDIDATES = 60          # cap payload work per outlet (matches scraper output)
HIGH_ERROR_MIN_TRIES = 5     # need this many attempts before calling an outlet blocked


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
