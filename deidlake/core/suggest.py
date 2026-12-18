# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Model suggestions for the columns, next to the rules. Everything runs on this machine.

Usage in a notebook (after classify(), and best after review.tails()):
    from suggest import learn, llm, background, progress, auto_decide

    learn()                 # a small model that learns from your decisions (instant)
    llm()                   # a local language model reads name, comment and sample values of every undecided column
    background()            # the same as llm(), but the notebook stays free; progress()
    auto_decide()           # decide the columns on which the sources agree

Two models:
  learned  Naive Bayes on the column name, type, comment and value shape. It is trained on
           your own decisions and on the automatic columns. No download.
  llm      A local model: served by Ollama on 127.0.0.1 (install it with llm_setup.sh), or a
           John Snow Labs medical model inside the Spark session (llm(api="jsl", spark=spark)).
           It gets real sample values, so its input is PHI: it must stay a local model.
Suggestions go to <work_dir>/mapping/suggestions.json and show up in the review app.
auto_decide() writes a decision (marked "model") only when the language model and one
other source agree; "not PHI" needs every source to agree. You can change it in the app.
"""

import ast
import fcntl
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict

import review
from discover import WORK_DIR, selector
from profiler import spawn, tail

MODEL = "gemma3:12b"
URL = "http://127.0.0.1:11434"
LABELS = tuple(e for e in review.ENTITIES if e not in ("rule_based_free_text", "masked_stars", "masked_date", "masked_number")) + ("none",)    # those: chosen by hand only
MEANING = {
    "id": "identifier of a person, encounter, account, order or record (MRN, keys, numbers that identify)",
    "name": "full name of a person (patient, physician, staff, user)", "first_name": "given name only",
    "middle_name": "middle name only", "last_name": "family name only",
    "date": "calendar date", "timestamp": "date with a time",
    "masked": "names a place of care or a group that could identify: room, nursing unit, facility, department, "
              "provider group, health plan, race, ethnicity. Not a place on the body",
    "address": "street address", "city": "city", "state": "US state (not a workflow status)", "country": "country",
    "zip": "postal code", "email": "e-mail address", "phone": "phone or fax number", "age": "age of a person",
    "organization": "company, hospital or payer name", "free_text": "notes or sentences written by people",
    "none": "not PHI: codes, flags, status, type, category, amounts, counts, measurements, and clinical content: "
            "body site, laterality, diagnosis, procedure, device, implant, specimen, medication"}
SCHEMA = {"type": "object", "required": ["entity", "confidence", "reason"],
          "properties": {"entity": {"type": "string", "enum": list(LABELS)},
                         "confidence": {"type": "number"}, "reason": {"type": "string"}}}


def _entity(it):
    """The entity a decided item ended up with ("none" for not PHI), or None if undecided."""
    d = it["decision"]
    return None if not d else it["proposed"] if d == "ok" else d


def _same(a, b):
    kind = lambda e: "date" if e in ("date", "timestamp") else e
    return kind(a) == kind(b)


def contexts(work_dir=WORK_DIR, head=10, tail_n=20):
    """Every column name with its proposal, decision and sample values (PHI)."""
    profiles, rows = review._profiles(work_dir), defaultdict(list)
    for r in review.load(work_dir):
        rows[r["column"]].append(r)
    items = review.catalog(work_dir)["items"]
    for it in items:
        it.update(review.detail(rows[it["column"]], profiles, work_dir, head, tail_n))
    return items


def _save(work_dir, suggestions):
    path = review.suggestions_path(work_dir)
    with open(path + ".tmp", "w") as f:
        json.dump(suggestions, f, indent=1)
    os.replace(path + ".tmp", path)


# ---------------------------------------------------------------------------
# 1. the model that learns from the decisions
# ---------------------------------------------------------------------------
def features(it):
    parts = it["column"].upper().split("_")
    shape = re.sub(r"(.)\1+", r"\1", it["shapes"][0][0]) if it["shapes"] else ""
    size = "few" if it["distinct"] <= 50 else "some" if it["distinct"] <= 1000 else "many"
    return ([f"n:{p}" for p in parts] + [f"last:{parts[-1]}", f"type:{it['type']}", f"size:{size}", f"shape:{shape}"]
            + [f"c:{w}" for w in set(re.findall(r"[a-z]{4,}", it["comment"].lower()))])


def _train(examples):
    """examples = [(features, label, weight)] -> Naive Bayes counts."""
    labels, counts, vocabulary = Counter(), defaultdict(Counter), set()
    for feats, label, weight in examples:
        labels[label] += weight
        for f in feats:
            counts[label][f] += weight
            vocabulary.add(f)
    return labels, counts, len(vocabulary) + 1


def _predict(model, feats):
    """-> (label, probability)."""
    labels, counts, v = model
    score = {}
    for label, n in labels.items():
        total = sum(counts[label].values())
        score[label] = math.log(n) + sum(math.log((counts[label][f] + 1) / (total + v)) for f in feats)
    best = max(score, key=score.get)
    return best, 1 / sum(math.exp(s - score[best]) for s in score.values())


def learn(work_dir=WORK_DIR, human_weight=3):
    """
    Train on your decisions (and, with less weight, on the automatic columns) and suggest
    an entity for every review column. Prints how often it would have matched your own
    decisions (each one predicted without having seen it). Run it again after more decisions.
    """
    items = contexts(work_dir, head=0, tail_n=0)
    mine = [(features(it), _entity(it) or "none", human_weight) for it in items if it["decision"] and it["by"] != "model"]
    auto = [(features(it), it["proposed"], 1) for it in items if it["status"] == "auto" and not it["decision"]]
    gold = lambda it: it["suggest"].get("gold", {})    # maps made by hand earlier (evaluate.compare)
    auto += [(features(it), gold(it)["entity"], 2) for it in items if gold(it) and not gold(it)["mixed"] and not it["decision"]]
    if not mine + auto:
        print("nothing to learn from yet")
        return
    hits = sum(_predict(_train(mine[:i] + mine[i + 1:] + auto), mine[i][0])[0] == mine[i][1] for i in range(len(mine)))
    model, suggestions = _train(mine + auto), review.read_suggestions(work_dir)
    for it in items:
        if it["status"] == "review":
            label, p = _predict(model, features(it))
            suggestions.setdefault(it["column"], {})["learned"] = {"entity": label, "p": round(p, 3)}
    _save(work_dir, suggestions)
    print(f"learned from {len(mine)} of your decisions and {len(auto)} automatic or gold columns")
    if mine:
        print(f"check on your decisions: {hits} of {len(mine)} predicted right ({100 * hits / len(mine):.0f}%)"
              + ("  (few decisions: do not trust it yet)" if len(mine) < 30 else ""))


# ---------------------------------------------------------------------------
# 2. the local language model
# ---------------------------------------------------------------------------
def _system(items, n_examples=16):
    lines = ["You label database columns of a hospital data warehouse for de-identification.",
             "Choose exactly one entity for the column. Entities:"]
    lines += [f"- {label}: {MEANING[label]}" for label in LABELS]
    lines += ["Use the column name, its description, the value shapes (A = letter, 9 = digit) and the sample values.",
              "Names of people are PHI even in a column of physicians or staff. A code list is 'none'.",
              "Decide from the values, not from one word in the name: SITE, LOCATION or SOURCE can mean a part of the "
              "body (left knee, abdomen), which is 'none', or a hospital location, which is 'masked'.",
              "Look at the rare values too. If some of them are sentences, notes or reports (they may hold names or "
              "dates), the column is 'free_text', even when most of its values are numbers or codes.",
              "confidence is between 0 and 1. reason is one short sentence."]
    seen, examples = Counter(), []
    for it in items:    # a few of the user's own decisions as examples, spread over the entities
        label = _entity(it)
        if label and it["by"] != "model" and seen[label] < 2 and len(examples) < n_examples:
            seen[label] += 1
            examples.append(f"- {it['column']} ({it['type']}) -> {label}")
    return "\n".join(lines + (["Decisions already made in this warehouse:"] + examples if examples else []))


def _describe(it):
    values = lambda rows, cut=60: ", ".join(f"{json.dumps(str(v)[:cut])} x{n}" for v, n in rows) or "-"
    rare = sorted(it["tail"], key=lambda vn: -len(str(vn[0])))[:RARE_SHOWN]    # the longest: text hides among short values
    return "\n".join([
        f"Column: {it['column']}",
        f"Type: {it['type']}; about {it['distinct']} distinct values; found in {len(it['tables'])} table(s)",
        f"Description: {it['comment'] or '-'}",
        "Value shapes: " + (", ".join(f"{json.dumps(s)} x{n}" for s, n in it["shapes"][:5]) or "-"),
        f"Most frequent values: {values(it['head'])}",
        f"Rare values (the longest of the {len(it['tail'])} rarest): {values(rare, RARE_CUT)}"])


def _call(url, path, body=None, timeout=900):
    request = urllib.request.Request(url + path, json.dumps(body).encode() if body else None,
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _json_in(text):
    """
    The answer {"entity", "confidence", "reason"} in what a model wrote. Models add words
    around the JSON, repeat the question, write {'entity': ...} or {\\"entity\\": ...}, or
    forget a quote: every {...} is tried from the last one back, then the words themselves.
    """
    for candidate in (text, text.replace('\\"', '"').replace("\\n", " ")):
        for chunk in reversed(re.findall(r"\{[^{}]*\}", candidate, re.S)):
            for parse in (json.loads, ast.literal_eval):
                try:
                    found = parse(chunk)
                except (ValueError, SyntaxError):
                    continue
                if isinstance(found, dict) and str(found.get("entity")).lower() in LABELS:
                    return {"entity": str(found["entity"]).lower(), "confidence": found.get("confidence", 0.5),
                            "reason": found.get("reason", "")}
    labels = "|".join(sorted(LABELS, key=len, reverse=True))
    hits = list(re.finditer(rf"entity\W{{1,8}}({labels})\b", text, re.I))
    if not hits:
        raise ValueError(f"cannot read the answer: {text[:100]!r}")
    rest = text[hits[-1].end():]
    confidence = re.search(r"confidence\W{1,8}([01](?:\.\d+)?)", rest)
    reason = re.search(r"reason\W{1,8}(.*)", rest, re.S)
    return {"entity": hits[-1].group(1).lower(), "confidence": float(confidence.group(1)) if confidence else 0.5,
            "reason": reason.group(1).strip(" \t\n\"'}\\") if reason else ""}


# llama.cpp grammar: the answer can only be {"entity": <one of the labels>, "confidence": 0..1, "reason": "..."}
GRAMMAR = "\n".join([
    r'''root ::= "{" ws "\"entity\"" ws ":" ws entity ws "," ws "\"confidence\"" ws ":" ws number ws "," ws "\"reason\"" ws ":" ws string ws "}"''',
    "entity ::= " + " | ".join('"\\"' + label + '\\""' for label in LABELS),
    r'''number ::= ("0" | "1") ("." [0-9] [0-9]?)?''',
    r'''string ::= "\"" [^"\\\n]* "\""''',
    r'''ws ::= [ \t\n]*'''])
JSL_MODEL = "jsl_medm_q8_v3"    # John Snow Labs medical model (14B), runs inside the Spark session, also without a GPU


RARE_SHOWN, RARE_CUT = 8, 200    # rare values in the question, and how many characters of each
SLOT_CTX = 4096    # context (tokens) for each of the questions answered at the same time
_loaded = {}    # model name (or (model, parallel, threads)) -> loaded John Snow Labs model


def _jsl(spark, model, say):
    """Load a John Snow Labs model into the Spark session (llama.cpp inside the JVM); returns ask(system, user)."""
    try:
        from sparknlp_jsl.llm import LLMLoader
    except ImportError:
        from sparknlp_jsl.llm.llm_loader import LLMLoader
    if model not in _loaded:    # loading takes minutes: keep the model for the next call
        _loaded[model] = LLMLoader(spark).pretrained(model, "en", "clinical/models")    # downloads on first use
    loader = _loaded[model]
    for setter, value in (("setNPredict", 200), ("setTemperature", 0.0), ("setSeed", 10), ("setUseChatTemplate", True),
                          ("setGrammar", GRAMMAR), ("setCachePrompt", True)):    # the instructions are the same every time
        try:
            getattr(loader, setter)(value)
        except Exception as e:    # an older library without this option: go on without it
            say(f"  {setter} not set: {str(e)[:100]}")

    def ask(system, user):
        return _answer(_prompt(system, user), str(loader.generate(_prompt(system, user))))
    return ask


def _prompt(system, user):
    return (f"{system}\n\n{user}\n\nAnswer with one JSON object and nothing else: "
            '{"entity": "...", "confidence": 0.0, "reason": "..."}')


def _answer(prompt, text):
    return _json_in(text[len(prompt):] if text.startswith(prompt) else text)    # some versions repeat the question


def _jsl_many(spark, model, parallel, threads, say):
    """
    The same model as an annotator (MedicalLLM): `parallel` questions are answered at the same
    time by one copy of the model. Returns many(system, [user, ...]) -> [answer or Exception].
    """
    from pyspark.ml import Pipeline
    from sparknlp.base import DocumentAssembler
    from sparknlp_jsl.annotator import MedicalLLM
    key = (model, parallel, threads)
    if key not in _loaded:    # these settings are read when the model starts, so one loaded model per combination
        annotator = MedicalLLM.pretrained(model, "en", "clinical/models").setInputCols(["document"]).setOutputCol("answer")
        for setter, value in [("setBatchSize", parallel), ("setNParallel", parallel), ("setNCtx", parallel * SLOT_CTX),
                              ("setNPredict", 200), ("setTemperature", 0.0), ("setSeed", 10), ("setUseChatTemplate", True),
                              ("setGrammar", GRAMMAR), ("setCachePrompt", True)] + ([("setNThreads", threads)] if threads else []):
            try:
                getattr(annotator, setter)(value)
            except Exception as e:
                say(f"  {setter} not set: {str(e)[:100]}")
        _loaded[key] = Pipeline(stages=[DocumentAssembler().setInputCol("text").setOutputCol("document"), annotator])
    pipeline = _loaded[key]

    def many(system, users):
        prompts = [_prompt(system, user) for user in users]
        df = spark.createDataFrame(list(enumerate(prompts)), "id int, text string").coalesce(1)    # one batch
        texts = {r["id"]: " ".join(r["result"] or []) for r in pipeline.fit(df).transform(df).select("id", "answer.result").collect()}
        answers = []
        for i, prompt in enumerate(prompts):
            try:
                answers.append(_answer(prompt, texts.get(i, "")))
            except Exception as e:
                answers.append(e)
        return answers
    return many


def _chat(url, model, api, system, user):
    """One question to the model server; returns the parsed JSON answer."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if api == "openai":    # any server with the OpenAI chat API (vLLM, llama.cpp, a vendor container)
        body = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 300}
        try:
            reply = _call(url, "/v1/chat/completions", dict(body, response_format={
                "type": "json_schema", "json_schema": {"name": "label", "schema": SCHEMA}}))
        except urllib.error.HTTPError:    # a server that does not know response_format: ask in words
            messages[-1]["content"] += '\n\nAnswer with one JSON object and nothing else: {"entity": "...", "confidence": 0.0, "reason": "..."}'
            reply = _call(url, "/v1/chat/completions", body)
        return _json_in(reply["choices"][0]["message"]["content"])
    reply = _call(url, "/api/chat", {"model": model, "messages": messages, "stream": False, "format": SCHEMA,
                                     "options": {"temperature": 0, "num_ctx": 4096}})
    return json.loads(reply["message"]["content"])


