"""Incremental, database-backed scraping cycle used by the server.

Token-saving rules:
- A candidate text is sent to the LLM at most once ever (the `seen` table).
- If a re-scrape finds no unseen candidates, the LLM is skipped entirely.
- Country pulses are regenerated only for countries that got new headlines.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed

from . import db
from .blocklist import split_blocked
from .llm import process_headlines, country_pulse
from .pipeline import load_sources
from .scraper import fetch_candidates, url_for

SCRAPE_WORKERS = 8
LLM_WORKERS = 6
MAX_NEW_PER_OUTLET = 15


def ingest_candidates(source, candidates, urls=None, max_new=MAX_NEW_PER_OUTLET):
    """Analyze and store never-seen candidates for one outlet.

    This is everything after the fetch: dedupe against `seen`, LLM-analyze the
    fresh ones, store them, and log the scrape. Shared by the local scrape
    cycle (`process_outlet`) and the HTTP ingest endpoint, so an outlet scraped
    remotely from a residential IP enters exactly like a locally-scraped one.

    `urls` is the optional {headline text -> article URL} map from the scrape;
    each stored headline links to its own article, falling back to the outlet
    homepage when no article link was captured.

    Returns the number of new headlines accepted.
    """
    outlet, code = source["outlet"], source["code"]
    urls = urls or {}
    fresh = db.filter_unseen(outlet, candidates)[:max_new]
    if not fresh:
        db.log_scrape(outlet, code, candidates=len(candidates), new_candidates=0)
        return 0

    try:
        headlines = process_headlines(outlet, source["country"], fresh)
    except Exception as e:  # noqa: BLE001
        db.log_scrape(outlet, code, candidates=len(candidates),
                      new_candidates=len(fresh), error=str(e)[:300])
        return 0

    # Mark only after a successful LLM call so failures get retried.
    db.mark_seen(outlet, fresh)
    accepted = 0
    for item in headlines:
        item.update(country=source["country"], code=code, outlet=outlet,
                    url=url_for(urls, item["original"]) or source.get("url"))
        if db.insert_headline(item):
            accepted += 1
    db.log_scrape(outlet, code, candidates=len(candidates),
                  new_candidates=len(fresh), accepted=accepted)
    return accepted


def process_outlet(source, max_new=MAX_NEW_PER_OUTLET):
    """Scrape one outlet, analyze only never-seen candidates, store results.

    Returns the number of new headlines accepted.
    """
    outlet, code = source["outlet"], source["code"]
    try:
        candidates, urls = fetch_candidates(source["url"])
    except Exception as e:  # noqa: BLE001 — per-site failures are logged, not fatal
        db.log_scrape(outlet, code, error=str(e)[:300])
        return 0
    return ingest_candidates(source, candidates, urls, max_new=max_new)


def refresh_pulse(code: str, country: str):
    rows = db.recent_headlines(code, limit=30)
    texts = [r["english"] or r["original"] for r in rows if r.get("english") or r.get("original")]
    if not texts:
        return
    pulse = country_pulse(country, texts)
    db.save_pulse(code, country, pulse["summary"], pulse["themes"],
                  values=pulse["values"], worldview=pulse["worldview"])


def run_cycle(countries=None, on_progress=print):
    """One full pass over all sources. Cheap when nothing is new."""
    sources = load_sources(countries)
    sources, blocked = split_blocked(sources)
    msg = f"cycle: scraping {len(sources)} outlets"
    if blocked:
        msg += (f" (skipping {len(blocked)} IP-blocked, relayed via /api/ingest: "
                f"{', '.join(s['outlet'] for s in blocked)})")
    on_progress(msg)

    new_by_country = {}
    with ThreadPoolExecutor(max_workers=SCRAPE_WORKERS) as pool:
        futures = {pool.submit(process_outlet, s): s for s in sources}
        for future in as_completed(futures):
            source = futures[future]
            try:
                accepted = future.result()
            except Exception as e:  # noqa: BLE001
                on_progress(f"  ✗ {source['outlet']}: {e}")
                continue
            if accepted:
                key = (source["code"], source["country"])
                new_by_country[key] = new_by_country.get(key, 0) + accepted
                on_progress(f"  + {source['outlet']} ({source['code']}): {accepted} new")

    if new_by_country:
        on_progress(f"cycle: refreshing pulse for {len(new_by_country)} countries")
        with ThreadPoolExecutor(max_workers=LLM_WORKERS) as pool:
            jobs = [pool.submit(refresh_pulse, code, country)
                    for code, country in new_by_country]
            for job in jobs:
                try:
                    job.result()
                except Exception as e:  # noqa: BLE001
                    on_progress(f"  ✗ pulse: {e}")

    total = sum(new_by_country.values())
    if total:
        from .events import cluster_unassigned
        cluster_unassigned(on_progress=on_progress)
    on_progress(f"cycle done: {total} new headlines in {len(new_by_country)} countries")
    return total
