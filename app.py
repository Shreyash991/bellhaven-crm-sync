"""Review app. Run:  python app.py   then open http://127.0.0.1:8000

Reviewers see each proposed change with its evidence and approve or reject it.
Only an approval triggers CRM writes (via apply.py). Nothing writes without approval.
"""
import json
import subprocess
import sys

from flask import Flask, redirect, render_template_string, request, url_for, flash

import config as C
import db
from apply import apply_proposal
from normalize import norm_text, norm_street, norm_state, norm_zip, norm_phone, care_set

NORM = {"street": norm_street, "state": norm_state, "zip": norm_zip, "phone": norm_phone,
        "care": lambda v: sorted(care_set(v))}

app = Flask(__name__)
app.secret_key = "bh-review-local"

TYPE_LABEL = {
    "update": "Field update", "reparent": "Re-parent", "chow": "CHOW (SOP)", "chow_link": "CHOW link (SOP)",
    "create": "New account", "duplicate": "Duplicate", "orphan": "Not on website", "parent_duplicate": "Duplicate parent",
}
TYPE_ORDER = ["chow", "chow_link", "reparent", "duplicate", "parent_duplicate", "update", "create", "orphan"]
COMPARE_FIELDS = [("name", "name"), ("street", "street"), ("city", "city"), ("state", "state"), ("zip", "zip"),
                  ("phone", "phone"), ("care", "care_offerings"), ("status", None), ("parent", None)]


def crm_link(acc_id):
    return C.CRM_ACCOUNT_URL_TEMPLATE.format(id=acc_id) if C.CRM_ACCOUNT_URL_TEMPLATE and acc_id else None


def view(row):
    ev = json.loads(row["evidence"] or "{}")
    crm = ev.get("crm") or ev.get("this_account")
    site = ev.get("website") or {}
    compare = []
    if site and crm:
        for logical, site_key in COMPARE_FIELDS:
            if logical == "parent":
                cur = ev.get("current_parent") or ev.get("this_parent")
                if isinstance(cur, str):
                    compare.append(("parent", cur, ev.get("target_parent") or "", cur != ev.get("target_parent")))
                continue
            cv = crm.get(logical)
            sv = site.get(site_key) if site_key else None
            if isinstance(sv, list):
                sv = ", ".join(sv)
            if isinstance(cv, list):
                cv = ", ".join(map(str, cv))
            if cv is None and sv is None:
                continue
            n = NORM.get(logical, norm_text)
            compare.append((logical, cv, sv, bool(sv) and n(cv or "") != n(sv or "")))
    log = json.loads(row["api_log"]) if row["api_log"] else {}
    new_id = (log.get("vars") or {}).get("new_id")
    return {
        "new_id": new_id, "new_url": crm_link(new_id),
        "row": row, "ev": ev, "crm": crm, "site": site, "compare": compare,
        "actions": json.dumps(json.loads(row["actions"] or "[]"), indent=2),
        "api_log": json.dumps(json.loads(row["api_log"]), indent=2) if row["api_log"] else None,
        "crm_url": crm_link(row["account_id"]), "label": TYPE_LABEL.get(row["type"], row["type"]),
    }


