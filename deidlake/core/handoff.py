# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
The round trip with the people who run the tool on the real data, on their own machine (we do
not see that data). Our side makes a handoff file with the maps; their side (client.py, the
client app) imports it, profiles the real tables, writes a check report, runs deid and writes a
verify report. The reports hold names, counts, shares and value shapes, never values; they come
back to us.

Our side:
    python ~/deid_lake/extras.py handoff          # -> ~/deid_lake/handoff/handoff_<time>.zip
    import handoff; handoff.show("/path/to/check_<time>.zip")      # read a report they sent

The handoff file holds real table and column names and our date shift (their side does not choose
one): send it through a channel that may carry them, never through the gist.
"""

import csv
import glob
import io
import json
import os
import re
import time
import zipfile
from collections import Counter, defaultdict

from discover import WORK_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "handoff")             # our side: the handoff files we make
REPORTS = "reports"                             # their side: <work_dir>/reports/check_*.zip, verify_*.zip
VERSION = 1
NOT_PHI = ("", "none")
# shares of the values that make a column PHI whatever the map says (see check())
STRONG = {"ssn": 0.2, "email": 0.2, "phone": 0.5, "date": 0.8, "timestamp": 0.8, "person": 0.5}
# "person" is a guess from the shape ("Last, First" also fits "Alert, Oriented"): a column approved as not PHI
# after looking at its values only WARNs for it; the exact patterns (ssn, email, phone, dates) still BLOCK
GUESSED = {"person"}
# leftovers after deid (see verify()): a not-PHI column whose values look like these
LEFT = {"ssn": re.compile(r"\d{3}-\d{2}-\d{4}"), "email": re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}"),
        "phone": re.compile(r"(\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}"),
        "date": re.compile(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?)?"),
        "person": re.compile(r"[A-Z][a-z]+(?:[- ][A-Z][a-z]+)?, [A-Z][a-z]+( [A-Z]\.?)?")}
LEFT_SHARE = {"ssn": 0.01, "email": 0.01, "phone": 0.05, "date": 0.2, "person": 0.2}
VERIFY_ROWS = 200_000    # rows read per table for the leftover scan


def _stamp():
    return time.strftime("%Y%m%d_%H%M%S")


# ---------------------------------------------------------------------------
# our side
# ---------------------------------------------------------------------------
def _ours(work_dir):
    """What a handoff file holds, from our work folder: (maps {(db, schema): {table: {column: entity}}},
    chosen tables {db: {schema: [tables]}}, related groups, {db.schema.table.column: what the profile saw})."""
    import review

    maps = {}
    for m in sorted(glob.glob(os.path.join(work_dir, "mapping", "*", "*", "deid_map.json"))):
        with open(m) as f:
            maps[tuple(m.split(os.sep)[-3:-1])] = json.load(f)
    if not maps:
        raise RuntimeError("no deid_map.json yet: press Build map in the review app first")
    selected = {}
    path = os.path.join(work_dir, "tables_selected.json")
    if os.path.exists(path):
        with open(path) as f:
            selected = json.load(f)
    rows = review.load(work_dir)
    seen = {f"{r['database']}.{r['schema']}.{r['table']}.{r['column']}": r.get("evidence") or "" for r in rows}
    groups = [[list(k) for k in g["members"]] for g in review.related_groups(work_dir, rows) or []]
    return maps, selected, groups, seen


def _shift_file():
    """The date shift of this side: ours next to the tool, theirs under DEID_LAKE_HOME (as deid.SHIFT_FILE)."""
    return os.path.join(os.environ.get("DEID_LAKE_HOME") or HERE, "shift.json")


def _our_shift():
    """The date shift we decided (deid.set_shift on our side); it goes in the handoff file, never printed."""
    path = _shift_file()
    if not os.path.exists(path):
        raise RuntimeError("no date shift saved on our side yet: run deid.set_shift(MY_DAYS, MY_SECONDS) once, then make the handoff")
    with open(path) as f:
        shift = json.load(f)
    if set(shift) != {"days", "seconds"} or not all(isinstance(v, int) and not isinstance(v, bool) for v in shift.values()):
        raise RuntimeError(f"{path} does not hold whole days and seconds")
    return shift


CONNECTION_TEMPLATE = "connection.env.template"
CONNECTION_NAMES = ("account", "user", "password", "role", "warehouse")    # when our side has no settings to copy the names of


def _connection_template():
    """The names of our Snowflake settings with empty values: their side fills them in (client app, Setup)."""
    try:
        import connection
        names = sorted(connection.load()) or list(CONNECTION_NAMES)
    except Exception:
        names = list(CONNECTION_NAMES)
    lines = ["# the Snowflake settings of this machine: one value after each =, no quotes needed",
             "# (or fill them in on the client app, Setup). Readable by its owner only."]
    return "\n".join(lines + [f"SNOWFLAKE_{n.upper()}=" for n in names]) + "\n"


def _approvals(work_dir):
    """{"DB.SCHEMA.TABLE.COLUMN": entity} of the approved columns of our side: the check report on their
    side WARNs instead of BLOCKing where we approved a column as not PHI against the value rules."""
    import review
    return {f"{t}.{c}": e or "" for t, cols in review.read_approved(work_dir).items() for c, e in cols.items()}


def _write(path, maps, selected, groups, seen, note="", approved=None):
    tables = sum(len(m) for m in maps.values())
    shift = _our_shift()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb"):    # it holds the shift: this user only
        pass
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("shift.json", json.dumps(shift))
        z.writestr(CONNECTION_TEMPLATE, _connection_template())    # names only, never our values
        for (db, schema), table_maps in maps.items():
            z.writestr(f"mapping/{db}/{schema}/deid_map.json", json.dumps(table_maps, indent=4))
        if selected:
            z.writestr("tables_selected.json", json.dumps(selected, indent=1))
        z.writestr("related.json", json.dumps(groups))
        z.writestr("seen.json", json.dumps(seen))
        z.writestr("approved.json", json.dumps(approved or {}))
        z.writestr("handoff.json", json.dumps({"version": VERSION, "made": time.strftime("%Y-%m-%d %H:%M"),
                                               "maps": len(maps), "tables": tables, "groups": len(groups), "note": note,
                                               "shift": True, "name": os.path.basename(path)}))
    return tables


def export(work_dir=WORK_DIR, out_dir=OUT, say=print):
    """
    Write the handoff file: the deid maps of every schema (build_map() first), the list of chosen
    tables, the related columns (for the check after deid), what our profile saw of each column
    and the date shift we decided (their side does not choose it).
    """
    maps, selected, groups, seen = _ours(work_dir)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"handoff_{_stamp()}.zip")
    tables = _write(path, maps, selected, groups, seen, approved=_approvals(work_dir))
    say(f"handoff: {len(maps)} schema maps, {tables} tables, {len(groups)} groups of related columns -> {path}")
    say("it holds real table and column names and the date shift: send it through a channel that may carry them, not the gist")
    return path


# ---------------------------------------------------------------------------
# test handoffs: on a machine where both sides read the same database the reports would find
# nothing, so a test handoff has differences planted on purpose, and an answer key (kept on our
# side) says what the reports must find. grade() compares a report with the key.
# ---------------------------------------------------------------------------
SMALL = 200_000      # tables up to this many rows are used for a test (deid of them is quick)
TEST_COLUMN = "ZZ_DEID_TEST_COLUMN"


def _small_tables(work_dir, maps):
    """[(db, schema, table)] with a map, no free_text column and at most SMALL rows, smallest first."""
    import pyarrow.parquet as pq

    path = os.path.join(work_dir, "catalog", "tables.parquet")
    rows = {(t["database"], t["schema"], t["table"]): t["rows"] or 0 for t in pq.read_table(path).to_pylist()} if os.path.exists(path) else {}
    ok = [(db, schema, t) for (db, schema), tm in maps.items() for t, cols in tm.items()
          if not set(cols.values()) & {"free_text", "rule_based_free_text"} and 0 < rows.get((db, schema, t), 0) <= SMALL]
    return sorted(ok, key=lambda k: rows[k])


APPROVED_NOTE = "approved as not PHI on our side"
PHONE = re.compile(r"(\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}")    # profiler.DETECTORS["phone"]


def _real_phone(value):
    """A US phone number could be this: area code and exchange start with 2-9, and not one digit repeated
    ("0000000000", "0000012345" and "1234567890" with a 0/1 area code are numbers, not phones)."""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    return len(digits) == 10 and digits[0] in "23456789" and digits[3] in "23456789" and len(set(digits)) > 1


def _shares(prof):
    """{STRONG kind: share of the non-null values}. The phone count leaves out the most frequent values
    that have the shape of a phone but cannot be one (zero-padded amounts and codes)."""
    import classify

    nn = prof.get("non_null") or 0
    if not nn:
        return {d: 0.0 for d in STRONG}
    out = {d: (prof.get(f"n_{d}") or 0) / nn for d in STRONG if d != "person"}
    try:
        top = json.loads(prof.get("top") or "[]")
    except ValueError:
        top = []
    fake = sum(c or 0 for v, c in top if v is not None and PHONE.fullmatch(str(v).strip()) and not _real_phone(str(v)))
    out["phone"] = max(0, (prof.get("n_phone") or 0) - fake) / nn
    out["person"] = classify._person_share(prof)
    return out


def _guessed(prof):
    """The kinds that are only a guess from the shape: "person" always; "phone" when every phone-shaped
    value is digits only, no ( ) - . or space ("9999999999": amounts and ids look the same)."""
    try:
        shapes = [s for s, _ in json.loads(prof.get("shapes") or "[]") if s]
    except ValueError:
        shapes = []
    phones = [s for s in shapes if PHONE.fullmatch(s)]
    return GUESSED | ({"phone"} if phones and all(set(s) == {"9"} for s in phones) else set())


def _block_reason(r, entity, prof, approved=False):
    """Why check() would BLOCK this column (a review row, its map entity or None, its profile), or "".
    approved: we approved it as not PHI, so the value rules alone only WARN (clear PHI values still BLOCK)."""
    if entity is None:
        return ""    # a new column of the table: deid reads only the columns of the map, so it is not in the lake (check WARNs)
    if entity not in NOT_PHI:
        return ""
    nn = prof.get("non_null") or 0
    if nn:
        shares, guessed = _shares(prof), _guessed(prof)
        strong = [d for d, cut in STRONG.items() if shares[d] >= cut and not (approved and d in guessed)]
        if strong:
            return "map says not PHI, values look like " + ", ".join(strong)
    if approved:
        return ""
    if r["status"] == "auto" and r["proposed"] not in NOT_PHI and "value" in (r.get("source") or ""):
        return f"map says not PHI, the value rules say {r['proposed']}"
    if r["proposed"] == "free_text":
        return "map says not PHI, the values look like free text"
    return ""


def _approved_not_phi(approved, key):
    """key = (database, schema, table, column); approved = {"DB.SCHEMA.TABLE.COLUMN": entity}."""
    return approved.get(".".join(key), "missing") in NOT_PHI


def _would_block(key, rows, table_map, profiles, approved=None):
    return any(_block_reason(r, table_map.get(r["column"]), profiles.get(key + (r["column"],)) or {},
                             _approved_not_phi(approved or {}, key + (r["column"],))) for r in rows)


def test_export(kind="check", work_dir=WORK_DIR, out_dir=OUT, say=print):
    """
    A handoff file with differences planted on purpose, and its answer key (<file>.answers.json,
    kept here; do not load it on the client side). Only a few small tables are chosen.
      kind="check"  : differences the check report must find (step 3). These are BLOCK lines,
                      so deid does not run with this file.
          hidden PHI     a PHI column whose values are clearly PHI is set to not PHI      -> BLOCK
          missing column a column is taken out of the map                                -> BLOCK
          extra column   a column that does not exist is added to the map               -> WARN
          false date     a text column that holds no dates is set to date               -> WARN
          seen empty     a column with values is said to have had none in our profile   -> WARN
      kind="verify" : a broken join the verify report must find (step 5): one column of a group of
                      related columns gets masked instead of its entity. The check report has no
                      planted line, so deid runs; the verify report must flag the join.
    """
    import classify
    import review

    maps, _, groups, seen = _ours(work_dir)
    approved = _approvals(work_dir)
    maps = json.loads(json.dumps({"|".join(k): v for k, v in maps.items()}))    # a copy to change
    get = lambda db, schema, t: maps.get(f"{db}|{schema}", {}).get(t)
    profiles, rows = review._profiles(work_dir), review.load(work_dir)
    small = _small_tables(work_dir, {tuple(k.split("|")): v for k, v in maps.items()})
    # tables our own profile already says the check report would BLOCK (a column the map leaves out,
    # free text or PHI values in a not-PHI column) would hide the planted differences: left out
    noisy = {key for key in small if _would_block(key, [r for r in rows if (r["database"], r["schema"], r["table"]) == key],
                                                   get(*key), profiles, approved)}
    small = [k for k in small if k not in noisy]
    if noisy:
        say(f"{len(noisy)} small tables left out: our own profile already gives BLOCK lines for them (see explain())")
    if not small:
        raise RuntimeError(f"no table with a map, without free text, without BLOCK lines and with at most {SMALL:,} rows")
    answers, chosen, used = [], [], set()

    def plant(key, column, change, flag, why, report="check"):
        chosen.append(key) if key not in chosen else None
        used.add(key + (column,))
        answers.append({"report": report, "database": key[0], "schema": key[1], "table": key[2], "column": column,
                        "planted": change, "flag": flag, "why": why})

    def find(test, tables=None):
        for r in rows:
            key = (r["database"], r["schema"], r["table"])
            if key in (tables or small) and key + (r["column"],) not in used and get(*key) and r["column"] in get(*key):
                if test(r, profiles.get(key + (r["column"],)) or {}, get(*key)[r["column"]]):
                    return key, r["column"]
        return None, None

    def share(p, d):
        return (p.get(f"n_{d}") or 0) / p["non_null"] if p.get("non_null") else 0

    if kind == "check":
        strong = lambda r, p, e: e not in NOT_PHI and p.get("non_null") and (
            any(share(p, d) >= cut for d, cut in STRONG.items() if d != "person") or classify._person_share(p) >= STRONG["person"])
        key, col = find(strong)
        if key:
            get(*key)[col] = ""
            plant(key, col, "PHI column set to not PHI", "BLOCK", "values look like")
        key, col = find(lambda r, p, e: True)
        if key:
            del get(*key)[col]
            plant(key, col, "column taken out of the map", "WARN", "not in the map")
        key = (chosen or small)[0]
        get(*key)[TEST_COLUMN] = "id"
        plant(key, TEST_COLUMN, "column added to the map", "WARN", "not in the real table")
        key, col = find(lambda r, p, e: r["data_type"] == "TEXT" and p.get("non_null") and e in NOT_PHI + ("masked",)
                        and share(p, "date") + share(p, "timestamp") < 0.1 and r["proposed"] not in ("date", "timestamp"))
        if key:
            get(*key)[col] = "date"
            plant(key, col, "text column set to date", "WARN", "map says a date")
        key, col = find(lambda r, p, e: (r.get("evidence") or "values") == "values" and p.get("non_null") and e not in NOT_PHI)
        if key:
            seen[".".join(key + (col,))] = "empty"
            plant(key, col, "our profile said empty", "WARN", "decided on empty")
    elif kind == "verify":
        smallset = set(small)
        for g in groups:
            members = [tuple(m) for m in g if tuple(m[:3]) in smallset]
            if len({m[:3] for m in members}) >= 2:
                members = members[:4]
                target = members[-1]
                if get(*target[:3]).get(target[3]) in NOT_PHI:
                    continue
                for m in members:
                    chosen.append(m[:3]) if m[:3] not in chosen else None
                get(*target[:3])[target[3]] = "masked"
                answers.append({"report": "verify", "database": target[0], "schema": target[1], "table": target[2],
                                "column": target[3], "planted": "one related column set to masked", "flag": "BLOCK",
                                "why": "join broken"})
                break
        if not answers:
            raise RuntimeError(f"no group of related PHI columns in two tables of at most {SMALL:,} rows without free text")
    else:
        raise ValueError('kind is "check" or "verify"')

    test_maps, selected = {}, {}
    for db, schema, t in chosen:
        test_maps.setdefault((db, schema), {})[t] = get(db, schema, t)
        selected.setdefault(db, {}).setdefault(schema, []).append(t)
    keep = {tuple(k) for k in chosen}
    test_groups = [[m for m in g if tuple(m[:3]) in keep] for g in groups]
    test_groups = [g for g in test_groups if len(g) > 1]
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"handoff_test_{kind}_{_stamp()}.zip")
    _write(path, test_maps, selected, test_groups, seen, note=f"TEST ({kind}): differences planted on purpose", approved=approved)
    with open(path[:-4] + ".answers.json", "w") as f:
        json.dump({"kind": kind, "handoff": os.path.basename(path), "tables": [list(k) for k in chosen], "answers": answers}, f, indent=1)
    say(f"test handoff ({kind}): {len(chosen)} tables, {len(answers)} planted differences -> {path}")
    for a in answers:
        say(f"  {a['schema']}.{a['table']}.{a['column']}: {a['planted']} -> expect {a['flag']} in the {a['report']} report")
    say(f"answer key -> {path[:-4]}.answers.json (keep it on our side)")
    return path


def grade(report, answers=None, out_dir=OUT):
    """
    Compare a report (check_*.zip or verify_*.zip) with the answer key of the test handoff it was
    made with (found from the report; or give it): each planted difference FOUND or MISSED, and the
    flagged lines that were not planted (real differences, or false alarms to look at).
    """
    with zipfile.ZipFile(report) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        rows = list(csv.DictReader(io.StringIO(z.read(name).decode())))
        summary = json.loads(z.read("summary.json"))
    kind = "verify" if name.startswith("verify") else "check"
    if answers is None:
        answers = _answer_key(summary, out_dir)
    with open(answers) as f:
        key = json.load(f)
    planted = [a for a in key["answers"] if a["report"] == kind]
    print(f"{kind} report of the handoff {key['handoff']} (a {key['kind']} test)")
    if not planted:
        print(f"nothing was planted for the {kind} report in a {key['kind']} test: every flagged line is a real difference")
    hit, found = set(), 0
    for a in planted:
        me = f"{a['schema']}.{a['table']}.{a['column']}"
        here = lambda r: r.get("schema") == a["schema"] and r.get("table") == a["table"] and r.get("column") == a["column"]
        match = [i for i, r in enumerate(rows) if r.get("flag") == a["flag"] and a["why"] in (r.get("why") or "")
                 and (here(r) or r.get("joins_with") == me)]
        hit.update(match)
        found += bool(match)
        print(f"{'FOUND ' if match else 'MISSED'}  {a['schema']}.{a['table']}.{a['column']}: {a['planted']} (expected {a['flag']})")
    other = [r for i, r in enumerate(rows) if r.get("flag") and i not in hit]
    print(f"{found} of {len(planted)} planted differences found; {len(other)} other flagged lines (not planted):")
    for why, n in Counter(re.sub(r"\d+(\.\d+)?%", "N%", r.get("why") or "") for r in other).most_common():
        print(f"   {n:>4} x {why}")
    print("each line: python ~/deid_lake/extras.py explain <report>" if other else "")
    return found == len(planted), other


def explain(report, work_dir=WORK_DIR, show=80):
    """
    The flagged lines of a report they sent, each next to our side: is the column in our profile,
    the entity of our map and where it comes from (decision, approval, gold = earlier map, rules),
    what our rules propose, and whether our own profile gives the same flag (then the map has to
    change) or not (then their data differs from what we profiled). Grouped by the kind of flag.
    """
    import review

    with zipfile.ZipFile(report) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        lines = [r for r in csv.DictReader(io.StringIO(z.read(name).decode())) if r.get("flag")]
    rows = review.load(work_dir)
    ours = {(r["database"], r["schema"], r["table"], r["column"]): r for r in rows}
    sources, approved, profiles, maps = review._sources(work_dir), review.read_approved(work_dir), review._profiles(work_dir), _maps(work_dir)
    groups = defaultdict(list)
    for l in lines:
        key = (l.get("database"), l.get("schema"), l.get("table"), l.get("column"))
        r = ours.get(key)
        if r is None:
            note = "not in our profile: a new column, or our profile is older than their data"
            same = False
        else:
            entity, source = review._settle(r, *sources)
            frozen = approved.get(review._table_key(r), {}).get(r["column"])
            if frozen is not None:
                entity, source = frozen, "approval"
            in_map = maps.get(key[:3], {}).get(key[3])
            same = bool(_block_reason(r, in_map, profiles.get(key) or {}, frozen is not None and (frozen or "") in NOT_PHI))
            note = (f"ours: {entity or 'none'} from {source}, our rules: {r['proposed'] or 'none'} ({r['status']}), "
                    f"our profile saw {r.get('evidence') or '?'}")
        groups[re.sub(r"\d+(\.\d+)?%", "N%", l.get("why") or "")].append((l, note, same))
    print(f"{len(lines)} flagged lines in {os.path.basename(report)}")
    for why, items in sorted(groups.items(), key=lambda g: -len(g[1])):
        compared = why.startswith(("map says not PHI", "column not in the map")) and APPROVED_NOTE not in why    # flags our profile can give too
        same = sum(1 for *_, s in items if s)
        print(f"\n{len(items)} x {why}" + (f"  ({same} of them our own profile flags too: the map has to change; "
                                         f"{len(items) - same} not: their data differs from what we profiled)" if compared else ""))
        for l, note, s in items[:show]:
            mark = "" if not compared or s else "  [not in our profile]" if note.startswith("not") else "  [ours differs]"
            print(f"   {l['flag']:<5} {l['schema']}.{l['table']}.{l['column']}  | {note}{mark}")
    return groups


def _answer_key(summary, out_dir=OUT):
    """The answer key of the handoff a report was made with: by its name, else by the minute it was made."""
    if summary.get("handoff_name"):
        path = os.path.join(out_dir, summary["handoff_name"][:-4] + ".answers.json")
        if os.path.exists(path):
            return path
        raise RuntimeError(f"the report was made with {summary['handoff_name']}, which has no answer key in {out_dir} (not a test handoff?)")
    for path in sorted(glob.glob(os.path.join(out_dir, "handoff_test_*.answers.json")), reverse=True):
        stamp = re.search(r"_(\d{8}_\d{6})\.answers\.json$", path)
        if stamp and time.strftime("%Y-%m-%d %H:%M", time.strptime(stamp.group(1), "%Y%m%d_%H%M%S")) == summary.get("handoff"):
            return path
    raise RuntimeError(f"no answer key in {out_dir} of the handoff made {summary.get('handoff')} (not a test handoff?)")


def show(report, n=40):
    """Print a report they sent (check_*.zip or verify_*.zip): the summary, then the flagged lines."""
    with zipfile.ZipFile(report) as z:
        summary = json.loads(z.read("summary.json"))
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        rows = list(csv.DictReader(io.StringIO(z.read(name).decode())))
    print(json.dumps(summary, indent=1))
    flagged = [r for r in rows if r.get("flag")]
    print(f"{len(flagged)} flagged lines of {len(rows)}:")
    for r in flagged[:n]:
        print("  " + "  ".join(f"{k}={v}" for k, v in r.items() if v not in ("", None)))
    return rows


# ---------------------------------------------------------------------------
# their side
# ---------------------------------------------------------------------------
def load(path, work_dir=WORK_DIR, say=print):
    """Put a handoff file in place: maps, chosen tables, related columns, the date shift. Replaces the earlier ones."""
    with zipfile.ZipFile(path) as z:
        info = json.loads(z.read("handoff.json"))
        if info.get("version") != VERSION:
            raise RuntimeError(f"handoff version {info.get('version')}, this tool reads {VERSION}: update the tool")
        if "shift.json" not in z.namelist():
            raise RuntimeError("this handoff file has no date shift: ask for a new one")
        shift = json.loads(z.read("shift.json"))
        if set(shift) != {"days", "seconds"} or not all(isinstance(v, int) and not isinstance(v, bool) for v in shift.values()):
            raise RuntimeError("the date shift in the handoff file is not whole days and seconds")
        target = _shift_file()
        os.makedirs(os.path.dirname(target), exist_ok=True)    # the first handoff on a new machine: no root folder yet
        changed = False
        if os.path.exists(target):
            with open(target) as f:
                changed = json.load(f) != shift
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(shift, f)
        os.chmod(target, 0o600)
        info["shift_changed"] = changed
        for old in glob.glob(os.path.join(work_dir, "mapping", "*", "*", "deid_map.json")):
            os.remove(old)
        for name in z.namelist():
            if name == "shift.json":
                continue
            if name.startswith("/") or ".." in name.split("/"):
                raise RuntimeError(f"unexpected path in the handoff file: {name}")
            target = os.path.join(work_dir, "handoff", name) if name in ("related.json", "seen.json", "handoff.json", "approved.json", CONNECTION_TEMPLATE) \
                else os.path.join(work_dir, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(z.read(name))
    say(f"handoff of {info['made']} loaded: {info['maps']} schema maps, {info['tables']} tables, the date shift")
    if changed:
        say("the date shift differs from the earlier handoff: tables deidentified before do not match the new ones")
    return info


def connection_names(work_dir=WORK_DIR):
    """The setting names of the template that came with the handoff (account, user, ...), or the usual ones."""
    path = os.path.join(work_dir, "handoff", CONNECTION_TEMPLATE)
    if not os.path.exists(path):
        return list(CONNECTION_NAMES)
    with open(path) as f:
        return [l.split("=", 1)[0].strip()[len("SNOWFLAKE_"):].lower() for l in f
                if l.strip().startswith("SNOWFLAKE_") and "=" in l]


def info(work_dir=WORK_DIR):
    path = os.path.join(work_dir, "handoff", "handoff.json")
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)


def _maps(work_dir):
    """{(database, schema, table): {column: entity}} from the deid_map.json files."""
    out = {}
    for path in glob.glob(os.path.join(work_dir, "mapping", "*", "*", "deid_map.json")):
        db, schema = path.split(os.sep)[-3:-1]
        with open(path) as f:
            for table, columns in json.load(f).items():
                out[db, schema, table] = columns
    return out


def _write_report(kind, rows, fields, summary, work_dir):
    folder = os.path.join(work_dir, REPORTS)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{kind}_{_stamp()}.zip")
    text = io.StringIO()
    w = csv.DictWriter(text, fieldnames=fields, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{kind}.csv", text.getvalue())
        z.writestr("summary.json", json.dumps(summary, indent=1))
    return path


def latest(kind, work_dir=WORK_DIR):
    """The newest report of a kind ("check" or "verify"), or None."""
    found = sorted(glob.glob(os.path.join(work_dir, REPORTS, f"{kind}_*.zip")))
    return found[-1] if found else None


CHECK_FIELDS = ["flag", "why", "database", "schema", "table", "column", "data_type", "our_entity", "our_seen",
                "prod_seen", "prod_proposal", "prod_reason", "null_pct", "distinct", "len_max",
                "date", "timestamp", "email", "phone", "ssn", "zip", "person", "shapes"]


def check(work_dir=WORK_DIR, say=print):
    """The check report of every table (see check_lines). Returns the report path."""
    out = check_lines(work_dir)
    flags = Counter(l["flag"] or "ok" for l in out)
    summary = {"made": time.strftime("%Y-%m-%d %H:%M"), "handoff": (info(work_dir) or {}).get("made", ""), "handoff_name": (info(work_dir) or {}).get("name", ""),
               "handoff_note": (info(work_dir) or {}).get("note", ""),
               "columns": len(out), "tables": len({(l["database"], l["schema"], l["table"]) for l in out}),
               "flags": dict(flags), "prod_seen": dict(Counter(l.get("prod_seen") or "" for l in out))}
    path = _write_report("check", out, CHECK_FIELDS, summary, work_dir)
    say(f"check: {len(out)} columns, {flags.get('BLOCK', 0)} BLOCK, {flags.get('WARN', 0)} WARN -> {path}")
    return path


# value shapes (profiler: letters -> A/a, digits -> 9) of year-months, which deid reads (deid.YEAR_MONTH_FORMS)
YEAR_MONTH_SHAPE = re.compile(r"^(9999[-/.]?99|9999[-/.]9|99?[-/.]9999|(Aaa|AAA|aaa)[-/ ]9999|9999[-/ ](Aaa|AAA|aaa))$")


def _year_month_share(prof, non_null):
    """The share of a column's values shaped like a year-month, from its most frequent shapes."""
    try:
        shapes = json.loads(prof.get("shapes") or "[]")
    except ValueError:
        return 0
    return sum(n for s, n in shapes if s and YEAR_MONTH_SHAPE.match(s)) / max(non_null, 1)


