"""Orchestrate: load sources -> scrape candidates -> LLM analysis -> save."""

import json
import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

from .config import SOURCES_FILE, OUTPUT_DIR
from .scraper import fetch_candidates, url_for
from .llm import process_headlines

SCRAPE_WORKERS = 8
LLM_WORKERS = 6


def load_sources(countries=None, outlets=None):
    sources = json.loads(SOURCES_FILE.read_text())
    if countries:
        wanted = {c.strip().upper() for c in countries}
        sources = [
            s for s in sources
            if s["code"].upper() in wanted or s["country"].upper() in wanted
        ]
    if outlets:
        wanted = {o.strip().upper() for o in outlets}
        sources = [s for s in sources if s["outlet"].upper() in wanted]
    return sources


def _scrape_one(source):
    try:
        candidates, urls = fetch_candidates(source["url"])
        return source, candidates, urls, None
    except Exception as e:  # noqa: BLE001 — record per-site failures, keep going
        return source, [], {}, str(e)


def run(countries=None, outlets=None, limit=None, max_headlines=15, merge_into=None):
    sources = load_sources(countries, outlets)
    if limit:
        sources = sources[:limit]
    if not sources:
        print("No matching sources.")
        return None

    print(f"Scraping {len(sources)} outlets...")
    scraped, errors = [], []
    with ThreadPoolExecutor(max_workers=SCRAPE_WORKERS) as pool:
        futures = [pool.submit(_scrape_one, s) for s in sources]
        for future in as_completed(futures):
            source, candidates, urls, error = future.result()
            tag = f"{source['outlet']} ({source['code']})"
            if error:
                errors.append({"outlet": source["outlet"], "url": source["url"], "error": error})
                print(f"  ✗ {tag}: {error}")
            else:
                scraped.append((source, candidates[:max_headlines], urls))
                print(f"  ✓ {tag}: {len(candidates)} candidates")

    print(f"\nAnalyzing with LLM ({len(scraped)} outlets)...")

    def _analyze_one(source, candidates, urls):
        headlines = process_headlines(source["outlet"], source["country"], candidates)
        for h in headlines:
            h.update(country=source["country"], code=source["code"],
                     outlet=source["outlet"],
                     url=url_for(urls, h["original"]) or source["url"])
        return headlines

    results = []
    with ThreadPoolExecutor(max_workers=LLM_WORKERS) as pool:
        futures = {
            pool.submit(_analyze_one, source, candidates, urls): source
            for source, candidates, urls in scraped if candidates
        }
        for future in as_completed(futures):
            source = futures[future]
            tag = f"{source['outlet']} ({source['code']})"
            try:
                headlines = future.result()
                results.extend(headlines)
                print(f"  ✓ {tag}: {len(headlines)} headlines")
            except Exception as e:  # noqa: BLE001
                errors.append({"outlet": source["outlet"], "url": source["url"], "error": str(e)})
                print(f"  ✗ {tag}: {e}")

    OUTPUT_DIR.mkdir(exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    if merge_into:
        # Fold this run into an existing output file: its results replace any
        # previous entries (and errors) for the outlets processed this run.
        out_file = merge_into
        previous = json.loads(out_file.read_text())
        processed = {s["outlet"] for s in sources}
        results += [h for h in previous["headlines"] if h["outlet"] not in processed]
        errors += [e for e in previous.get("errors", []) if e["outlet"] not in processed]
    else:
        out_file = OUTPUT_DIR / f"headlines_{stamp}.json"
    results.sort(key=lambda h: (h.get("code", ""), h.get("outlet", "")))
    out_file.write_text(json.dumps(
        {"generated": stamp, "headlines": results, "errors": errors},
        ensure_ascii=False, indent=2,
    ))
    print(f"\n{len(results)} headlines from {len(scraped)} outlets -> {out_file}")
    if errors:
        print(f"{len(errors)} outlets failed (recorded in output file).")
    return out_file
