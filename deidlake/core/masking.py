"""
How this copy of the data hides values. A copy made for us is often masked already, and not in one way: one table
writes *****, another XXX-XX-1234, another [NAME] or REDACTED, another puts the same stand-in value in every row, another a
hash. A masked column is PHI in the real data (it was hidden on purpose); its values cannot say which entity.

Three kinds of evidence, all from the profile (head values with their counts, the tail, the shapes):
  pattern   the value itself looks hidden: mask characters (* X # •), a placeholder in brackets ([NAME], <PHI>), a word
            (REDACTED, REMOVED, WITHHELD, ...), or a value mostly made of mask characters (XXX-XX-1234, J*** D**)
  learned   a stand-in of this copy: one value that fills whole columns whose names say PHI, in more than one table.
            It is learned from the profiles (learn()), so each copy's own stand-in is found, whatever it is
  token     a hash or token in place of the value: hex strings of one length (32, 40, 64), almost all different

Not a mask: many nulls or empty strings (often just missing data), flags (Y / N / 0 / 1), a constant in columns whose
names say nothing of PHI (a source system, a load date). This module prints no value.
"""

import json
import re
from collections import defaultdict

MASK_CHARS = "*X#•●█?"
# PRIVATE, CONFIDENTIAL, RESTRICTED, PROTECTED are left out: they are real values too (a private insurance, a
# confidential note type)
MASK_WORDS = {"MASKED", "REDACTED", "REMOVED", "HIDDEN", "WITHHELD", "SUPPRESSED", "DEIDENTIFIED", "DE-IDENTIFIED", "ANONYMIZED", "ANONYMISED", "PSEUDONYMIZED", "SCRUBBED",
              "PHI", "PII", "NOT DISCLOSED", "UNDISCLOSED", "BLINDED", "OBFUSCATED", "ENCRYPTED"}
PLACEHOLDER_WORDS = {"NAME", "FIRSTNAME", "LASTNAME", "FULLNAME", "PATIENT", "PERSON", "DATE", "DOB", "BIRTHDATE", "BIRTH", "MRN",
                     "SSN", "ADDRESS", "STREET", "CITY", "ZIP", "ZIPCODE", "POSTAL", "PHONE", "FAX", "EMAIL", "ACCOUNT", "PROVIDER",
                     "PHYSICIAN", "DOCTOR", "HOSPITAL", "AGE", "CONTACT", "URL", "IP", "PHI", "PII", "REDACTED", "MASKED", "REMOVED",
                     "HIDDEN", "DEIDENTIFIED", "ID", "IDENTIFIER", "MEMBER", "GUARANTOR", "SUBSCRIBER"}
STRONG_WORDS = {"MASKED", "REDACTED", "REMOVED", "WITHHELD", "SUPPRESSED", "DEIDENTIFIED", "DE-IDENTIFIED", "ANONYMIZED",
                "ANONYMISED", "PSEUDONYMIZED", "SCRUBBED", "OBFUSCATED"}
FLAGS = {"0", "1", "Y", "N", "YES", "NO", "TRUE", "FALSE", "T", "F", "UNKNOWN", "UNK", "N/A", "NA", "NONE", "NULL", "-", ""}
_BRACKET = re.compile(r"^[\[<{(]{1,3}\s*[A-Za-z][A-Za-z0-9 _./-]{0,40}\s*[\]>})]{1,3}$")    # [NAME], <<PATIENT>>, {PHI}
_HEX = re.compile(r"^[0-9a-fA-F]+$")
HASH_LENGTHS = (32, 40, 56, 64, 96, 128)
FULL = 0.95            # this share of the non-null values hidden: the column is masked
PARTLY = 0.2           # this share or more (but under FULL): partly masked, a person looks
MIN_VALUES = 20        # fewer non-null values: too few to say


def pattern(value):
    """The kind of hiding the value itself shows ("stars", "placeholder", "word", "partial") or None."""
    v = str(value).strip()
    if len(v) < 2:
        return None
    up = v.upper()
    core = re.sub(r"[\s\-_./:,()\[\]<>{}]", "", up)
    if core and all(c in MASK_CHARS for c in core) and len(core) >= 2:
        if set(core) <= {"X"} and len(core) < 3:            # "X" or "XX" can be a code
            return None
        return "stars"
    words = re.sub(r"[^A-Z\- ]", " ", up).split()
    # [NAME], <PATIENT NAME>, {DOB}: the brackets name what was taken out. Other text in brackets is a value ([Required],
    # <Select>, (blank) in a tooltip or a code column)
    inner = re.sub(r"[^A-Z]", " ", up).split()
    if _BRACKET.match(v) and not re.search(r"\d", v) and 0 < len(inner) <= 3 and set(inner) & PLACEHOLDER_WORDS:
        return "placeholder"
    # a mask word alone (REDACTED, CONFIDENTIAL), or a strong one with a word or two (NAME REDACTED, DATA REMOVED);
    # PRIVATE ROOM or CONFIDENTIAL NOTE TYPE stay values
    if words and (" ".join(words) in MASK_WORDS or (len(words) <= 3 and set(words) & STRONG_WORDS)):
        return "word"
    if len(core) >= 4:
        hidden = sum(c in MASK_CHARS for c in core)
        if hidden / len(core) >= 0.5 and hidden >= 3:       # XXX-XX-1234, J*** D**, ****1234
            return "partial"
    return None


