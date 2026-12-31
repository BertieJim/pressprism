#!/usr/bin/env python3
"""Recover a missed scrape window from archived outlet homepages.

The live scraper intentionally marks candidates as seen only after a successful
LLM call. That makes transient failures retryable, but failed candidate text is
not persisted. For an extended outage, the closest faithful reconstruction is
to fetch Wayback Machine captures of the same configured homepages, run the
normal headline-candidate heuristics, and pass those candidates through the
normal LLM analysis stage.

Collection is checkpointed before any LLM work. Re-running is safe: headline
and seen hashes are identical to the live pipeline, and existing headlines are
only backdated when an earlier archive capture proves they were already live.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import gzip
import email.utils
import json
import os
import random
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from lxml import html
from lxml import etree

# Direct execution (``python scripts/backfill_wayback.py``) otherwise puts only
# ``scripts/`` on sys.path, not the project root that owns the headlines package.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from headlines import db
from headlines.llm import process_headlines
from headlines.pipeline import load_sources
from headlines.scraper import MAX_CANDIDATES, _clean, _looks_like_headline

UTC = dt.timezone.utc
CDX_URL = "https://web.archive.org/cdx/search/cdx"
WAYBACK_URL = "https://web.archive.org/web/{timestamp}id_/{original}"
USER_AGENT = "PressPrism-history-recovery/1.0 (+https://pressprism.com)"
DEFAULT_BATCH = 15
DEFAULT_FEED_CANDIDATES_PER_DAY = 120
WAYBACK_MIN_INTERVAL_SEC = float(os.environ.get("WAYBACK_MIN_INTERVAL_SEC", "0.5"))
_fetch_lock = threading.Lock()
_next_fetch = 0.0


def parse_time(value: str, *, end: bool = False) -> dt.datetime:
    """Parse ISO dates/timestamps or Wayback's 14-digit UTC timestamp."""
    value = value.strip()
    if re.fullmatch(r"\d{14}", value):
        return dt.datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        suffix = "T23:59:59+00:00" if end else "T00:00:00+00:00"
        return dt.datetime.fromisoformat(value + suffix)
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def iso_time(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def wayback_time(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%d%H%M%S")


def _decompress(body: bytes, encoding: str = "") -> bytes:
    if body[:2] == b"\x1f\x8b" or "gzip" in encoding.lower():
        return gzip.decompress(body)
    return body


def fetch_bytes(url: str, *, timeout: int = 45, attempts: int = 4,
                max_bytes: int = 12_000_000) -> bytes:
    """Fetch with bounded retries; Wayback commonly rate-limits short bursts."""
    global _next_fetch
    last_error = None
    for attempt in range(attempts):
        try:
            # The archive rejects bursty parallel traffic with connection
            # resets rather than a clean 429. Workers may parse concurrently,
            # but outbound archive requests are globally paced.
            if "web.archive.org" in url:
                with _fetch_lock:
                    now = time.monotonic()
                    if _next_fetch > now:
                        time.sleep(_next_fetch - now)
                    _next_fetch = time.monotonic() + WAYBACK_MIN_INTERVAL_SEC
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(max_bytes)
                return _decompress(body, response.headers.get("Content-Encoding", ""))
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in (429, 500, 502, 503, 504):
                raise
            retry_after = exc.headers.get("Retry-After")
            try:
                delay = float(retry_after)
            except (TypeError, ValueError):
                delay = min(30, 2 ** attempt) + random.random()
        except (TimeoutError, urllib.error.URLError) as exc:
            last_error = exc
            delay = min(30, 2 ** attempt) + random.random()
        if attempt < attempts - 1:
            time.sleep(delay)
    raise RuntimeError(f"fetch failed after {attempts} attempts: {url}: {last_error}")


def _cdx_target(source_url: str) -> str:
    parsed = urllib.parse.urlsplit(source_url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path or "/"
    return host + path


def cdx_snapshots(source_url: str, start: dt.datetime,
                  end: dt.datetime) -> list[dict]:
    params = [
        ("url", _cdx_target(source_url)),
        ("from", wayback_time(start)),
        ("to", wayback_time(end)),
        ("output", "json"),
        ("fl", "timestamp,original,statuscode,digest"),
        ("filter", "statuscode:200"),
        ("filter", "mimetype:text/html"),
        ("collapse", "digest"),
    ]
    body = fetch_bytes(CDX_URL + "?" + urllib.parse.urlencode(params))
    rows = json.loads(body.decode("utf-8", "replace"))
    if not rows:
        return []
    header = rows[0]
    return [dict(zip(header, row)) for row in rows[1:]]


def _publication_time(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        return parse_time(value)
    except (TypeError, ValueError):
        try:
            parsed = email.utils.parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
        except (TypeError, ValueError):
            return None


def parse_feed_candidates(body: bytes, start: dt.datetime,
                          end: dt.datetime) -> list[dict]:
    """Extract strictly dated titles from RSS, Atom, or news sitemap XML."""
    try:
        root = etree.fromstring(body, parser=etree.XMLParser(recover=True))
    except (etree.XMLSyntaxError, ValueError):
        return []
    entries = root.xpath(
        "//*[local-name()='url' or local-name()='item' or local-name()='entry']"
    )
    found = []
    for entry in entries:
        def texts(name):
            return [str(value).strip() for value in entry.xpath(
                f".//*[local-name()='{name}']/text()"
            ) if str(value).strip()]

        titles = texts("title")
        dates = (texts("publication_date") or texts("pubDate")
                 or texts("published") or texts("updated"))
        locations = texts("loc") or texts("link")
        if not locations:
            locations = [str(value).strip() for value in entry.xpath(
                ".//*[local-name()='link']/@href"
            ) if str(value).strip()]
        published = _publication_time(dates[0] if dates else None)
        if not titles or not published or not (start <= published <= end):
            continue
        title = _clean(titles[0])
        if _looks_like_headline(title):
            found.append({
                "text": title,
                "url": locations[0] if locations else None,
                "observed_at": iso_time(published),
            })
    return found


def collect_live_feeds(source: dict, start: dt.datetime,
                       end: dt.datetime) -> tuple[list[dict], list[str]]:
    """Fallback for outlets unavailable in Wayback: RSS/news-sitemap history."""
    parsed = urllib.parse.urlsplit(source["url"])
    origin = f"{parsed.scheme}://{parsed.netloc}"
    candidates = []
    errors = []
    urls = [
        origin + "/sitemap.xml",
        origin + "/sitemap_index.xml",
        origin + "/news-sitemap.xml",
        origin + "/post-sitemap.xml",
        origin + "/feed",
        origin + "/rss",
        origin + "/rss.xml",
        origin + "/feed.xml",
    ]
    try:
        robots = fetch_bytes(origin + "/robots.txt", timeout=12, attempts=1,
                             max_bytes=500_000)
        urls[:0] = [match.decode("utf-8", "replace") for match in re.findall(
            rb"(?im)^\s*sitemap:\s*(\S+)", robots
        )]
    except Exception:
        pass

    queue = list(dict.fromkeys(urls))
    visited = set()
    while queue and len(visited) < 20:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        try:
            body = fetch_bytes(url, timeout=15, attempts=1, max_bytes=6_000_000)
        except Exception as exc:
            if len(errors) < 3:
                errors.append(f"feed {url}: {str(exc)[:180]}")
            continue
        candidates.extend(parse_feed_candidates(body, start, end))
        try:
            root = etree.fromstring(body, parser=etree.XMLParser(recover=True))
        except (etree.XMLSyntaxError, ValueError):
            continue
        if etree.QName(root).localname != "sitemapindex":
            continue
        children = []
        for sitemap in root.xpath("//*[local-name()='sitemap']"):
            locations = sitemap.xpath(".//*[local-name()='loc']/text()")
            lastmods = sitemap.xpath(".//*[local-name()='lastmod']/text()")
            if not locations:
                continue
            location = str(locations[0]).strip()
            modified = _publication_time(str(lastmods[0])) if lastmods else None
            relevant = modified and (
                start - dt.timedelta(days=2) <= modified <= end + dt.timedelta(days=2)
            )
            named = re.search(
                r"(news|latest|2026[/_-]?(?:07|08)|20260[78])", location, re.I
            )
            if relevant or named:
                children.append(location)
        queue.extend(children[:12])

    unique = {}
    for item in candidates:
        key = item["text"].lower()
        if key not in unique or item["observed_at"] < unique[key]["observed_at"]:
            unique[key] = item
    return sorted(unique.values(), key=lambda item: item["observed_at"]), errors


def select_snapshots(rows: list[dict], per_day: int) -> list[dict]:
    """Keep at most one capture per evenly-sized UTC time bucket."""
    bucket_seconds = max(1, 86_400 // max(1, per_day))
    selected = {}
    for row in sorted(rows, key=lambda item: item["timestamp"]):
        observed = parse_time(row["timestamp"])
        bucket = int(observed.timestamp()) // bucket_seconds
        selected.setdefault(bucket, row)
    return list(selected.values())


def _article_url(element, page_url: str) -> str | None:
    if element.tag == "a":
        href = element.get("href")
    else:
        links = element.xpath(".//a[@href][1] | ancestor::a[@href][1]")
        href = links[0].get("href") if links else None
    if not href or re.match(r"^(#|javascript:|mailto:|tel:|data:)", href, re.I):
        return None
    return urllib.parse.urljoin(page_url, href.strip())


def extract_snapshot_candidates(body: bytes, page_url: str) -> tuple[list[str], dict]:
    """Mirror scraper.extract_candidates using lxml for archived HTML bytes."""
    document = html.fromstring(body.decode("utf-8", "replace"), base_url=page_url)
    candidates = []
    urls = {}
    seen = set()

    def add(element):
        text = _clean(" ".join(element.itertext()))
        if not _looks_like_headline(text):
            return
        key = text.lower()
        if key not in seen:
            seen.add(key)
            candidates.append(text)
        href = _article_url(element, page_url)
        if href and key not in urls:
            urls[key] = href

    for element in document.xpath("//h1 | //h2 | //h3"):
        add(element)
    for element in document.xpath("//a"):
        if len(candidates) >= MAX_CANDIDATES * 2:
            break
        add(element)
    top = candidates[:MAX_CANDIDATES]
    kept = {text.lower() for text in top}
    return top, {key: value for key, value in urls.items() if key in kept}


def collect_source(source: dict, start: dt.datetime, end: dt.datetime,
                   per_day: int) -> dict:
    errors = []
    try:
        rows = cdx_snapshots(source["url"], start, end)
    except Exception as exc:
        rows = []
        errors.append(f"archive index: {str(exc)[:240]}")
    selected = select_snapshots(rows, per_day)
    by_text = {}
    for row in selected:
        timestamp = row["timestamp"]
        original = row["original"]
        archive_url = WAYBACK_URL.format(timestamp=timestamp, original=original)
        try:
            body = fetch_bytes(archive_url)
            candidates, urls = extract_snapshot_candidates(body, original)
        except Exception as exc:  # keep the rest of an outlet's captures usable
            errors.append(f"{timestamp}: {str(exc)[:240]}")
            continue
        observed_at = iso_time(parse_time(timestamp))
        for text in candidates:
            key = _clean(text).lower()
            candidate = by_text.get(key)
            if candidate is None or observed_at < candidate["observed_at"]:
                by_text[key] = {
                    "text": text,
                    "url": urls.get(key) or source["url"],
                    "observed_at": observed_at,
                }
    fallback = None
    if not by_text:
        feed_candidates, feed_errors = collect_live_feeds(source, start, end)
        fallback = "feeds"
        errors.extend(feed_errors)
        for item in feed_candidates:
            by_text[item["text"].lower()] = item
    return {
        "source": source,
        "captures_found": len(rows),
        "captures_used": len(selected),
        "candidates": sorted(by_text.values(), key=lambda item: item["observed_at"]),
        "errors": errors,
        "fallback": fallback,
    }


def save_checkpoint(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    os.replace(temporary, path)


def source_key(source: dict) -> str:
    """Stable checkpoint key; outlet names alone are not globally unique."""
    return f"{source['code']}\x1f{source['outlet']}"


def collect(sources: list[dict], start: dt.datetime, end: dt.datetime,
            per_day: int, workers: int, checkpoint: Path,
            retry_errors: bool = False) -> dict:
    if checkpoint.exists():
        payload = json.loads(checkpoint.read_text())
    else:
        payload = {
            "start": iso_time(start),
            "end": iso_time(end),
            "outlets": {},
        }
    # Migrate early incident checkpoints that used only outlet name as the key.
    # Several configured countries have an outlet called "La Prensa"; keeping
    # the country code prevents one source from overwriting another.
    done = {
        source_key(record["source"]): record
        for record in payload["outlets"].values()
    }
    payload["outlets"] = done
    pending = [
        source for source in sources
        if source_key(source) not in done
        # A partial archive capture is already useful and expensive to
        # recollect. The recovery pass targets only outlets with zero usable
        # titles (including index errors); those receive the live-feed fallback.
        or (retry_errors and not done[source_key(source)].get("candidates"))
    ]
    print(f"collect: {len(sources) - len(pending)} cached, {len(pending)} pending",
          flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {
            pool.submit(collect_source, source, start, end, per_day): source
            for source in pending
        }
        for number, future in enumerate(concurrent.futures.as_completed(jobs), 1):
            source = jobs[future]
            try:
                result = future.result()
            except Exception as exc:
                result = {
                    "source": source,
                    "captures_found": 0,
                    "captures_used": 0,
                    "candidates": [],
                    "errors": [str(exc)[:500]],
                }
            done[source_key(source)] = result
            save_checkpoint(checkpoint, payload)
            print(
                f"  [{number}/{len(pending)}] {source['outlet']} ({source['code']}): "
                f"{result['captures_used']} captures, "
                f"{len(result['candidates'])} candidates, "
                f"{len(result['errors'])} errors",
                flush=True,
            )
    return payload


def _candidate_metadata(candidates: list[dict]) -> dict:
    return {_clean(item["text"]).lower(): item for item in candidates}


def limit_candidates_per_day(candidates: list[dict], limit: int) -> list[dict]:
    """Evenly sample very large news sitemaps to approximate homepage flow."""
    if limit <= 0:
        return candidates
    by_day = {}
    for item in sorted(candidates, key=lambda value: value["observed_at"]):
        by_day.setdefault(item["observed_at"][:10], []).append(item)
    selected = []
    for day_items in by_day.values():
        if len(day_items) <= limit:
            selected.extend(day_items)
            continue
        # Preserve the whole day's time span instead of taking only its first
        # stories, which would bias the recovered archive toward mornings.
        step = len(day_items) / limit
        selected.extend(day_items[min(int(index * step), len(day_items) - 1)]
                        for index in range(limit))
    return sorted(selected, key=lambda value: value["observed_at"])


def _backdate_existing(conn: sqlite3.Connection, source: dict,
                       candidates: list[dict]) -> tuple[list[dict], int]:
    unseen = []
    backdated = 0
    for item in candidates:
        digest = db.candidate_hash(source["outlet"], item["text"])
        row = conn.execute(
            "SELECT id, first_seen FROM headlines WHERE hash = ?", (digest,)
        ).fetchone()
        if row:
            if item["observed_at"] < row["first_seen"]:
                conn.execute(
                    "UPDATE headlines SET first_seen = ?, "
                    "source_url = COALESCE(source_url, ?) WHERE id = ?",
                    (item["observed_at"], item.get("url"), row["id"]),
                )
                backdated += 1
            continue
        if not conn.execute("SELECT 1 FROM seen WHERE hash = ?", (digest,)).fetchone():
            unseen.append(item)
    conn.commit()
    return unseen, backdated


def _store_batch(conn: sqlite3.Connection, source: dict, batch: list[dict],
                 analyzed: list[dict]) -> int:
    metadata = _candidate_metadata(batch)
    fallback = min(batch, key=lambda item: item["observed_at"])
    accepted = 0
    for item in analyzed:
        meta = metadata.get(_clean(item.get("original", "")).lower(), fallback)
        digest = db.candidate_hash(source["outlet"], item["original"])
        fields = (
            digest, source["code"], source["country"], source["outlet"],
            meta.get("url") or source["url"], item["original"],
            item.get("language"), item.get("english"), item.get("category"),
            item.get("tone"), item.get("scope"), item.get("frame"),
            json.dumps(item.get("countries_mentioned", [])),
            json.dumps(item.get("entities", []), ensure_ascii=False),
            item.get("llm"), meta["observed_at"], meta["observed_at"],
        )
        before = conn.total_changes
        conn.execute(
            """INSERT OR IGNORE INTO headlines
               (hash, code, country, outlet, source_url, original, language,
                english, category, tone, scope, frame, countries_mentioned,
                entities, llm, first_seen, last_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            fields,
        )
        accepted += conn.total_changes > before
    # Match the live pipeline: candidates are marked seen only after the LLM
    # call succeeded, including candidates it classified as boilerplate.
    conn.executemany(
        "INSERT OR IGNORE INTO seen (hash, first_seen) VALUES (?, ?)",
        [
            (db.candidate_hash(source["outlet"], item["text"]), item["observed_at"])
            for item in batch
        ],
    )
    conn.commit()
    return accepted


def ingest(payload: dict, batch_size: int = DEFAULT_BATCH,
           workers: int = 4,
           feed_candidates_per_day: int = DEFAULT_FEED_CANDIDATES_PER_DAY) -> dict:
    conn = db.connect()
    totals = {"candidates": 0, "unseen": 0, "backdated": 0,
              "inserted": 0, "failed_batches": 0}
    outlets = list(payload["outlets"].values())
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for number, record in enumerate(outlets, 1):
            source = record["source"]
            candidates = record["candidates"]
            if record.get("fallback") == "feeds":
                candidates = limit_candidates_per_day(
                    candidates, feed_candidates_per_day)
            if not candidates:
                continue
            unseen, backdated = _backdate_existing(conn, source, candidates)
            inserted = 0
            failures = 0
            jobs = {}
            for offset in range(0, len(unseen), batch_size):
                batch = unseen[offset:offset + batch_size]
                future = pool.submit(
                    process_headlines, source["outlet"], source["country"],
                    [item["text"] for item in batch],
                )
                jobs[future] = batch
            # SQLite writes remain on this main thread; only remote LLM calls
            # run concurrently, so the thread-local DB connection is safe.
            for future in concurrent.futures.as_completed(jobs):
                batch = jobs[future]
                try:
                    inserted += _store_batch(conn, source, batch, future.result())
                except Exception as exc:
                    failures += 1
                    print(f"    batch failed: {str(exc)[:300]}", flush=True)
            totals["candidates"] += len(candidates)
            totals["unseen"] += len(unseen)
            totals["backdated"] += backdated
            totals["inserted"] += inserted
            totals["failed_batches"] += failures
            print(
                f"  [{number}/{len(outlets)}] {source['outlet']} "
                f"({source['code']}): {len(unseen)} analyzed, "
                f"{inserted} inserted, {backdated} backdated, "
                f"{failures} failed batches",
                flush=True,
            )
    return totals


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", required=True,
                        help="UTC ISO date/timestamp at which the gap began")
    parser.add_argument("--end", default=iso_time(dt.datetime.now(UTC)),
                        help="UTC ISO date/timestamp at which recovery resumed")
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--snapshots-per-day", type=int, default=4)
    parser.add_argument("--collect-workers", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH)
    parser.add_argument("--ingest-workers", type=int, default=4)
    parser.add_argument("--feed-candidates-per-day", type=int,
                        default=DEFAULT_FEED_CANDIDATES_PER_DAY)
    parser.add_argument("--collect-only", action="store_true")
    parser.add_argument("--ingest-only", action="store_true")
    parser.add_argument("--retry-errors", action="store_true",
                        help="recollect checkpointed outlets that had fetch errors")
    parser.add_argument("--skip-events", action="store_true")
    parser.add_argument("--limit-sources", type=int)
    parser.add_argument("-c", "--country", action="append")
    args = parser.parse_args()

    start = parse_time(args.start)
    end = parse_time(args.end, end=True)
    if end <= start:
        parser.error("--end must be later than --start")
    sources = load_sources(args.country)
    if args.limit_sources:
        sources = sources[:args.limit_sources]

    if args.ingest_only:
        payload = json.loads(args.checkpoint.read_text())
    else:
        payload = collect(sources, start, end, args.snapshots_per_day,
                          args.collect_workers, args.checkpoint,
                          retry_errors=args.retry_errors)

    candidates = sum(len(record["candidates"])
                     for record in payload["outlets"].values())
    covered = sum(bool(record["candidates"])
                  for record in payload["outlets"].values())
    print(f"collection summary: {candidates} candidates from "
          f"{covered}/{len(payload['outlets'])} outlets", flush=True)
    if args.collect_only:
        return

    totals = ingest(payload, args.batch_size, args.ingest_workers,
                    args.feed_candidates_per_day)
    print("ingest summary:", json.dumps(totals, sort_keys=True), flush=True)
    if totals["inserted"] and not args.skip_events:
        from headlines.events import cluster_unassigned
        cluster_unassigned(on_progress=lambda message: print(message, flush=True))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
