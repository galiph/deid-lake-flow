# Porting plan

What is in this repo now, and what of the original tool comes next. The original is a folder of flat Python files
(logic modules plus pages served with `http.server`, HTML and JavaScript in Python strings); this repo keeps its logic
in `deidlake/core/` (synced with `tools/sync_core.py`) and replaces its pages with FastAPI + React, its background
steps with jobs and stages.

## Rule: every step works on any database

A step never speaks a database's SQL itself: it asks the source layer (`deidlake/understand/source.py`), which has one
class per kind (Snowflake, DuckDB, SQLAlchemy for PostgreSQL, SQL Server, MySQL, Oracle, ...). A new step adds its
question to every class there (or to the base class, written with SQLAlchemy expressions), and is tried on at least two
kinds (the DuckDB demo and one more) before it is done. Counting happens inside the database (only aggregates come
back), whatever the kind. The SQL that differs between databases (sampling, TOP / LIMIT, regular expressions,
TRANSLATE, quoting) is in `deidlake/understand/dialect.py`; what a database cannot count stays empty, never guessed.
A database's own words (`SHOW`, `TRY_TO_DOUBLE`, `::VARCHAR`, `ILIKE`, `IFF`) live only in its class.

Where this is not true yet (Snowflake only, from the original tool in `deidlake/core/`):

| step | now | to do |
|---|---|---|
| Survey, Test connection, Discover, Profile, Find relations, Classify | every kind (tried: DuckDB, SQLite; Snowflake keeps the original tool's Discover and Profile) | try on a real PostgreSQL / SQL Server; Discover's row count is a COUNT(*) per table there (slow on very large tables) |
| Tail and longest values (inside Profile; Config page ticks) | every kind (tried: DuckDB, SQLite) | try on Snowflake |
| Deid (unload), Verify | Snowflake | read the table through the source layer (U6) |


## Done

- [x] App skeleton: FastAPI server (`/api` + `web/dist` on one port), `config.yaml` with the app home, `run.sh`,
      Dockerfile + docker-compose, conda `environment.yml`, `tools/pack.sh` (a bundle with the built web app).
- [x] Jobs: `runs/<time>_<step>/` (job.json, log.txt, pid, exit_code), own process group, stop, progress from the log.
- [x] Stages: discover, profile, classify, rare values (tails), build map, check, deid, verify, run table.
- [x] Review page: tables, tabs, column list with bulk approve, detail (proposal, suggestions, decisions for all /
      schema / table, keys, approve, head / tail / longest / shapes, lines per table).
- [x] Tables page: live state per table, Run (map → check → deid → compare → verify) one table at a time, check / compare / verify results;
      the problems of the last Run marked on the review page.
- [x] Run, Jobs, Config pages (licence upload, Snowflake settings, date shift, config.yaml).
- [x] Never drop: `drop` decisions refused; an old `drop` becomes `masked` in the map; deid stops on a `drop`.
- [x] `tools/make_demo.py`: a fake DuckDB database (five invented tables, one with names that say nothing, one column
      whose name misleads) to try it end to end.
- [x] **Understand, first slice** (the app as a general tool for a database nobody has explained):
      a source layer (Snowflake, DuckDB, SQLAlchemy); Scan (catalog and profiles of a non-Snowflake source in the
      Discover / Profile files, so Classify and Review work on any database); Relations (declared keys, name hints,
      value overlap measured inside the database); the graph (roles, reach, person columns, patient / visit roots, the
      tree from the patient); decisions kept in `work/understand/decisions.json`; the Understand page.
- [x] **Any database**: Survey (what the connection sees), the scope chosen from it; Discover and Profile through the
      source layer, counted inside every database (`dialect.py`, `profile.py`), Scan gone; tried on DuckDB and SQLite.

## Next: Understand

The aim: open any database and, without anybody explaining it, know what its tables are, how they hang together and
where the patient is, before a single deid decision.

U1. **A draft data dictionary by the local model**: per table and column a short description from names, types, value
    shapes, comments, counts and the relations (never a value), for a person to correct. The descriptions feed the
    review (suggestions) and the page.
U2. **Relations into the review**: write the confirmed relations as the review's `explore.json` (its related-columns
    check), so a key column and the columns that point to it are decided together.
U3. **More evidence on Snowflake**: the view joins and the query history of the original explore module (`collect`,
    `usage`) as evidence kinds next to declared / values / name.
U4. **Composite and text keys**: keys of two columns; ids with a prefix or padding (`P00123` vs `123`).
U5. **Coverage**: the share of the key's values that are pointed to (a 1:1 extension table vs a real child).
U6. **Deid of a non-Snowflake source**: unload through the source layer instead of Snowflake's COPY.
U7. The patient across the database (the original patient page) on top of the tree: one key value, every table it
    reaches, through the source layer.

## Next

1. **Run page extras** (the original run page): stages for *recount* (whole-table stats), *longest values*,
   *outlier counts*, *dataset stats*, *export unique values* of a column (a button on the review page), and the
   *auto decide* step (decide where the sources agree, with an "only show" first).
2. **Suggestions** (`core/suggest.py`): a stage for the learned model and one for the local language model (served on
   this machine, or a Spark NLP for Healthcare medical LLM); their suggestions already show on the review page.
3. **Gold maps** (`core/evaluate.py`): compare / adopt earlier hand-made maps as a stage; a file picker on the page.
4. **Explore** (the original explore page and its sub-pages): `explore.collect / usage / build` as stages; pages for the
   tables and their relations, choosing the table list (`tables_selected.json`), the patient tree, one patient across
   the warehouse, and the one-page table sheet. `deidlake/core/explore.py` is a stand-in until then (it only reads
   `explore.json`, which the review's related-columns check uses).
5. **Handoff round trip** (`core/handoff.py`): export the handoff file (maps + date shift; it holds real names: never
   in git), and on the other side a *client mode* of this app (the original client app): import the handoff, profile,
   classify, check report, deid, verify report, the reports as zips to send back; on our side, read a report
   (`show`, `grade`, `explain`).
6. **Lake page**: the deidentified tables (`lake.status`), the DuckDB file of views, a sample of rows of a table.
7. **Free text**: tables with `free_text` columns wait for the big-model step (not in the original yet either).
8. **Tests**: API tests against the demo work dir (review actions, tables state, job start / stop), run in CI.

Each item: logic stays in `deidlake/core` (or a sync), a stage folder per background step, an API route per page
action, a React page or panel.
