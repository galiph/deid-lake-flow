# Copied from the original flat tool by tools/sync_core.py, then changed here (this repo owns it now): masking.py
# finds how this copy hides values (patterns, its own stand-ins, tokens; partly masked columns). Do not sync over it.
"""
Propose a deid entity for every profiled column. Run profile() first.

Usage in a notebook:
    from classify import classify
    rows = classify()

Three steps, no language model:
  A. name rule       (rules.py)
  B. value evidence  (the statistics from profiler.py), helped by the column comment
  C. consistency     (the same column name must get the same entity in every table)
A column is "auto" when the evidence is clear, otherwise "review" (a person decides).
An unknown column is never silently treated as "not PHI".

Output: <work_dir>/mapping/mapping_review.csv, one row per column. It holds names and
        numbers only, no data values.
"""

import csv
import glob
import json
import os
import re
from collections import Counter, defaultdict

import pyarrow.parquet as pq

from discover import WORK_DIR, selector
import masking
from rules import PERSON_WORDS, comment_hint, is_body_site, is_unit_name, name_rule

MIN_SHARE = 0.95       # share of the non-null values that must match a pattern
MIN_VALUES = 20        # fewer non-null values than this: the statistics are not trusted
LOW_CARD = 50          # at most this many distinct values = a code list
HIGH_CARD = 1000       # a number column with more distinct values may be an identifier
UNIQUE = 0.9           # distinct / non-null above this = almost unique
CODE_LEN = 12          # a code is at most this long and has no space
FREE_TEXT_LEN = 50     # average length from which a text column with spaces is free text
DATE_FAMILY = ("date", "timestamp")
LONG_VALUE = 100       # a value this long among short ones: a sentence or a report
BODY_SHARE = 0.8       # this share of the common values names a place on the body = not a place of care
PERSON = ("name", "first_name", "middle_name", "last_name")
REPEATS = 1000         # a "name" value used this often on average may be a category, not a person
FLAG_VALUES = {"0", "1", "yes", "no", "y", "n", "true", "false", "unknown", "unk", "n/a", "na", "none", "not applicable", ""}
WEAK = ("phone", "zip")    # patterns that plain numbers also match: only used to support the name
FIELDS = ["database", "schema", "table", "column", "data_type", "scanned", "null_pct", "distinct",
          "proposed", "confidence", "status", "source", "reason", "comment", "evidence"]
# what the profile saw of a column: "values", "masked" (every value hidden: ***** , or one stand-in
# value in every row, see one_value, or any way masking.py knows), "partly" (some of the values hidden),
# "empty" (no value at all), or "unknown" (the profile query failed).
# A copy of the data that is not the real one can hide or leave out values: a decision on a masked or
# empty column rests on the name only. Many nulls or empty strings are not a sign of hiding.
MASK = re.compile(r"\s*([*#]{2,}|[xX]{3,}|\*+ ?[A-Za-z ]+ ?\*+|\[?(masked|redacted|removed|hidden)\]?)\s*", re.I)
MASK_SHARE = 0.95      # this share of the values masked = the column is masked


def _share(r, stat):
    return (r.get(stat) or 0) / r["non_null"] if r["non_null"] else 0.0


# value shapes (letters -> A, digits -> 9) that are dates, whatever the separator or the order:
# 9999-99-99, 9999/99/99, 99/99/9999, each with an optional time ("9999/99/99 99:99:99", "99/99/9999, 99:99:99")
# ... in more spellings: 1/31/2024, 01-31-24, 2024.01.31, 31.01.2024, 31-Jan-2024, 31 JAN 2024, Jan 31, 2024 (a dotted
# date needs a four-digit year: 10.2.15 is a version)
_MON = r"(Aaa|AAA|Aaaa+|AAAA+)"
_DATE = (r"(9999[-/.]9{1,2}[-/.]9{1,2}|9{1,2}[-/]9{1,2}[-/](99|9999)|9{1,2}\.9{1,2}\.9999"
         rf"|9{{1,2}}[- ]{_MON}[- ](99|9999)|{_MON}\.? 9{{1,2}},? 9999)")
_TIME = r"9{1,2}:99(:99)?(\.9+)?( ?(AA|aa))?"
SHAPE_KINDS = (("timestamp", re.compile(f"{_DATE}[ ,A]+{_TIME}")), ("date", re.compile(_DATE)), ("time", re.compile(_TIME)))


def _date_shares(r):
    """Share of the values that are a date, a timestamp or a time of day."""
    if not r.get("shapes"):    # no shapes: use the counters (they only know 9999-99-99)
        return {k: _share(r, f"n_{k}") for k in ("date", "timestamp", "time")}
    found = Counter()
    for shape, n in _shapes(r):
        for kind, pattern in SHAPE_KINDS:
            if shape and pattern.fullmatch(shape):
                found[kind] += n
                break
    return {k: min(1.0, found[k] / r["non_null"]) for k in ("date", "timestamp", "time")}


def _shapes(r):
    return json.loads(r.get("shapes") or "[]")


def one_value(r):
    """
    The stand-in this copy put in every row instead of the real value, or None: a number column (or
    text of digits) that is 0 everywhere, or a date / timestamp column with one and the same date
    everywhere. Nulls and empty strings do not count.
    """
    r = _without_empty(r)
    if (r.get("non_null") or 0) < MIN_VALUES or r.get("distinct") != 1:
        return None
    top = [(v, n) for v, n in json.loads(r.get("top") or "[]") if v is not None and str(v).strip()]
    if not top:
        return None
    value, dtype = str(top[0][0]).strip(), r.get("data_type") or ""
    if dtype in ("NUMBER", "FLOAT", "TEXT") and re.fullmatch(r"0+(\.0+)?", value):
        return "0"
    if dtype == "DATE" or dtype.startswith("TIMESTAMP"):
        return value
    return None


LEARNED = {}    # this copy's own stand-ins (masking.learn), set by classify() from every profile in scope


def masked_how(r, tail=None):
    """(state, share, why) of masking.column, with one_value and the old MASK pattern as before"""
    if one_value(r) is not None:
        return "masked", 1.0, ""
    state, share, why = masking.column(r, tail, LEARNED, phi_named=bool(name_rule(r["column"])[0]))
    if state is None:
        old = sum(n for v, n in json.loads(r.get("top") or "[]") if v is not None and MASK.fullmatch(str(v)))
        if r["non_null"] and old >= MASK_SHARE * r["non_null"]:
            return "masked", 1.0, ""
    return state, share, why