def check_lines(work_dir=WORK_DIR, tables=None):
    """
    Compare the map with what the profile of the real data saw (profile() and classify() first).
    One line per column, flagged:
      BLOCK  the map says not PHI, but the values say otherwise (dates, phone numbers, SSNs, e-mail
             addresses, names written "Last, First", or a PHI proposal of the value rules).
             deid does not run while a BLOCK line is open.
      WARN   a column of the table is not in the map (deid does not read it); the map has a column the table no longer has; the map says date but the values are
             not dates (deid would stop); or the map decided on no values and now there are values.
    Names, counts, shares and value shapes only. tables = {(database, schema, table)}: those only.
    Returns the lines.
    """
    import classify
    import review

    rows, profiles, maps = review.load(work_dir), review._profiles(work_dir), _maps(work_dir)
    if tables:
        rows = [r for r in rows if (r["database"], r["schema"], r["table"]) in tables]
        maps = {k: v for k, v in maps.items() if k in tables}
    seen, approved = {}, {}
    for name in ("seen", "approved"):
        p = os.path.join(work_dir, "handoff", f"{name}.json")
        if os.path.exists(p):
            with open(p) as f:
                (seen if name == "seen" else approved).update(json.load(f))
    # the approvals of the review now (our side; none on the client side) go before the copy in the last handoff file
    approved.update(_approvals(work_dir))
    out, present = [], set()
    for r in rows:
        key = (r["database"], r["schema"], r["table"])
        present.add(key + (r["column"],))
        prof = profiles.get(key + (r["column"],), {}) or {}
        nn = prof.get("non_null") or 0
        share = lambda d: round((prof.get(f"n_{d}") or 0) / nn, 3) if nn else 0.0
        shares = {d: share(d) for d in ("date", "timestamp", "email", "phone", "ssn", "zip")}
        shares.update({d: round(v, 3) for d, v in _shares(prof).items() if d in ("phone", "person")})
        table_map = maps.get(key)
        ours = None if table_map is None else table_map.get(r["column"])
        line = {**{k: r[k] for k in ("database", "schema", "table", "column", "data_type", "null_pct", "distinct")},
                "our_entity": "(no map)" if table_map is None else "(not in map)" if ours is None else ours or "none",
                "our_seen": seen.get(".".join(key + (r["column"],)), ""), "prod_seen": r.get("evidence") or "",
                "prod_proposal": r["proposed"] or "none", "prod_reason": r["reason"][:200],
                "len_max": prof.get("len_max") or "", **shares,
                "shapes": " | ".join(f"{s} x{n}" for s, n in json.loads(prof.get("shapes") or "[]")[:5] if s is not None)}
        flag, why = "", ""
        if table_map is None:
            pass    # the table has no map yet: deid skips it
        elif ours is None:
            flag, why = "WARN", "column not in the map (new in the real table): deid does not read it, it is not in the lake"
        elif ours in NOT_PHI:
            strong = [d for d, cut in STRONG.items() if shares[d] >= cut]
            mine = _approved_not_phi(approved, key + (r["column"],))
            if strong and not (mine and set(strong) <= _guessed(prof)):
                flag, why = "BLOCK", "map says not PHI, values look like " + ", ".join(f"{d} {shares[d]:.0%}" for d in strong)
            elif strong:    # only the shape guess, and we approved it as not PHI after looking at the values
                flag, why = "WARN", "map says not PHI, values look like " + ", ".join(f"{d} {shares[d]:.0%}" for d in strong) + f" ({APPROVED_NOTE})"
            else:
                if r["status"] == "auto" and r["proposed"] not in NOT_PHI and "value" in r["source"]:
                    why = f"map says not PHI, the value rules say {r['proposed']}"
                elif r["proposed"] == "free_text":
                    why = "map says not PHI, the values look like free text"
                if why:    # a decision we approved stands: only a warning (clear PHI values above still BLOCK)
                    flag, why = ("WARN", f"{why} ({APPROVED_NOTE})") if _approved_not_phi(approved, key + (r["column"],)) else ("BLOCK", why)
        elif ours in ("date", "timestamp") and nn and shares["date"] + shares["timestamp"] + _year_month_share(prof, nn) < 0.5 and r["proposed"] not in ("date", "timestamp"):
            flag, why = "WARN", "map says a date, but most values are not ISO dates (deid stops on too many unreadable dates)"
        if not flag and line["our_seen"] in ("empty", "masked") and line["prod_seen"] == "values":
            flag, why = "WARN", f"decided on {line['our_seen']} values; the real data has values: look again"
        line["flag"], line["why"] = flag, why
        out.append(line)
    for key, columns in maps.items():
        for column in columns:
            if key + (column,) not in present and any(k[:3] == key for k in present):
                out.append({"flag": "WARN", "why": "in the map, not in the real table", "database": key[0],
                            "schema": key[1], "table": key[2], "column": column, "our_entity": columns[column] or "none"})
    out.sort(key=lambda l: ({"BLOCK": 0, "WARN": 1, "": 2}[l["flag"]], l["database"], l["schema"], l["table"], l["column"]))
    return out


