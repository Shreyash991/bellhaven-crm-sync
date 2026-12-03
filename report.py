"""Summarise decisions in state.db for the writeup.

    python report.py
"""
import json
from collections import Counter

import db

TYPES = [
    ("update", "Field updates (renames, address fixes)"),
    ("reparent", "Re-parented directly (SOP: no revenue or no AR)"),
    ("chow", "CHOW: new account created, old account preserved"),
    ("chow_link", "CHOW links on duplicate billing accounts"),
    ("duplicate", "Duplicates marked Inactive"),
    ("parent_duplicate", "Duplicate parent records marked Inactive"),
    ("create", "New accounts created"),
    ("orphan", "Flagged Needs Review (under Bellhaven, not on website)"),
]


def main():
    conn = db.connect()
    runs = conn.execute("SELECT id, started_at, stats FROM runs WHERE stats IS NOT NULL ORDER BY id").fetchall()
    if not runs:
        print("No pipeline runs yet. Run python pipeline.py first.")
        return
    first, last = json.loads(runs[0]["stats"]), json.loads(runs[-1]["stats"])
    rows = conn.execute("SELECT * FROM proposals ORDER BY id").fetchall()
    by = Counter((r["type"], r["status"]) for r in rows)

    print(f"Pipeline runs: {len(runs)} (first {runs[0]['started_at']}, last {runs[-1]['started_at']})\n")
    print("| | Count |")
    print("|---|---|")
    hdr = first.get("site_header_count")
    claim = first.get("homepage_claim")
    print(f"| Locations scraped (directory header said {hdr}, homepage said {claim}) | {first.get('locations')} |")
    print(f"| CRM accounts read | {first.get('crm_accounts')} |")
    print(f"| Matched and already correct on first run | {first.get('verified_ok')} |")
    for t, label in TYPES:
        a, rj = by[(t, "approved")], by[(t, "rejected")]
        if a or rj:
            print(f"| {label} | {a} approved" + (f" / {rj} rejected" if rj else "") + " |")
    print(f"| Matched and correct after review (last run) | {last.get('verified_ok')} |")
    print(f"| Last run: new proposals | **{(last.get('state') or {}).get('new')}** |")

    rejected = [r for r in rows if r["status"] == "rejected"]
    print("\nRejected proposals:")
    for r in rejected:
        print(f"  #{r['id']} [{r['type']}] {r['title']} - reason: {r['decision_note'] or '(none given)'}")
    if not rejected:
        print("  (none)")

    created = []
    for r in rows:
        if r["status"] == "approved" and r["api_log"]:
            new_id = (json.loads(r["api_log"]).get("vars") or {}).get("new_id")
            if new_id:
                created.append(f"  #{r['id']} [{r['type']}] {r['title']} -> new account {new_id}")
    print("\nAccounts created:")
    print("\n".join(created) if created else "  (none)")

    open_ = [r for r in rows if r["status"] in ("pending", "failed")]
    print(f"\nStill pending/failed: {len(open_)}" + (" (good)" if not open_ else ""))
    for r in open_:
        print(f"  #{r['id']} [{r['type']}] {r['status']}: {r['title']}")


if __name__ == "__main__":
    main()
