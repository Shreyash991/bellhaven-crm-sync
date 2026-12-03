"""Match website locations to CRM accounts and turn findings into reviewable proposals.

Every proposal is a list of API actions + the evidence a reviewer needs. Nothing here writes.

Proposal types
  update            matched account has stale fields (name/address/phone/care/status)
  reparent          matched account sits under the wrong parent, no blocking billing -> PATCH parent_id
  chow              wrong parent AND lifetime_revenue > 0 AND outstanding_ar > 0 -> create new account
                    under Bellhaven, set chow_current_account on the old one, leave old one untouched
  chow_link         a duplicate copy that carries billing (rev>0 & AR>0) under another parent ->
                    preserve it, just point chow_current_account at the surviving account
  create            location on the website with no CRM account
  duplicate         extra CRM copy of the same facility -> duplicate_of_account + Inactive
  orphan            under Bellhaven in CRM but not on the website -> Needs Review + note
  parent_duplicate  a second "Bellhaven" parent account -> duplicate_of_account + Inactive
"""
import datetime
import hashlib
import json
from collections import Counter, defaultdict

from rapidfuzz import fuzz

import config as C
from crm import account_id
from normalize import (clean, norm_text, norm_street, house_number, norm_zip, norm_phone, norm_state,
                       norm_city, core_name, parse_money, care_list, care_set, care_canon, parse_full_address)


# --------------------------------------------------------------------------- field mapping
class FieldMap:
    """Maps logical field names to the real keys the API uses (auto-detected from data)."""

    def __init__(self, accounts):
        keys = set()
        for a in accounts:
            keys.update(a.keys())
        self.keys = keys
        self.map = {}
        for logical, aliases in C.FIELD_ALIASES.items():
            if logical in C.FIELD_OVERRIDES:
                self.map[logical] = C.FIELD_OVERRIDES[logical]
                continue
            for al in aliases:
                if al in keys:
                    self.map[logical] = al
                    break
        sample = next((a.get(self.map.get("care")) for a in accounts
                       if self.map.get("care") and a.get(self.map["care"]) is not None), None)
        self.care_is_list = isinstance(sample, list) or sample is None
        self.combined_address = self.has("street") and not self.has("city")

    def has(self, logical):
        return logical in self.map

    def key(self, logical):
        # Write-side fallback: use the documented name even if no account has it populated yet.
        return self.map.get(logical) or C.FIELD_ALIASES[logical][0]

    def get(self, acc, logical, default=None):
        k = self.map.get(logical)
        return acc.get(k, default) if k else default

    def describe(self):
        return dict(self.map)


def crm_addr(acc, fm):
    street, city = clean(fm.get(acc, "street")), clean(fm.get(acc, "city"))
    state, zip_ = clean(fm.get(acc, "state")), clean(fm.get(acc, "zip"))
    if street and not city:
        full = parse_full_address(street)
        if full:
            street, city, state, zip_ = full
    return {"street": street, "city": city, "state": state, "zip": zip_}


def fmt_addr(d):
    return f"{d.get('street', '')}, {d.get('city', '')}, {d.get('state', '')} {d.get('zip', '')}".strip(", ")