def blocking(work_dir=WORK_DIR):
    """(number of BLOCK lines in the newest check report, its path); (None, None) without a report."""
    path = latest("check", work_dir)
    if not path:
        return None, None
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read("summary.json"))["flags"].get("BLOCK", 0), path


VERIFY_FIELDS = ["flag", "why", "database", "schema", "table", "column", "entity", "rows_source", "rows_lake",
                 "scanned", "ssn", "email", "phone", "date", "person",
                 "joins_with", "source_keys", "source_found", "source_share", "lake_keys", "lake_found", "lake_share"]
JOIN_DROP = 0.05     # the share of keys found in the other table drops this much in the lake: the join is broken
JOIN_MOVE = 0.01     # ... moves this much: look at it (the source may have changed since deid)
MAX_JOINS = 300      # pairs of related columns checked at most


def _source_join(cur, a, b):
    """(distinct keys of a, how many of them are in b) in Snowflake; keys compared as text, as in the lake."""
    from profiler import _q, table_sql
    side = lambda m: f"SELECT DISTINCT TO_VARCHAR({_q(m[3])}) AS K FROM {table_sql(*m[:3])} WHERE {_q(m[3])} IS NOT NULL"
    return tuple(int(v) for v in cur.execute(
        f"SELECT COUNT(*), COUNT(Y.K) FROM ({side(a)}) X LEFT JOIN ({side(b)}) Y ON X.K = Y.K").fetchone())


