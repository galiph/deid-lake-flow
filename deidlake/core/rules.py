# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Name rules: guess the deid entity of a column from the parts of its name.
The column name is split on "_"; the first rule that matches wins.
"""

import re

# (entity, any of these name parts, and also this part or None)
RULES = [
    ("id", {"ID"}, None),
    ("timestamp", {"TS", "DTTM", "DATETIME", "DOB", "TM", "DT", "DTIME", "DATE"}, None),
    ("id", {"MRN", "ACCOUNT", "EMPI", "NO"}, None),
    ("masked", {"LOCATION", "PLAN", "PROVIDER", "ETHNICITY", "RACE"}, None),
    ("address", {"ADDRESS1", "ADDRESS2"}, None),
    ("city", {"CITY"}, None),
    ("country", {"COUNTRY"}, None),
    ("state", {"STATE"}, None),
    ("email", {"EMAIL"}, None),
    ("zip", {"ZIP"}, None),
    ("name", {"FULL"}, "NAME"),
    ("first_name", {"FIRST"}, "NAME"),
    ("middle_name", {"MIDDLE"}, "NAME"),
    ("last_name", {"LAST"}, "NAME"),
    ("name", {"PERSONNEL"}, None),
    ("age", {"AGE"}, None),
    ("phone", {"PHONE"}, None),
    ("organization", {"ORGANIZATION"}, None),
    ("id", {"KEY", "SK", "NBR", "NUM", "NUMBER"}, None),    # last: ..._NBR_LOCATION is a location, not a number
    ("id", {"IDENTIFIER"}, None),    # not IDENTIFIER_TYPE, see NOT_THE_ID
]


NOT_THE_ID = {"TYPE", "CODE", "CD", "CDE", "STATUS", "CATEGORY", "CLASS", "NAME", "DESC", "DESCRIPTION", "FLAG", "IND", "SYSTEM", "SOURCE"}    # with IDENTIFIER: about the identifier
CODE_PARTS = {"CD", "CODE", "CDE"}    # with a "masked" name: the code of the place or group, see name_rule
# A LOCATION or SITE can be a place on the body. Words that name one, and words that show a
# place of care after all ("Heart Center", "Hand Clinic"): see classify.decide
BODY_WORDS = {
    "head", "scalp", "face", "forehead", "eye", "ear", "nose", "mouth", "lip", "jaw", "chin", "cheek", "neck", "throat",
    "shoulder", "arm", "elbow", "forearm", "wrist", "hand", "finger", "thumb", "chest", "breast", "back", "spine",
    "abdomen", "abdominal", "flank", "groin", "inguinal", "pelvis", "pelvic", "hip", "buttock", "buttocks", "sacrum",
    "sacral", "coccyx", "perineum", "thigh", "leg", "knee", "calf", "shin", "ankle", "foot", "heel", "toe", "skin",
    "torso", "trunk", "axilla", "rib", "sternum", "clavicle", "scapula", "femur", "tibia", "fibula", "humerus", "radius",
    "ulna", "lumbar", "thoracic", "cervical", "cranial", "occiput", "occipital", "ischium", "trochanter", "malleolus",
    "umbilicus", "navel", "genital", "penis", "scrotum", "vagina", "vulva", "rectum", "anus", "tongue", "limb",
    "extremity", "quadrant", "left", "right", "bilateral", "upper", "lower", "anterior", "posterior", "lateral",
    "medial", "proximal", "distal", "dorsal", "ventral"}
CARE_WORDS = {"center", "centre", "clinic", "unit", "room", "floor", "hospital", "institute", "department", "dept",
              "wing", "ward", "office", "lab", "laboratory", "suite", "building", "campus", "pavilion", "tower",
              "station", "pod", "bay", "bed", "icu", "er", "ed", "or", "pacu", "nicu"}


def is_body_site(value):
    """True for a value such as "Left heel" or "Abdomen": a body word and no word of a place of care."""
    words = set(re.findall(r"[a-z]+", str(value).lower()))
    return bool(words & BODY_WORDS) and not words & CARE_WORDS


UNIT_PARTS = {"UNIT", "UNITS", "UOM"}    # AGE_UNIT holds "years" / "days", not an age: see classify.decide


def is_unit_name(column):
    return bool(set(column.upper().split("_")) & UNIT_PARTS)


def name_rule(column):
    """Returns (entity, reason); ("", "") when no rule matches."""
    order = column.upper().split("_")
    parts, pairs = set(order), {frozenset(p) for p in zip(order, order[1:])}
    for entity, any_of, also in RULES:
        hit = parts & any_of
        if hit == {"IDENTIFIER"} and parts & NOT_THE_ID:
            continue
        if also:    # LAST_NAME or NAME_LAST, not LAST_..._NAME where LAST means "most recent"
            hit = {h for h in hit if frozenset((h, also)) in pairs}
        if hit:
            code = parts & CODE_PARTS if entity == "masked" else None
            if code:    # LOCATION_CD: not the name of the place but its code, which other tables join on
                return "id", f"name has {'+'.join(sorted(hit))} and {'+'.join(sorted(code))}: the code of it"
            return entity, f"name has {'+'.join(sorted(hit) + ([also] if also else []))}"
    return "", ""


# Words in the column comment (the description stored in Snowflake). They only help when
# no name rule matches: a person or place word sends the column to review with a proposal,
# a "safe" word lets a column with few distinct values pass as not PHI.
PERSON_WORDS = {"surgeon", "physician", "provider", "nurse", "staff", "doctor", "anesthesiologist",
                "anesthetist", "clinician", "practitioner", "employee", "user", "personnel",
                "resident", "attending", "assistant", "technician", "caregiver", "guarantor"}
PLACE_WORDS = {"room", "location", "facility", "department", "hospital", "clinic", "site", "campus"}
SAFE_WORDS = {"status", "type", "category", "classification", "class", "flag", "indicator",
              "priority", "level", "method", "mode"}


def comment_hint(comment):
    """Returns (kind, proposed entity, word); kind is "person", "place", "safe" or None."""
    words = set(re.findall(r"[a-z]+", (comment or "").lower()))
    person = sorted(words & PERSON_WORDS)
    if "name" in words and (person or "patient" in words):
        return "person", "name", "name"
    if person:
        return "person", "masked", person[0]
    for kind, proposal, vocabulary in (("place", "masked", PLACE_WORDS), ("safe", "", SAFE_WORDS)):
        hit = sorted(words & vocabulary)
        if hit:
            return kind, proposal, hit[0]
    return None, "", ""