# --------------------------------------------------------------------------- scoring
def compare(loc, acc, fm, phone_ok):
    a = crm_addr(acc, fm)
    reasons, score = [], 0.0
    ls, as_ = norm_street(loc["street"]), norm_street(a["street"])
    lhn, ahn = house_number(ls), house_number(as_)
    st_sim = fuzz.ratio(ls, as_) if ls and as_ else 0
    street_match = bool(lhn) and lhn == ahn and st_sim >= C.STREET_FUZZ
    street_conflict = bool(ls and as_) and not street_match
    if street_match:
        score += 45
        reasons.append(f"street matches ({st_sim:.0f}%): '{a['street']}'")
    elif street_conflict:
        reasons.append(f"street differs: CRM '{a['street']}' vs site '{loc['street']}'")
    zip_match = bool(norm_zip(loc["zip"])) and norm_zip(loc["zip"]) == norm_zip(a["zip"])
    if zip_match:
        score += 15
        reasons.append("zip matches")
    city_match = bool(norm_city(loc["city"])) and norm_city(loc["city"]) == norm_city(a["city"]) \
        and norm_state(loc["state"]) == norm_state(a["state"])
    if city_match:
        score += 10
        reasons.append("city/state match")
    lp, ap = norm_phone(loc.get("phone")), norm_phone(fm.get(acc, "phone"))
    phone_match = bool(lp) and lp == ap and lp in phone_ok
    if phone_match:
        score += 25
        reasons.append("phone matches")

    acc_name = fm.get(acc, "name") or ""
    names = [loc["name"]] + list(loc.get("aliases") or [])
    city_toks = set(norm_city(loc["city"]).split())
    best_name = 0.0
    for n in names:
        cn, ca = core_name(n), core_name(acc_name)
        core_sim = fuzz.ratio(cn, ca) if cn and ca else 0
        full_sim = fuzz.ratio(norm_text(n), norm_text(acc_name))
        distinctive = bool(set(cn.split()) - city_toks)  # core name is more than just the city
        sim = core_sim if distinctive else min(core_sim, full_sim)
        best_name = max(best_name, sim)
    score += best_name * 0.3
    if best_name >= 60:
        reasons.append(f"name similarity {best_name:.0f}% ('{acc_name}')")

    strong = (street_match and (zip_match or city_match)) or (phone_match and (city_match or best_name >= 80))
    # Name + city alone is only trusted when the addresses don't contradict each other: two
    # communities in the same town can share a place name ("Union Square") and be different buildings.
    medium = (not strong) and city_match and best_name >= C.NAME_STRONG and not street_conflict
    if strong:
        level = "strong"
    elif medium:
        level = "medium"
    elif score >= C.WEAK_SCORE or best_name >= 75:
        level = "weak"
    else:
        level = None
    return {"score": round(score, 1), "level": level, "reasons": reasons, "street_match": street_match,
            "zip_match": zip_match, "city_match": city_match, "phone_match": phone_match,
            "name_sim": round(best_name, 1)}


# --------------------------------------------------------------------------- helpers
def _key(ptype, subject, basis):
    raw = json.dumps([ptype, subject, basis], sort_keys=True, default=str)
    return hashlib.sha1(raw.encode()).hexdigest()


def proposal(ptype, subject, title, summary, actions, evidence, expected, basis,
             account_id=None, slug=None, confidence=None):
    return {"key": _key(ptype, subject, basis), "type": ptype, "subject": subject, "title": title,
            "summary": summary, "actions": actions, "evidence": evidence, "expected": expected,
            "account_id": account_id, "slug": slug, "confidence": confidence}


def acc_snapshot(acc, fm):
    out = {"id": account_id(acc)}
    for logical in ("name", "parent_id", "status", "street", "city", "state", "zip", "phone", "care",
                    "lifetime_revenue", "outstanding_ar", "duplicate_of", "chow", "note"):
        if fm.has(logical):
            out[logical] = fm.get(acc, logical)
    return out


def loc_snapshot(loc):
    return {k: loc.get(k) for k in ("name", "street", "city", "state", "zip", "phone", "care_offerings",
                                    "administrator", "aliases", "flags", "url")}


def website_fields(loc, fm):
    """Account fields (real API keys) built from the website listing."""
    f = {fm.key("name"): loc["name"]}
    if fm.combined_address:
        f[fm.key("street")] = fmt_addr(loc)
    else:
        f[fm.key("street")] = loc["street"]
        f[fm.key("city")] = loc["city"]
        f[fm.key("state")] = loc["state"]
        f[fm.key("zip")] = loc["zip"]
    if fm.has("phone") and loc.get("phone"):
        f[fm.key("phone")] = loc["phone"]
    if fm.has("care") and loc.get("care_offerings"):
        f[fm.key("care")] = care_value(loc, fm)
    return f


