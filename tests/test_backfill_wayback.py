import datetime as dt
import sqlite3

from scripts import backfill_wayback as backfill


def test_select_snapshots_uses_time_buckets():
    rows = [
        {"timestamp": "20260731000500"},
        {"timestamp": "20260731010000"},
        {"timestamp": "20260731070000"},
    ]

    selected = backfill.select_snapshots(rows, per_day=4)

    assert [row["timestamp"] for row in selected] == [
        "20260731000500", "20260731070000"
    ]


def test_extract_snapshot_candidates_keeps_article_url():
    body = b"""
        <html><body>
          <a href="/story"><h2>A sufficiently long archived headline today</h2></a>
          <a href="/sports">Sports</a>
        </body></html>
    """

    candidates, urls = backfill.extract_snapshot_candidates(
        body, "https://example.com/"
    )

    assert candidates == ["A sufficiently long archived headline today"]
    assert urls[candidates[0].lower()] == "https://example.com/story"


def test_parse_date_end_is_end_of_utc_day():
    parsed = backfill.parse_time("2026-08-03", end=True)

    assert parsed == dt.datetime(2026, 8, 3, 23, 59, 59, tzinfo=dt.timezone.utc)


def test_parse_rss_candidates_filters_to_recovery_window():
    body = b"""<rss><channel>
      <item><title>A sufficiently long historical headline</title>
        <link>https://example.com/in-window</link>
        <pubDate>Fri, 31 Jul 2026 12:00:00 GMT</pubDate></item>
      <item><title>A sufficiently long but much older headline</title>
        <link>https://example.com/old</link>
        <pubDate>Wed, 01 Jul 2026 12:00:00 GMT</pubDate></item>
    </channel></rss>"""

    items = backfill.parse_feed_candidates(
        body,
        dt.datetime(2026, 7, 30, tzinfo=dt.timezone.utc),
        dt.datetime(2026, 8, 3, tzinfo=dt.timezone.utc),
    )

    assert [item["text"] for item in items] == [
        "A sufficiently long historical headline"
    ]
    assert items[0]["url"] == "https://example.com/in-window"


def test_ingest_preserves_historical_timestamp(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
      CREATE TABLE headlines (
        id INTEGER PRIMARY KEY, hash TEXT UNIQUE, code TEXT, country TEXT,
        outlet TEXT, source_url TEXT, original TEXT, language TEXT, english TEXT,
        category TEXT, tone TEXT, scope TEXT, frame TEXT,
        countries_mentioned TEXT, entities TEXT, llm TEXT,
        first_seen TEXT, last_seen TEXT
      );
      CREATE TABLE seen (hash TEXT PRIMARY KEY, first_seen TEXT);
    """)
    monkeypatch.setattr(backfill.db, "connect", lambda: conn)
    monkeypatch.setattr(
        backfill,
        "process_headlines",
        lambda outlet, country, texts: [{
            "original": texts[0], "english": texts[0], "llm": "test"
        }],
    )
    payload = {"outlets": {"Example News": {
        "source": {
            "outlet": "Example News", "country": "Exampleland",
            "code": "EX", "url": "https://example.com",
        },
        "candidates": [{
            "text": "A sufficiently long historical headline",
            "url": "https://example.com/story",
            "observed_at": "2026-07-31T12:00:00Z",
        }],
    }}}

    totals = backfill.ingest(payload, workers=2)

    row = conn.execute(
        "SELECT first_seen, last_seen, source_url FROM headlines"
    ).fetchone()
    assert totals["inserted"] == 1
    assert row["first_seen"] == "2026-07-31T12:00:00Z"
    assert row["last_seen"] == "2026-07-31T12:00:00Z"
    assert row["source_url"] == "https://example.com/story"


def test_source_key_distinguishes_same_named_outlets():
    assert backfill.source_key({"code": "HN", "outlet": "La Prensa"}) != \
        backfill.source_key({"code": "NI", "outlet": "La Prensa"})


def test_feed_candidate_limit_samples_across_day():
    items = [{
        "text": f"Headline {index}",
        "observed_at": f"2026-07-31T{index:02d}:00:00Z",
    } for index in range(10)]

    selected = backfill.limit_candidates_per_day(items, 3)

    assert [item["text"] for item in selected] == [
        "Headline 0", "Headline 3", "Headline 6"
    ]