def evidence(r, tail=None):
    """What the profile saw of the column: "values", "masked", "partly", "empty" or "unknown" (see masked_how)."""
    if r.get("non_null") is None:
        return "unknown"
    r = _without_empty(r)
    if not r["non_null"]:
        return "empty"
    return masked_how(r, tail)[0] or "values"


def _without_empty(r):
    """Empty strings are not null in the database; count them as null so they do not dilute the shares."""
    empty = sum(n for shape, n in _shapes(r) if shape is not None and not shape.strip())
    return dict(r, non_null=max(0, r["non_null"] - empty)) if empty else r


# "Last, First" with an optional middle part, after runs of equal characters are collapsed (Aaaa -> Aa)
_PERSON = re.compile(r"(Aa|A)([- ](Aa|A))?, (Aa|A)( (Aa|A)\.?)*")


def _person_share(r):
    """Share of the common values that are written like "Last, First"."""
    counts = [(re.sub(r"(.)\1+", r"\1", shape), n) for shape, n in _shapes(r) if shape and shape.strip()]
    total = sum(n for _, n in counts)
    return sum(n for shape, n in counts if _PERSON.fullmatch(shape)) / total if total else 0.0


US_STATES = set("""AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND
OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI""".split()) | {s.strip() for s in """ALABAMA, ALASKA, ARIZONA,
ARKANSAS, CALIFORNIA, COLORADO, CONNECTICUT, DELAWARE, DISTRICT OF COLUMBIA, FLORIDA, GEORGIA, HAWAII, IDAHO, ILLINOIS,
INDIANA, IOWA, KANSAS, KENTUCKY, LOUISIANA, MAINE, MARYLAND, MASSACHUSETTS, MICHIGAN, MINNESOTA, MISSISSIPPI, MISSOURI,
MONTANA, NEBRASKA, NEVADA, NEW HAMPSHIRE, NEW JERSEY, NEW MEXICO, NEW YORK, NORTH CAROLINA, NORTH DAKOTA, OHIO, OKLAHOMA,
OREGON, PENNSYLVANIA, RHODE ISLAND, SOUTH CAROLINA, SOUTH DAKOTA, TENNESSEE, TEXAS, UTAH, VERMONT, VIRGINIA, WASHINGTON,
WEST VIRGINIA, WISCONSIN, WYOMING, PUERTO RICO""".replace("\n", " ").split(",")}


def _state_share(r):
    """Share of the most frequent values (empty ones left out) that are US states."""
    counts = [(str(v).strip().upper(), n) for v, n in json.loads(r.get("top") or "[]") if v is not None and str(v).strip()]
    total = sum(n for _, n in counts)
    return sum(n for v, n in counts if v in US_STATES) / total if total else 0.0


# Strong value kinds, read from the shapes of the values (letters -> A / a, digits -> 9, the rest kept): the shape alone
# says what the value is. (shape pattern, entity, what it is). URLs and IP addresses are masked: deid has no entity of
# its own for them yet.
STRONG_SHAPES = (
    (re.compile(r"[Aa9._%+'-]+@[Aa9-]+(\.[Aa9-]+)*\.[Aa]{2,}"), "email", "email addresses"),
    (re.compile(r"([Aa]{4,5}://|[Aa]{3}\.[Aa9-]+\.[Aa]{2,}).*"), "masked", "web addresses (URLs)"),
    (re.compile(r"9{1,3}\.9{1,3}\.9{1,3}\.9{1,3}(:9+)?"), "masked", "IP addresses"),
    (re.compile(r"(\+9{1,3}[ .-]?)?(\(999\) ?|999[ .-])999[ .-]9999( ?[Aa]{1,3}\.? ?9{1,6})?"), "phone", "phone numbers"),
    (re.compile(r"999-99-9999|999 99 9999"), "id", "social security numbers"),
    (re.compile(r"99999-9999"), "zip", "ZIP+4 codes"),
)
# plain digits: a phone, an SSN, a ZIP code or a date only when the name says so too
WEAK_SHAPES = {"phone": re.compile(r"(\+?9)?9{10}"), "ssn": re.compile(r"9{9}"), "zip": re.compile(r"9{5}"), "date": re.compile(r"9{8}")}
PHONE_WORDS = {"PHONE", "FAX", "TEL", "TELEPHONE", "MOBILE"}
SSN_WORDS = {"SSN", "SOCIAL"}
ZIP_WORDS = {"ZIP", "POSTAL", "ZIPCODE", "POSTCODE"}
MIXED = 0.5            # this share or more of one strong kind (but under MIN_SHARE): a person looks


# a record number with a short prefix (the site or the system it comes from): AB-001234567, AAAA 0123456, 001234567.
# Six digits or more: a diagnosis or a procedure code has fewer
PREFIXED = re.compile(r"([Aa]{1,8}([-_ /.][Aa]{1,8})?[-_ /.#:]{0,2})?9{6,}")
PREFIXED_SHARE = 0.8    # of the values (the profile keeps the most common shapes only, so not all of them)


def shape_share(r, pattern):
    """Share of the non-null values whose shape matches the pattern (from the profile's most common shapes)."""
    nn = r.get("non_null") or 0
    return min(1.0, sum(n for shape, n in _shapes(r) if shape and pattern.fullmatch(shape.strip())) / nn) if nn else 0.0


def strong_kind(r):
    """(entity, share, what) of the strong kind most of the values have, or (None, 0, "")."""
    best = (None, 0.0, "")
    for pattern, entity, what in STRONG_SHAPES:
        share = shape_share(r, pattern)
        if entity == "email":
            share = max(share, _share(r, "n_email"))
        if what.startswith("social"):
            share = max(share, _share(r, "n_ssn"))
        if share > best[1]:
            best = (entity, share, what)
    return best


def _yyyymmdd(r):
    """the common values of an eight-digit column are dates (19000101 ... 21001231)"""
    vals = [str(v).strip() for v, _ in json.loads(r.get("top") or "[]") if v is not None and str(v).strip()]
    ok = [v for v in vals if re.fullmatch(r"(19|20)\d\d(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])", v)]
    return bool(vals) and len(ok) == len(vals)