def care_value(loc, fm):
    """What to write into the CRM care field: the full list, or the primary offering in CRM wording."""
    offerings = [care_canon(c) for c in loc["care_offerings"]]
    return offerings if fm.care_is_list else offerings[0]


def care_differs(loc, acc, fm):
    site, crm = care_set(loc["care_offerings"]), care_set(fm.get(acc, "care"))
    if fm.care_is_list:
        return site != crm
    # Single-value field: fine as long as the CRM value is one of the site's offerings.
    return not crm or not crm <= site


def field_diffs(loc, acc, fm):
    """[(logical, real_key, current, proposed)] for fields where the website disagrees with the CRM."""
    diffs = []
    cur_name = fm.get(acc, "name") or ""
    if loc["name"] and norm_text(loc["name"]) != norm_text(cur_name):
        diffs.append(("name", fm.key("name"), cur_name, loc["name"]))
    a = crm_addr(acc, fm)
    if fm.combined_address:
        same = (norm_street(a["street"]) == norm_street(loc["street"]) and norm_city(a["city"]) == norm_city(loc["city"])
                and norm_state(a["state"]) == norm_state(loc["state"]) and norm_zip(a["zip"]) == norm_zip(loc["zip"]))
        if loc["street"] and not same:
            diffs.append(("street", fm.key("street"), fm.get(acc, "street"), fmt_addr(loc)))
    else:
        checks = [("street", norm_street), ("city", norm_city), ("state", norm_state), ("zip", norm_zip)]
        for logical, norm in checks:
            if fm.has(logical) and loc.get(logical) and norm(loc[logical]) != norm(a[logical]):
                diffs.append((logical, fm.key(logical), fm.get(acc, logical), loc[logical]))
    if C.SYNC_PHONE and fm.has("phone") and loc.get("phone") and norm_phone(loc["phone"]) != norm_phone(fm.get(acc, "phone")):
        diffs.append(("phone", fm.key("phone"), fm.get(acc, "phone"), loc["phone"]))
    if fm.has("care") and loc.get("care_offerings") and care_differs(loc, acc, fm):
        diffs.append(("care", fm.key("care"), fm.get(acc, "care"), care_value(loc, fm)))
    if (fm.get(acc, "status") or "") != C.STATUS_ACTIVE:
        diffs.append(("status", fm.key("status"), fm.get(acc, "status"), C.STATUS_ACTIVE))
    return diffs


def sop_check(acc, fm):
    rev = parse_money(fm.get(acc, "lifetime_revenue"))
    ar = parse_money(fm.get(acc, "outstanding_ar"))
    blocked = rev > 0 and ar > 0
    return {"lifetime_revenue": rev, "outstanding_ar": ar, "preserve_old_account": blocked,
            "rule": "revenue history AND outstanding AR > 0 -> do NOT re-parent; create new account + chow link",
            "branch": "CHOW (new account, old untouched)" if blocked else "direct re-parent"}


# --------------------------------------------------------------------------- main entry
def find_bellhaven_parents(accounts, fm):
    children = Counter(str(fm.get(a, "parent_id")) for a in accounts if fm.get(a, "parent_id"))
    parents = []
    for a in accounts:
        aid = account_id(a)
        name = (fm.get(a, "name") or "").lower()
        if C.BELLHAVEN_PARENT_ID and aid == str(C.BELLHAVEN_PARENT_ID):
            parents.append(a)
        elif C.PARENT_NAME_HINT in name and (children[aid] > 0 or not crm_addr(a, fm)["street"]):
            parents.append(a)
    if not parents:
        raise RuntimeError("Could not find a Bellhaven parent account. Run explore.py and set BH_PARENT_ID.")
    if C.BELLHAVEN_PARENT_ID:
        canonical = next(p for p in parents if account_id(p) == str(C.BELLHAVEN_PARENT_ID))
    else:
        canonical = max(parents, key=lambda p: (children[account_id(p)],
                                                (fm.get(p, "status") or "") == C.STATUS_ACTIVE,
                                                not fm.get(p, "duplicate_of"),
                                                -len(fm.get(p, "name") or "")))
    return canonical, parents, children


