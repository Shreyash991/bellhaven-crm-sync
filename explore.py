"""Step 1 helper: look at the CRM before trusting any matching logic.

    python explore.py           # field names, fill rates, parents, Bellhaven candidates, a sample record
    python explore.py --dump    # also writes data/crm_export.json + data/crm_export.csv (before/after evidence)
"""
import argparse
import csv
import json
import os
from collections import Counter

import config as C
from crm import CRM, account_id
from match import FieldMap, find_bellhaven_parents


def main(dump=False, tag=""):
    crm = CRM(read_only=True)
    print("== /me ==")
    print(json.dumps(crm.me(), indent=2))
    accounts = crm.list_accounts()
    print(f"\n== {len(accounts)} accounts ==")

    keys = Counter()
    for a in accounts:
        for k, v in a.items():
            if v not in (None, "", [], {}):
                keys[k] += 1
    print("\n== fields (non-empty count) ==")
    all_keys = sorted({k for a in accounts for k in a})
    for k in all_keys:
        ex = next((a[k] for a in accounts if a.get(k) not in (None, "", [], {})), None)
        print(f"  {k:28s} {keys[k]:4d}  e.g. {str(ex)[:60]!r}")

    fm = FieldMap(accounts)
    print("\n== detected field map (fix via config.FIELD_OVERRIDES if wrong) ==")
    print(json.dumps(fm.describe(), indent=2))

    print("\n== status values ==", dict(Counter(fm.get(a, "status") for a in accounts)))

    by_id = {account_id(a): a for a in accounts}
    parents = Counter(str(fm.get(a, "parent_id")) for a in accounts if fm.get(a, "parent_id"))
    print("\n== parent accounts by # children ==")
    for pid, n in parents.most_common(20):
        print(f"  {n:3d}  {pid}  {fm.get(by_id.get(pid, {}), 'name')}")

    canonical, bh, children = find_bellhaven_parents(accounts, fm)
    print("\n== Bellhaven parent candidates ==")
    for p in bh:
        mark = "  <== canonical" if p is canonical else ""
        print(f"  {account_id(p)}  {fm.get(p, 'name')!r}  children={children[account_id(p)]} "
              f"status={fm.get(p, 'status')}{mark}")

    print("\n== accounts with 'bellhaven' in the name ==")
    for a in accounts:
        if "bellhaven" in (fm.get(a, "name") or "").lower():
            print(f"  {account_id(a)}  {fm.get(a, 'name')!r}  parent={fm.get(by_id.get(str(fm.get(a, 'parent_id'))) or {}, 'name')!r} "
                  f"status={fm.get(a, 'status')}")

    print("\n== sample record ==")
    print(json.dumps(accounts[0], indent=2, default=str))

    if dump:
        os.makedirs(C.DATA_DIR, exist_ok=True)
        base = os.path.join(C.DATA_DIR, f"crm_export{tag}")
        with open(base + ".json", "w") as f:
            json.dump(accounts, f, indent=2, default=str)
        with open(base + ".csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=all_keys)
            w.writeheader()
            for a in accounts:
                w.writerow({k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in a.items()})
        print(f"\nWrote {base}.json and {base}.csv")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--tag", default="", help="suffix for the export file, e.g. _before or _after")
    args = ap.parse_args()
    main(dump=args.dump, tag=args.tag)