def _lake_keys(files, column):
    """The distinct non-empty values of a column of a lake table, as text."""
    import pyarrow.parquet as pq
    keys = set()
    for f in files:
        pf = pq.ParquetFile(f)
        if column not in pf.schema_arrow.names:
            continue
        for batch in pf.iter_batches(columns=[column], batch_size=200_000):
            keys.update(str(v) for v in batch.column(0).to_pylist() if v is not None and str(v) != "")
    return keys


def _lake_join(a_files, a_col, b_files, b_col):
    """(distinct keys of a, how many of them are in b) in the lake. DuckDB if it is there, else in memory."""
    try:
        import duckdb
    except ImportError:
        a, b = _lake_keys(a_files, a_col), _lake_keys(b_files, b_col)
        return len(a), len(a & b)
    qa, qb = '"' + a_col.replace('"', '""') + '"', '"' + b_col.replace('"', '""') + '"'
    side = lambda files, q: (f"SELECT DISTINCT CAST({q} AS VARCHAR) AS k FROM read_parquet({files!r}) "
                             f"WHERE {q} IS NOT NULL AND CAST({q} AS VARCHAR) <> ''")
    with duckdb.connect() as con:
        return tuple(int(v) for v in con.execute(
            f"SELECT COUNT(*), COUNT(y.k) FROM ({side(a_files, qa)}) x LEFT JOIN ({side(b_files, qb)}) y ON x.k = y.k").fetchone())