def build_proposals(locations, accounts):
    fm = FieldMap(accounts)
    by_id = {account_id(a): a for a in accounts}
    canonical, bh_parents, children = find_bellhaven_parents(accounts, fm)
    can_id = account_id(canonical)
    can_name = fm.get(canonical, "name")
    bh_ids = {account_id(p) for p in bh_parents}
    note_key = fm.key("note")
    parent_key, status_key = fm.key("parent_id"), fm.key("status")

    def name_of(aid):
        a = by_id.get(str(aid)) if aid else None
        return fm.get(a, "name") if a else (str(aid) if aid else "(none)")

    def resolved(a):  # already handled in an earlier run / by a human
        return bool(fm.get(a, "duplicate_of")) or bool(fm.get(a, "chow"))

    facilities = [a for a in accounts if account_id(a) not in bh_ids]
    live = [a for a in facilities if not resolved(a)]

    # Phones that identify exactly one facility (ignore shared corporate numbers).
    site_ph = Counter(norm_phone(l.get("phone")) for l in locations if norm_phone(l.get("phone")))
    crm_ph = Counter(norm_phone(fm.get(a, "phone")) for a in accounts if norm_phone(fm.get(a, "phone")))
    phone_ok = {p for p, n in site_ph.items() if n == 1 and crm_ph.get(p, 0) <= C.PHONE_MAX_CRM_REPEATS}

    # Score every (location, account) pair; each account goes to its single best location.
    comps, assign = {}, {}
    for a in live:
        aid, best = account_id(a), None
        for i, loc in enumerate(locations):
            c = compare(loc, a, fm, phone_ok)
            comps[(i, aid)] = c
            if c["level"] in ("strong", "medium"):
                k = (c["level"] == "strong", c["score"])
                if best is None or k > best[0]:
                    best = (k, i)
        if best:
            assign[aid] = best[1]
    clusters = defaultdict(list)
    for aid, i in assign.items():
        clusters[i].append(by_id[aid])

    proposals, verified = [], []

    def candidates_for_loc(i, exclude=()):
        rows = []
        for a in live:
            aid = account_id(a)
            c = comps.get((i, aid))
            if c and c["level"] and aid not in exclude:
                rows.append({"account": acc_snapshot(a, fm), "parent_name": name_of(fm.get(a, "parent_id")),
                             "score": c["score"], "level": c["level"], "reasons": c["reasons"],
                             "assigned_to": locations[assign[aid]]["name"] if aid in assign else None})
        return sorted(rows, key=lambda r: -r["score"])[:4]

    for i, loc in enumerate(locations):
        cluster = clusters.get(i, [])
        site = loc_snapshot(loc)

        # ---------------------------------------------------------------- no CRM account
        if not cluster:
            fields = website_fields(loc, fm)
            fields[parent_key] = can_id
            fields[status_key] = C.STATUS_ACTIVE
            cands = candidates_for_loc(i)
            proposals.append(proposal(
                "create", f"slug:{loc['slug']}", f"Create account: {loc['name']}",
                f"{loc['name']} ({loc['city']}, {loc['state']}) is on the Bellhaven website but has no CRM account. "
                f"Create it under {can_name}.",
                actions=[{"op": "create", "fields": fields, "save_as": "new_id", "note_field": note_key,
                          "note": f"Created from Bellhaven website listing {loc['url']}."}],
                evidence={"website": site, "candidates": cands,
                          "notes": (["Possible existing matches listed below - reject this if one of them is "
                                     "really this facility."] if cands else []) + [f"flag on site: {f}" for f in loc["flags"]]},
                expected={}, basis={"slug": loc["slug"]}, slug=loc["slug"], confidence="n/a"))
            continue

        # ---------------------------------------------------------------- pick the surviving account
        def rank(a):
            c = comps[(i, account_id(a))]
            filled = sum(1 for v in a.values() if v not in (None, "", [], {}))
            return (str(fm.get(a, "parent_id")) == can_id, (fm.get(a, "status") or "") == C.STATUS_ACTIVE,
                    parse_money(fm.get(a, "lifetime_revenue")) > 0, c["level"] == "strong", c["score"], filled)

        cluster.sort(key=rank, reverse=True)
        surv = cluster[0]
        sid = account_id(surv)
        sc = comps[(i, sid)]
        conf = sc["level"]

        # ---------------------------------------------------------------- extra copies
        for dup in cluster[1:]:
            did = account_id(dup)
            dc = comps[(i, did)]
            sop = sop_check(dup, fm)
            ev = {"website": site, "survivor": acc_snapshot(surv, fm), "this_account": acc_snapshot(dup, fm),
                  "this_parent": name_of(fm.get(dup, "parent_id")), "match": dc, "survivor_match": sc, "sop": sop,
                  "notes": [f"Survivor chosen by: correct parent > Active > has revenue > match strength > completeness."]}
            if sop["preserve_old_account"] and str(fm.get(dup, "parent_id")) != can_id:
                sop["branch"] = "preserve this billing account; link it to the surviving account (no re-parent)"
                proposals.append(proposal(
                    "chow_link", f"acc:{did}", f"Link old billing account → current: {fm.get(dup, 'name')}",
                    f"'{fm.get(dup, 'name')}' ({did}) is another record of {loc['name']} under "
                    f"{name_of(fm.get(dup, 'parent_id'))} with billing history (rev {sop['lifetime_revenue']:,.2f}, "
                    f"AR {sop['outstanding_ar']:,.2f}). Per SOP keep it untouched; only set chow_current_account → {sid}.",
                    actions=[{"op": "patch", "account_id": did, "fields": {fm.key("chow"): sid}}],
                    evidence=ev, expected={did: {fm.key("chow"): fm.get(dup, "chow"), parent_key: fm.get(dup, "parent_id")}},
                    basis={"to": sid}, account_id=did, slug=loc["slug"], confidence=dc["level"]))
            else:
                if sop["outstanding_ar"] > 0:
                    ev["notes"].append(f"This copy has outstanding AR {sop['outstanding_ar']:,.2f} - tell billing it is now Inactive.")
                proposals.append(proposal(
                    "duplicate", f"acc:{did}", f"Duplicate: {fm.get(dup, 'name')} → {fm.get(surv, 'name')}",
                    f"'{fm.get(dup, 'name')}' ({did}) is a second record of {loc['name']}. Mark duplicate_of_account={sid}, Inactive.",
                    actions=[{"op": "patch", "account_id": did, "note_field": note_key,
                              "note": f"Duplicate of {sid} ({fm.get(surv, 'name')}); same facility as {loc['url']}.",
                              "fields": {fm.key("duplicate_of"): sid, status_key: C.STATUS_INACTIVE}}],
                    evidence=ev, expected={did: {fm.key("duplicate_of"): fm.get(dup, "duplicate_of"),
                                                 status_key: fm.get(dup, "status")}},
                    basis={"survivor": sid}, account_id=did, slug=loc["slug"], confidence=dc["level"]))

        # ---------------------------------------------------------------- parent check (+ SOP)
        cur_parent = str(fm.get(surv, "parent_id") or "")
        chow = False
        if cur_parent != can_id:
            sop = sop_check(surv, fm)
            ev = {"website": site, "crm": acc_snapshot(surv, fm), "current_parent": name_of(cur_parent),
                  "target_parent": can_name, "match": sc, "sop": sop,
                  "notes": [f"flag on site: {f}" for f in loc["flags"]]}
            if sop["preserve_old_account"]:
                chow = True
                new_fields = {k: surv[k] for k in C.COPY_ON_CHOW if surv.get(k) not in (None, "")}
                new_fields.update(website_fields(loc, fm))
                new_fields[parent_key] = can_id
                new_fields[status_key] = C.STATUS_ACTIVE
                proposals.append(proposal(
                    "chow", f"acc:{sid}", f"CHOW: {loc['name']} (keep old billing account)",
                    f"'{fm.get(surv, 'name')}' ({sid}) is under {name_of(cur_parent)} but the site lists it as Bellhaven. "
                    f"It has revenue {sop['lifetime_revenue']:,.2f} and AR {sop['outstanding_ar']:,.2f}, so per SOP: "
                    f"create a NEW account under {can_name} and set chow_current_account on the old one. Old account otherwise unchanged.",
                    actions=[{"op": "create", "fields": new_fields, "save_as": "new_id", "note_field": note_key,
                              "allow_existing": [account_id(x) for x in cluster],
                              "note": f"Created via CHOW: replaces {sid} ('{fm.get(surv, 'name')}', formerly under "
                                      f"{name_of(cur_parent)}). Old account kept for billing."},
                             {"op": "patch", "account_id": sid, "fields": {fm.key("chow"): "$new_id"}}],
                    evidence=ev, expected={sid: {parent_key: fm.get(surv, "parent_id"), fm.key("chow"): fm.get(surv, "chow"),
                                                 fm.key("lifetime_revenue"): fm.get(surv, "lifetime_revenue"),
                                                 fm.key("outstanding_ar"): fm.get(surv, "outstanding_ar")}},
                    basis={"to": can_id}, account_id=sid, slug=loc["slug"], confidence=conf))
            else:
                proposals.append(proposal(
                    "reparent", f"acc:{sid}", f"Re-parent: {fm.get(surv, 'name')} → {can_name}",
                    f"'{fm.get(surv, 'name')}' ({sid}) is under {name_of(cur_parent)}; the website lists it as a Bellhaven "
                    f"community. SOP check passed (revenue {sop['lifetime_revenue']:,.2f}, AR {sop['outstanding_ar']:,.2f}) "
                    f"→ re-parent directly.",
                    actions=[{"op": "patch", "account_id": sid, "fields": {parent_key: can_id}, "note_field": note_key,
                              "note": f"Re-parented from {name_of(cur_parent)} to {can_name}: listed at {loc['url']}."}],
                    evidence=ev, expected={sid: {parent_key: fm.get(surv, "parent_id"),
                                                 fm.key("lifetime_revenue"): fm.get(surv, "lifetime_revenue"),
                                                 fm.key("outstanding_ar"): fm.get(surv, "outstanding_ar")}},
                    basis={"to": can_id}, account_id=sid, slug=loc["slug"], confidence=conf))

        # ---------------------------------------------------------------- stale fields (not for CHOW'd accounts)
        if not chow:
            diffs = field_diffs(loc, surv, fm)
            if diffs:
                fields = {k: new for _, k, _, new in diffs}
                change_txt = "; ".join(f"{lg}: '{cur}' → '{new}'" for lg, _, cur, new in diffs)
                notes = [f"flag on site: {f}" for f in loc["flags"]]
                if conf == "medium":
                    notes.append("MEDIUM confidence: matched on name + city only (address/phone did not match). Check carefully.")
                proposals.append(proposal(
                    "update", f"acc:{sid}", f"Update {fm.get(surv, 'name')}",
                    f"Website disagrees with CRM on {len(diffs)} field(s): {change_txt}",
                    actions=[{"op": "patch", "account_id": sid, "fields": fields, "note_field": note_key,
                              "note": f"Synced from website {loc['url']}: {change_txt}"}],
                    evidence={"website": site, "crm": acc_snapshot(surv, fm), "match": sc,
                              "diffs": [{"field": lg, "current": cur, "proposed": new} for lg, _, cur, new in diffs],
                              "notes": notes},
                    expected={sid: {k: surv.get(k) for _, k, _, _ in diffs}},
                    basis={"fields": {k: new for _, k, _, new in diffs}}, account_id=sid, slug=loc["slug"],
                    confidence=conf))
            elif cur_parent == can_id:
                verified.append({"location": loc["name"], "account_id": sid, "confidence": conf})

    # -------------------------------------------------------------------- orphans under Bellhaven
    for a in live:
        aid = account_id(a)
        if aid in assign or str(fm.get(a, "parent_id")) not in bh_ids:
            continue
        if (fm.get(a, "status") or "") in (C.STATUS_INACTIVE, C.STATUS_REVIEW):
            continue
        best = sorted(({"location": locations[i]["name"], "url": locations[i]["url"], **c}
                       for (i, x), c in comps.items() if x == aid and c["level"]), key=lambda r: -r["score"])[:3]
        sop = sop_check(a, fm)
        proposals.append(proposal(
            "orphan", f"acc:{aid}", f"Not on website: {fm.get(a, 'name')}",
            f"'{fm.get(a, 'name')}' ({aid}) is under {name_of(fm.get(a, 'parent_id'))} in the CRM but no matching "
            f"community is on the Bellhaven website. Flag Needs Review (likely sold/closed/renamed); parent left as-is "
            f"because the new owner is unknown.",
            actions=[{"op": "patch", "account_id": aid, "fields": {status_key: C.STATUS_REVIEW}, "note_field": note_key,
                      "note": f"Not listed on {C.BASE_URL}/communities - verify current owner (possible sale/closure)."}],
            evidence={"crm": acc_snapshot(a, fm), "closest_website_locations": best, "sop": sop,
                      "notes": ["Revenue/AR shown for context; status change is not a parent change, SOP not triggered."]},
            expected={aid: {status_key: fm.get(a, "status"), parent_key: fm.get(a, "parent_id")}},
            basis={"status": C.STATUS_REVIEW}, account_id=aid, confidence="n/a"))

    # -------------------------------------------------------------------- extra Bellhaven parent records
    for p in bh_parents:
        pid = account_id(p)
        if pid == can_id or resolved(p):
            continue
        proposals.append(proposal(
            "parent_duplicate", f"acc:{pid}", f"Second Bellhaven parent: {fm.get(p, 'name')}",
            f"'{fm.get(p, 'name')}' ({pid}, {children[pid]} children) looks like a duplicate of the main parent "
            f"'{can_name}' ({can_id}, {children[can_id]} children). Its children are handled by re-parent / orphan proposals.",
            actions=[{"op": "patch", "account_id": pid, "note_field": note_key,
                      "note": f"Duplicate parent record of {can_id} ({can_name}).",
                      "fields": {fm.key("duplicate_of"): can_id, status_key: C.STATUS_INACTIVE}}],
            evidence={"this_parent": acc_snapshot(p, fm), "canonical_parent": acc_snapshot(canonical, fm),
                      "children_of_this": [fm.get(a, "name") for a in accounts if str(fm.get(a, "parent_id")) == pid],
                      "notes": ["Reject if this is a legitimate separate entity (e.g. a regional sub-parent)."]},
            expected={pid: {fm.key("duplicate_of"): fm.get(p, "duplicate_of"), status_key: fm.get(p, "status")}},
            basis={"to": can_id}, account_id=pid, confidence="n/a"))

    stats = Counter(p["type"] for p in proposals)
    return {"proposals": proposals, "verified": verified, "field_map": fm.describe(),
            "canonical_parent": {"id": can_id, "name": can_name},
            "bellhaven_parents": [{"id": account_id(p), "name": fm.get(p, "name"), "children": children[account_id(p)]}
                                  for p in bh_parents],
            "stats": dict(stats), "generated_at": datetime.datetime.now().isoformat(timespec="seconds")}
