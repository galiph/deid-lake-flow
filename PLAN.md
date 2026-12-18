# Porting plan

What is in this repo now, and what of the original tool comes next. The original is a folder of flat Python files
(logic modules plus pages served with `http.server`, HTML and JavaScript in Python strings); this repo keeps its logic
in `deidlake/core/` (synced with `tools/sync_core.py`) and replaces its pages with FastAPI + React, its background
steps with jobs and stages.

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
- [x] `tools/make_demo.py`: a fake work dir to try it end to end.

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