def weak_kind(r, name):
    """(entity, reason) when plain digits fit what the name says (PHONE + ten digits, SSN + nine, ZIP + five,
    a date name + eight digits that are dates), else (None, "")."""
    parts = set(r["column"].upper().split("_"))
    if (r.get("non_null") or 0) < MIN_VALUES:
        return None, ""
    checks = []
    if name == "phone" or parts & PHONE_WORDS:
        checks.append(("phone", shape_share(r, WEAK_SHAPES["phone"]) + shape_share(r, STRONG_SHAPES[3][0]), "phone numbers"))
    if parts & SSN_WORDS:
        checks.append(("id", shape_share(r, WEAK_SHAPES["ssn"]) + shape_share(r, STRONG_SHAPES[4][0]), "social security numbers"))
    if name == "zip" or parts & ZIP_WORDS:
        checks.append(("zip", shape_share(r, WEAK_SHAPES["zip"]) + shape_share(r, STRONG_SHAPES[5][0]), "ZIP codes"))
    if name in DATE_FAMILY and _yyyymmdd(r):
        checks.append(("date", shape_share(r, WEAK_SHAPES["date"]), "dates written as YYYYMMDD"))
    for entity, share, what in checks:
        if share >= MIN_SHARE:
            return entity, f"name says so and {min(share, 1):.0%} of values are {what}"
    return None, ""


def value_evidence(r):
    """What the type and the values say on their own: (entity, reason) or (None, "")."""
    dtype = r["data_type"]
    if dtype == "DATE":
        return "date", "type DATE"
    if dtype.startswith("TIMESTAMP"):
        return "timestamp", f"type {dtype}"
    if dtype != "TEXT" or r["non_null"] < MIN_VALUES:
        return None, ""
    shares = _date_shares(r)
    d, t = shares["date"], shares["timestamp"]
    if d + t >= MIN_SHARE:
        return ("timestamp" if t >= d else "date"), f"{d + t:.0%} of values are dates"
    if shares["time"] >= MIN_SHARE:
        return "time", f"{shares['time']:.0%} of values are times of day, with no date"
    entity, share, what = strong_kind(r)
    if entity and share >= MIN_SHARE:
        return entity, f"{share:.0%} of values are {what}"
    if _share(r, "n_rtf") >= 0.5:
        return "free_text", f"{_share(r, 'n_rtf'):.0%} of values are RTF"
    if r["len_avg"] >= FREE_TEXT_LEN and _share(r, "n_space") >= 0.5:
        return "free_text", f"long text, {r['len_avg']:.0f} characters on average"
    return None, ""


# Codes. CODE_WORDS: a word of the column name (between underscores) that says it holds codes; config.yaml
# classify.code_words sets them (classify(code_words=...)). A text column with few distinct values is a code when its
# name has such a word, or when its values are written like codes (digits, capitals only, punctuation, or a phrase of
# three words or more), and in both cases none of the values seen (head, tail, longest) is written like a person's
# name: "Aaaa Aaaa", "Aaaa, Aaaa", "Aaaa A. Aaaa". A title-case phrase of category words ("Not Started", "In Progress")
# is not a name.
CODE_WORDS = {"CD", "CODE", "TYPE", "STATUS", "FLAG", "IND", "CATEGORY", "CLASS", "LEVEL", "UNIT", "MODE"}
LONG_CODE = 40          # with a code word in the name, a column of up to HIGH_CARD values this long at most is a code list
CATEGORY_WORDS = set("""NOT IN ON OFF OF AND OR NO YES OUT OTHER UNKNOWN NONE PENDING ACTIVE INACTIVE COMPLETE COMPLETED
CLOSED OPEN NEW STARTED PROGRESS CANCELLED CANCELED APPROVED DENIED REVIEW DRAFT FINAL STANDARD PRIMARY SECONDARY HIGH
LOW MEDIUM FEMALE MALE ONLY ALL SENT RECEIVED SCHEDULED MISSED DONE NEEDED REQUIRED OPTIONAL TO BE FOR AT BY THE A
ON HOLD WITHDRAWN ELIGIBLE INELIGIBLE CONSENTED ENROLLED SCREENING FOLLOW UP OFF STUDY TREATMENT""".split())
_NAME_LIKE = re.compile(r"[A-Z][a-z]+(?:['-][A-Z][a-z]+)?,? (?:[A-Z]\.? )*[A-Z][a-z]+(?:['-][A-Z][a-z]+)?\.?")


def code_word(column):
    """the code word of the column name (STATUS of VISIT_STATUS_CD), or None"""
    return next((w for w in column.upper().split("_") if w in CODE_WORDS), None)


def _values(r, tail=None, longest=None):
    """the values of the column the profile saw: head, tail, longest (strings, no empty ones)"""
    vals = [v for v, _ in json.loads(r.get("top") or "[]")] + [x[0] for x in (tail or [])] + [x[0] for x in (longest or [])]
    return sorted({str(v).strip() for v in vals if v is not None and str(v).strip()})


def name_like(values):
    """the values written like a person's name (two or three title-case words, not category words)"""
    return [v for v in values if _NAME_LIKE.fullmatch(v) and not {w.strip(".,").upper() for w in v.split()} & CATEGORY_WORDS]


def _code_shaped(v):
    """a value written like a code: it has a digit, no lowercase letter, punctuation other than - ' . , or 3+ words"""
    return bool(re.search(r"\d", v)) or not re.search(r"[a-z]", v) or bool(re.search(r"[^\w\s'.,-]", v)) or len(v.split()) >= 3


def is_code(r, tail=None, longest=None):
    """why the column is a code (its name, or how its values are written), or "" when it may hold names"""
    vals = _values(r, tail, longest)
    if not vals or name_like(vals):
        return ""
    w = code_word(r["column"])
    if w:
        return f"the name says a code ({w}) and none of the {len(vals)} values seen is written like a person's name"
    if all(_code_shaped(v) for v in vals):
        return f"all {len(vals)} values seen are written like codes (digits, capitals, punctuation or phrases)"
    return ""