def llm(work_dir=WORK_DIR, model=None, url=URL, api="ollama", restart=False, limit=None, say=print, spark=None,
        parallel=1, threads=None, every=True, schemas=None):
    """
    Ask the local model about every column you have not decided yourself and that has no answer
    yet: first the review columns, then the ones the rules classified automatically (a rule goes
    by the column name, which can be wrong), last the ones an earlier hand-made map covers.
    The model is not told what the rules or the maps say. every=False asks the review columns only.
    Saves after each column, so it resumes. limit = only the first n columns (to try it out).
      schemas : ask only the column names that occur in these schemas; the same filter as in
            deid(): ["MY_SCHEMA"], ["MY_DB.MY_SCHEMA"] or {"MY_SCHEMA": ["MY_TABLE*"]}. An answer
            is still one per column name, with the values of every table that has the column.
      api : "ollama"  the server of llm_setup.sh (default model gemma3:12b)
            "openai"  another local server with the OpenAI chat API, such as jsl_llm_setup.sh:
                      llm(api="openai", url="http://127.0.0.1:8080", model="MY_MODEL")
            "jsl"     a John Snow Labs model loaded into the Spark session, no server needed:
                      llm(api="jsl", spark=spark)        (default model jsl_medm_q8_v3)
      parallel, threads : api="jsl" only. parallel=8 answers 8 columns at the same time with one
            copy of the model; threads = CPU threads of the model (None = the model's own choice).
            To compare speeds: llm(api="jsl", spark=spark, parallel=8, limit=16, restart=True)
    """
    model = model or (JSL_MODEL if api == "jsl" else MODEL)
    if api == "jsl":
        if spark is None:
            raise ValueError('api="jsl" needs the Spark NLP for Healthcare session: llm(api="jsl", spark=spark)')
        if parallel > 1:
            return _run(work_dir, model, None, restart, limit, say, _jsl_many(spark, model, parallel, threads, say), parallel, every, schemas)
        return _run(work_dir, model, _jsl(spark, model, say), restart, limit, say, every=every, schemas=schemas)
    if not re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?/?$", url):
        raise ValueError("the prompt holds real values: only a model on this machine may be used")
    if "cloud" in model.lower():    # some servers pass such models on to a hosted service
        raise ValueError(f"model {model!r} is not a local model")
    try:
        _call(url, "/v1/models" if api == "openai" else "/api/version", timeout=10)
    except urllib.error.HTTPError:    # it answers, only not on this path: the server is there
        pass
    except Exception as e:
        raise RuntimeError(f"no model server at {url} ({e}); for Ollama start it with: bash ~/deid_lake/llm_setup.sh") from None
    return _run(work_dir, model, lambda system, user: _chat(url, model, api, system, user), restart, limit, say, every=every, schemas=schemas)


