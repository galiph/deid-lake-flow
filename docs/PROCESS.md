# The whole process: from an unknown database to a deidentified lake

A plan for review. It describes what deid-lake-flow does today, step by step, what it should do instead, and why. It
is written so that someone who has not seen the code can judge the order of the steps and the choices behind them.

Status words used below: **now** = in the app today; **proposed** = a change this document argues for;
**later** = agreed to be needed, decided or built after the parts this document covers.

Revision 2 takes in an external review of revision 1 (section 11 lists what was taken, what was not, and why).

---

## 1. The job

A client has a clinical database (today Snowflake; tomorrow maybe PostgreSQL, SQL Server, Oracle, ...). Nobody
explains it to us: we do not know the names of its databases, schemas or tables, which tables hold patients, or how the
tables join. The goal is a copy of the chosen tables (a **deidentified lake**: Parquet files) whose risk of identifying
a person is very small, in which the tables still join and the dates still line up, so that the copy is useful for
analysis.

**Release standard: HIPAA Expert Determination.** Full dates are kept (moved, not cut to the year), which Safe Harbor
would not allow. So a release is not "approved" by passing the app's checks: the app produces the evidence (what was
done to every column, residual detections, disclosure-risk measurements, integrity checks) and a qualified expert
makes and documents the determination. The app never says that a dataset is HIPAA compliant.

Who does what:

- The app runs **on a machine inside the client's environment** (a VM), next to the data. A person opens its pages in a
  browser in that same environment.
- **Nothing leaves that environment** but reports free of values. The app's code comes from a public GitHub
  repository; the client's names, counts, values, decisions and maps stay in a folder on the VM (`~/deid-home`).
- In production **the client runs the app** and sends back reports with no value in them; in those, schema, table and
  column names are replaced by aliases and small counts are suppressed (section 4, 3.4).
- Every model (Spark NLP for Healthcare, any language model) **runs on that machine**; no text goes to an outside
  service.

## 2. Rules every step follows

| rule | what it means in practice |
|---|---|
| **Explore before deidentifying** | The first phases only read names, counts and profiles and decide. No licence, no Spark is needed until the deid phase. |
| **Decide first, transform later** | Phases 1 and 2 say *what* a column is (its meaning and privacy category). *How* it is transformed is a separate field, filled later. Example: today we decide which columns are free text; how free text is handled is later work. |
| **Every step works on any database** | A step never writes a database's SQL itself. It asks the *source layer* (one class per database kind); the SQL pieces that differ between databases live in one place. What a database cannot count stays empty, never guessed. Each step is tried on at least two kinds before it is done. |
| **Count inside the database** | Profiles and relation tests are aggregate queries run by the database. Only numbers and the most frequent values come back during exploring. (Phase 3 does read the rows, to transform them, on the same machine.) |
| **Never drop a column** | A column that must not be seen is *masked* (kept, its values hidden), never removed, so that the lake keeps the source's shape. |
| **Works without a model** | Every step runs to the end on rules and measurements alone. A model only adds proposals next to them; with no model the proposal is empty and the flow goes on (section 5). |
| **A person decides; the app does not assume** | The app proposes; a person confirms. Where evidence is missing the state is *unknown* and unknown is reviewed, never treated as safe. |
| **Unmeasured, nothing found and passed are different** | Every check reports which of the three it is. A check that did not finish (time, cost, error) is *unmeasured*, and an unmeasured mandatory check blocks the release. |
| **One read moment** | Every measurement and the deid read the source as of one recorded moment (section 4, 1.3). |
| **Nothing real in git** | No database, schema, table or client name in the code or the docs (placeholders `MY_DB`, `MY_SCHEMA`, `MY_TABLE`); a name scan runs before every commit. |

## 3. The flow today (now)

