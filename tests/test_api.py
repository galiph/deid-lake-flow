"""API smoke test against a fake work dir (tools/make_demo.py): review actions, never drop, the tables page, a job.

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
