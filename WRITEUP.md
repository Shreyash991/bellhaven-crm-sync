# Bellhaven CRM sync: writeup

**Time spent:** about 1 h 45 min (estimate from file and run timestamps, including the demo recording)
**Demo:** <link>
**Repo / zip:** <link>

## What I built
A daily pipeline (`pipeline.py`) scrapes all 35 Bellhaven communities and compares them with the 121 CRM accounts. It turns every discrepancy into a proposal backed by evidence. The pipeline only reads the CRM: its API client refuses anything other than GET. A local Flask review app (`app.py`, http://127.0.0.1:8000) shows each proposal with the CRM and website values side by side, the reasons it matched, the billing-SOP check and the exact API calls that will run. A proposal writes to the CRM only when a reviewer approves it.

## Results
| | Count |
|---|---|
| Locations scraped (directory header said 34, homepage said 35) | 35 |
| CRM accounts read | 121 |
| Matched and already correct on first run | 16 |
| Field updates (renames, address fixes) | 11 |
| Re-parented directly (SOP: no revenue or no AR) | 4 |
| CHOW: new account created, old account preserved | 2 |
| Duplicates marked Inactive | 7 |
| New accounts created | 4 |
| Flagged Needs Review (under Bellhaven, not on website) | 3 |
| Matched and correct after review | 35 of 35 |
| Second run: new proposals | **0** |

## Findings worth calling out
- **The directory is incomplete.** `/communities` says 34, but the homepage says "we proudly serve 35 communities" and announces **Bellhaven Meadows of Findlay** as a new acquisition. Its page exists but isn't in the paginated list. The scraper now also collects community links from the homepage and About page and checks the homepage count. The CRM had Findlay with **no parent** (revenue 22,000, AR 0), so it was re-parented directly. The administrator on the website, Sam Pruitt, is also the contact on that CRM account.
- **The About page confirms the history in the data.** Bellhaven took over Harborview (2025) and some Cedar Trail communities (2026). That matches the re-parents (Lima, Kettering, Zanesville), the CHOWs (Marietta, Tiffin) and the Harborview/Cedar Trail duplicate records.
- **Union Square: not linked, new account created.** "Union Square Senior Living" (Juniper Point, 240 Market St, New Albany) shares a place name and a city with "Bellhaven at Union Square" (118 Union Square Dr). Nothing else connects them: a different street, phone and administrator, and Juniper Point is not one of the acquisitions on the About page. The first version of the matcher accepted it as a medium name+city match and proposed re-parenting and renaming a competitor's facility. I changed the rule so a name+city match doesn't count when the two street addresses contradict each other. Union Square Senior Living is listed as a "possible existing account" on the create card for the reviewer.
- **Name collisions I created new accounts for:** Amberly Manor (the CRM's Amberly Manor is in Colorado Springs) and Bellhaven of Carlisle, PA (not Bellhaven of New Carlisle, OH). Bellhaven of Batavia had no candidate at all.
- **SOP cases:** Marietta (revenue 51,250 / AR 3,800) and Tiffin (84,000 / 12,400) sat under Cedar Trail. Each old account was left exactly as it was apart from `chow_current_account`, and a new account was created under Bellhaven from the website data. Lima (47,000 / AR 0) and Kettering, Zanesville and Findlay (no AR) were re-parented directly.
- **Kettering** had three records at 3313 Wilmington Pike: one under Harborview, one under Cedar Trail and one with no parent, all with no revenue. Kettering Care Centre survived (re-parented and renamed Bellhaven of Kettering). The other two are Inactive duplicates pointing at it.
- **Not on the website:** Alliance, Coldwater and Sandusky are under Bellhaven in the CRM, but their pages return 404. They're marked Needs Review with a note rather than Inactive. Sandusky still has 5,200 AR, and we don't know the new owner.

## Matching approach
- Normalization: street suffixes and directions, suite/unit removal, 5-digit zip, phone digits, state names to abbreviations, and a "core name" with Bellhaven/care words removed.
- A **strong** match needs the house number and street (≥85% similar) plus the zip or city, or a unique phone number plus the city or a close name. A **medium** match needs the city plus a ≥90% core-name match **and no conflicting street**. Names that are only the city don't count.
- Each location is compared against **all** accounts, not just Bellhaven's children, and each account is assigned to its single best location.
- When several accounts match one facility, the survivor is chosen by: correct parent > Active > has revenue history > match strength > completeness.
- I checked the matches afterwards against CRM contacts: every website administrator that appears as a contact is on the account the matcher picked. Contacts are stale on several correct matches, so I use them only as a check, not as match evidence.

## What the sync writes, and what it leaves alone
- **Synced from the website:** name, street, city, state, zip, plus `care_type` for new accounts. The website says "Short-Term Rehabilitation & Nursing" and "Memory Support", while the CRM's picklist says "Skilled Nursing" and "Memory Care", so care terms are mapped before comparing (`config.CARE_MAP`). Every existing account already agreed after mapping, so no care updates were needed.
- **Phone is used for matching only, never written** (`config.SYNC_PHONE = False`). It isn't one of the fields this sync owns. Overwriting 15 CRM phone numbers based on website data I couldn't verify would be churn without evidence.

## How I expressed each outcome
- **Wrong parent, no blocking billing:** PATCH `parent_id`, plus a `[bh-sync]` note.
- **Wrong parent with revenue > 0 AND AR > 0 (SOP):** the old account is left exactly as it was. I POST a new account under Bellhaven using the website data, then set `chow_current_account` on the old account. The SOP values are checked again at approval time.
- **Duplicate:** `duplicate_of_account` = survivor, `status` = Inactive, plus a note. If a losing copy had billing history under another parent, the code would preserve it and only set `chow_current_account` (none occurred in this data).
- **Under Bellhaven but not on the website:** `status` = Needs Review plus a note. The parent is left alone because the new owner is unknown.

## Review decisions
- I approved every proposal in the final queue after checking each one against the website page, the CRM record and the CRM contacts.
- Before running for real, I turned two classes of proposals that I would have rejected into matcher rules, so the daily job doesn't keep producing them: the Union Square false match, and 15 phone-only changes.
- Left alone on purpose: Maplewood Senior Care Center (Stonebridge, 431 Main St) is a different facility in the same town as Bellhaven of Maplewood.

## Re-run safety
Every proposal has a deterministic key: hash(type, subject, decision). Decided keys are never re-inserted. Approved changes make the CRM agree with the website, so nothing is regenerated. Stale pending items become `superseded`. At approval time, `apply.py` re-reads the account and refuses if it changed. It also refuses to create a second account at an address that already has one, and it checkpoints multi-step CHOWs so a retry never creates the new account twice. The second run produced **0** new proposals.

## Schedule
- `crontab.txt` runs daily at 06:15.
- `.github/workflows/daily.yml` is the alternative. It commits `state.db` back to the repo so decision state persists between runs. In production I'd keep that state in a shared database instead.

## What I'd do next
- Alert when the homepage, directory and scraped counts disagree, instead of only logging a warning.
- Notify billing whenever a CHOW or an Inactive duplicate carries open AR.
- Add a reviewer login and audit export, plus Slack alerts when the daily run creates new proposals.
- Keep website snapshots over time, so that a community disappearing is detected the day it happens.
