# Bellhaven → CRM sync: step-by-step guide

The pipeline scrapes every Bellhaven community from the website, matches each one to the CRM and turns the differences into **proposals**. A reviewer approves or rejects each proposal in a small local web app. **Only an approval writes to the CRM.**

```
website ──scrape.py──┐
                     ├─ match.py ──> proposals ──> state.db ──> app.py (approve / reject) ──apply.py──> CRM API
CRM API ───crm.py────┘     (read-only)                              (only writer)
```

| File | What it does |
|---|---|
| `config.py` | Every setting and threshold: token, URLs, field names, match thresholds |
| `scrape.py` | Crawls `/communities?page=N` and every detail page, then parses name, address, phone and care offerings |
| `crm.py` | API client. The pipeline uses it in `read_only=True` mode, so the pipeline physically can't write |
| `normalize.py` | Normalizes addresses, names, phones and money values so equivalent formats compare as equal |
| `match.py` | Scores matches, picks a surviving record per facility, applies the SOP and builds the proposals |
| `db.py` | SQLite state (`state.db`). Every proposal and its decision is stored, which is what makes re-runs safe |
| `pipeline.py` | The daily job: scrape, read the CRM, match, store new proposals |
| `apply.py` | Runs an approved proposal: checks the account hasn't changed since the proposal was made, writes to the CRM, and can safely retry after a partial failure |
| `app.py` | The review UI at http://127.0.0.1:8000 |
| `report.py` | Summarises decisions in `state.db` for the writeup |
| `explore.py` | Inspects the CRM before you trust the matcher, and exports before/after snapshots |
| `crontab.txt`, `.github/workflows/daily.yml` | Two ways to schedule the daily run |
| `tests/` | An offline mock of the site and API, plus an end-to-end test |

---

## STEP 0: Set up (5 min)

