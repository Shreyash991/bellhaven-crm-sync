"""Daily pipeline: scrape -> read CRM -> match -> store NEW proposals. Never writes to the CRM.

Usage:
    python pipeline.py              # normal run
    python pipeline.py --dry-run    # print proposals, don't touch state.db
"""
import argparse
import datetime
import json
import os
import sys

import config as C
import db
from crm import CRM, CRMError
from match import build_proposals
from scrape import scrape_all


def run(dry_run=False, verbose=True):
    if not C.TOKEN:
        sys.exit("Set BH_TOKEN first (export BH_TOKEN=bh_...)")
    os.makedirs(C.DATA_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    crm = CRM(read_only=True)  # hard guarantee: the pipeline cannot write
    try:
        crm.me()
    except CRMError as e:
        sys.exit(f"CRM auth check failed: {e}")

    site = scrape_all(verbose=verbose)
    accounts = crm.list_accounts()
    if verbose:
        print(f"[crm] accounts fetched: {len(accounts)}", file=sys.stderr)
    if not site["locations"]:
        sys.exit("Scraper returned 0 locations - aborting so we don't flag every account as an orphan.")

    result = build_proposals(site["locations"], accounts)

    with open(os.path.join(C.DATA_DIR, f"website_{stamp}.json"), "w") as f:
        json.dump(site, f, indent=2)
    with open(os.path.join(C.DATA_DIR, f"crm_{stamp}.json"), "w") as f:
        json.dump(accounts, f, indent=2, default=str)

    summary = {"locations": len(site["locations"]), "site_header_count": site["listed_count"],
               "homepage_claim": site.get("homepage_claim"), "off_directory": site.get("off_directory"),
               "crm_accounts": len(accounts), "verified_ok": len(result["verified"]),
               "proposals_by_type": result["stats"], "canonical_parent": result["canonical_parent"],
               "bellhaven_parents": result["bellhaven_parents"], "field_map": result["field_map"],
               "scrape_warnings": site["warnings"]}

    if dry_run:
        for p in result["proposals"]:
            print(f"- [{p['type']}] {p['title']} :: {p['summary']}")
    else:
        conn = db.connect()
        run_id = db.start_run(conn)
        counts = db.upsert_proposals(conn, run_id, result["proposals"])
        summary["state"] = counts
        db.finish_run(conn, run_id, summary)
        summary["run_id"] = run_id

    with open(os.path.join(C.DATA_DIR, f"report_{stamp}.json"), "w") as f:
        json.dump({**summary, "verified": result["verified"]}, f, indent=2, default=str)
    print(json.dumps(summary, indent=2, default=str))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    run(dry_run=args.dry_run)