PAGE = """
<!doctype html><html><head><meta charset="utf-8"><title>Bellhaven CRM review</title>
<style>
 body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f5f6f8;color:#1d2330}
 header{background:#1f3a5f;color:#fff;padding:14px 24px;display:flex;align-items:center;gap:20px;flex-wrap:wrap}
 header h1{font-size:18px;margin:0} header a{color:#cfe0ff}
 .wrap{max-width:1150px;margin:0 auto;padding:16px 24px}
 .tabs a{display:inline-block;padding:6px 10px;margin:2px;border-radius:6px;background:#e4e8ef;color:#1d2330;text-decoration:none;font-size:13px}
 .tabs a.on{background:#1f3a5f;color:#fff}
 .card{background:#fff;border:1px solid #dde2ea;border-radius:10px;padding:14px 16px;margin:12px 0}
 .card h3{margin:0 0 6px;font-size:16px}
 .badge{display:inline-block;font-size:11px;padding:2px 8px;border-radius:10px;margin-right:6px;background:#e4e8ef}
 .t-chow,.t-chow_link{background:#ffe2c6}.t-reparent{background:#dbe8ff}.t-duplicate,.t-parent_duplicate{background:#f3d9ff}
 .t-create{background:#d6f5df}.t-orphan{background:#ffd9d9}.t-update{background:#fff3c4}
 .c-strong{background:#c9f0d3}.c-medium{background:#ffe9a8}
 .s-approved{background:#c9f0d3}.s-rejected{background:#f6c9c9}.s-failed{background:#ffb3b3}.s-superseded{background:#ddd}
 table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0}
 td,th{border:1px solid #e3e6ec;padding:4px 8px;text-align:left;vertical-align:top}
 th{background:#f0f2f6} tr.diff td{background:#fff6d6}
 .sop{border-left:4px solid #e07b00;background:#fff4e8;padding:8px 10px;margin:8px 0;font-size:13px}
 .sop.ok{border-color:#2e8b57;background:#eefaf2}
 .muted{color:#6b7280;font-size:12px} ul{margin:4px 0 4px 18px;padding:0;font-size:13px}
 pre{background:#0f172a;color:#d8e1f0;padding:8px;border-radius:6px;font-size:11.5px;overflow:auto;max-height:260px}
 .btns{display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap}
 button{border:0;border-radius:6px;padding:7px 14px;cursor:pointer;font-weight:600}
 .ap{background:#1f8a4c;color:#fff}.rj{background:#c0392b;color:#fff}.rt{background:#1f3a5f;color:#fff}
 input[type=text]{padding:6px;border:1px solid #ccd;border-radius:6px;width:280px}
 .flash{background:#e8f1ff;border:1px solid #b9d3ff;padding:8px 12px;border-radius:6px;margin:8px 0;font-size:13px}
</style></head><body>
<header><h1>Bellhaven → CRM review queue</h1>
 <span class="muted" style="color:#cfe0ff">canonical parent: {{ parent or 'n/a' }}</span>
 <form method="post" action="{{ url_for('run_pipeline') }}" style="margin-left:auto"><button class="rt">Run pipeline now</button></form>
</header>
<div class="wrap">
 {% for m in get_flashed_messages() %}<div class="flash">{{ m }}</div>{% endfor %}
 <div class="tabs">Status:
  {% for s in ['pending','approved','rejected','failed','superseded','all'] %}
   <a class="{{ 'on' if s==status }}" href="{{ url_for('index', status=s, type=type) }}">{{ s }} ({{ counts.get(s,0) }})</a>{% endfor %}
 </div>
 <div class="tabs">Type: <a class="{{ 'on' if not type }}" href="{{ url_for('index', status=status) }}">all</a>
  {% for t in type_order %}<a class="{{ 'on' if t==type }}" href="{{ url_for('index', status=status, type=t) }}">{{ labels[t] }} ({{ tcounts.get(t,0) }})</a>{% endfor %}
 </div>
 {% if not items %}<p class="muted">Nothing here.</p>{% endif %}
 {% for v in items %}{% set r = v.row %}{% set ev = v.ev %}
 <div class="card" id="p{{ r.id }}">
  <span class="badge t-{{ r.type }}">{{ v.label }}</span>
  {% if r.confidence and r.confidence!='n/a' %}<span class="badge c-{{ r.confidence }}">{{ r.confidence }} match</span>{% endif %}
  <span class="badge s-{{ r.status }}">{{ r.status }}</span>
  <span class="muted">#{{ r.id }} · created {{ r.created_at }}{% if r.decided_at %} · decided {{ r.decided_at }} by {{ r.decided_by }}{% endif %}</span>
  <h3>{{ r.title }}</h3>
  <div>{{ r.summary }}</div>
  {% if v.site.url %}<div class="muted">Website: <a href="{{ v.site.url }}" target="_blank">{{ v.site.url }}</a>
    {% if r.account_id %} · CRM account <b>{{ r.account_id }}</b>{% if v.crm_url %} (<a href="{{ v.crm_url }}" target="_blank">open</a>){% endif %}{% endif %}</div>
  {% elif r.account_id %}<div class="muted">CRM account <b>{{ r.account_id }}</b>{% if v.crm_url %} (<a href="{{ v.crm_url }}" target="_blank">open</a>){% endif %}</div>{% endif %}
  {% if v.new_id %}<div class="muted">New account created: <b>{{ v.new_id }}</b>{% if v.new_url %} (<a href="{{ v.new_url }}" target="_blank">open</a>){% endif %}</div>{% endif %}

  {% if ev.diffs %}<table><tr><th>Field</th><th>CRM now</th><th>Proposed (website)</th></tr>
   {% for d in ev.diffs %}<tr class="diff"><td>{{ d.field }}</td><td>{{ d.current }}</td><td>{{ d.proposed }}</td></tr>{% endfor %}</table>
  {% elif v.compare %}<table><tr><th>Field</th><th>CRM</th><th>Website / target</th></tr>
   {% for f,c,s,diff in v.compare %}<tr class="{{ 'diff' if diff }}"><td>{{ f }}</td><td>{{ c if c is not none }}</td><td>{{ s if s is not none }}</td></tr>{% endfor %}</table>
  {% elif v.site %}<table><tr><th>Website field</th><th>Value</th></tr>
   {% for k in ['name','street','city','state','zip','phone','care_offerings','administrator'] %}<tr><td>{{ k }}</td><td>{{ v.site[k]|join(', ') if v.site[k] is iterable and v.site[k] is not string else v.site[k] }}</td></tr>{% endfor %}</table>
  {% endif %}

  {% if ev.sop %}<div class="sop {{ '' if ev.sop.preserve_old_account else 'ok' }}"><b>Billing SOP:</b>
   lifetime_revenue = {{ '{:,.2f}'.format(ev.sop.lifetime_revenue) }} · outstanding_ar = {{ '{:,.2f}'.format(ev.sop.outstanding_ar) }}
   → <b>{{ ev.sop.branch }}</b><br><span class="muted">{{ ev.sop.rule }}</span></div>{% endif %}

  {% if ev.match %}<div><b>Why matched</b> ({{ ev.match.level }}, score {{ ev.match.score }}):<ul>{% for x in ev.match.reasons %}<li>{{ x }}</li>{% endfor %}</ul></div>{% endif %}
  {% if ev.survivor %}<div><b>Surviving account:</b> {{ ev.survivor.id }} – {{ ev.survivor.name }} (status {{ ev.survivor.status }})</div>{% endif %}
  {% if ev.candidates %}<div><b>Possible existing accounts:</b><ul>{% for c in ev.candidates %}
     <li>{{ c.account.id }} – {{ c.account.name }} ({{ c.account.street }}, {{ c.account.city }}) under {{ c.parent_name }} · {{ c.level }} {{ c.score }}{% if c.assigned_to %} · already matched to {{ c.assigned_to }}{% endif %}</li>{% endfor %}</ul></div>{% endif %}
  {% if ev.closest_website_locations %}<div><b>Closest website communities:</b><ul>{% for c in ev.closest_website_locations %}<li>{{ c.location }} – {{ c.level }} {{ c.score }}: {{ c.reasons|join('; ') }}</li>{% endfor %}</ul></div>
  {% elif r.type=='orphan' %}<div class="muted">No website community resembles this account.</div>{% endif %}
  {% if ev.children_of_this %}<div><b>Children of this parent:</b> {{ ev.children_of_this|join(', ') }}</div>{% endif %}
  {% if ev.notes %}<ul>{% for n in ev.notes %}<li>{{ n }}</li>{% endfor %}</ul>{% endif %}

  <details><summary class="muted">API calls that run on approval</summary><pre>{{ v.actions }}</pre></details>
  {% if v.api_log %}<details {{ 'open' if r.status=='failed' }}><summary class="muted">API log</summary><pre>{{ v.api_log }}</pre></details>{% endif %}
  {% if r.decision_note %}<div class="muted">Reviewer note: {{ r.decision_note }}</div>{% endif %}

  <div class="btns">
  {% if r.status in ('pending','failed') %}
   <form method="post" action="{{ url_for('approve', pid=r.id) }}"><input type="hidden" name="back" value="{{ request.full_path }}">
     <button class="ap">{{ 'Retry' if r.status=='failed' else 'Approve & write to CRM' }}</button></form>
   <form method="post" action="{{ url_for('reject', pid=r.id) }}" style="display:flex;gap:6px"><input type="hidden" name="back" value="{{ request.full_path }}">
     <input type="text" name="note" placeholder="reason (optional)"><button class="rj">Reject</button></form>
  {% elif r.status=='rejected' %}
   <form method="post" action="{{ url_for('reopen', pid=r.id) }}"><input type="hidden" name="back" value="{{ request.full_path }}"><button>Re-open</button></form>
  {% endif %}
  </div>
 </div>
 {% endfor %}
</div></body></html>
"""