def joins(work_dir=WORK_DIR, say=print, tables=None):
    """
    For the related columns (the same key in several tables, from the handoff file) whose tables
    are all in the lake: the share of the keys of one table that are found in the other, in the
    source (Snowflake) and in the lake. After a good deid the shares are the same; a broken join
    (different entities, or a key that came out different in each table) makes the lake share fall.
    Each group is checked against its first member that is in the lake. Lines for the verify report.
    """
    import connection
    import lake

    path = os.path.join(work_dir, "handoff", "related.json")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        groups = [[tuple(m) for m in g] for g in json.load(f)]
    where = {}
    for st in lake.status(work_dir):
        if st.get("source") != "earlier run" and st.get("path") and os.path.exists(st["path"]):
            where[(st.get("database") or "", st["schema"], st["table"])] = lake._rows(st["path"])[1]
    pairs = []
    for g in groups:
        inside = [m for m in g if m[:3] in where]
        pairs += [(inside[0], m) for m in inside[1:] if not tables or inside[0][:3] in tables or m[:3] in tables]
    if not pairs:
        return []
    out = []
    try:
        conn = connection.connect()
    except Exception as e:
        return [{"flag": "WARN", "why": f"join check skipped: no Snowflake connection ({str(e)[:120]})"}]
    with conn, conn.cursor() as cur:
        for a, b in pairs[:MAX_JOINS]:
            line = {"database": a[0], "schema": a[1], "table": a[2], "column": a[3], "joins_with": ".".join(b[1:])}
            try:
                sk, sf = _source_join(cur, a, b)
                lk, lf = _lake_join(where[a[:3]], a[3], where[b[:3]], b[3])
            except Exception as e:
                out.append(dict(line, flag="WARN", why=f"join not checked: {str(e).splitlines()[0][:150]}"))
                continue
            ss, ls = (round(sf / sk, 4) if sk else 0), (round(lf / lk, 4) if lk else 0)
            flag = "BLOCK" if ls < ss - JOIN_DROP else "WARN" if abs(ls - ss) > JOIN_MOVE else ""
            why = (f"join broken: {ss:.1%} of the keys are found in the source, {ls:.1%} in the lake" if flag == "BLOCK"
                   else f"{ss:.1%} of the keys found in the source, {ls:.1%} in the lake (the source may have changed since deid)" if flag else "")
            out.append(dict(line, flag=flag, why=why, source_keys=sk, source_found=sf, source_share=ss,
                            lake_keys=lk, lake_found=lf, lake_share=ls))
    if len(pairs) > MAX_JOINS:
        out.append({"flag": "WARN", "why": f"only the first {MAX_JOINS} of {len(pairs)} related pairs were checked"})
    say(f"joins: {len(out)} pairs of related columns checked")
    return out


