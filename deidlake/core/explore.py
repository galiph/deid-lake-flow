# Not copied by tools/sync_core.py: a stand-in for the original tool's explore page module, which is not ported yet
# (see PLAN.md). It gives the core modules what they read from it: the relations file explore.json, if a run of the
# explore build made one in <work_dir>/explore/.
import json
import os

EXPLORE = "explore"
_cache = {}


def _dir(work_dir):
    return os.path.join(work_dir, EXPLORE)


def _data(work_dir):
    """explore.json (tables, edges), read again only when it changed; None when it was never built"""
    path = os.path.join(_dir(work_dir), "explore.json")
    stamp = os.path.getmtime(path) if os.path.exists(path) else None
    if _cache.get(path, (0,))[0] != stamp:
        data = None
        if stamp is not None:
            with open(path) as f:
                data = json.load(f)
        _cache[path] = (stamp, data)
    return _cache[path][1]