def decide(r, comment="", tail=None, longest=None):
    """One profile row (and its column comment, its tail values, its longest values) -> (proposed, confidence, status,
    source, reason)."""
    if r.get("non_null") is None:    # the profile query of this column failed: a person decides
        name, _ = name_rule(r["column"])
        return name, 0.3, "review", "unknown", "could not be profiled (the query failed)"
    ev = evidence(r, tail)
    if ev == "partly":    # some values hidden, some not: PHI in some rows at least; a person looks at the rest
        name, why_name = name_rule(r["column"])
        _, share, why = masked_how(_without_empty(r), tail)
        return (name or "masked"), 0.5, "review", "masked", (f"{why_name}; " if name else "") + why + ": PHI in those rows; choose the entity"
    if ev == "masked":    # hidden on purpose in this copy, so PHI; the values cannot tell which entity
        name, why_name = name_rule(r["column"])
        stand_in, dtype = one_value(r), r.get("data_type") or ""
        how = masked_how(_without_empty(r), tail)[2]
        hidden = ((how + " (hidden on purpose, so PHI)" if how else "every value is masked in this copy of the data (hidden on purpose, so PHI)")
                  if stand_in is None else f"every value is {stand_in} in this copy of the data (a stand-in for the real value, so PHI)")
        if name:
            return name, 0.8, "auto", "masked", f"{why_name}; {hidden}"
        if stand_in is not None and (dtype == "DATE" or dtype.startswith("TIMESTAMP")):    # the real dates are to be shifted
            return ("date" if dtype == "DATE" else "timestamp"), 0.8, "auto", "masked", f"type {dtype}; {hidden}"
        return "masked", 0.6, "review", "masked", f"{hidden}: choose the entity"
    r = _without_empty(r)
    name, why_name = name_rule(r["column"])
    value, why_value = value_evidence(r)
    if name == "state":    # STATE in a name is more often a workflow state than a US state: the values decide
        share = _state_share(r)
        if share >= 0.8:
            return "state", 0.95, "auto", "name+value", f"{why_name}; {share:.0%} of the common values are US states"
        name, why_name = "", ""
    dtype, nn, distinct = r["data_type"], r["non_null"], r.get("distinct")
    if name == "masked" and dtype in ("NUMBER", "FLOAT"):    # a number cannot be masked: it is the code of the place or group
        name, why_name = "id", f"{why_name}, and the values are numbers: the code of it"

    if value == "time":    # nothing to shift; a person confirms when the name promised a date
        return "", 0.7, "review" if name else "auto", "value", f"{why_name}, but {why_value}" if name else why_value
    if value:
        if name in ("", value) or (name in DATE_FAMILY and value in DATE_FAMILY):
            both = bool(name)
            return (value, 0.95 if both else 0.9, "auto", "name+value" if both else "value",
                    f"{why_name}; {why_value}" if both else why_value)
        return name, 0.5, "review", "conflict", f"{why_name}, but {why_value}"
    weak, why_weak = weak_kind(r, name)
    if weak:
        return weak, 0.95, "auto", "name+value", f"{why_name}; {why_weak}" if why_name else why_weak
    if name in WEAK and nn >= MIN_VALUES and _share(r, f"n_{name}") >= MIN_SHARE:
        return name, 0.95, "auto", "name+value", f"{why_name}; {_share(r, f'n_{name}'):.0%} of values look like {name}"
    mixed, share, what = strong_kind(r) if dtype == "TEXT" and nn >= MIN_VALUES else (None, 0.0, "")
    if mixed and share >= MIXED:    # most values are phones (or emails, ...), some are not: PHI in those rows at least
        return mixed, 0.5, "review", "value", f"{share:.0%} of values are {what}, the rest are not" + (f" ({why_name})" if why_name else "")
    if name in DATE_FAMILY and nn:
        return name, 0.5, "review", "conflict", f"{why_name}, but the values are not dates (deid would skip them)"
    if name == "age" and is_unit_name(r["column"]) and dtype == "TEXT" and distinct and distinct <= LOW_CARD:
        seen = [str(v) for v, _ in _shapes(r) + json.loads(r.get("top") or "[]") if v is not None]
        if seen and not any(re.search(r"\d", v) for v in seen):    # "years", "days": the unit of an age, no value
            return "", 0.85, "auto", "name+value", f"{why_name}, but also UNIT, and none of the {distinct} distinct values has a digit: a unit"
    if name == "masked" and dtype == "TEXT":    # LOCATION of a wound, SITE of an implant: a place on the body
        top = [(v, n) for v, n in json.loads(r.get("top") or "[]") if v is not None and str(v).strip()]
        body = sum(n for v, n in top if is_body_site(v)) / max(sum(n for _, n in top), 1)
        if len(top) >= 3 and body >= BODY_SHARE:
            return "", 0.85, "auto", "name+value", f"{why_name}, but {body:.0%} of the common values are places on the body"
    if name and dtype in ("TEXT", "NUMBER", "FLOAT") and distinct and distinct <= len(FLAG_VALUES):
        seen = {re.sub(r"\.0+$", "", str(v).strip().lower()) for v, _ in json.loads(r.get("top") or "[]") if v is not None}
        if len(seen) >= distinct and seen <= FLAG_VALUES:    # every value is known, and all are yes / no / 0 / 1 / unknown
            return "", 0.9, "auto", "name+value", f"{why_name}, but the only values are {' / '.join(sorted(seen - {''}))}: a flag"
    if name in PERSON and dtype == "TEXT" and distinct and distinct <= LOW_CARD and nn >= REPEATS * distinct:
        return (name, 0.5, "review", "conflict",    # FIRST_..._NAME of a scale, or the few physicians of a unit: a person decides
                f"{why_name}, but only {distinct} distinct values in {nn:,} rows: names of people, or a list of categories?")
    if name:
        return name, 0.8, "auto", "name", why_name

    # no name rule and no clear value evidence: "not PHI" needs a positive reason
    if nn == 0:
        return "", 0.9, "auto", "value", "all values are null or empty"
    if dtype in ("BOOLEAN", "TIME"):
        return "", 0.9, "auto", "type", f"type {dtype}"
    if distinct is None:
        return "", 0.3, "review", "unknown", f"type {dtype}: values are not profiled"
    if nn < MIN_VALUES:
        return "", 0.3, "review", "unknown", f"only {nn} values: too little to decide"
    if dtype == "TEXT" and distinct > LOW_CARD and (r.get("len_max") or 0) >= LONG_VALUE and r.get("n_space"):
        return ("free_text", 0.5, "review", "value",    # a result column: numbers in most rows, a report in some
                f"most values are short, but the longest has {r['len_max']:,} characters: free text in some rows?")
    if dtype in ("NUMBER", "FLOAT") or _share(r, "n_number") >= MIN_SHARE:
        if distinct / nn >= UNIQUE:
            return "id", 0.5, "review", "value", "numbers, almost unique: looks like an identifier"
        if distinct > HIGH_CARD:
            return "", 0.4, "review", "value", f"numbers with {distinct:,} distinct values: identifier or measure?"
        return "", 0.8, "auto", "value", f"numbers with {distinct:,} distinct values"
    if dtype == "TEXT" and distinct > HIGH_CARD and shape_share(r, PREFIXED) >= PREFIXED_SHARE:
        return "id", 0.5, "review", "value", f"{shape_share(r, PREFIXED):.0%} of the values are long numbers, some with a short prefix: looks like an identifier"
    if _person_share(r) >= 0.5:
        return "name", 0.6, "review", "value", f"{_person_share(r):.0%} of the common values are written like 'Last, First'"
    kind, hinted, word = comment_hint(comment)
    if kind in ("person", "place"):
        return hinted, 0.5, "review", "comment", f"comment mentions '{word}'"
    if dtype == "TEXT" and distinct <= LOW_CARD:
        if r["len_max"] <= CODE_LEN and not r["n_space"]:
            return "", 0.85, "auto", "value", f"{distinct} short codes"
        if kind == "safe":
            return "", 0.8, "auto", "comment+value", f"{distinct} distinct values; comment mentions '{word}'"
        code = is_code(r, tail, longest)
        if code:
            return "", 0.85, "auto", "name+value" if code_word(r["column"]) else "value", f"{distinct} distinct values; {code}"
        people = name_like(_values(r, tail, longest))
        return "", 0.4, "review", "value", (f"only {distinct} distinct values: {len(people)} of the values seen are written like a person's name"
                                             if people else f"only {distinct} distinct values: check that they are not names")
    if dtype == "TEXT" and distinct <= HIGH_CARD and code_word(r["column"]) and (r.get("len_max") or 0) <= LONG_CODE:
        code = is_code(r, tail, longest)
        if code:
            return "", 0.8, "auto", "name+value", f"{distinct:,} distinct values; {code}"
    return "", 0.3, "review", "unknown", f"type {dtype}, no rule matches"


