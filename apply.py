"""Executes an APPROVED proposal against the CRM. The only module that writes."""
import datetime
import json

import config as C
import db
from crm import CRM, account_id
from normalize import norm_street, norm_zip, clean


class StaleError(Exception):
    pass


def _same(a, b):
    def n(v):
        if v is None or v == "":
            return ""
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return clean(json.dumps(v, sort_keys=True) if isinstance(v, (list, dict)) else v).lower()
    return n(a) == n(b)


def _subst(fields, vars_):
    return {k: (vars_.get(v[1:], v) if isinstance(v, str) and v.startswith("$") else v) for k, v in fields.items()}


def _append_note(existing, text):
    stamp = datetime.date.today().isoformat()
    line = f"{C.NOTE_TAG} {stamp}: {text}"
    existing = (existing or "").rstrip()
    return f"{existing}\n{line}" if existing else line


def apply_proposal(conn, pid, crm=None):
    """Returns (ok, message). Safe to retry: completed steps are remembered in api_log."""
    crm = crm or CRM()
    p = db.get(conn, pid)
    if p is None:
        return False, "not found"
    if p["status"] not in ("pending", "failed"):
        return False, f"proposal is {p['status']}"
    actions = json.loads(p["actions"])
    expected = json.loads(p["expected"] or "{}")
    log = json.loads(p["api_log"] or "{}")
    vars_ = log.setdefault("vars", {})
    done = log.setdefault("done", {})
    log.setdefault("calls", [])
    try:
        # 1) Stale check: the CRM must still look like it did when the proposal was generated.
        if not done:
            for acc_id, fields in expected.items():
                cur = crm.get_account(acc_id)
                for k, v in fields.items():
                    if not _same(cur.get(k), v):
                        raise StaleError(f"Account {acc_id} changed since proposal ({k}: expected {v!r}, now "
                                         f"{cur.get(k)!r}). Re-run the pipeline.")
        # 2) Execute actions in order.
        for idx, act in enumerate(actions):
            if done.get(str(idx)):
                continue
            fields = _subst(act.get("fields", {}), vars_)
            if act["op"] == "create":
                _precheck_create(crm, fields, act.get("allow_existing", []))
                if act.get("note"):
                    fields[act["note_field"]] = _append_note("", act["note"])
                res = crm.create_account(fields)
                new_id = account_id(res)
                if not new_id:
                    raise RuntimeError(f"Create returned no id: {res}")
                vars_[act.get("save_as", "new_id")] = new_id
                log["calls"].append({"op": "POST /accounts", "body": fields, "response_id": new_id})
            elif act["op"] == "patch":
                if act.get("note"):
                    cur = crm.get_account(act["account_id"])
                    fields[act["note_field"]] = _append_note(cur.get(act["note_field"]), act["note"])
                crm.update_account(act["account_id"], fields)
                log["calls"].append({"op": f"PATCH /accounts/{act['account_id']}", "body": fields})
            done[str(idx)] = True
            db.set_status(conn, pid, "failed", api_log=log)  # checkpoint: partial progress survives a crash
        db.set_status(conn, pid, "approved", api_log=log)
        created = f" (new account {vars_['new_id']})" if "new_id" in vars_ else ""
        return True, f"Applied {len(actions)} action(s){created}"
    except StaleError as e:
        # Out of date: let the next pipeline run regenerate it with fresh evidence.
        log["error"] = str(e)
        db.set_status(conn, pid, "superseded" if not done else "failed", api_log=log)
        return False, str(e)
    except Exception as e:  # noqa: BLE001 - surface every failure to the reviewer
        log["error"] = str(e)
        db.set_status(conn, pid, "failed", api_log=log)
        return False, str(e)


def _precheck_create(crm, fields, allow_existing):
    """Never create a second account at an address that already has one (unless it's the CHOW source)."""
    street_key = next((k for k in C.FIELD_ALIASES["street"] if k in fields), None)
    zip_key = next((k for k in C.FIELD_ALIASES["zip"] if k in fields), None)
    if not street_key or not zip_key or not norm_zip(fields.get(zip_key)):
        return
    for a in crm.list_accounts(zip=norm_zip(fields[zip_key])):
        aid = account_id(a)
        if aid in allow_existing or a.get("duplicate_of_account") or a.get("chow_current_account"):
            continue
        if norm_street(a.get(street_key)) == norm_street(fields[street_key]):
            raise StaleError(f"Account {aid} ('{a.get('name')}') already exists at this address. Re-run the pipeline.")
