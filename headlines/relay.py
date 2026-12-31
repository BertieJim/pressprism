"""Local residential-IP relay for IP-blocked outlets.

This is the ONLY thing that runs locally for the blocked outlets, and it is
deliberately dumb: fetch the raw candidate headlines from a residential IP
(which the publishers don't block) and POST them to the server's `/api/ingest`.
No LLM, no local database — the server does all analysis and storage.

Config:
- `INGEST_URL`   target server base (default https://pressprism.com)
- `INGEST_ORIGIN_IP` optional origin IP that bypasses a CDN/WAF while keeping
  the `INGEST_URL` hostname for TLS and HTTP routing
- `INGEST_TOKEN` bearer token, or a one-line `ingest.token` file at project root
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit

from curl_cffi import Curl, requests
from curl_cffi.const import CurlOpt
from curl_cffi.requests.exceptions import HTTPError

from .blocklist import load_blocked, source_key
from .config import PROJECT_ROOT, SOURCES_FILE
from .scraper import fetch_candidates

WORKERS = 5
DEFAULT_INGEST_URL = "https://pressprism.com"
_UA = "PressPrism-Relay/1.0 (+https://pressprism.com)"


def _ingest_base() -> str:
    return (os.environ.get("INGEST_URL") or DEFAULT_INGEST_URL).rstrip("/")


def _token() -> str:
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


def _server_session(base: str):
    """Create the impersonated session used for authenticated server calls.

    `INGEST_ORIGIN_IP` maps the public hostname directly to the origin via
    libcurl's RESOLVE option. This preserves certificate verification and the
    nginx Host header, but avoids a CDN/WAF blocking the relay's private ingest
    route. Scraping publisher sites is unaffected.
    """
    origin = (os.environ.get("INGEST_ORIGIN_IP") or "").strip()
    if not origin:
        return requests.Session(impersonate="chrome")

    parsed = urlsplit(base)
    if not parsed.hostname or parsed.scheme not in {"http", "https"}:
        raise ValueError(f"invalid INGEST_URL: {base}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    curl = Curl()
    curl.setopt(
        CurlOpt.RESOLVE,
        [f"{parsed.hostname}:{port}:{origin}".encode("ascii")],
    )
    return requests.Session(curl=curl, impersonate="chrome")


def _server_blocklist(sess, base: str, headers: dict):
    """The server's authoritative blocklist (GET /api/ingest/blocklist), as a
    set of source keys — or None when unreachable, so the caller can fall back
    to the local file. Server-first kills the drift failure: a stale local copy
    meant an outlet was either scraped by both sides or by neither."""
    try:
        r = sess.get(f"{base}/api/ingest/blocklist", timeout=20, headers=headers)
        r.raise_for_status()
        entries = r.json().get("blocked", [])
        return {source_key(e) for e in entries
                if isinstance(e, dict) and e.get("outlet") and e.get("code")}
    except Exception as e:  # noqa: BLE001 — fall back, don't skip the run
        print(f"  ! server blocklist unavailable ({str(e)[:120]}); "
              f"using local blocked_outlets.json")
        return None


def _post(sess, base: str, headers: dict, source: dict,
          candidates: list, urls: dict) -> dict:
    r = sess.post(
        f"{base}/api/ingest", timeout=30,
        json={"outlet": source["outlet"], "code": source["code"],
              "country": source["country"], "url": source.get("url"),
              "candidates": candidates, "urls": urls},
        headers=headers)
    r.raise_for_status()
    return r.json()


def scrape_blocked_and_post(verbose: bool = True) -> int:
    base, token = _ingest_base(), _token()
    if not token:
        raise SystemExit("no ingest token: set INGEST_TOKEN or create ingest.token")
    # One impersonated session for every server call in the run (blocklist,
    # posts, heartbeat): curl_cffi with impersonate="chrome", NOT stdlib
    # urllib — Cloudflare silently resets urllib's TLS handshake to this
    # endpoint (RemoteDisconnected, no HTTP response at all); confirmed
    # 2026-07-04 it's the client TLS fingerprint, not headers/payload/HTTP
    # version. The session also reuses the TLS connection across calls. It is
    # not thread-safe, so scrapes run in parallel but server calls are serial.
    sess = _server_session(base)
    headers = {"Authorization": f"Bearer {token}", "User-Agent": _UA}

    blocked = _server_blocklist(sess, base, headers)
    if blocked is None:
        blocked = load_blocked()
    sources = [s for s in json.loads(SOURCES_FILE.read_text())
               if source_key(s) in blocked]
    if verbose:
        print(f"relaying {len(sources)} blocked outlet(s) -> {base}")

    def _scrape(s: dict):
        try:
            return s, *fetch_candidates(s["url"]), None
        except Exception as e:  # noqa: BLE001 — a scrape failure is per-outlet
            return s, None, None, f"scrape failed: {str(e)[:200]}"

    results = []
    if sources:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = [pool.submit(_scrape, s) for s in sources]
            results = [f.result() for f in as_completed(futures)]

    total, sent_total, errors = 0, 0, []
    for s, candidates, urls, err in results:
        tag = f"{s['outlet']} ({s['code']})"
        if not err:
            try:
                res = _post(sess, base, headers, s, candidates, urls)
                total += res.get("accepted", 0)
                sent_total += res.get("received", 0)
                if verbose:
                    print(f"  ✓ {tag}: sent {res.get('received', 0)}, "
                          f"accepted {res.get('accepted', 0)}")
                continue
            except HTTPError as e:
                code = e.response.status_code if e.response is not None else "?"
                body = e.response.text[:200] if e.response is not None else ""
                err = f"POST HTTP {code}: {body}"
            except Exception as e:  # noqa: BLE001
                err = f"POST failed: {str(e)[:200]}"
        errors.append(f"{tag}: {err}")
        if verbose:
            print(f"  ✗ {tag}: {err}")

    # Heartbeat even for an empty or all-error run: "the relay is alive" is
    # the signal — the server alerts on its absence (see ingest.py).
    try:
        sess.post(f"{base}/api/ingest/heartbeat", timeout=20, headers=headers,
                  json={"outlets": len(sources), "sent": sent_total,
                        "accepted": total, "errors": errors[:10]}
                  ).raise_for_status()
    except Exception as e:  # noqa: BLE001 — never fail the run over telemetry
        print(f"  ! heartbeat failed: {str(e)[:120]}")
    if verbose:
        print(f"done: {total} new headline(s) relayed to {base}")
    return total


def report_block_candidates():
    """Ask the server which outlets it's still scraping that error ~100% of the
    time — i.e. newly IP-blocked outlets to consider adding to the blocklist."""
    base, token = _ingest_base(), _token()
    if not token:
        raise SystemExit("no ingest token: set INGEST_TOKEN or create ingest.token")
    try:
        r = requests.get(
            f"{base}/api/ingest/block-candidates", timeout=30, impersonate="chrome",
            headers={"Authorization": f"Bearer {token}", "User-Agent": _UA})
        r.raise_for_status()
    except HTTPError as e:
        code = e.response.status_code if e.response is not None else "?"
        body = e.response.text[:200] if e.response is not None else ""
        raise SystemExit(f"request failed: HTTP {code} {body}")
    cands = r.json().get("block_candidates", [])
    if not cands:
        print("no new ~100%-error outlets on the server — blocklist looks current")
        return
    print("outlets erroring ~100% on the server (last 24h), NOT yet in the blocklist:")
    for c in cands:
        print(f"  {c['outlet']} ({c['code']}): {c['errors']}/{c['tries']} failed"
              f"  <- consider adding to blocked_outlets.json")