def _consistency(rows):
    """Same column name, different entity in different tables -> all of them go to review."""
    labels = defaultdict(Counter)
    for r in rows:
        labels[r["column"]][r["proposed"]] += 1
    for r in rows:
        seen = labels[r["column"]]
        kinds = {"date" if k in DATE_FAMILY else k for k in seen}    # date vs timestamp is fine
        if len(kinds) > 1:
            r["status"] = "review"
            r["reason"] += "; other tables: " + ", ".join(f"{k or 'none'} x{n}" for k, n in seen.most_common())


def _empty_tables(work_dir, rows, comments, databases, keep):
    """
    Rows for the columns of tables with no rows in this copy (profile skips them, so there is nothing
    to go by but the catalog). The real data may have rows, so they still go into the map:
    a column name seen in other tables takes their proposal; a new name goes to review with the
    entity its name (or its date type) points to.
    """
    from profiler import profile_path
    cat = os.path.join(work_dir, "catalog")
    if not os.path.exists(os.path.join(cat, "tables.parquet")) or not os.path.exists(os.path.join(cat, "columns.parquet")):
        return []
    empty = {(t["database"], t["schema"], t["table"]) for t in pq.read_table(os.path.join(cat, "tables.parquet")).to_pylist()
             if t.get("rows") == 0 and not os.path.exists(profile_path(work_dir, t))
             and (not databases or t["database"] in databases) and keep(t["schema"], t["table"], t["database"])}
    if not empty:
        return []
    seen = defaultdict(Counter)    # column name -> Counter of (proposed, status) in the profiled tables
    for r in rows:
        seen[r["column"]][r["proposed"], r["status"]] += 1
    out = []
    for c in sorted(pq.read_table(os.path.join(cat, "columns.parquet")).to_pylist(), key=lambda c: (c["database"], c["schema"], c["table"], c["position"])):
        key = (c["database"], c["schema"], c["table"])
        if key not in empty:
            continue
        dtype = c["data_type"]
        if seen[c["column"]]:
            (proposed, status), n = seen[c["column"]].most_common(1)[0]
            conf, source, reason = 0.6, "name", f"no rows in this copy; the same column in {n} other table(s) has {proposed or 'none'}"
        else:
            proposed, why = name_rule(c["column"])
            if not proposed and dtype.startswith(("TIMESTAMP", "DATE")):
                proposed, why = ("date" if dtype == "DATE" else "timestamp"), f"type {dtype}"
            conf, status, source = 0.4, "review", "name" if proposed else "unknown"
            reason = "no rows in this copy, so no values to look at: " + (why if proposed else "choose by the name")
            if proposed in ("id", "date", "timestamp"):    # the safe side: masked or shifted if the name is wrong
                conf, status = 0.6, "auto"
                reason = f"no rows in this copy; {why}: masked or shifted on the safe side (look again on the real data)"
            if not proposed and code_word(c["column"]):
                conf, status, source = 0.7, "auto", "name"
                reason = f"no rows in this copy; the name says a code ({code_word(c['column'])})"
        out.append({"database": c["database"], "schema": c["schema"], "table": c["table"], "column": c["column"],
                    "data_type": dtype, "scanned": 0, "distinct": 0, "null_pct": None, "proposed": proposed,
                    "confidence": conf, "status": status, "source": source, "reason": reason,
                    "comment": comments.get(key + (c["column"],), ""), "evidence": "empty"})
    return out


def _few_values(rows):
    """
    A column with too few values to decide (fewer than MIN_VALUES) takes the decision of the same column name in other
    tables, where it was decided from enough values without a person ("auto"); else a code word in its name makes it a
    code. Changes the rows in place.
    """
    seen = defaultdict(Counter)
    for r in rows:
        if r["status"] == "auto" and r["source"] not in ("name",):
            seen[r["column"]][r["proposed"]] += 1
    for r in rows:
        if not (r["status"] == "review" and r["source"] == "unknown" and r["reason"].endswith("too little to decide")):
            continue
        if seen[r["column"]]:
            (proposed, n), = seen[r["column"]].most_common(1)
            r.update(proposed=proposed, confidence=0.7, status="auto", source="name",
                     reason=f"{r['reason'].split(':')[0]} here; the same column in {n} other table(s) is {proposed or 'none'}")
        elif code_word(r["column"]) and not name_rule(r["column"])[0]:
            r.update(proposed="", confidence=0.7, status="auto", source="name",
                     reason=f"{r['reason'].split(':')[0]} here; the name says a code ({code_word(r['column'])})")