def verify(work_dir=WORK_DIR, say=print):
    """The verify report of every table deid wrote (see verify_lines). Returns the report path."""
    out = verify_lines(work_dir, say=say)
    joined = [l for l in out if l.get("joins_with") or (not l.get("table") and l.get("why"))]
    flags = Counter(l["flag"] or "ok" for l in out)
    summary = {"made": time.strftime("%Y-%m-%d %H:%M"), "handoff": (info(work_dir) or {}).get("made", ""), "handoff_name": (info(work_dir) or {}).get("name", ""),
               "handoff_note": (info(work_dir) or {}).get("note", ""),
               "tables": sum(1 for l in out if not l.get("column") and not l.get("joins_with") and l.get("table")),
               "joins": sum(1 for l in joined if l.get("joins_with")),
               "broken_joins": sum(1 for l in joined if l.get("flag") == "BLOCK"), "flags": dict(flags)}
    path = _write_report("verify", out, VERIFY_FIELDS, summary, work_dir)
    say(f"verify: {summary['tables']} tables, {flags.get('BLOCK', 0)} BLOCK -> {path}")
    return path


def verify_lines(work_dir=WORK_DIR, tables=None, say=print):
    """
    After deid: for every table deid wrote, the row count of the source and of the lake, a scan
    of the not-PHI columns of the lake for values that still look like PHI (SSNs, e-mail
    addresses, phone numbers, dates, "Last, First" names; up to VERIFY_ROWS rows per table), and
    the joins of the related columns, source against lake (see joins()).
    Counts and shares only. tables = {(database, schema, table)}: those only (and their joins).
    Returns the lines.
    """
    import pyarrow.parquet as pq

    import lake

    maps, out, approved = _maps(work_dir), [], _approvals(work_dir)
    for st in lake.status(work_dir):
        if st.get("source") == "earlier run" or not st.get("path") or not os.path.exists(st["path"]):
            continue
        key = (st.get("database") or "", st["schema"], st["table"])
        if tables and key not in tables:
            continue
        written, files = lake._rows(st["path"])
        line = {"database": key[0], "schema": key[1], "table": key[2], "column": "", "rows_source": st.get("rows"),
                "rows_lake": written, "flag": "" if written == st.get("rows") else "BLOCK",
                "why": "" if written == st.get("rows") else "row counts differ"}
        out.append(line)
        plain = [c for c, e in maps.get(key, {}).items() if e in NOT_PHI]
        if not plain or not files:
            continue
        counts, scanned = {c: Counter() for c in plain}, 0
        for f in files:
            pf = pq.ParquetFile(f)
            names = [c for c in plain if c in pf.schema_arrow.names]
            for batch in pf.iter_batches(columns=names, batch_size=50_000):
                data = batch.to_pydict()
                for c, values in data.items():
                    for v in values:
                        if isinstance(v, str) and v:
                            for kind, pattern in LEFT.items():
                                if pattern.fullmatch(v.strip()):
                                    counts[c][kind] += 1
                scanned += batch.num_rows
                if scanned >= VERIFY_ROWS:
                    break
            if scanned >= VERIFY_ROWS:
                break
        for c in plain:
            share = {k: round(counts[c][k] / scanned, 4) if scanned else 0 for k in LEFT}
            bad = [k for k, cut in LEFT_SHARE.items() if share[k] >= cut]
            if counts[c]:
                # as in check: a column approved as not PHI after looking at its values only WARNs when just the shape guess
                # ("Last, First" also fits "Alert, Oriented") finds something; exact patterns (ssn, email, phone, dates) BLOCK
                mine = _approved_not_phi(approved, key + (c,))
                soft = bool(bad) and mine and set(bad) <= GUESSED
                out.append({"database": key[0], "schema": key[1], "table": key[2], "column": c, "entity": "none",
                            "scanned": scanned, **share, "flag": ("WARN" if soft else "BLOCK") if bad else "",
                            "why": (("not PHI in the map, but values look like " + ", ".join(f"{k} {share[k]:.1%}" for k in bad))
                                    + (f" ({APPROVED_NOTE})" if soft else "")) if bad else ""})
    return out + joins(work_dir, say, tables=tables)