```mermaid
flowchart LR
    subgraph A[Set up]
      A1[Database + Test connection]
    end
    subgraph B[Explore]
      B1[Survey] --> B2[Choose schemas = scope] --> B3[Discover] --> B4[Profile: full] --> B5[Find relations + roots]
    end
    subgraph C[Decide]
      C1[Classify] --> C3[Review] --> C4[Build map]
    end
    subgraph D[Deid]
      D1[Licence + date shift + Spark] --> D2[Run per table: map, check, deid, compare, verify]
    end
    A --> B --> C --> D
```

| # | step | page | reads | writes (in `~/deid-home/work`) | any database? |
|---|---|---|---|---|---|
| 1 | Database, Test connection | Config | server info | `secrets/` | yes |
| 2 | Survey | Understand | names and counts of every database and schema the connection sees | `understand/survey.json` | yes |
| 3 | Use as scope | Understand | (a person ticks schemas) | `config.yaml` scope | yes |
| 4 | Discover | Understand | names and types of the tables and columns of the scope | `catalog/tables.parquet`, `columns.parquet` | yes |
| 5 | Profile | Understand | per column: non-null, distinct, length, shapes, detector hits (date, email, phone, ssn, zip, number), 25 most frequent values; sampled above 1M rows | `profile/<db>/<schema>/<table>.parquet` | yes |
| 6 | Find relations | Understand | declared foreign keys, name hints, value overlap tested inside the database | `understand/relations.json` | yes |
| 7 | Roots, roles, tree | Understand | (a person confirms the patient and visit tables, relations) | `understand/decisions.json` | yes |
| 8 | Classify | Run | names, types, profiles, rules | `mapping/mapping_review.csv` | yes |
| 9 | (in Profile) | — | tail (least frequent) and longest values of the columns, after the head; ticks on the Config page | `tail/`, `longest/` | every database |
| 10 | Review | Review | (a person decides every column: ok, none, id, masked, name, timestamp, phone, free_text, ...) | `mapping/decisions.csv` | yes |
| 11 | Build map | Review | decisions | `mapping/deid_map.json` | yes |
| 12 | Licence, date shift, Spark NLP | Config, `./setup.sh` | | `secrets/` | yes |
| 13 | Run a table: map → check → deid → compare → verify | Tables | the table's rows (read by Spark), the map | `lake/<schema>/data/deid_tables/<table>.parquet` | **Snowflake only** |

### What works well

- The setup: `git clone`, `./setup.sh` (its own Python environment by uv), `./run.sh`; the Update button pulls a new
  version and restarts the app; the data folder is never touched by an update.
- Exploring starts from nothing (Survey), reads metadata before data, and counts inside the database.
- Relations are found by evidence (declared keys, names, values), with the evidence shown, and a person confirms them.

### What does not fit yet

1. **Exploration does not feed the decisions.** Classify decides from a column's name and profile only. It does not
   know that `T_0412.C2` holds patient ids (found by Find relations).
2. **A decision spreads by column name.** A decision for "all tables" applies to every column of that name: one
   decision on `VALUE`, `ID`, `NAME` or `COMMENT` reaches unrelated columns in other tables.
3. **The full profile runs too early and on everything**, and it is sampled above 1M rows, so a rare identifier in a
   large table can be missed; nothing checks the whole column later.
4. **The scope is per schema**; backup, temporary and empty tables are profiled like the rest.
5. **Views add noise**: a view over a table produces relations that are not real.
6. **Relations are judged by one overlap number**; overlapping integer ids of unrelated tables look related.
7. **Small counts are counted in rows, not patients**; five rows can be one patient.
8. **There is no dataset-level risk**: every column is approved on its own; nothing measures whether a combination
   (ZIP + birth date + sex, a rare diagnosis) singles out a person.
9. **The detectors are few** (date, email, phone, ssn, zip, number) and look at whole values only.
10. **"Deid done" means the Spark job and its checks passed for one table**; there is no release gate for the set.
11. **The read moment is chosen late** (at deid time, after the profile was made on other data).
12. **Exploration ends without a readable result** (no data dictionary), and **the steps are spread over pages**.
13. **Deid and Verify speak Snowflake only.** (Tail and longest values are now read by Profile on every database.)

