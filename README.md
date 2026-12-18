# deid-lake-flow

A web app for de-identifying the tables of a clinical data warehouse into a Parquet lake, column by column, with
[Spark NLP for Healthcare](https://nlp.johnsnowlabs.com/):

1. **Discover** the databases, schemas, tables and columns (metadata only).
2. **Profile** every column inside the database: counts, lengths, value shapes, detector hits, the most frequent
   values. Only aggregates come back; no table is downloaded.
3. **Classify**: a proposed deid entity per column (name rules, value evidence, consistency across tables; no language
   model). Clear columns are automatic, the rest go to review.
4. **Review** in the browser: decide each column name (it holds in every table, or only in a chosen table or schema),
   look at its most and least frequent values, approve.
5. **Build map**: one deid map per schema from the decisions and approvals.
6. Per table, **Run**: map → **check** (the map against the profile: a BLOCK stops) → **deid** (StructuredDeidentification
   with a fixed date shift, into Parquet) → **verify** (row counts, a PHI scan of the not-PHI columns, the joins).

Columns are never dropped: a column that must not be kept as it is gets **masked**.
Everything runs on the machine that holds the data; the model runs locally and no data leaves the machine.

This repository holds **code only**: no data, no profiles, no review files, no maps, no logs, no licence key, no
credentials and no date shift. You bring your own licence and database connection.

The source warehouse is read with the Snowflake connector (`deidlake/core/connection.py`); the rest works on files.

## The pages

| Page | What it does |
|---|---|
| **Review** | Left: the tables with how many columns are approved. Middle: the column names of the chosen table, schema or all tables, by tab (to decide, decided, by model, automatic, approved, conflicts). Right: the chosen column: the proposal and why, suggestions, a decision row (keys `o n i m a t h f`, `p` approve, `↑ ↓` column, `← →` table), head / tail / longest values, shapes, and one line per table (click a table's proposal to decide it for that table only). **Build map** writes the maps. |
| **Tables** | Every table with where it stands now (approved, free text, map up to date or not, deid, state), refreshed every few seconds. **Run** starts map → check → deid → compare → verify for one table as a background job; the row shows its progress and the share of PHI cells the deid changed and, opened, the check, compare and verify results. |
| **Run** | Every step as a card with its settings (from its `stage.yaml`) and Start; its jobs below. |
| **Jobs** | Every job with its status, progress, result and live log; Stop. |
| **Config** | The paths, `config.yaml` as text, and the secrets: licence upload, Snowflake settings, the date shift. Secrets are written to the app home's `secrets/` (mode 600) and never sent back to the page. |
| **Explore** | Not ported yet: see [PLAN.md](PLAN.md). |

## Layout

```
server/           FastAPI: the JSON API under /api and the built web app (web/dist), on one port
deidlake/
  config.py       config.yaml -> paths; hands them to the core modules
  jobs.py         background jobs: runs/<time>_<step>/ with job.json, log.txt, exit_code; own process group; stoppable
  tables.py       the Tables page and the run of one table (map -> check -> deid -> verify)
  core/           the deid logic (catalog, profiler, classify, review, map, deid, checks, lake): see below
stages/           one folder per step: stage.yaml (label, settings form, text), run.py (the job), progress.py
web/              React + TypeScript (vite, built with bun or npm by run.sh; web/dist is not in git)
tools/
  make_demo.py    a fake work dir (invented tables and values) to try the app without a database
  sync_core.py    copy the core modules from the original flat tool and apply this repo's patches
config.default.yaml, run.sh, Dockerfile, docker-compose.yml, environment.yml
```

The app home (`DEIDLAKE_HOME`, default this folder, `/data` in Docker) holds `config.yaml`, `work/` (catalog, profiles,
review files, decisions, maps, results), `lake/` (the deidentified tables), `runs/` (jobs) and `secrets/`. The work dir
holds names, counts and values of the real data: keep the app home on the machine that holds the data.

## Try it without a database

```bash
python -m venv .venv && . .venv/bin/activate && pip install fastapi uvicorn psutil pyyaml pyarrow pandas
export DEIDLAKE_HOME=/tmp/deid-demo
python tools/make_demo.py          # three invented tables with made-up values
./run.sh                           # http://localhost:8765 -> Run -> Classify -> Review
```

Deid needs Spark NLP for Healthcare and a licence; without them a table's Run stops at step 3 with a clear message.

## Install with Docker

```bash
mkdir -p secrets && cp license.example.json secrets/license.json && chmod 600 secrets/license.json
# fill in secrets/license.json with your licence's values (or put your licence JSON there)
docker compose up -d --build       # http://localhost:8765 (bound to 127.0.0.1)
```

The licence is a BuildKit secret: it installs `spark-nlp-jsl` of the licence's version and is not stored in the image.
Then set the Snowflake settings and the date shift on the Config page.

## Install without Docker (conda)

```bash
conda env create -f environment.yml && conda activate deid-lake-flow
# Spark NLP for Healthcare, the versions of your licence (SECRET, JSL_VERSION, PUBLIC_VERSION in its JSON):
pip install "spark-nlp==$PUBLIC_VERSION" "spark-nlp-jsl==$JSL_VERSION" pyspark --extra-index-url "https://pypi.johnsnowlabs.com/$SECRET"
./run.sh
```

`run.sh` builds the web app on the first start (bun if installed, else npm); `BUILD=1 ./run.sh` builds it again. For a
machine without internet, make a bundle where you can build (`tools/pack.sh` -> `deid-lake-flow-<commit>.tar.gz`,
the code with the built `web/dist`), copy it over and unpack it: `run.sh` then finds `web/dist` and builds nothing. For web development: `cd web && bun install && bun run dev` (port
5173, API proxied to 8765).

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
