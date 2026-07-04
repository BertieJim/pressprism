"""Local residential-IP relay for IP-blocked outlets.

This is the ONLY thing that runs locally for the blocked outlets, and it is
deliberately dumb: fetch the raw candidate headlines from a residential IP
(which the publishers don't block) and POST them to the server's `/api/ingest`.
No LLM, no local database — the server does all analysis and storage.

Config:
- `INGEST_URL`   target server base (default https://pressprism.com)
- `INGEST_TOKEN` bearer token, or a one-line `ingest.token` file at project root
"""

import json
import os
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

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


def _blocked_sources() -> list:
    """The source entries (outlet/code/country/url) for every blocked outlet."""
    blocked = load_blocked()
    sources = json.loads(SOURCES_FILE.read_text())
    return [s for s in sources if source_key(s) in blocked]


def _post(base: str, token: str, source: dict, candidates: list, urls: dict) -> dict:
    payload = json.dumps({
        "outlet": source["outlet"], "code": source["code"],
        "country": source["country"], "url": source.get("url"),
        "candidates": candidates, "urls": urls,
    }).encode()
    req = urllib.request.Request(
        f"{base}/api/ingest", data=payload, method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json", "User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def scrape_blocked_and_post(verbose: bool = True) -> int:
    base, token = _ingest_base(), _token()
    if not token:
        raise SystemExit("no ingest token: set INGEST_TOKEN or create ingest.token")
    sources = _blocked_sources()
    if not sources:
        if verbose:
            print("no blocked outlets configured (blocked_outlets.json is empty)")
        return 0
    if verbose:
        print(f"relaying {len(sources)} blocked outlet(s) -> {base}")

    def _one(s: dict):
        try:
            candidates, urls = fetch_candidates(s["url"])
        except Exception as e:  # noqa: BLE001 — a scrape failure is per-outlet
            return s, None, f"scrape failed: {str(e)[:200]}"
        try:
            return s, _post(base, token, s, candidates, urls), None
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:200]
            return s, None, f"POST HTTP {e.code}: {body}"
        except Exception as e:  # noqa: BLE001
            return s, None, f"POST failed: {str(e)[:200]}"

    total = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(_one, s) for s in sources]
        for future in as_completed(futures):
            s, res, err = future.result()
            tag = f"{s['outlet']} ({s['code']})"
            if err:
                if verbose:
                    print(f"  ✗ {tag}: {err}")
            else:
                total += res.get("accepted", 0)
                if verbose:
                    print(f"  ✓ {tag}: sent {res.get('received', 0)}, "
                          f"accepted {res.get('accepted', 0)}")
    if verbose:
        print(f"done: {total} new headline(s) relayed to {base}")
    return total


def report_block_candidates():
    """Ask the server which outlets it's still scraping that error ~100% of the
    time — i.e. newly IP-blocked outlets to consider adding to the blocklist."""
    base, token = _ingest_base(), _token()
    if not token:
        raise SystemExit("no ingest token: set INGEST_TOKEN or create ingest.token")
    req = urllib.request.Request(
        f"{base}/api/ingest/block-candidates",
        headers={"Authorization": f"Bearer {token}", "User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"request failed: HTTP {e.code} "
                         f"{e.read().decode('utf-8', 'replace')[:200]}")
    cands = data.get("block_candidates", [])
    if not cands:
        print("no new ~100%-error outlets on the server — blocklist looks current")
        return
    print("outlets erroring ~100% on the server (last 24h), NOT yet in the blocklist:")
    for c in cands:
        print(f"  {c['outlet']} ({c['code']}): {c['errors']}/{c['tries']} failed"
              f"  <- consider adding to blocked_outlets.json")