def _side_path(work_dir, r, kind):
    """the file of one table in work/<kind>: tail, longest, guard"""
    safe = lambda name: re.sub(r"[^A-Za-z0-9_.$-]", "_", name)
    return os.path.join(work_dir, kind, safe(r["database"]), safe(r["schema"]), safe(r["table"]) + ".json")


def _read_tail(work_dir, r, kind="tail"):
    """{column: [[value, count, ...], ...]} of a table's least frequent values (kind tail) or longest values (kind
    longest), from deidlake/understand/rare.py, or {}"""
    try:
        with open(_side_path(work_dir, r, kind)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _comments(work_dir):
    """{(database, schema, table, column): comment} from the catalog; empty if there is none."""
    path = os.path.join(work_dir, "catalog", "columns.parquet")
    if not os.path.exists(path):
        return {}
    return {(c["database"], c["schema"], c["table"], c["column"]): " ".join((c["comment"] or "").split())[:300]
            for c in pq.read_table(path).to_pylist()}


# What the relations say decides a column only when the column's own evidence is weak: no proposal, or "id" from the
# name or from "numbers, almost unique". A mask, a value kind (dates, phones, ...) or a name rule other than id stay.
# A code ("none" from the values: few distinct values, short codes) stays a code unless the column points to the
# patient or visit key and its name says so too: small numbers are found inside a patient key by chance.
# A link to the key of any other table changes nothing: that is a row of something, a code or an identifier, a person
# decides (the reason says where it points).
WEAK_SOURCES = ("unknown", "value", "name", "conflict")


def by_relation(decision, ev):
    """(proposed, confidence, status, source, reason) after what the relations say (colevidence.for_classify)"""
    proposed, conf, status, source, reason = decision
    if not ev or source not in WEAK_SOURCES or proposed not in ("", "id"):
        return decision
    kind, why = ev["kind"], ev["why"]
    code = proposed == "" and source != "unknown"            # the values said: a code, a flag, a measure
    if kind in ("patient", "visit"):
        if code and not ev.get("hint"):
            return "id", 0.5, "review", "relation", f"{why}, but the values looked like a code ({reason}) and the name does not say so"
        return "id", 0.95, "auto", "relation", why
    if kind == "lookup":
        return "", 0.85, "auto", "relation", why + ": a code, not PHI"
    if kind == "key":
        return proposed, conf, status, source, f"{reason}; {why}"
    # staff, person: a code stays a code; but few different values that wait for a person anyway may be the staff themselves
    if code and not (kind == "staff" and status == "review"):
        return decision
    return "id", 0.5, "review", "relation", why + (": a staff column?" if kind == "staff" else ": whose identifier?")


# PHI Guard (deidlake/understand/phiguard.py): "is there PHI in this text", asked for every value the profile saw of the
# text columns in review. It was made for notes and suspects many short codes and names of procedures too, so what it
# suspects proves nothing and proposes no entity. What it does not suspect says more (columns known to hold names always had
# 20% or more of their values suspected): see _no_names. The counts go into the reason, and the values
# it suspects are kept (work/guard, one file per table, like the tail) so that the review page can mark them. Rare values
# (in at most RARE rows) are counted apart: a false alarm often repeats in many rows, but so does the name of a staff
# member or of a patient with many rows. The same question on some columns that are already decided (names, codes) shows
# how far its answers can be trusted on this data.
GUARD_SOURCES = ("value", "unknown", "comment")
RARE = 2
GUARD_CONTROLS = 40    # decided columns of each kind that are asked too


def _value_counts(r, tail=None, longest=None):
    """{value: rows it was seen in} of the values _values() gives"""
    out = {}
    for v, n in [x[:2] for x in json.loads(r.get("top") or "[]") + (tail or []) + (longest or [])]:
        if v is not None and str(v).strip():
            out[str(v).strip()] = max(int(n or 0), out.get(str(v).strip(), 0))
    return out


def guard_counts(counts, labels):
    """{"n", "phi", "unsure", "rare", "rare_phi"} of one column: values labelled, with PHI, not decided; the same for rare ones"""
    got = [(labels[v], n <= RARE) for v, n in counts.items() if v in labels]
    return {"n": len(got), "phi": sum(x == "PHI_PRESENT" for x, _ in got),
            "unsure": sum(x not in ("PHI_PRESENT", "NO_PHI_PRESENT") for x, _ in got),
            "rare": sum(rare for _, rare in got), "rare_phi": sum(rare and x == "PHI_PRESENT" for x, rare in got)}


GUARD_BANDS = ("50% or more", "20-50%", "under 20%", "0%")


NO_NAMES_MIN = 5       # with fewer values than this all of them must be seen, and none written like a person's name
NO_NAMES_SEEN = 0.9    # else this share of the distinct values must be seen


def _no_names(r, c, values):
    """
    PHI Guard suspects nothing in a column of few distinct values that waits because they might be names: "" when it is
    "none" for that, else why it still waits. Never asked for long texts: a sample proves nothing there.
    """
    distinct = r["distinct"] - (r.get("_blank") or 0)    # an empty text counts as a value there, not here
    if c["unsure"]:
        return "the model did not decide on some values"
    if {w.lower().rstrip("s") for w in r["column"].split("_")} & {w.rstrip("s") for w in PERSON_WORDS}:
        return "the name says a person"
    if r["proposed"] or "; other tables" in r["reason"]:
        return "another entity proposed, here or in other tables"
    if distinct < 2:
        return "one value only"
    if c["n"] < (distinct if distinct < NO_NAMES_MIN else NO_NAMES_SEEN * distinct):
        return "not all values seen"
    if distinct < NO_NAMES_MIN and name_like(values):
        return "under 5 values, some written like a name"
    return ""


def _band(c):
    share = c["phi"] / c["n"]
    return GUARD_BANDS[0 if share >= 0.5 else 1 if share >= 0.2 else 2 if share else 3]


def _write_guard(work_dir, chosen, suspects):
    """work/guard/<DB>/<SCHEMA>/<TABLE>.json: {column: [values PHI Guard suspects]} of the tables classified now; an older
    file of such a table goes, its answers were for another run.  (PHI: stays in the work dir)"""
    by_path = {_side_path(work_dir, r, "guard"): {} for r in chosen}
    for r, values in suspects:
        by_path[_side_path(work_dir, r, "guard")][r["column"]] = values
    for path, columns in by_path.items():
        if columns:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "w") as f:
                json.dump(columns, f)
            os.replace(path + ".tmp", path)
        elif os.path.exists(path):
            os.remove(path)


