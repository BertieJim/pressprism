"""The IP-blocked-outlet list, shared by two callers:

- the **server** skips these outlets in its scrape cycle (its datacenter IP
  gets 403/444 from them every time), and
- the **local relay** (`relay.py`) scrapes exactly these from a residential IP
  and POSTs the raw results to the server's `/api/ingest`.

Entries are keyed by **(outlet, code)**, not outlet name alone: names aren't
unique across sources (e.g. "El País" exists for both Spain and Uruguay, and
France has both Le Monde and Le Figaro), so name-only matching would skip the
wrong country's outlet. The list is `blocked_outlets.json`, a JSON array of
`{"outlet": ..., "code": ...}`. It lives in the code tree (not `data/`, which
the rsync deploy excludes) so it ships with the image; edit + redeploy to
change prod's skip-list.
"""

import json
from pathlib import Path

BLOCKLIST_FILE = Path(__file__).parent / "blocked_outlets.json"


def source_key(source: dict) -> tuple:
    """(outlet_lower, code_upper) — the identity used to match the blocklist."""
    return ((source.get("outlet") or "").strip().lower(),
            (source.get("code") or "").strip().upper())


def load_blocked_entries() -> list:
    """The raw blocklist entries ({outlet, code} dicts), read fresh each call
    (the file is tiny) so an edit is picked up without a restart. This is what
    `/api/ingest/blocklist` serves to the relay — the server's copy is the
    authoritative one, since the server is what skips these outlets.
    Missing/invalid file = empty list, degrading safely to "nothing blocked"."""
    try:
        entries = json.loads(BLOCKLIST_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return []
    return [e for e in entries
            if isinstance(e, dict) and e.get("outlet") and e.get("code")]


def load_blocked() -> set:
    """The blocked sources as a set of (outlet_lower, code_upper) tuples."""
    return {source_key(e) for e in load_blocked_entries()}


def is_blocked(outlet: str, code: str) -> bool:
    return source_key({"outlet": outlet, "code": code}) in load_blocked()


def split_blocked(sources: list):
    """Partition sources into (reachable, blocked) by (outlet, code)."""
    blocked = load_blocked()
    reachable, blk = [], []
    for s in sources:
        (blk if source_key(s) in blocked else reachable).append(s)
    return reachable, blk