## 4. The proposed flow

```mermaid
flowchart TB
    subgraph P0[0 · Connect]
      c1[Choose the database kind] --> c2[Save and test]
    end
    subgraph P1[1 · Explore]
      e1[Survey] --> e2[Choose schemas] --> e3[Fix the read moment]
      e3 --> e4[Discover] --> e5[Rank and trim the tables]
      e5 --> e6[Light profile] --> e7[Find relations: candidates]
      e7 --> e8[Roots and identifier domains: provisional]
      e8 --> e9[Data dictionary v1]
    end
    subgraph P2[2 · Decide]
      d1[Full profile: patient tables first] --> d2[Rare and odd values: all text-like columns]
      d2 --> d3[Relations: second pass, confirm]
      d3 --> d4[Classify: meaning + privacy category]
      d4 --> d5[Review]
      d5 --> d6[Dataset risk: before]
      d6 --> d7[Transformation plan and maps]
    end
    subgraph P3[3 · Deidentify and validate]
      x1[Run per table into staging] --> x2[Table validation: full columns]
      x2 --> x3[Dataset validation: risk after, joins, dates]
      x3 --> x4[Release record and gate]
    end
    P0 --> P1 --> P2 --> P3
    d3 -. a changed relation invalidates .-> d4
```

### Phase 0 · Connect (now, unchanged)

The Config page: choose Snowflake, another database by URL (PostgreSQL, SQL Server, MySQL, Oracle, ...) or a DuckDB
file; **Save and test** shows the server version and what the connection sees. Nothing else is asked for yet.

### Phase 1 · Explore

The questions: *What is there? Which tables hold people? How do the tables join?*

**1.1 Survey** (now). Every database and schema the connection sees, with tables, views, rows and size.

**1.2 Choose schemas** (now). Tick schemas; saved as the scope.

**1.3 Fix the read moment** (proposed). Right after the schemas are chosen, before anything is counted: record the
moment every later read uses, with the connection's role and, per table, whether the database can read it as of that
moment.
- Snowflake: Time Travel (`AT (TIMESTAMP => ...)`). Its retention is limited (one day by default, up to 90), and a
  human review can last longer: the app shows the deadline and, past it, marks the measurements made on the old moment
  as stale.
- A database without it: exploration goes on, marked *provisional*; before Phase 3 the scope is copied as one
  consistent read (a snapshot or a transaction where the database offers one), or the release is blocked.

**1.4 Discover** (now). Names and types of the tables and columns of the scope.

**1.5 Rank and trim the tables** (proposed).
- Rank, from names, types, declared keys and the database's own row estimate (never `COUNT(*)`): tables with a
  patient-like key or named like a patient or visit table; tables those point to; tables with note-like text; tables
  with code-like columns; the rest; empty ones. Expensive reads go in that order, within a budget.
- Trim, conservatively: propose to leave out empty tables and names that look like copies (`*_BKP`, `*_OLD`, `*_TMP`,
  `*_<date>`; the patterns are a setting). Equal columns and row counts alone never make a table a copy; a suspected
  copy is shown with its evidence (creation and change times, a fingerprint of a key column) and stays until a person
  leaves it out.
- Views: not profiled and not tested as tables by default. Where a view is the only object the role may read, it is
  the table. A view's definition, where the database gives it, is evidence for relations.