def _guard(rows, counts_of, text_check):
    """Ask PHI Guard about the text columns in review; adds the counts to their reasons, decides the ones of
    _no_names, prints counts only.
    Returns [(row, [values it suspects])]."""
    seen = lambda r: counts_of.get((r["database"], r["schema"], r["table"], r["column"])) or {}
    text = [r for r in rows if r["data_type"] == "TEXT" and r["evidence"] == "values" and seen(r)]
    asked = [r for r in text if r["status"] == "review" and r["source"] in GUARD_SOURCES]
    auto = [r for r in text if r["status"] == "auto"]
    controls = {"names": [r for r in auto if r["proposed"] in PERSON][:GUARD_CONTROLS],
                "codes": [r for r in auto if not r["proposed"] and r["source"] in ("value", "name+value")][:GUARD_CONTROLS]}
    if not asked:
        return []
    labels = text_check(sorted({v for r in asked + controls["names"] + controls["codes"] for v in seen(r)}))
    if not labels:
        return []
    bands, every, suspects, cleared, waits = defaultdict(Counter), [], [], 0, Counter()
    in_order = lambda c: {b: c[b] for b in GUARD_BANDS if c[b]}

    def total(counts):
        t = {k: sum(c[k] for c in counts) for k in ("n", "phi", "rare", "rare_phi")}
        return f"suspects {t['phi']:,} of {t['n']:,} values" + (f" ({t['phi'] / t['n']:.0%})" if t["n"] else "") + f", {t['rare_phi']:,} of the {t['rare']:,} rare ones"

    for r in asked:
        c = guard_counts(seen(r), labels)
        if not c["n"]:
            continue
        every.append(c)
        bands[_pattern(r["reason"])][_band(c)] += 1
        suspects.append((r, [v for v in seen(r) if labels.get(v) == "PHI_PRESENT"]))
        r["reason"] += (f"; PHI Guard suspects {c['phi']} of {c['n']} values, {c['rare_phi']} of {c['rare']} rare ones"
                        + (f", {c['unsure']} not decided" if c["unsure"] else ""))
        if r["source"] == "value" and r["distinct"] and r["distinct"] <= LOW_CARD and not c["phi"]:
            why = _no_names(r, c, list(seen(r)))
            if why:
                waits[why] += 1
            else:
                r.update(status="auto", confidence=0.7, source="PHI Guard")
                cleared += 1
    print(f"PHI Guard: {len(every)} text columns in review: {total(every)} (rare: in at most {RARE} rows)")
    print("  columns, by the share of their values it suspects:", in_order(sum(bands.values(), Counter())))
    for why, c in sorted(bands.items(), key=lambda kv: -sum(kv[1].values()))[:6]:
        print(f"    {why}: {in_order(c)}")
    print(f"  nothing suspected in a column of few values: {cleared} columns -> none, automatic; {sum(waits.values())} still wait"
          + (f": {dict(waits.most_common())}" if waits else ""))
    for kind, rs in controls.items():
        counts = [c for c in (guard_counts(seen(r), labels) for r in rs) if c["n"]]
        print(f"  to compare, {len(counts)} columns already decided as {kind}: {total(counts)}; {in_order(Counter(map(_band, counts)))}")
    return suspects


def _pattern(reason):
    """a reason without its numbers, quoted values and column names: the kind of reason"""
    p = re.sub(r"'[^']*'", "'…'", reason or "")
    p = re.sub(r"\b[A-Z][A-Z0-9]*(?:[_.][A-Z0-9]+)+\b", "NAME", p)       # column and table names (types such as TEXT stay)
    p = re.sub(r"\d[\d,.]*%?", "N", p)
    return p.split(";")[0][:80]


def reason_patterns(rows, top=12):
    """{"source: kind of reason": count} of the review columns, most common first (counts only, no names)"""
    return dict(Counter(f"{r['source']}: {_pattern(r['reason'])}" for r in rows).most_common(top))


def _relation_counts(rows, evidence):
    """{kind: {before -> after}} of the columns the relations speak about"""
    out = defaultdict(Counter)
    for r in rows:
        ev = evidence.get((r["database"], r["schema"], r["table"], r["column"]))
        if ev:
            out[ev["kind"]][f"{r.get('_before') or 'none'} -> {(r['proposed'] or 'none')}/{r['status']}"] += 1
    return {k: dict(v.most_common(4)) for k, v in sorted(out.items(), key=lambda kv: -sum(kv[1].values()))}


