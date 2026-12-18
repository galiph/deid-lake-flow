"""API smoke test against the fake database of tools/make_demo.py: relations and roots, review actions, never drop,
the tables page, a job.

    pip install pytest httpx && pytest -q tests
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    os.environ["DEIDLAKE_HOME"] = str(home)
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_demo.py")], check=True, env=dict(os.environ))
    sys.path.insert(0, str(ROOT))
    from fastapi.testclient import TestClient
    from server.main import app
    return TestClient(app)


def wait(client, name, timeout=60):
    for _ in range(timeout * 4):
        j = client.get(f"/api/jobs/{name}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.25)
    raise TimeoutError(name)


def test_understand(client):
    """the demo database: relations from a declared key, from names + values, and from values alone (T_0412.C2)"""
    j = client.post("/api/stages/relations/start", json={"params": {}}).json()
    assert wait(client, j["name"])["status"] == "done"
    d = client.get("/api/understand").json()
    best = {r["id"] for r in d["relations"] if r["best"] and r["confidence"] >= d["accept"]}
    p = "MY_DB.MY_SCHEMA."
    assert {f"{p}ENCOUNTER.PATIENT_ID > {p}PATIENT.PATIENT_ID", f"{p}T_0412.C2 > {p}PATIENT.PATIENT_ID",
            f"{p}LAB_RESULT.ENCOUNTER_ID > {p}ENCOUNTER.ENCOUNTER_ID", f"{p}ENCOUNTER.DEPT_CD > {p}DEPT.DEPT_CD"} == best
    assert any("values differ" in r["evidence"] and r["child"][2:] == ["LAB_RESULT", "PATIENT_ID"] for r in d["relations"])
    g = d["graph"]
    assert g["roots"]["patient"]["current"]["table"] == f"{p}PATIENT"
    assert g["roots"]["visit"]["current"]["table"] == f"{p}ENCOUNTER"
    rid = f"{p}T_0412.C2 > {p}PATIENT.PATIENT_ID"
    client.post("/api/understand/action", json={"action": "relation", "id": rid, "decision": "rejected"})
    assert f"{p}T_0412" in client.get("/api/understand").json()["graph"]["unreached"]
    client.post("/api/understand/action", json={"action": "relation", "id": rid, "decision": None})


def test_flow(client):
    assert client.get("/api/review/items").json()["empty"]
    j = client.post("/api/stages/classify/start", json={"params": {}}).json()
    assert wait(client, j["name"])["status"] == "done"
    items = client.get("/api/review/items").json()["items"]
    todo = [i["column"] for i in items if i["status"] == "review"]
    assert todo
    assert client.post("/api/review/action", json={"action": "decide", "column": todo[0], "decision": "drop"}).status_code == 400
    for c in todo:
        assert client.post("/api/review/action", json={"action": "decide", "column": c, "decision": "masked"}).status_code == 200
    assert "approved" in client.post("/api/review/action", json={"action": "approve"}).json()["message"]
    client.post("/api/review/action", json={"action": "build_map"})
    tables = client.get("/api/tables").json()["tables"]
    assert {t["state"] for t in tables} == {"ready for deid"}
    assert all(t["map"] == "up to date" for t in tables)
    detail = client.get("/api/review/detail", params={"column": todo[0]}).json()
    assert detail["head"] and detail["tables"]

    # a finished Run whose compare found a PHI column not changed: marked on the review page (no values in it)
    t = tables[0]
    col = next(i["column"] for i in items if t["id"] in i["tables"])
    sys.path.insert(0, str(ROOT / "deidlake" / "core"))
    import board
    from deidlake import config
    from deidlake.tables import write_result
    res = {"result": "ok", "compare": {"columns": [{"column": col, "entity": "masked", "changed_pct": 0.0, "note": "", "flag": "NOT CHANGED"}]}}
    res["problems"] = board.problems(res)
    write_result(config.load()["work_dir"], (t["database"], t["schema"], t["table"]), res)
    item = next(i for i in client.get("/api/review/items").json()["items"] if i["column"] == col)
    assert item["run_problem"][item["tables"].index(t["id"])].startswith("not changed: masked")