**1.6 Light profile** (proposed: today's Profile split in two). Cheap measurements, one aggregate query per table,
batched: row count; per column non-null, approximate distinct count, minimum / maximum length, share of numeric,
alphabetic and mixed values, share with leading zeros, integer range, the share of stand-in values (`0`, `-1`,
`UNKNOWN`, `1900-01-01`). No regular expressions and no top values yet. This is what relations and ranking need.

**1.7 Find relations: candidates** (now, extended; section 6.3).
- Candidates come in stages, so that a warehouse of thousands of tables does not mean billions of pairs: compatible
  types → plausible id shapes → a parent that is (nearly) unique → name, declared-key, view and query-history evidence
  → an approximate value comparison → an exact measurement of the shortlisted pairs only.
- Each measured pair gets several numbers, not one (section 6.3) and a state: strong, weak, ambiguous, contradicted
  or unknown. Nothing is confirmed yet.
- A declared foreign key is strong evidence but is measured too: Snowflake does not enforce declared keys on ordinary
  tables, so the data may break them.

**1.8 Roots and identifier domains: provisional** (now in part). The page proposes the patient table(s) and the visit
table(s) and shows the graph of tables linked to them (a graph, not a tree: a lab result can reach the patient
directly and through the visit, and both ways must give the same person). It also proposes **identifier domains**:
which columns hold the same kind of id (patient id of system A, visit id, order id ...), so that the same original
value is replaced by the same new value only inside its domain. Every table gets one of three states: **linked to a
person**, **reference data** (confirmed by a person, with evidence), or **unknown**. Unknown is reviewed like the rest.

**1.9 Data dictionary v1** (proposed). Per table and column: measured facts, the inferred meaning, the confirmed
meaning, open questions and the evidence, each kept apart, so that a plausible description never counts as evidence
for itself. Without a model the text is a template filled from facts ("Visit table. One row per visit. Linked to the
patient key. Three columns unresolved."). It is enriched after the full profile (v2).

### Phase 2 · Decide (every column)

The question: *For each column, what is it, and how risky is it?* (How it is transformed is decided in the
transformation plan, 2.7.)

**2.1 Full profile** (now; proposed order). The 25 most frequent values, value shapes, length distribution, detector
hits. Tables linked to the patient first, then unknown ones, then reference data. Where a patient path exists, counts
are given in **distinct patients** as well as rows. A person can mark a column *not profiled* (a large binary or a
known document column): it is still listed, kept and decided.

**2.2 Rare and odd values** (now for some columns; proposed for all text-like ones). Before classifying, on every
retained text-like and mixed column: the least frequent values, the number of distinct shapes, the longest values,
unexpected spaces and punctuation, date-like and contact-like substrings, values outside the column's own vocabulary.
A status column of a million codes with one name in it is found here. A hit sends the column back to classification.

**2.3 Relations: second pass** (proposed). The full profile can show that a "patient id" is a visit id, that a key
needs two columns (`(FACILITY_ID, PATIENT_ID)`), or that a table mixes ids of two systems. Relations and domains are
confirmed here by a person. Changing a confirmed relation later invalidates the classifications and maps that depend
on it.

**2.4 Classify** (now; proposed: three fields and the relations). Each column gets:

| field | values (closed lists) | filled by |
|---|---|---|
| **meaning** | patient id, visit id, record id, reference id, birth date, death date, event date, code, name of a code, category, value, unit, free text, other, unknown | rules, relations, a model's suggestion, a person |
| **privacy category** | direct identifier, quasi-identifier, date of a person, sensitive clinical attribute, free text, not personal, unknown | rules from the meaning and the profile, a person |
| **transformation** | replace in domain, mask, date policy (later), generalise, keep | the transformation plan (2.7) |

Inputs from Phase 1: a column that points to the patient key or the visit key **is** that id, whatever its name, and
joins its domain; columns of one domain are decided together; the dictionary text is shown next to the proposal.
**Free text** is decided here: a column is free text, or holds free text in some rows (the mixed columns of 2.2). What
is done with free text is later work. Evidence that is missing gives *unknown*, and an unknown that may identify is
proposed as *mask*.

**2.5 Review** (now; proposed changes).
- A decision spreads only to columns of the **same domain or with a compatible profile** (type, shapes, length,
  detector hits), never by name alone; before a bulk decision the page lists the columns it would reach and the
  exceptions.
- Bulk *mask* is easy; bulk *keep* (no transformation) needs the exceptions seen; *keep* on a column with detector
  hits or an unknown category asks for a reason.
- The page orders work by risk: contradictions and unknowns first, then direct and quasi-identifiers.

**2.6 Dataset risk, before** (proposed, new). Column approvals cannot show that a combination singles out a person.
On the joined data, counted in distinct patients:
- the quasi-identifier combinations (age or birth year, sex, geography, race and ethnicity, facility, admission
  period): size of the smallest group, share of patients in groups under 5, 10 and 20;
- ages over 89, also when they can be computed from other columns (birth year and a visit year);
- rare diagnoses, procedures and medications by number of patients, and rare combinations of them;
- geography finer than the expert allows (5-digit ZIP, coordinates, census tracts, facility ids that name a place).
The results go to the expert, who sets the thresholds; the app does not choose them.

**2.7 Transformation plan and maps** (now as one map per table; proposed: one plan). One plan for the whole release,
compiled into the per-table maps: identifier domains and how each is replaced (random new ids kept in a protected
local lookup, never in the lake; not a hash of the original), the date policy per date column (later, section 7),
masking, generalisation, the read moment, and the versions of the rules and of the plan. Tables are never mapped
apart from the plan, so ids and dates stay consistent across them.

### Phase 3 · Deidentify and validate

**3.1 Licence, Spark NLP** (now). Asked for here only.

**3.2 Run per table into staging** (now on Snowflake; proposed: any database, staging). Map → check → deid → compare,
written to a staging folder, not the lake. The Parquet files are written new from the transformed data, with no
statistics or metadata carried from the source; file, folder and partition names use aliases where a name could
identify.

**3.3 Validation** (proposed; now in part). Separate from the code that transforms, so that the same mistake is not
made twice. Each check says *unmeasured*, *nothing found* or *passed*:
- **Completeness**: every scoped table and column is in the output with a decided disposition; masked columns are
  present; row counts match or the difference is explained.
- **Residual identifiers, on every column and every row** (the sample of the profile is not enough): original
  identifier values found in the output (matched locally against the protected lookup), identifier-like values,
  embedded dates, finer geography, ages over 89.
- **Metadata**: Parquet statistics and key-value metadata, file and folder names, logs and temporary files.
- **Joins**: per confirmed relation, parent keys still unique, no new orphans, no id collisions, no unexpected
  many-to-many growth, the same patient reached by every path.
- **Dates**: no new negative durations or impossible orders, intervals within a patient preserved as the date policy
  promises.
- **Dataset risk, after**: the measurements of 2.6 on the output.
- **The detectors themselves**: a synthetic test database with planted cases (an id inside a comment, a birth date as
  an integer, a name in a code list, one rare identifier in a million codes, two unrelated identical id sequences, an
  age computable from two years) runs on every change of rules or detectors; a detector that finds nothing there is
  broken.

**3.4 Release record and gate** (proposed). A table moves through *transformed → table checks passed → dataset
checks passed → expert determination recorded → released*; files leave staging only at the end. The gate blocks while
any of these remain: an undecided column, an unresolved direct identifier, a failed or unmeasured mandatory check, an
id collision or an inconsistent domain, a read-moment mismatch, no recorded determination. The release record holds:
the run, the read moment, the scope, what was done to each column, every check's result, the risk measurements, the
versions of software, rules, detectors and models, and the approvals. The copy that leaves the client's environment
has no value, uses aliases for names and suppresses small counts.

## 5. Models: three modes (proposed)

The machine may or may not have a GPU. Rules and measurements decide; a model only proposes:

| mode | when | what the model does |
|---|---|---|
| **none** (the baseline) | no model installed, or turned off | nothing: every proposal comes from rules |
| **small** | no GPU: on the CPU | a classifier proposing a column's meaning and a table's role from closed lists (section 6.5) |
| **large** | a GPU on the same machine | the table card of section 6.5: roles, meanings and findings from closed lists; later the free-text work |

- **One setting** `model: none | small | large` (default `none`). The doctor and the Config page show what the machine
  has; the Flow page marks a model step "not on this machine" instead of failing. A language model, licensed Spark NLP
  models, deterministic transformation and a GPU are four separate things, each reported.
- **Never given to a model**: clearing a column as not personal, confirming a relation, replacing ids, the date
  policy, clearing free text, overriding a failed check, running SQL it wrote, or saying a dataset is compliant.
- **What a model sees**: names, types, counts, shapes ("AA-999999", "YYYY-MM-DD", "99.7% numeric"), relations and the
  rules' proposals. No example values by default (cut values can still be whole identifiers); a run with values needs
  an explicit setting, keeps no prompt logs, and stays on the machine.
- **Small mode first means a plain classifier**, compared before any small language model: character n-grams of the
  name with logistic regression; gradient-boosted trees over name, profile and relation features; a Spark NLP sentence
  embedding with a classifier. Trained on maps people already decided; tested on schemas it has not seen (split by
  schema or source system, not by column, since copied schemas have near-identical names). Measured by recall of
  personal columns per category, the rate of personal columns proposed as not personal, and how often it abstains.
- **Descriptions are templates in every mode** below large: each statement comes from a measurement.

| step | none | small | large |
|---|---|---|---|
| Survey, Discover, profiles, relations, risk, validation | code | code | code |
| Classify (meaning, role) | rules + relations | + the classifier's ranked suggestion | + the table card |
| Data dictionary | template | template | table card text, checked against the facts |
| Review | a person | a person, ordered by disagreements | a person, ordered by disagreements |
| Deid | deterministic transformations + Spark NLP for Healthcare (no GPU needed) | same | same; free text later |

## 6. Ideas from a sibling project's schema scan

A sibling project (an agentic search service over clinical databases) has a *schema scan* that reads a database nobody
explained. What we take from it, adjusted by the review:

**6.1 Proposed and final kept apart; a rescan keeps the history.** Measured facts are replaced by every scan; a
reviewed field holds the machine's `proposed` and the person's `final`. A rescan merges into the reviewed map, but a
`final` is **bound to the evidence it was made on** (the object, its type, its profile): when that evidence changes
(a new type, new shapes, detector hits where there were none, a recreated table, a changed relation), the decision is
kept as history and marked *to review again*, and what depends on it is invalidated. What a change means:

| change | runs again |
|---|---|
| new rows | light profile, drift checks (shapes, lengths, detector hits, vocabularies), the risk measurements |
| new column | its full profile, classification and review |
| changed type or value distribution | its profile; its decision is marked to review again |
| changed relation | the domains and maps that depend on it |
| a table recreated under the same name | treated as a new table |
| a changed plan | the maps and the outputs |
| every release | the dataset checks |

**6.2 Rank before reading** (Phase 1, 1.5).

**6.3 Relations measured several ways.** For a pair (child column → parent key):

| measurement | what it shows |
|---|---|
| parent uniqueness | the parent can be a key |
| distinct containment | share of the child's distinct values found in the parent |
| row-weighted containment | share of the child's rows whose value is found (99% of the ids can be 60% of the rows) |
| reverse containment | direction; a subset or the same set |
| orphans | child rows with no parent, active and all rows apart (soft-deleted and archived parents) |
| join growth | whether the join multiplies rows |
| stand-ins and nulls | how much `0`, `-1`, null take |
| the other candidates | how many other keys hold the same values, and the gap to the best one |
| time | linked rows in a plausible order (a visit not before the patient's birth) |

Thresholds (90% containment, 5 distinct values, ids of 4 characters) only **rank** candidates; they accept nothing.
Several parents that hold the values make the pair **ambiguous**, shown for a person to resolve, not hidden. Two keys
holding the same values are **not** merged into one: that needs other evidence (a declared key, a one-to-one
extension a person confirms). A table no relation links to a person is **unknown**, never a code list by default.

**6.4 Completion by code.** After the relations are confirmed: per table its paths to the patient and rows per
patient; per column a proposed meaning and privacy category (2.4).

**6.5 The table card (large mode); the classifier (small mode).** The model gets one card per table: name, numbered
columns with type and profile numbers, what the rules found, what earlier steps settled. It answers through a typed
tool from closed lists, names columns by number, and an answer that breaks a rule goes back with the reason. Wide
tables are cut into batches of columns.

**6.6 Small counts in patients.** A value list that is stored or shown keeps only values of at least 5 **patients**
where a patient path exists; where none exists the count is *unknown* and the list is not shown outside the machine.
Complementary counts (a hidden count recoverable from a total) are suppressed too. This controls displays and reports;
it is not a measure of the dataset's risk (that is 2.6).

**6.7 Findings and open points.** What a table does to whoever reads it, as a finding of a known kind: rows that do not
count (cancelled, test, repeated), how codes are stored, how values are stored (units, stand-ins), what a date is,
how it joins when no key says it, how text is stored. What no rule can settle becomes a question for the site.

**6.8 The same port rule.** One reader interface, one module of reads per engine.

Not taken: the search side, the service machinery and the vendor-specific name patterns of its rules.

## 7. Dates (later, a decision of its own)

Dates are kept and moved, not cut to the year (Expert Determination). How they move is **decided later and per date
column**: some dates may move within 14 days, others up to a year; whether a shift is one for the release, one per
patient, or one per column, and how intervals are kept, is part of that decision. What this document fixes now:

- the date policy is a **transformation** field per date column (2.4), separate from the column's meaning, so that
  choosing it later needs no new exploration;
- the risk of one shift for everything (one known real date reveals the shift for every patient) and the cost of a
  shift per patient (calendar and population analyses break) are written down for that decision;
- date validation (3.3) checks whatever the policy promises.

## 8. One page for the whole flow (proposed)

A **Flow** page as the home page: a checklist of the phases and steps above, each with its state (not started,
running, done, needs a person, stale), its last result in one line, the read moment and its deadline, and the one
button that starts the next step. Understand, Review and Tables stay as the places where a person works; Run and Jobs
stay for details and logs.

```mermaid
flowchart LR
    F[Flow page: where we are, what is next] --> U[Understand: survey, tables, relations, dictionary]
    F --> R[Review: column decisions]
    F --> K[Risk: dataset measurements]
    F --> T[Tables: deid per table, validation, release]
    F --> J[Run and Jobs: details, logs]
```

## 9. Order of the work (proposed)

Release controls before reach: a release that can be trusted on Snowflake comes before more database kinds and before
any model.

| # | change | section | size | mode |
|---|---|---|---|---|
| 1 | Three fields per column (meaning, privacy category, transformation); unknown is a state; release standard recorded | 2.4, 1 | medium | none |
| 2 | Decisions spread by domain or compatible profile, never by name; exceptions before bulk; order by risk | 2.5 | medium | none |
| 3 | Read moment fixed after choosing schemas; stale measurements marked | 1.3 | small | none |
| 4 | Relations: several measurements, states, no merge by values, unknown instead of code list; views out | 6.3, 1.5 | medium | none |
| 5 | Identifier domains and the graph to the patient; relations into Classify | 1.8, 6.4 | medium | none |
| 6 | Light / full profile split, rank and trim; counts in patients | 1.5, 1.6, 2.1, 6.6 | medium | none |
| 7 | Rare and odd values on all text-like columns; free text and mixed columns detected; more detectors (MRN, account and member numbers, IP, URL, device serials, plates, embedded dates) | 2.2, 2.4 | medium | none |
| 8 | Validation on full columns, metadata and names; unmeasured / nothing found / passed; staging and release gate | 3.2–3.4 | large | none |
| 9 | Planted-case test database for the detectors | 3.3 | small | none |
| 10 | Dataset risk before and after (quasi-identifier groups, ages over 89, rare conditions, geography) | 2.6 | large | none |
| 11 | Transformation plan compiled into maps; protected id lookup | 2.7 | medium | none |
| 12 | Rescan bound to evidence; drift checks | 6.1 | medium | none |
| 13 | Flow page; data dictionary as templates; findings and open points | 8, 1.9, 6.7 | medium | none |
| 14 | Model setting and detection; the small-mode classifier, measured | 5 | medium | small |
| 15 | Table card | 6.5 | large | large |
| 16 | Deid, Verify through the source layer (any database end to end; tail and longest done) | — | large | none |
| later | date policy (7), free-text handling, utility queries, subgroup effects, l-diversity, sampled human checks with bounds | | | |

## 10. Open questions

1. **Answered.** Release standard: Expert Determination (section 1).
2. **Answered.** Free text: decided in Phase 2 (is it free text), handled later (section 2, 2.4).
3. **Answered.** Tables with no person: *unknown*, reviewed; *reference data* only when a person confirms it.
4. **Answered.** Who runs Phase 3: the client; reports without values, with aliases and suppressed small counts, come
   back (section 1, 3.4).
5. **Answered.** Scope granularity: per table, plus *not profiled* for a column (2.1).
6. **Answered.** Example values for a model: none by default (section 5).
7. **Open.** Date policy per date column (section 7).
8. **Open.** Which quasi-identifiers and which thresholds the expert wants measured in 2.6; who the expert is in each
   project, and in which form the determination is recorded in the release record.
9. **Open.** Geography: which reference data (populations by area) the expert accepts, kept locally with a version.
10. **Open.** Common map format with the sibling project (a shared exploration part, a separate deid part; secret
    lookups and date offsets never in it).
11. **Open.** A database without Time Travel: copy the scope locally (disk, encryption) or block the release.

## 11. The external review of revision 1

Taken: decisions not spread by name; unknown instead of "no relation means a code list"; no key merge by equal values;
relations measured several ways with states, thresholds for ranking only; ambiguity shown; a graph instead of a tree;
identifier domains and a release-wide plan; a two-pass relation confirmation with invalidation; the read moment before
trimming; conservative trimming; a richer light profile; rare and odd values on all text-like columns before
classifying; meaning, privacy category and transformation as three fields; more detectors and embedded values; counts
in patients; a dataset-risk step before and after; full-column validation, metadata and names, staging, the three
states of a check and a release gate; a planted-case test database; evidence-bound decisions on rescan; a cost budget
per step with unmeasured as a result; a plain classifier before a small language model, split by schema; no example
values for models by default.

Settled differently:
- **Release standard**: Expert Determination; the Safe Harbor rules of the review (year-only dates, `000` ZIP
  prefixes) are not requirements, but the measurements behind them go to the expert.
- **Date shift**: not replaced now; it becomes its own decision, per date column (section 7).
- **Free text**: not masked now; detected now, handled later.
- **Reports**: value-free reports do come back from the client (with aliases and suppressed small counts), since the
  client runs production.
- **Database kinds**: the read-only source layer stays; deid on other databases waits behind the release controls.

Later: analytical utility queries, effects by subgroup, l-diversity and t-closeness, sampled manual review with
statistical bounds, a second reviewer for high-risk *keep* decisions.

## 12. Where things are

| what | where |
|---|---|
| Server and API | `server/main.py`, `server/understandapi.py`, `server/update.py` |
| Source layer (one class per database) | `deidlake/understand/source.py` |
| SQL that differs between databases | `deidlake/understand/dialect.py` |
| Discover / Profile for every database | `deidlake/understand/profile.py` (Snowflake: `deidlake/core/discover.py`, `profiler.py`) |
| Relations, roots, tree | `deidlake/understand/relations.py`, `graph.py`, `store.py` |
| Classify, review, map, deid, verify | `deidlake/core/` (from the original tool) |
| Background steps | `stages/<group>/<step>/` (stage.yaml, run.py) |
| Pages | `web/src/pages/` |
| The demo database | `tools/make_demo.py` |
| Setting up a machine | `docs/VM.md`, `setup.sh`, `run.sh` |
| What is done and what is next | `PLAN.md` |