def _run(work_dir, model, ask, restart, limit, say, many=None, chunk=1, every=True, schemas=None):
    """ask(system, user) answers one column; many(system, users) answers `chunk` columns at the same time."""
    lock = open(os.path.join(work_dir, "llm.lock"), "w")    # two runs would fight for the CPU and overwrite each other's answers
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        say("NOT STARTED: another llm run is still going (see progress()). To stop it, restart its kernel.")
        return
    try:
        _ask_all(work_dir, model, ask, restart, limit, say, many, chunk, every, schemas)
    finally:
        lock.close()


def _ask_all(work_dir, model, ask, restart, limit, say, many, chunk, every=True, schemas=None):
    items, suggestions = contexts(work_dir), review.read_suggestions(work_dir)
    system = _system(items)
    if schemas:
        keep = selector(schemas)
        items = [it for it in items if any(keep(t["schema"], t["table"], t["database"]) for t in it["tables"])]
    first = lambda it: it["status"] == "review" and len(it["gold_tables"]) < len(it["tables"])    # the ones waiting for a decision
    order = lambda it: 0 if first(it) else 1 if len(it["gold_tables"]) < len(it["tables"]) else 2    # then automatic, then gold
    todo = sorted((it for it in items if not it["decision"] and (every or first(it))
                   and (restart or "llm" not in suggestions.get(it["column"], {}))), key=order)[:limit]
    say((f"only the schemas {sorted(schemas)}: " if schemas else "") + f"{len(todo)} columns to ask ({sum(first(it) for it in todo)} of them wait for a decision), model {model}"
        + (f", {chunk} at a time" if many else ""))
    begin, done = time.time(), 0
    for at in range(0, len(todo), chunk):
        batch, start = todo[at:at + chunk], time.time()
        try:
            answers = many(system, [_describe(it) for it in batch]) if many else [ask(system, _describe(batch[0]))]
        except Exception as e:
            answers = [e] * len(batch)
        each = (time.time() - start) / len(batch)
        for it, answer in zip(batch, answers):
            done += 1
            try:
                if isinstance(answer, Exception):
                    raise answer
                if answer["entity"] not in LABELS:
                    raise ValueError(f"unknown entity {answer['entity']!r}")
                suggestions.setdefault(it["column"], {})["llm"] = {
                    "entity": answer["entity"], "confidence": round(max(0.0, min(1.0, float(answer["confidence"]))), 2),
                    "reason": str(answer["reason"])[:300], "model": model}
                note = f"{answer['entity']} ({answer['confidence']})"
            except Exception as e:
                note = f"failed: {str(e)[:200]}"
            say(f"[{done}/{len(todo)}] {it['column']}: {note}  {each:.0f}s")
        _save(work_dir, suggestions)
    if todo:
        say(f"DONE: {len(todo)} columns in {time.time() - begin:.0f}s, {(time.time() - begin) / len(todo):.1f}s per column")