def _top(r):
    return [(str(v), n) for v, n in json.loads(r.get("top") or "[]") if v is not None and str(v).strip()]


def _non_null(r):
    """non-null values, empty strings left out (they are not hiding)"""
    empty = sum(n for s, n in json.loads(r.get("shapes") or "[]") if s is not None and not s.strip())
    return max(0, (r.get("non_null") or 0) - empty)


def constant(r):
    """The one value of a column that holds one value only (nulls and empty strings left out), else None."""
    top = _top(r)
    if r.get("distinct") != 1 or _non_null(r) < MIN_VALUES or not top:
        return None
    return top[0][0].strip()


def learn(rows, phi_name):
    """
    The stand-ins of this copy: {value (upper case): {"columns": n, "tables": n}} for a value that fills whole columns
    whose names say PHI of at least two kinds (a name and a phone: no real value is both; a state that is MA everywhere
    is one kind only), in at least two tables, and fills more PHI-named columns than other ones.
    rows: the profile rows of every table. phi_name(column) -> the entity its name says, or "".
    Flags and numbers other than 0 are never stand-ins.
    """
    seen = defaultdict(lambda: {"phi": 0, "other": 0, "tables": set(), "kinds": set()})
    for r in rows:
        v = constant(r)
        if v is None:
            continue
        key = v.upper()
        if key in FLAGS - {"0"} or (re.fullmatch(r"-?\d+(\.\d+)?", key) and not re.fullmatch(r"0+(\.0+)?", key)):
            continue
        s = seen[key]
        kind = phi_name(r["column"])
        if kind:
            s["phi"] += 1
            s["tables"].add((r["database"], r["schema"], r["table"]))
            s["kinds"].add(kind)
        else:
            s["other"] += 1
    return {k: {"columns": s["phi"] + s["other"], "tables": len(s["tables"])} for k, s in seen.items()
            if len(s["kinds"]) >= 2 and len(s["tables"]) >= 2 and s["phi"] > s["other"]}


def _token(r):
    """hashes or tokens: the common values are hex of one usual hash length, and almost all different"""
    top, nn = _top(r), _non_null(r)
    if nn < MIN_VALUES or not top or (r.get("distinct") or 0) < 0.9 * nn:
        return False
    lengths = {len(v.strip()) for v, _ in top}
    return len(lengths) == 1 and lengths.pop() in HASH_LENGTHS and all(_HEX.match(v.strip()) for v, _ in top)


LOW_CARD = 50          # a column with this few distinct values is a list (codes, labels, tooltips)


def column(r, tail=None, learned=None, phi_named=True):
    """
    What hides the values of one profiled column: (state, share, why), state "masked", "partly" or None.
    share is the share of the non-null values that are hidden (from the head counts; the tail adds the rare ones).
    """
    nn = _non_null(r)
    if nn < 1:
        return None, 0.0, ""
    learned = learned or {}
    if _token(r):
        return "masked", 1.0, "the values are hashes or tokens (hex of one length, almost all different)"
    hidden, kinds = 0, defaultdict(int)
    seen = set()
    for v, n in _top(r) + [(str(v), n) for v, n in (tail or []) if v is not None and str(v).strip()]:
        if v in seen:
            continue
        seen.add(v)
        k = "stand-in" if v.strip().upper() in learned else pattern(v)
        if k:
            hidden += n
            kinds[k] += n
    share = min(1.0, hidden / nn)
    if not kinds:
        return None, 0.0, ""
    what = {"stars": "mask characters (* X #)", "placeholder": "placeholders in brackets", "word": "words such as REDACTED",
            "partial": "values mostly of mask characters (such as XXX-XX-1234)",
            "stand-in": "the stand-in this copy puts in other PHI columns too"}
    how = ", ".join(what[k] for k, _ in sorted(kinds.items(), key=lambda x: -x[1]))
    if share >= FULL:
        return "masked", share, f"every value is hidden in this copy: {how}"
    if share >= PARTLY:
        listy = (r.get("distinct") or 0) <= LOW_CARD and not phi_named
        if listy and set(kinds) <= {"placeholder", "word"}:    # [Patient Name] in a list of labels: a label, not a mask
            return None, share, ""
        return "partly", share, f"{share:.0%} of the values are hidden in this copy ({how}), the rest are not"
    return None, share, ""
