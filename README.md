# deid-lake-flow

A web app for de-identifying the tables of a clinical data warehouse into a Parquet lake, column by column, with
[Spark NLP for Healthcare](https://nlp.johnsnowlabs.com/):

0. **Understand** a database nobody has explained: which column points to which (declared keys, names, and the
   values themselves, compared inside the database), what each table is (hub, event, lookup, ...), and where the
   patient and the visit are. A person confirms or rejects; the rest follows from it.
1. **Discover** the databases, schemas, tables and columns (metadata only).
2. **Profile** every column inside the database: counts, lengths, value shapes, detector hits, the most frequent
   values. Only aggregates come back; no table is downloaded.
3. **Classify**: a proposed deid entity per column (name rules, value evidence, consistency across tables; PHI Guard, a small
   model on this machine, gives a hint on the text columns in review). Clear columns are automatic, the rest go to review.
4. **Review** in the browser: decide each column name (it holds in every table, or only in a chosen table or schema),
   look at its most and least frequent values, approve.
5. **Build map**: one deid map per schema from the decisions and approvals.
6. Per table, **Run**: map → **check** (the map against the profile: a BLOCK stops) → **deid** (StructuredDeidentification
   with a fixed date shift, into Parquet) → **verify** (row counts, a PHI scan of the not-PHI columns, the joins).

Columns are never dropped: a column that must not be kept as it is gets **masked**.
Everything runs on the machine that holds the data; the model runs locally and no data leaves the machine.

This repository holds **code only**: no data, no profiles, no review files, no maps, no logs, no licence key, no
credentials and no date shift. You bring your own licence and database connection.

The source database is Snowflake (the full pipeline, deid included), a DuckDB file, or anything SQLAlchemy reaches
(Understand, Classify and Review; deid of those comes later): `source:` in `config.yaml`.

## The pages

| Page | What it does |
|---|---|
| **Understand** | The source and its catalog; **Scan** (DuckDB / SQLAlchemy: catalog and profiles from a sample of rows read on this machine) and **Find relations**. The patient and visit roots (suggested from the relations and the person columns; confirm or choose another), the tables as a tree from the patient, the relations with their evidence (declared, values, name), the share of values found and a confidence (confirm ✓ / reject ✗; tabs for the ones to check and for names that mislead), and every table with its role, links, person columns, dates and your description. |
| **Review** | Left: the tables with how many columns are approved. Middle: the column names of the chosen table, schema or all tables, by tab (to decide, decided, by model, automatic, approved, conflicts). Right: the chosen column: the proposal and why, suggestions, a decision row (keys `o n i m a t h f`, `p` approve, `↑ ↓` column, `← →` table), head / tail / longest values, shapes, and one line per table (click a table's proposal to decide it for that table only). **Build map** writes the maps. |
| **Tables** | Every table with where it stands now (approved, free text, map up to date or not, deid, state), refreshed every few seconds. **Run** starts map → check → deid → compare → verify for one table as a background job; the row shows its progress and the share of PHI cells the deid changed and, opened, the check, compare and verify results. |
| **Run** | Every step as a card with its settings (from its `stage.yaml`) and Start; its jobs below. |
| **Jobs** | Every job with its status, progress, result and live log; Stop. |
| **Config** | The paths, `config.yaml` as text, and the secrets: licence upload, Snowflake settings, the date shift. Secrets are written to the app home's `secrets/` (mode 600) and never sent back to the page. |
| **Explore** | Not ported yet (the patient across the warehouse, the table sheet, the documents): see [PLAN.md](PLAN.md). |

## Layout

```
server/           FastAPI: the JSON API under /api and the built web app (web/dist), on one port
deidlake/
  config.py       config.yaml -> paths; hands them to the core modules
  jobs.py         background jobs: runs/<time>_<step>/ with job.json, log.txt, exit_code; own process group; stoppable
  tables.py       the Tables page and the run of one table (map -> check -> deid -> compare -> verify)
  understand/     source.py (Snowflake / DuckDB / SQLAlchemy), dialect.py, profile.py, relations.py, graph.py, store.py
  core/           the deid logic (catalog, profiler, classify, review, map, deid, checks, lake): see below
stages/           one folder per step: stage.yaml (label, settings form, text), run.py (the job), progress.py
web/              React-style TypeScript on Preact (vite); web/dist, the built app, is in git: no Node needed to run
tools/
  make_demo.py    a fake DuckDB database (invented tables and values) to try the app without a real one
  sync_core.py    copy the core modules from the original flat tool and apply this repo's patches
config.default.yaml, setup.sh (uv), run.sh, requirements.txt + requirements.lock.txt, Dockerfile, docker-compose.yml, environment.yml
```

The app home (`DEIDLAKE_HOME`, default `~/deid-home`, made on the first start; `/data` in Docker) holds `config.yaml`, `work/` (catalog, profiles,
review files, decisions, maps, results), `lake/` (the deidentified tables), `runs/` (jobs) and `secrets/`. The work dir
holds names, counts and values of the real data: keep the app home on the machine that holds the data.

## Try it without a database

```bash
export DEIDLAKE_HOME=/tmp/deid-demo
./setup.sh --no-spark              # Python 3.10 + the app's packages in .venv (uv)
.venv/bin/python tools/make_demo.py   # a DuckDB file of five invented tables; config.yaml points at it
./run.sh                           # http://localhost:8765 -> Understand -> Find relations; Run -> Classify -> Review
```

Deid needs Spark NLP for Healthcare and a licence; without them a table's Run stops at step 3 with a clear message.

## On the machine that holds the data

[docs/VM.md](docs/VM.md): from zero, step by step: `git clone` this repository, `./setup.sh` (uv: Python 3.10, the
app's exact package versions and Spark NLP for Healthcare of your licence in `.venv`, then a machine check), `./run.sh`.
The data goes to new folders under `~/deid-home`, outside the code: a `git pull` updates the app and never touches them.

## Install with Docker

```bash
mkdir -p secrets && cp license.example.json secrets/license.json && chmod 600 secrets/license.json
# fill in secrets/license.json with your licence's values (or put your licence JSON there)
docker compose up -d --build       # http://localhost:8765 (bound to 127.0.0.1)
```

The licence is a BuildKit secret: it installs `spark-nlp-jsl` of the licence's version and is not stored in the image.
Then set the Snowflake settings and the date shift on the Config page.

## Install with conda instead of uv

```bash
conda env create -f environment.yml && conda activate deid-lake-flow
# Spark NLP for Healthcare, the versions of your licence (SECRET, JSL_VERSION, PUBLIC_VERSION in its JSON):
pip install "spark-nlp==$PUBLIC_VERSION" "spark-nlp-jsl==$JSL_VERSION" pyspark --extra-index-url "https://pypi.johnsnowlabs.com/$SECRET"
./run.sh
```

The built web app (`web/dist`) is in the repository, so `run.sh` builds nothing. After a change in `web/src`, build it
again (`cd web && npm install && npm run build`, or `BUILD=1 ./run.sh`) and commit `web/dist` with the change. For a
machine without internet, `tools/pack.sh` makes `deid-lake-flow-<commit>.tar.gz` (the committed code) to copy over. For
web development: `cd web && npm install && npm run dev` (port 5173, API proxied to 8765).

## Security

- The server listens on `127.0.0.1` by default: the review page shows values of the real data. Reach it through an
  SSH tunnel (`ssh -L 8765:localhost:8765 <machine>`). It has no login.
- Secrets (licence, Snowflake settings, date shift) live in `secrets/` of the app home, mode 600, outside git; the
  API accepts them but never returns them.
- Jobs run as separate processes in their own process group: closing the browser or restarting the server does not
  stop them; the Jobs page stops them.

## The core modules

`deidlake/core/` holds the logic of the original tool (a folder of flat Python files used from notebooks and simple
pages), copied by `tools/sync_core.py`, which applies this repo's patches (paths from `config.yaml`, no `drop`
decisions, neutral defaults). Improvements made in the original are pulled again with the script; the pages of the
original are replaced by `server/` and `web/`. The modules import each other by flat names (`import review`), so
`deidlake.config.apply()` puts the folder on `sys.path`.

## Understand: how relations are found

The Relations step (`deidlake/understand/relations.py`) starts from the catalog and profiles. A column can be a key
when almost all its values are distinct; another column can point to it when it has enough distinct values (a short
code list matches anything by chance), no more than the key, and a type that can hold the same values. For each such
pair the database is asked how many of up to 5000 distinct values of the one are in the other: two counts come back,
no value. Pairs the names hint at are tested first (`max_pairs` per run). Declared foreign keys count as they are.
A pair whose names agree but whose values do not is kept and shown ("names mislead"), because a name that lies is worth
knowing before any deid. The words names are read with (patient, visit, key suffixes) are in `config.yaml`
`understand.words`, for databases named in another language.