def background(**options):
    """Run llm() in the background. Progress goes to <work_dir>/llm.log; read it with progress()."""
    return spawn(llm, os.path.join(options.get("work_dir", WORK_DIR), "llm.log"), **options)


def progress(work_dir=WORK_DIR, n=15):
    tail(os.path.join(work_dir, "llm.log"), n)


# ---------------------------------------------------------------------------
# 3. decide where the sources agree
# ---------------------------------------------------------------------------
def auto_decide(work_dir=WORK_DIR, min_confidence=0.8, min_p=0.9, dry_run=False):
    """
    Decide the undecided review columns on which a strong source (the language model, or a
    gold map made by hand earlier, see evaluate.py) and at least one other source (the rule
    proposal, the learned model, the other strong source) agree. "Not PHI" is only accepted
    when no source says otherwise. The decisions are marked "model"; check them in the app
    (tab "By model"). dry_run=True only counts.
    """
    decided, left, backing = Counter(), 0, defaultdict(Counter)
    for it in review.catalog(work_dir)["items"]:
        if it["status"] != "review" or it["decision"] or len(it["gold_tables"]) == len(it["tables"]):
            continue    # automatic, decided, or covered by a gold map in every table
        s, votes = it["suggest"], {}
        if it["source"] != "unknown":    # "unknown" = the rules had no opinion
            votes["rules"] = it["proposed"]
        if s.get("learned", {}).get("p", 0) >= min_p:
            votes["learned"] = s["learned"]["entity"]
        strong = {}    # independent of the rules: the language model and the gold maps
        if s.get("llm", {}).get("confidence", 0) >= min_confidence:
            strong["llm"] = s["llm"]["entity"]
        if s.get("gold") and not s["gold"]["mixed"]:
            strong["gold"] = s["gold"]["entity"]
            votes.pop("learned", None)    # the learned model was trained on the gold maps: not a second opinion
        votes.update(strong)
        answer = next(iter(strong.values()), None)
        if answer not in LABELS or not all(_same(v, answer) for v in strong.values()):
            answer = None    # no strong source, an unknown label, or the strong sources disagree
        agree = [v for v in votes.values() if answer and _same(v, answer)]
        if len(agree) >= 2 and (answer != "none" or len(agree) == len(votes)):
            decided[answer] += 1
            backing["not PHI" if answer == "none" else "PHI"]["+".join(sorted(k for k, v in votes.items() if _same(v, answer)))] += 1
            if not dry_run:
                review.save_decision(it["column"], answer, work_dir, by="model")
        else:
            left += 1
    print(f"{'would decide' if dry_run else 'decided'} {sum(decided.values())} columns: {dict(decided.most_common())}")
    for kind, sources in backing.items():    # which sources stand behind the decisions
        print(f"  {kind}, agreed by: {dict(sources.most_common())}")
    print(f"left for you: {left}")
    return dict(decided)


