"""Fetch news homepages with Scrapling and extract candidate headlines.

Extraction is heuristic on purpose: every news site differs, so we collect
*candidates* (heading tags and prominent link texts) and let the LLM stage
decide what is a genuine headline.
"""

import re
from scrapling.fetchers import Fetcher, StealthyFetcher

MAX_CANDIDATES = 40

# Texts that are navigation/boilerplate, not headlines.
_BOILERPLATE = re.compile(
    r"^(home|news|world|sports?|politics|business|opinion|video|live|menu|"
    r"search|subscribe|sign in|log ?in|register|contact|about( us)?|more|"
    r"latest|trending|top stories|breaking news|advertisement|cookies?.*)$",
    re.IGNORECASE,
)


def _looks_like_headline(text: str) -> bool:
    if not text:
        return False
    if _BOILERPLATE.match(text):
        return False
    words = text.split()
    # Latin-script headlines: at least 4 words. CJK/Thai/etc. have no spaces,
    # so fall back to a character-length check.
    if len(words) >= 4:
        return 15 <= len(text) <= 200
    return 10 <= len(text) <= 120 and bool(re.search(r"[^\x00-\x7F]", text))


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _fetch(url: str):
    """Plain HTTP first; fall back to a stealth headless browser when the
    site blocks bots (403/anti-bot pages) or the TLS handshake fails."""
    try:
        page = Fetcher.get(url, timeout=25, stealthy_headers=True)
        if page.status == 200:
            return page
    except Exception:  # noqa: BLE001 — TLS/connection errors, try the browser
        pass
    page = StealthyFetcher.fetch(url, headless=True, solve_cloudflare=True, timeout=90000)
    if page.status != 200:
        raise RuntimeError(f"HTTP {page.status} for {url}")
    return page


def fetch_candidates(url: str) -> list:
    """Return de-duplicated candidate headline strings from a homepage."""
    page = _fetch(url)

    seen = set()
    candidates = []

    def add(text):
        text = _clean(text)
        key = text.lower()
        if key not in seen and _looks_like_headline(text):
            seen.add(key)
            candidates.append(text)

    # Heading tags first — highest precision.
    for el in page.css("h1, h2, h3"):
        add(el.get_all_text(strip=True))
    # Then prominent anchors (article links).
    for el in page.css("a"):
        if len(candidates) >= MAX_CANDIDATES * 2:
            break
        add(el.get_all_text(strip=True))

    return candidates[:MAX_CANDIDATES]
