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


# hrefs that don't lead to an article page.
_BAD_HREF = re.compile(r"^(#|javascript:|mailto:|tel:|data:)", re.IGNORECASE)


def _href_for(el):
    """Absolute article URL for a heading/anchor candidate, or None.

    Anchors carry the href directly. Headings usually don't, so we look for a
    link *inside* the heading and, failing that, an <a> ancestor that wraps it
    (a very common "whole card is a link" pattern)."""
    raw = None
    if el.tag == "a":
        raw = el.attrib.get("href")
    else:
        for a in el.css("a"):
            if a.attrib.get("href"):
                raw = a.attrib.get("href")
                break
        if not raw:
            anc = el.find_ancestor(lambda e: e.tag == "a")
            if anc is not None:
                raw = anc.attrib.get("href")
    if not raw:
        return None
    raw = raw.strip()
    if not raw or _BAD_HREF.match(raw):
        return None
    try:
        return el.urljoin(raw)  # resolve relative links against the page URL
    except Exception:  # noqa: BLE001 — malformed href, treat as no link
        return None


def url_for(urls: dict, original: str):
    """Look up the article URL for an LLM-returned headline. Normalizes the
    same way keys were stored, so whitespace/case differences don't miss."""
    return urls.get(_clean(original).lower())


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


def extract_candidates(page):
    """Pull candidate headlines + their article URLs from a parsed page.

    Returns (candidates, urls): a de-duplicated list of candidate strings and
    a {normalized_text -> absolute_url} map. Split out from fetch_candidates so
    it can be unit-tested without a network fetch."""
    seen = set()
    candidates = []
    urls = {}

    def add(text, href=None):
        text = _clean(text)
        if not _looks_like_headline(text):
            return
        key = text.lower()
        if key not in seen:
            seen.add(key)
            candidates.append(text)
        # First usable link for a given text wins; this also backfills a URL
        # for a heading that was harvested (link-less) before its anchor twin.
        if href and key not in urls:
            urls[key] = href

    # Heading tags first — highest precision.
    for el in page.css("h1, h2, h3"):
        add(el.get_all_text(strip=True), _href_for(el))
    # Then prominent anchors (article links).
    for el in page.css("a"):
        if len(candidates) >= MAX_CANDIDATES * 2:
            break
        add(el.get_all_text(strip=True), _href_for(el))

    top = candidates[:MAX_CANDIDATES]
    kept = {t.lower() for t in top}
    urls = {k: v for k, v in urls.items() if k in kept}
    return top, urls


def fetch_candidates(url: str):
    """Fetch a homepage and return (candidate headlines, {text -> article URL})."""
    return extract_candidates(_fetch(url))
