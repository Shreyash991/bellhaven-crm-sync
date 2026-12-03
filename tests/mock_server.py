"""Local stand-in for the Bellhaven website + CRM API, used only to test the pipeline offline.
It reproduces the traps seen on the real site: uneven pagination, one care type on the listing
but several on the detail page, label-based detail pages, plus every CRM scenario type."""
import copy
import threading

from flask import Flask, jsonify, request, abort
from werkzeug.serving import make_server

TOKEN = "test-token"

LOCATIONS = [
    # slug, name, street, city, state, zip, phone, care
    ("bellhaven-of-maplewood", "Bellhaven of Maplewood", "100 Main St", "Maplewood", "OH", "45340", "(937) 555-0101", ["Assisted Living"]),
    ("bellhaven-meadows-of-findlay", "Bellhaven Meadows of Findlay", "1800 N Blanchard St.", "Findlay", "OH", "45840", "(419) 555-0102", ["Assisted Living", "Memory Support"]),
    ("bellhaven-of-saline", "Bellhaven of Saline", "50 Ann Arbor St", "Saline", "MI", "48176", "(734) 555-0103", ["Short-Term Rehabilitation & Nursing"]),
    ("bellhaven-woods-of-toledo", "Bellhaven Woods of Toledo", "9 Oak Rd", "Toledo", "OH", "43601", "(419) 555-0104", ["Memory Support"]),
    ("bellhaven-of-goshen", "Bellhaven of Goshen", "22 Elm Ave", "Goshen", "IN", "46526", "(574) 555-0105", ["Assisted Living"]),
    ("bellhaven-of-erie", "Bellhaven of Erie", "77 Lake Shore Dr", "Erie", "PA", "16501", "(814) 555-0106", ["Assisted Living"]),
    ("bellhaven-of-toledo", "Bellhaven of Toledo", "400 Lake Dr", "Toledo", "OH", "43602", "(419) 555-0107", ["Assisted Living"]),
    ("bellhaven-of-lansing", "Bellhaven of Lansing", "5 Pine St", "Lansing", "MI", "48933", "(517) 555-0108", ["Assisted Living"]),
]
PAGES = [LOCATIONS[0:4], LOCATIONS[4:6], LOCATIONS[6:8]]  # uneven pages


def acct(id, name, parent, street="", city="", state="", zip="", phone="", status="Active", rev=0, ar=0, care=None, **kw):
    a = {"id": id, "name": name, "parent_id": parent, "status": status, "street": street, "city": city,
         "state": state, "zip": zip, "phone": phone, "care_offerings": care, "lifetime_revenue": rev,
         "outstanding_ar": ar, "duplicate_of_account": None, "chow_current_account": None, "note": ""}
    a.update(kw)
    return a


SEED = [
    acct("A100", "Bellhaven Senior Living", None),
    acct("A101", "Bellhaven Senior Living LLC", None),
    acct("A200", "Crestview Health Partners", None),
    acct("A001", "Bellhaven of Maplewood", "A100", "100 Main Street", "Maplewood", "Ohio", "45340", "937-555-0101", care="Assisted Living"),
    acct("A002", "Meadows of Findlay Care Center", "A100", "1800 North Blanchard Street", "Findlay", "OH", "45840-1234", "(419) 555-0102", care="Assisted Living"),
    acct("A003", "Bellhaven of Saline", "A200", "50 Ann Arbor Street", "Saline", "MI", "48176", "734.555.0103", care="Short-Term Rehabilitation & Nursing"),
    acct("A004", "Woods of Toledo Memory Care", "A200", "9 Oak Road", "Toledo", "OH", "43601", "419-555-0104", rev=120000, ar=3500, care="Memory Support"),
    acct("A005", "Bellhaven of Goshen", "A100", "22 Elm Avenue", "Goshen", "IN", "46526", "574-555-0105", rev=5000, care="Assisted Living"),
    acct("A006", "Bellhaven Goshen", "A100", "22 Elm Ave Suite 1", "Goshen", "IN", "46526", "", care="Assisted Living"),
    acct("A007", "Goshen Assisted Living", "A200", "22 Elm Ave", "Goshen", "IN", "46526", "", rev=9000, ar=400),
    acct("A008", "Pinecrest of Lansing", "A101", "5 Pine St", "Lansing", "MI", "48901", "517-555-0108", rev=2000, ar=0, care="Assisted Living"),
    acct("A009", "Bellhaven of Lima", "A100", "10 Elm St", "Lima", "OH", "45801", "", rev=100, ar=50),
    acct("A010", "Toledo Senior Living", "A200", "999 Other Rd", "Toledo", "OH", "43604", ""),
    acct("A011", "Sunrise Acres", "A200", "1 Sun Way", "Dayton", "OH", "45402", ""),
    acct("A012", "Bellhaven Maplewood (old)", "A100", "100 Main St", "Maplewood", "OH", "45340", "", status="Inactive", duplicate_of_account="A001"),
]