```bash
cd bellhaven-crm-sync
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Set your token. You need to do this in every new terminal.
```bash
export BH_TOKEN=bh_YOUR_TOKEN        # macOS/Linux
# Windows PowerShell:  $env:BH_TOKEN="bh_YOUR_TOKEN"
```

Check that the code works on your machine, using the offline mock (no network needed):
```bash
python tests/test_end_to_end.py      # must end with: ALL CHECKS PASSED
```

Start a timer now. The form asks for your real time spent.

---

## STEP 1: Explore the CRM before trusting anything (10 min)

```bash
python explore.py --dump --tag _before
```
This also saves `data/crm_export_before.json` and `.csv`, which become your "before" evidence.

Check these things in the output:

1. **Detected field map.** Each logical field should point at a real key, for example `"street": "street"`. If one is wrong or missing (say the address key is really `address_line1`), fix it in `config.py`:
   ```python
   FIELD_OVERRIDES = {"street": "address_line1"}
   ```
2. **Status values** should be `Active`, `Inactive` and `Needs Review`.
3. **Bellhaven parent candidates.** The one marked `<== canonical` must be the real "Bellhaven Senior Living" parent. If it isn't, run `export BH_PARENT_ID=<the right id>`. A second Bellhaven parent (for example "... LLC") is expected. The pipeline proposes marking it as a duplicate.
4. **Accounts with 'bellhaven' in the name.** Skim them. You will see some with the wrong parent, old names and duplicates. Those are what the pipeline has to catch.
5. **Sample record.** Confirm `lifetime_revenue`, `outstanding_ar`, `duplicate_of_account`, `chow_current_account` and `note` exist.

Also open the **CRM browser** from your assessment page and click into one account. Copy its URL pattern so the review app can link to accounts:
```bash
export BH_CRM_ACCOUNT_URL="https://analyst-assessment-production.up.railway.app/<path-you-saw>/{id}"
```

> ⚠️ Don't make test writes against real accounts. Your **final CRM state is graded**, so a stray PATCH stays in it.

---

## STEP 2: Check the scraper on its own (5 min)

```bash
python scrape.py > data/website_check.json
```
On stderr you should see something like `pages crawled: 6 | locations: 35 | directory header count: 34 | off-directory: ['bellhaven-meadows-of-findlay'] | homepage claim: 35`. The directory lists 34 communities; the 35th (Findlay) is only linked from the homepage, so the scraper also reads `/` and `/about`.

- If the location count doesn't match the header count, a warning prints. Open `data/website_check.json` and look at what was missed.
- Spot-check 3 locations against their pages in a browser: the street, the city/state/zip line, **all** the care offerings (the listing page only shows one), and the phone number.
- Any `missing street` or `no care offerings parsed` warnings mean a page's layout differs. Open that page and adjust the `LABELS` set in `scrape.py`.

---

## STEP 3: Dry run, then a real run (5 min)

```bash
python pipeline.py --dry-run         # prints proposals; writes nothing, not even state.db
```
Read every line. Ask yourself whether each one makes sense. If something looks off, tune `config.py` (thresholds or overrides) and dry-run again.

Then:
```bash
python pipeline.py
```
This prints a summary: how many locations were verified with no changes needed, proposals by type, the canonical parent and the field map. The files in `data/` (`website_*.json`, `crm_*.json`, `report_*.json`) are your audit trail.

---

## STEP 4: Review in the app (30–40 min, the most important part)

```bash
python app.py
# open http://127.0.0.1:8000
```

Each card shows the CRM values next to the website values (differences highlighted), why the record matched, a billing-SOP box, possible alternative accounts, and the exact API calls that will run if you approve.

Follow these rules type by type. The queue is sorted with the riskiest types first.

| Type | Approve when… | Reject when… |
|---|---|---|
| **CHOW (SOP)** | `lifetime_revenue > 0` **and** `outstanding_ar > 0`, and the address clearly matches. Approving creates a **new** account under Bellhaven and sets `chow_current_account` on the old one. Nothing else on the old account changes. | The match is wrong |
| **CHOW link (SOP)** | A second record of the same facility carries billing history under another parent. Approving keeps it as-is and only points `chow_current_account` at the surviving account. | The record is a different facility |
| **Re-parent** | The SOP box is green (no revenue, or AR = 0) and the address matches | The facility isn't on the Bellhaven site, or the match is weak |
| **Duplicate** | Same address as the survivor, and the survivor is the better record. Approving sets `duplicate_of_account` and status Inactive. | They're really two facilities, for example different suites or different care types in separate buildings |
| **Duplicate parent** | The record is clearly the same company as the canonical parent | It's a legitimate separate entity, like a regional sub-parent |
| **Field update** | The website value is clearly newer (a rebrand, a zip correction, added care offerings). Be extra careful with **medium** matches, which matched on name and city only. | The website value looks wrong, or the change is just formatting noise |
| **New account** | The "Possible existing accounts" list is empty or has nothing that's really this facility | One of the listed candidates **is** this facility. Reject, then handle that account manually or with an override. |
| **Not on website** | You've double-checked the website (search the communities list by city). Approving sets **Needs Review** plus a note. It doesn't change the parent, because the new owner is unknown. | It's actually on the site under a new name. Reject it, and the create proposal for that location should be rejected too. |

Suggested order: CHOW → CHOW link → Duplicate → Duplicate parent → Re-parent → Field update → New account → Not on website.

- Approving shows ✅ or ❌ with the reason. A ❌ that says "changed since proposal" means the CRM changed under you. Click **Run pipeline now** and re-review that item.
- **Reject** takes an optional reason, which shows up in your writeup and the demo. Rejected items never come back.
- After the queue is empty, spot-check 4–5 accounts in the **CRM browser**: one re-parent, the CHOW (old account unchanged, new account under Bellhaven), a duplicate and a created account.

---

## STEP 5: Prove re-runs are safe (2 min)

```bash
python pipeline.py
```
The summary's `"state"` should show `"new": 0`. Screenshot it for the writeup. Then export the "after" snapshot:
```bash
python explore.py --dump --tag _after
```

---

## STEP 6: Record the ~2 minute demo

Leave about 3 proposals un-reviewed, ideally including a CHOW or re-parent, so you have something to approve on camera. Use Loom, an unlisted YouTube video or a Google Drive file, shared as "anyone with the link can view". Script:

1. **(0:00–0:20)** "This queue is the output of the daily pipeline. It scraped 34 Bellhaven communities and matched them to the CRM. Nothing is written until I approve."
2. **(0:20–0:50)** Open a CHOW card. "This facility sits under another parent, but the Bellhaven site lists it. It has revenue and open AR, so per the SOP I don't re-parent it. Approving creates a new account under Bellhaven and links the old one through chow_current_account." Point at the evidence: address match, phone and the SOP box.
3. **(0:50–1:10)** Approve one, for example a re-parent with a green SOP box. Show the ✅ message.
4. **(1:10–1:30)** Reject one, for example an update that's only formatting or a weak create. Type the reason and show it under Rejected.
5. **(1:30–2:00)** Switch to the CRM browser and open the account you approved to show the new parent and the `[bh-sync]` note. Optionally click **Run pipeline now** and show `new: 0`.

---

## STEP 7: Writeup and submit

Fill in `WRITEUP.md` with the numbers from `data/report_*.json` and your review decisions. Then submit through the form on your assessment page:
- [ ] Code: push to a GitHub repo, or zip it. Don't include `.venv`. Including `state.db` and `data/` is fine and shows your decisions.
- [ ] Demo link (anyone with the link can view)
- [ ] Writeup
- [ ] Honest time spent

---

## STEP 8: Prepare for the live 45-minute walkthrough

Expect to be asked for a small live change. Know where each kind lives:

| Likely request | Where to change it |
|---|---|
| "Make matching stricter or looser" | `config.py`: `STREET_FUZZ`, `NAME_STRONG`, `WEAK_SCORE` |
| "Also sync the administrator name" | `scrape.py` already parses `administrator`. Add it to `FIELD_ALIASES` and to `field_diffs()` in `match.py` (copy the phone block). |
| "Orphans should be Inactive, not Needs Review" | `match.py`, orphan section: `C.STATUS_REVIEW` → `C.STATUS_INACTIVE` |
| "Change the SOP threshold, e.g. AR > $100" | `sop_check()` in `match.py` |
| "Add a new proposal type" | Add a block in `build_proposals()` that returns `proposal(...)` with an `actions` list, then add it to `TYPE_LABEL` / `TYPE_ORDER` in `app.py` |
| "Show contacts as evidence" | `crm.list_contacts(account_id)` already exists. Call it in `app.py`'s `view()`. |
| "Bulk approve" | Add a route in `app.py` that loops `apply_proposal` over the selected ids |

After any change, run `python tests/test_end_to_end.py` to make sure nothing broke.

---

## Design decisions (also summarized in WRITEUP.md)

- **Matching** compares each location to *every* account, not just Bellhaven's children, because a facility under the wrong parent is one of the cases to catch.
  - A **strong** match means the house number and street match plus the zip or city, *or* the phone matches plus the city or a close name.
  - A **medium** match means the city plus a ≥90% name match, and the street addresses must not contradict each other. If the name is just the city ("Toledo Senior Living"), it doesn't count. This rule is what keeps "Union Square Senior Living" (240 Market St) from being merged into "Bellhaven at Union Square" (118 Union Square Dr).
  - Phone numbers shared by several accounts (corporate lines) are ignored.
- **Every account is assigned to at most one location**, its best match. When several accounts match one location, the surviving record is picked by: correct parent > Active > has revenue > match strength > completeness.
- **Fields synced:** name and address. `care_type` is set on new accounts, with website wording mapped to the CRM picklist (`config.CARE_MAP`). Phone is match evidence only (`config.SYNC_PHONE = False`).
- **Discovery:** the directory pages plus any community linked from the homepage or About page. The homepage's "we serve N communities" figure is checked against the scraped count.
- **The SOP** is "revenue > 0 AND AR > 0", in which case the old account is left untouched: a new account is created and `chow_current_account` is set on the old one. Otherwise the account is re-parented directly. The values are re-checked at approval time.
- **Duplicate copies that carry billing** and sit under another parent aren't made Inactive. They get a `chow_current_account` link, which follows the same intent as the SOP.
- **Orphans** become Needs Review with a note, not Inactive and not re-parented, because the new owner is unknown and billing may still be live.
- **Idempotency.** Each proposal has a deterministic key: hash(type, subject, the decision itself). Approved or rejected keys are never inserted again. After an approval the CRM matches the website, so nothing new is generated. Pending items that a run no longer produces are marked `superseded`. Notes carry a date, but the date is added at apply time and isn't part of the key.
- **Safety.**
  - The pipeline's client is read-only.
  - Before writing, `apply.py` re-reads each account and refuses if anything changed since the proposal was made.
  - A create is refused if an account already exists at that address.
  - Multi-step proposals (like a CHOW) checkpoint after each step, so a retry never creates the new account twice.
