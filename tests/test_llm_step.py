"""The language model step: only waiting columns with values are asked, and its log shows no name, value or error text."""
import importlib
import json
import sys


def load(tmp_path, monkeypatch):
    job = tmp_path / "job"
    job.mkdir()
    (tmp_path / "config.yaml").write_text("scope: {}\n")
    (job / "job.json").write_text(json.dumps({"config": str(tmp_path / "config.yaml"), "params": {}}))
    monkeypatch.setattr(sys, "argv", ["run", "--job", str(job)])
    sys.modules.pop("stages.review.llm.run", None)
    return importlib.import_module("stages.review.llm.run")


def test_the_log_is_quiet_and_scope_skips_empty_tables(tmp_path, monkeypatch, capsys):
    run = load(tmp_path, monkeypatch)
    capsys.readouterr()
    run.quiet("only the schemas ['MY_DB.MY_SCHEMA']: 3 columns to ask (3 of them wait for a decision), model m")
    run.quiet("[1/3] SECRET_COL: none (0.95)  9s")
    run.quiet("[2/3] SECRET_COL: failed: cannot read the answer: 'Anna Berg:\n id (1)  7s'  11s")
    run.quiet("  setGrammar not set: something")
    text = capsys.readouterr().out
    assert text.splitlines() == ["3 columns to ask (3 of them wait for a decision), model m", "[llm] 1/3 none, 9s", "[llm] 2/3 no answer, 11s"]
    base = {"database": "MY_DB", "schema": "MY_SCHEMA", "column": "C", "status": "review", "evidence": "values"}
    monkeypatch.setattr(run.review, "load", lambda: [{**base, "table": "A"}, {**base, "table": "B", "evidence": "empty"}, {**base, "table": "C", "status": "auto"}])
    assert run.tables_with_rows(lambda s, t, d: True) == {"MY_DB.MY_SCHEMA": ["A"]}
    from stages.review.llm.progress import parse
    out = {}
    parse(text.splitlines() + ["[llm] 2 columns asked: {'none': 1}"], {}, out)
    assert out["progress"]["done"] == 2 and out["result"].startswith("2 columns asked")


def test_a_few_columns_come_from_different_tables(tmp_path, monkeypatch):
    run = load(tmp_path, monkeypatch)

    def item(column, *tables, **kw):
        return {"column": column, "status": "review", "decision": "",
                "tables": [{"database": "MY_DB", "schema": "MY_SCHEMA", "table": t} for t in tables], **kw}

    items = [item("A1", "A"), item("A2", "A"), item("A3", "A", "B"), item("DONE", "C"), item("C1", "C"), item("AUTO", "D", status="auto"),
             item("OUT", "E"), item("B1", "B")]
    order = [it["column"] for it in run.spread(items, lambda s, t, d: t != "E", {"DONE"})]
    assert order[:5] == ["A1", "A3", "C1", "A2", "B1"] and set(order[5:]) == {"DONE", "AUTO", "OUT"}
