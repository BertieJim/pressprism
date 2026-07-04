"""Pure-logic tests for headline+URL extraction (no network, no LLM).

Feeds a fixed HTML fragment through the same extraction path fetch_candidates
uses, and checks that article links are captured and resolved to absolute URLs.
"""

from scrapling.parser import Adaptor

from headlines.scraper import extract_candidates, url_for

BASE = "https://ex.com/section/"

HTML = """<html><body>
  <h2><a href="/world/story-1">Global Summit Opens In Geneva Today</a></h2>
  <a href="https://news.example.com/tech/ai-boom">Artificial Intelligence Boom Reshapes Job Market</a>
  <h3>Local Weather Stays Mild This Weekend Ahead</h3>
  <div class="card"><a href="/sports/final-recap"><h2>National Team Wins Dramatic Championship Final</h2></a></div>
  <a href="javascript:void(0)">Opinion Writers Debate The New Policy Today</a>
  <a href="/subscribe">Subscribe</a>
  <h2>Markets Rally After Central Bank Decision Today</h2>
  <a href="/business/markets-rally">Markets Rally After Central Bank Decision Today</a>
</body></html>"""


def _extract():
    return extract_candidates(Adaptor(content=HTML, url=BASE))


def test_candidates_exclude_boilerplate():
    candidates, _ = _extract()
    assert "Global Summit Opens In Geneva Today" in candidates
    assert "Subscribe" not in candidates          # boilerplate + too short


def test_anchor_href_captured_and_absolute():
    _, urls = _extract()
    assert url_for(urls, "Artificial Intelligence Boom Reshapes Job Market") == \
        "https://news.example.com/tech/ai-boom"


def test_relative_heading_link_resolved_against_page():
    _, urls = _extract()
    assert url_for(urls, "Global Summit Opens In Geneva Today") == \
        "https://ex.com/world/story-1"


def test_heading_wrapped_in_anchor_uses_ancestor():
    _, urls = _extract()
    assert url_for(urls, "National Team Wins Dramatic Championship Final") == \
        "https://ex.com/sports/final-recap"


def test_heading_without_link_has_no_url():
    _, urls = _extract()
    assert url_for(urls, "Local Weather Stays Mild This Weekend Ahead") is None


def test_javascript_href_is_rejected():
    _, urls = _extract()
    assert url_for(urls, "Opinion Writers Debate The New Policy Today") is None


def test_url_backfilled_from_later_anchor_for_same_text():
    # The heading is harvested first (no link); the identical anchor later
    # carries the real article href and must backfill it.
    _, urls = _extract()
    assert url_for(urls, "Markets Rally After Central Bank Decision Today") == \
        "https://ex.com/business/markets-rally"


def test_url_for_normalizes_whitespace_and_case():
    _, urls = _extract()
    assert url_for(urls, "  global   summit opens in geneva today ") == \
        "https://ex.com/world/story-1"
