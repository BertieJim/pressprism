import argparse
from pathlib import Path

from .config import OUTPUT_DIR


def main():
    parser = argparse.ArgumentParser(
        prog="headlines",
        description="Scrape mainstream-media headlines worldwide, identify "
                    "entities, and translate to English.",
    )
    sub = parser.add_subparsers(dest="command")

    p_scrape = sub.add_parser("scrape", help="One-off run, results to a JSON file (legacy).")
    p_scrape.add_argument("-c", "--country", action="append",
                          help="Country name or ISO code (repeatable).")
    p_scrape.add_argument("-o", "--outlet", action="append",
                          help="Outlet name (repeatable).")
    p_scrape.add_argument("-n", "--limit", type=int,
                          help="Only process the first N outlets (for testing).")
    p_scrape.add_argument("--max-headlines", type=int, default=15,
                          help="Max candidates per outlet sent to the LLM (default 15).")
    p_scrape.add_argument("--merge-into", type=Path,
                          help="Merge results into an existing output JSON.")

    p_cycle = sub.add_parser("cycle", help="One incremental cycle into the database.")
    p_cycle.add_argument("-c", "--country", action="append")

    p_seed = sub.add_parser("seed", help="Import a JSON output file into the database, "
                                         "enrich aspects, and build country pulses.")
    p_seed.add_argument("file", type=Path, nargs="?",
                        help="JSON file (default: newest in output/).")

    sub.add_parser("serve", help="Run the web server + background scraper (port 8400).")
    sub.add_parser("events", help="Cluster all unassigned headlines into events.")

    sub.add_parser("scrape-blocked",
                   help="Residential-IP relay: scrape the IP-blocked outlets and "
                        "POST raw candidates to the server's /api/ingest (no LLM/DB "
                        "locally). Config: INGEST_URL, INGEST_TOKEN/ingest.token.")
    sub.add_parser("blocked-report",
                   help="Show server outlets at ~100%% error not yet in the "
                        "blocklist (candidates to add to blocked_outlets.json).")

    p_sub = sub.add_parser("sub", help="Grant/revoke a subscription for an email "
                                       "by hand (normally the Stripe webhook in "
                                       "billing.py drives this).")
    p_sub.add_argument("email")
    p_sub.add_argument("--revoke", action="store_true", help="Revoke instead of grant.")

    args = parser.parse_args()
    if args.command == "cycle":
        from .incremental import run_cycle
        run_cycle(countries=args.country)
    elif args.command == "seed":
        from .seed import seed
        file = args.file or max(OUTPUT_DIR.glob("headlines_*.json"))
        seed(file)
    elif args.command == "events":
        from .events import cluster_unassigned, backfill_centroids, consolidate
        backfill_centroids()
        cluster_unassigned()
        consolidate()
    elif args.command == "serve":
        from .server import main as serve
        serve()
    elif args.command == "sub":
        from . import db
        user = db.get_or_create_user(args.email)
        db.set_subscription(user["id"], is_subscribed=not args.revoke,
                            status=None if args.revoke else "manual")
        state = "revoked" if args.revoke else "granted"
        print(f"subscription {state} for {user['email']} (id {user['id']})")
    elif args.command == "scrape":
        from .pipeline import run
        run(countries=args.country, outlets=args.outlet, limit=args.limit,
            max_headlines=args.max_headlines, merge_into=args.merge_into)
    elif args.command == "scrape-blocked":
        from .relay import scrape_blocked_and_post
        scrape_blocked_and_post()
    elif args.command == "blocked-report":
        from .relay import report_block_candidates
        report_block_candidates()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
