# bellhaven-crm-sync

Keeps the CRM in line with the Bellhaven website. A daily job scrapes the communities, matches them to CRM accounts and queues proposed changes. Nothing is written until someone approves it in the review app.

## Setup

```
python -m venv .venv
.venv\Scripts\activate          (mac/linux: source .venv/bin/activate)
pip install -r requirements.txt
set BH_TOKEN=bh_...             (PowerShell: $env:BH_TOKEN="bh_...", mac/linux: export BH_TOKEN=bh_...)
```

## Running it

```
python pipeline.py --dry-run    # print proposals, save nothing
python pipeline.py              # save proposals to state.db
python app.py                   # review app on http://127.0.0.1:8000
python report.py                # counts of what was approved/rejected
python tests/test_end_to_end.py # offline test against a mock site + API
```

Scheduling: `crontab.txt` (06:15 daily) or `.github/workflows/daily.yml`.

## Files

- `scrape.py` - reads the community directory, plus the homepage and About page (the directory showed 34, the homepage said 35; the missing one was Findlay)
- `match.py` - matching and proposal building
- `apply.py` - the only code that writes to the CRM, runs when a proposal is approved
- `crm.py`, `normalize.py`, `db.py`, `config.py` - API client, address/name cleanup, SQLite state, settings
- `explore.py` - dumps the CRM for before/after comparison
- `data/` - snapshots from each run, `state.db` - every proposal and its decision

## How matching works

- Same house number + street, plus zip or city = strong match. A phone number that only one community uses, plus the city, also counts.
- Name + city alone only counts if the streets don't conflict. That's what keeps Union Square Senior Living (Juniper Point, 240 Market St) separate from Bellhaven at Union Square (118 Union Square Dr).
- Every account is checked, not just ones already under Bellhaven, since a wrong parent is one of the things to catch.
- If several accounts match one community, one is kept (right parent > active > has revenue > better match) and the rest become duplicates.

## Decisions

- Wrong parent: if lifetime_revenue > 0 and outstanding_ar > 0, the old account isn't touched. A new account is created under Bellhaven and the old one gets chow_current_account. Otherwise parent_id is just updated. This is checked again at approval time.
- Duplicates: duplicate_of_account set to the kept account, status Inactive.
- Under Bellhaven but gone from the website: Needs Review plus a note. Not Inactive, because we don't know who owns it now and billing may still be open (Sandusky has AR).
- Synced fields are name and address. Phone is only used for matching, because the website numbers didn't look reliable. care_type is set on new accounts, with the website wording mapped to the CRM's (Memory Support -> Memory Care, etc.).

## Re-runs

Each proposal has a key built from its type, the account and the change itself. Once a key is approved or rejected it never comes back. Before writing, `apply.py` re-reads the account and stops if it changed since the proposal was made. The second run proposed nothing new.
