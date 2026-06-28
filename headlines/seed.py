"""Seed the database from a JSON output file produced by the file-based
pipeline, backfill the aspect fields (tone/scope/frame/countries) the old
format lacks, and generate country pulses.

Re-uses already-paid-for LLM analysis: only the missing aspect fields and
pulses cost tokens, in batched calls.
"""

import json
from concurrent.futures import ThreadPoolExecutor

from . import db
from .incremental import refresh_pulse
from .llm import enrich_headlines

ENRICH_BATCH = 25
WORKERS = 6


def _update_aspects(conn, hash_, aspects):
    with db._lock:
        conn.execute(
            """UPDATE headlines SET category = COALESCE(?, category), tone = ?,
               scope = ?, frame = ?, countries_mentioned = ? WHERE hash = ?""",
            (aspects.get("category"), aspects.get("tone"), aspects.get("scope"),
             aspects.get("frame"),
             json.dumps(aspects.get("countries_mentioned", [])), hash_),
        )
        conn.commit()


def seed(json_file):
    data = json.loads(json_file.read_text())
    headlines = data["headlines"]
    print(f"Importing {len(headlines)} headlines into {db.DB_FILE} ...")

    inserted = 0
    for item in headlines:
        db.mark_seen(item["outlet"], [item["original"]])
        if db.insert_headline(item):
            inserted += 1
    print(f"  {inserted} inserted")

    conn = db.connect()
    todo = conn.execute(
        "SELECT hash, country, english, original FROM headlines WHERE tone IS NULL"
    ).fetchall()
    if todo:
        print(f"Enriching {len(todo)} headlines with aspects "
              f"({-(-len(todo) // ENRICH_BATCH)} LLM calls)...")
        batches = [todo[i:i + ENRICH_BATCH] for i in range(0, len(todo), ENRICH_BATCH)]

        def enrich_batch(batch):
            items = [{"country": r["country"], "english": r["english"] or r["original"]}
                     for r in batch]
            results = enrich_headlines(items)
            done = 0
            for row, aspects in zip(batch, results):
                if aspects:
                    _update_aspects(db.connect(), row["hash"], aspects)
                    done += 1
            return done

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for i, n in enumerate(pool.map(enrich_batch, batches)):
                print(f"  batch {i + 1}/{len(batches)}: {n} enriched")

    countries = conn.execute(
        "SELECT DISTINCT code, country FROM headlines"
    ).fetchall()
    print(f"Generating pulses for {len(countries)} countries...")
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        jobs = {pool.submit(refresh_pulse, r["code"], r["country"]): r["code"]
                for r in countries}
        for job, code in jobs.items():
            try:
                job.result()
            except Exception as e:  # noqa: BLE001
                print(f"  ✗ pulse {code}: {e}")
    print("Seed complete.")