@app.route("/")
def index():
    status = request.args.get("status", "pending")
    ptype = request.args.get("type") or None
    conn = db.connect()
    q, args = "SELECT * FROM proposals WHERE 1=1", []
    if status != "all":
        q += " AND status=?"
        args.append(status)
    if ptype:
        q += " AND type=?"
        args.append(ptype)
    rows = conn.execute(q + " ORDER BY id", args).fetchall()
    rows.sort(key=lambda r: (TYPE_ORDER.index(r["type"]) if r["type"] in TYPE_ORDER else 99, r["id"]))
    counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM proposals GROUP BY status")}
    counts["all"] = sum(counts.values())
    tq = "SELECT type, COUNT(*) n FROM proposals" + ("" if status == "all" else " WHERE status=?") + " GROUP BY type"
    tcounts = {r["type"]: r["n"] for r in conn.execute(tq, [] if status == "all" else [status])}
    last = conn.execute("SELECT stats FROM runs WHERE stats IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    parent = None
    if last:
        cp = json.loads(last["stats"]).get("canonical_parent") or {}
        parent = f"{cp.get('name')} ({cp.get('id')})"
    return render_template_string(PAGE, items=[view(r) for r in rows], status=status, type=ptype, counts=counts,
                                  tcounts=tcounts, labels=TYPE_LABEL, type_order=TYPE_ORDER, parent=parent)


def _back():
    return redirect(request.form.get("back") or url_for("index"))


@app.post("/p/<int:pid>/approve")
def approve(pid):
    conn = db.connect()
    ok, msg = apply_proposal(conn, pid)
    flash(f"#{pid}: {'✅ ' if ok else '❌ '}{msg}")
    return _back()


@app.post("/p/<int:pid>/reject")
def reject(pid):
    conn = db.connect()
    row = db.get(conn, pid)
    if row and row["status"] in ("pending", "failed"):
        db.set_status(conn, pid, "rejected", note=request.form.get("note") or None)
        flash(f"#{pid}: rejected (will not be proposed again)")
    return _back()


@app.post("/p/<int:pid>/reopen")
def reopen(pid):
    conn = db.connect()
    conn.execute("UPDATE proposals SET status='pending', decided_at=NULL, decided_by=NULL WHERE id=? AND status='rejected'", (pid,))
    conn.commit()
    flash(f"#{pid}: re-opened")
    return _back()


@app.post("/run")
def run_pipeline():
    res = subprocess.run([sys.executable, "pipeline.py"], capture_output=True, text=True)
    if res.returncode != 0:
        flash("Pipeline failed: " + (res.stderr or res.stdout)[-600:])
    else:
        try:
            s = json.loads(res.stdout)
            flash(f"Pipeline run {s.get('run_id')}: {s.get('locations')} locations, {s.get('crm_accounts')} accounts, "
                  f"state {s.get('state')}")
        except ValueError:
            flash("Pipeline finished.")
    return redirect(url_for("index"))


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 8000))
    print(f"Review app running at http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False)