def classify(work_dir=WORK_DIR, databases=None, schemas=None, relation_evidence=None, code_words=None, text_check=None, only=None):
    """
    Classify every profiled column that matches the filters and write the review file.
    schemas is a list of schema names or {schema: [tables]}, as in discover().
    relation_evidence: {(database, schema, table, column): {"kind", "why"}} from deidlake/understand/colevidence.py.
    code_words: the words of a column name that say it holds codes (config.yaml classify.code_words), else CODE_WORDS.
    only: a selection like schemas: the tables to write. The other tables are read too (the same column name elsewhere and
        this copy's stand-ins count, so a table gets the decisions of a full run), but their lines in the review file stay as
        they were, and PHI Guard is not asked about them.
    text_check: values -> {value: label}, PHI Guard (deidlake/understand/phiguard.py); None = not asked.
    Returns the rows it wrote anew (list of dicts). Prints counts only, no names and no values.
    """
    global LEARNED, CODE_WORDS
    if code_words is not None:
        CODE_WORDS = {str(w).upper() for w in code_words}
    rows, comments, keep = [], _comments(work_dir), selector(schemas)
    chosen = selector(only)
    if only:
        in_scope = keep
        keep = lambda schema, table, database=None: in_scope(schema, table, database) or chosen(schema, table, database)
    profiled = []
    recounts = {}    # columns counted again on the whole table (review.recount()): their numbers replace the sample's
    for path in glob.glob(os.path.join(work_dir, "recount", "*", "*", "*.json")):
        with open(path) as f:
            for column, s in json.load(f).items():
                if s.get("key") and s.get("non_null") is not None:
                    recounts[tuple(s["key"]) + (column,)] = s
    for path in sorted(glob.glob(os.path.join(work_dir, "profile", "*", "*", "*.parquet"))):
        for r in pq.read_table(path).to_pylist():
            if (databases and r["database"] not in databases) or not keep(r["schema"], r["table"], r["database"]):
                continue
            s = recounts.get((r["database"], r["schema"], r["table"], r["column"]))
            if s:
                r.update({k: v for k, v in s.items() if k not in ("key", "rows")}, scanned=s.get("rows") or r["scanned"])
            profiled.append(r)
    # this copy's own stand-ins, from every profile in scope: a value that fills PHI-named columns in several tables
    LEARNED = masking.learn([r for r in profiled if r.get("non_null") is not None], lambda c: name_rule(c)[0])
    tails, longs, counts_of = {}, {}, {}
    for r in profiled:
        key = (r["database"], r["schema"], r["table"])
        if key not in tails:
            tails[key], longs[key] = _read_tail(work_dir, r), _read_tail(work_dir, r, "longest")
        tail = tails[key].get(r["column"])
        if text_check and r["data_type"] == "TEXT":
            counts_of[key + (r["column"],)] = _value_counts(r, tail, longs[key].get(r["column"]))
        comment = comments.get(key + (r["column"],), "")
        first = decide(r, comment, tail, longs[key].get(r["column"]))
        proposed, conf, status, source, reason = by_relation(first, (relation_evidence or {}).get(key + (r["column"],)))
        rows.append({**{k: r[k] for k in FIELDS[:6]}, "distinct": r.get("distinct"),
                     "null_pct": round(100 * (1 - r["non_null"] / r["scanned"]), 1) if r["scanned"] and r["non_null"] is not None else None,
                     "proposed": proposed, "confidence": conf, "status": status,
                     "source": source, "reason": reason, "comment": comment, "evidence": evidence(r, tail),
                     "_blank": sum(v is not None and not str(v).strip() for v, _ in json.loads(r.get("top") or "[]")),
                     "_before": f"{first[0] or 'none'}/{first[2]}"})
    _few_values(rows)
    _consistency(rows)
    rows += _empty_tables(work_dir, rows, comments, databases, keep)    # after the consistency check: they have no values to compare
    if only:
        rows = [r for r in rows if chosen(r["schema"], r["table"], r["database"])]
    empty = [r for r in rows if r["evidence"] == "empty" and not r["scanned"]]
    if empty:
        print(f"{len(empty)} columns of {len({(r['database'], r['schema'], r['table']) for r in empty})} tables with no rows in this copy: "
              "decided by the name (look again on the real data)")
    _write_guard(work_dir, rows, _guard(rows, counts_of, text_check) if text_check else [])

    out = os.path.join(work_dir, "mapping")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "mapping_review.csv")
    old = _lines(path)
    others = [r for r in old or [] if not chosen(r["schema"], r["table"], r["database"])] if only else []
    before = None if old is None else {(r["database"], r["schema"], r["table"], r["column"]): (r["proposed"], r["status"])
                                       for r in old if not only or chosen(r["schema"], r["table"], r["database"])}
    with open(path + ".tmp", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(others + rows, key=lambda r: (r["database"], r["schema"], r["table"])) if only else rows)
    os.replace(path + ".tmp", path)

    if only:
        print(f"only the chosen tables; {len(others)} columns of the other tables stay as they were")
    review = [r for r in rows if r["status"] == "review"]
    tables = {(r["database"], r["schema"], r["table"]) for r in rows}
    print(f"{len(rows)} columns in {len(tables)} tables: {len(rows) - len(review)} auto, {len(review)} review "
          f"({len({r['column'] for r in review})} distinct column names)")
    print("auto, by entity   :", dict(Counter(r["proposed"] or "none" for r in rows if r["status"] == "auto").most_common()))
    print("review, by source :", dict(Counter(r["source"] for r in review).most_common()))
    print("review, by reason :", reason_patterns(review))
    if relation_evidence is not None:
        by_rel = [r for r in rows if r["source"] == "relation"]
        print(f"decided by the relations: {len(by_rel)} columns", dict(Counter(f"{r['proposed'] or 'none'}/{r['status']}" for r in by_rel).most_common()))
        print("relations, by kind (before -> now):", _relation_counts(rows, relation_evidence))
    print("what the profile saw:", dict(Counter(r["evidence"] for r in rows).most_common()),
          "(masked / empty: the decision rests on the name; look again on the real data)")
    if LEARNED:    # counts only: the stand-ins themselves are not printed
        print(f"stand-ins of this copy: {len(LEARNED)} value(s) that fill PHI-named columns in several tables, "
              f"{sum(v['columns'] for v in LEARNED.values())} columns in all")
    if before is not None:
        print(_compare(before, rows))
    print(f"-> {path}")
    return rows


def _lines(path):
    """the lines of the review file as the last run left them, or None"""
    if not os.path.exists(path):
        return None
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _compare(before, rows):
    """one line of counts: what changed since the last run (no names, no values)"""
    now = {(r["database"], r["schema"], r["table"], r["column"]): (r["proposed"], r["status"]) for r in rows}
    reasons = {(r["database"], r["schema"], r["table"], r["column"]): r["reason"] for r in rows}
    both = now.keys() & before.keys()
    proposal = sum(now[k][0] != before[k][0] for k in both)
    to_auto = sum(before[k][1] == "review" and now[k][1] == "auto" for k in both)
    to_review = sum(before[k][1] == "auto" and now[k][1] == "review" for k in both)
    moves = Counter(f"{before[k][0] or 'none'}->{now[k][0] or 'none'}" for k in both if now[k][0] != before[k][0])
    line = (f"since the last run: {proposal} proposals changed, {to_auto} review -> auto, {to_review} auto -> review, "
            f"{len(now.keys() - before.keys())} new columns, {len(before.keys() - now.keys())} gone")
    line += f"; changes: {dict(moves.most_common(8))}" if moves else ""
    # why the proposals changed: the kind of the new reason, per change (counts only, no names)
    why = Counter(f"{before[k][0] or 'none'}->{now[k][0] or 'none'}: {_pattern(reasons[k])}" for k in both if now[k][0] != before[k][0])
    return line + (f"\n  changed, by reason: {dict(why.most_common(10))}" if why else "")
