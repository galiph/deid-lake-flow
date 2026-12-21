"""A column that points to a twin of the root (the same rows in another table) points to the root."""
from deidlake.understand import colevidence as CE

ROOT = {"table": "MY_DB.MY_SCHEMA.VISIT", "column": "VISIT_ID", "twins": ["MY_DB.MY_SCHEMA.VISIT_BILLING"]}


def test_root_copy_and_twin():
    assert CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "VISIT", "VISIT_ID"))
    assert CE._is_root(ROOT, ("MY_DB", "OTHER_SCHEMA", "VISIT", "VISIT_ID"))
    assert CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "VISIT_BILLING", "VISIT_ID"))
    assert not CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "VISIT_BILLING", "BILL_ID"))
    assert not CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "PROCEDURE", "VISIT_ID"))