app = Flask(__name__)
import logging; logging.getLogger("werkzeug").setLevel(logging.ERROR)
STATE = {"accounts": copy.deepcopy(SEED), "next": 900}
NAV = '<nav><a href="/">Home</a> <a href="/communities">Communities</a><ul><li>Careers</li></ul></nav>'
FOOT = '<footer><ul><li>Assisted Living info</li></ul>© Bellhaven</footer>'


def reset():
    STATE["accounts"] = copy.deepcopy(SEED)
    STATE["next"] = 900


@app.get("/communities")
def listing():
    page = int(request.args.get("page", 1))
    if page > len(PAGES):
        return f"<html><body>{NAV}<main><h1>Our Communities</h1><p>No communities.</p></main></body></html>"
    items = "".join(f'<li class="card"><a href="/communities/{s}">{n}</a><span>{c}, {st}</span><span>{care[0]}</span></li>'
                    for s, n, _, c, st, _, _, care in PAGES[page - 1])
    nxt = f'<a href="?page={page + 1}">Next →</a>' if page < len(PAGES) else ""
    return (f"<html><body>{NAV}<main><h1>Our Communities</h1><p>Page {page} of {len(PAGES)} · "
            f"{len(LOCATIONS)} communities listed</p><ul>{items}</ul>{nxt}</main>{FOOT}</body></html>")


@app.get("/communities/<slug>")
def detail(slug):
    loc = next((l for l in LOCATIONS if l[0] == slug), None)
    if not loc:
        abort(404)
    _, name, street, city, st, z, ph, care = loc
    cares = "".join(f"<li>{c}</li>" for c in care)
    return (f"<html><body>{NAV}<main><h1>{name}</h1><div class='grid'>"
            f"<div><h4>Address</h4><p>{street}</p><p>{city}, {st} {z}</p></div>"
            f"<div><h4>Care Offerings</h4><ul>{cares}</ul></div>"
            f"<div><h4>Phone</h4><p>{ph}</p></div><div><h4>Administrator</h4><p>Pat Doe</p></div>"
            f"</div></main>{FOOT}</body></html>")


def _auth():
    if request.headers.get("Authorization") != f"Bearer {TOKEN}":
        abort(401)


@app.get("/api/v1/me")
def me():
    _auth()
    return jsonify({"candidate": "test"})


@app.get("/api/v1/accounts")
def list_accounts():
    _auth()
    rows = STATE["accounts"]
    for f in ("zip", "city", "state", "street", "parent_id"):
        v = request.args.get(f, "")
        if v:
            rows = [a for a in rows if v.lower() in str(a.get(f) or "").lower()]
    q = request.args.get("q", "").lower()
    if q:
        rows = [a for a in rows if q in a["name"].lower()]
    page, ps = int(request.args.get("page", 1)), int(request.args.get("page_size", 50))
    return jsonify({"items": rows[(page - 1) * ps: page * ps], "total": len(rows), "page": page, "page_size": ps})


def _find(aid):
    a = next((a for a in STATE["accounts"] if a["id"] == aid), None)
    if not a:
        abort(404)
    return a


@app.get("/api/v1/accounts/<aid>")
def get_account(aid):
    _auth()
    return jsonify(_find(aid))


def _validate(body):
    if "status" in body and body["status"] not in ("Active", "Inactive", "Needs Review"):
        abort(422)
    for k in ("parent_id", "duplicate_of_account", "chow_current_account"):
        if body.get(k) and not any(a["id"] == body[k] for a in STATE["accounts"]):
            abort(422)


@app.patch("/api/v1/accounts/<aid>")
def patch(aid):
    _auth()
    a = _find(aid)
    body = request.get_json()
    _validate(body)
    a.update(body)
    return jsonify(a)


@app.post("/api/v1/accounts")
def create():
    _auth()
    body = request.get_json()
    _validate(body)
    STATE["next"] += 1
    a = acct(f"A{STATE['next']}", body.get("name"), None)
    a.update(body)
    STATE["accounts"].append(a)
    return jsonify(a), 201


class Server(threading.Thread):
    def __init__(self, port=8765):
        super().__init__(daemon=True)
        self.srv = make_server("127.0.0.1", port, app)

    def run(self):
        self.srv.serve_forever()

    def stop(self):
        self.srv.shutdown()