def check_llm(work_dir=WORK_DIR, show=15):
    """
    How often the language model says the same as a hand-made (gold) map and as your own
    decisions, on the column names where both exist. "PHI called not PHI" is the mistake that
    matters: those column names are listed (names only, no values).
    """
    for title, reference in (("gold maps", lambda it: (it["suggest"].get("gold") or {}).get("entity")
                              if not (it["suggest"].get("gold") or {}).get("mixed") else None),
                             ("your decisions", lambda it: _entity(it) if it["by"] != "model" else None)):
        pairs = [(it["column"], reference(it), it["suggest"]["llm"]["entity"]) for it in review.catalog(work_dir)["items"]
                 if it["suggest"].get("llm") and reference(it) in LABELS + ("drop",)]
        pairs = [(c, "none" if r == "drop" else r, m) for c, r, m in pairs]
        if not pairs:
            print(f"{title}: no column name has both")
            continue
        same = sum(_same(r, m) for _, r, m in pairs)
        missed = [(c, r) for c, r, m in pairs if r != "none" and m == "none"]
        extra = sum(r == "none" and m != "none" for _, r, m in pairs)
        print(f"{title}: {len(pairs)} column names, same {same} ({100 * same / len(pairs):.0f}%), PHI called not PHI {len(missed)}, "
              f"not PHI called PHI {extra}, other entity {len(pairs) - same - len(missed) - extra}")
        for column, r in missed[:show]:
            print(f"    {column}: {title} say {r}, the model says none")
