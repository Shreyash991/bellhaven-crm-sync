"""End-to-end test against the local mock:  python tests/test_end_to_end.py"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ.update(BH_BASE_URL="http://127.0.0.1:8765", BH_TOKEN="test-token", BH_DB_PATH=os.path.join(tmp, "state.db"),
                  BH_DATA_DIR=os.path.join(tmp, "data"), BH_REQUEST_DELAY="0", NO_PROXY="127.0.0.1,localhost")

import mock_server  # noqa: E402
import db  # noqa: E402
import pipeline  # noqa: E402
from apply import apply_proposal  # noqa: E402

srv = mock_server.Server()
srv.start()
acc = lambda i: next(a for a in mock_server.STATE["accounts"] if a["id"] == i)  # noqa: E731

# ---- run 1
s1 = pipeline.run(verbose=True)
conn = db.connect()
rows = conn.execute("SELECT id, type, title, status FROM proposals ORDER BY id").fetchall()
print("\nRun 1 proposals:")
for r in rows:
    print(f"  #{r['id']:2d} {r['type']:16s} {r['title']}")
types = sorted(r["type"] for r in rows)
assert s1["locations"] == 8, s1
expected_types = sorted(["update", "reparent", "chow", "duplicate", "chow_link", "create", "create",
                         "reparent", "update", "orphan", "parent_duplicate"])
assert types == expected_types, types

# app renders
import app as review_app  # noqa: E402
client = review_app.app.test_client()
assert client.get("/").status_code == 200
assert client.get("/?status=all").status_code == 200

# reject one (the Lansing name/zip update), approve the rest through the app's route
reject_id = next(r["id"] for r in rows if r["type"] == "update" and "Pinecrest" in r["title"])
client.post(f"/p/{reject_id}/reject", data={"note": "test reject"})
order = ["duplicate", "chow_link", "parent_duplicate", "reparent", "chow", "update", "create", "orphan"]
for t in order:
    for r in rows:
        if r["type"] == t and r["id"] != reject_id:
            ok, msg = apply_proposal(conn, r["id"])
            print(f"  apply #{r['id']} {t}: {ok} {msg}")
            assert ok, msg

# ---- checks on end state
A = acc
assert A("A003")["parent_id"] == "A100"
assert A("A004")["parent_id"] == "A200" and A("A004")["chow_current_account"], A("A004")
assert A("A004")["note"] == "", "CHOW old account must be left exactly as is"
new = A(A("A004")["chow_current_account"])
assert new["parent_id"] == "A100" and new["name"] == "Bellhaven Woods of Toledo"
assert A("A006")["duplicate_of_account"] == "A005" and A("A006")["status"] == "Inactive"
assert A("A007")["chow_current_account"] == "A005" and A("A007")["parent_id"] == "A200"
assert A("A008")["parent_id"] == "A100" and A("A008")["name"] == "Pinecrest of Lansing"  # update was rejected
assert A("A009")["status"] == "Needs Review" and "[bh-sync]" in A("A009")["note"]
assert A("A101")["duplicate_of_account"] == "A100"
assert A("A002")["name"] == "Bellhaven Meadows of Findlay"
assert A("A010")["parent_id"] == "A200" and A("A011")["parent_id"] == "A200"
names = {a["name"] for a in mock_server.STATE["accounts"]}
assert {"Bellhaven of Erie", "Bellhaven of Toledo"} <= names

# ---- run 2: nothing already decided may come back
s2 = pipeline.run(verbose=False)
print("\nRun 2 state:", s2["state"])
assert s2["state"]["new"] == 0, s2["state"]
pending = conn.execute("SELECT COUNT(*) FROM proposals WHERE status='pending'").fetchone()[0]
assert pending == 0, pending
print("\nALL CHECKS PASSED")
srv.stop()
