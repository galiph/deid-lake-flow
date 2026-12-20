# On the machine that holds the data: from zero, step by step

For a Linux machine (a VM) that reaches the database and GitHub, where pip works, and where the pages are opened in a
browser on that machine or in the same protected environment. Do the steps in this order; each one says how you know it
is done. Nothing of an earlier tool is used: everything starts in new folders.

Two folders, kept apart on purpose:

| folder | what | changed by an update (`git pull`)? |
|---|---|---|
| `~/deid-lake-flow` | this repository: the code and the built web app | yes |
| `~/deid-home` | made by the first start: `config.yaml`, `secrets/`, `work/` (catalog, profiles, decisions, maps), `lake/`, `runs/` | never |

Nothing of `~/deid-home` leaves the machine: it holds names, counts and values of the real data.

## A. Set up (once)

**1. uv** (it makes the app's own Python environment; nothing of another environment is touched).

```bash
command -v uv || curl -LsSf https://astral.sh/uv/install.sh | sh
```
Then open a new shell. Done when `uv --version` prints a version.

**2. The code.**

```bash
git clone https://github.com/galiph/deid-lake-flow.git ~/deid-lake-flow
```
Done when `~/deid-lake-flow/setup.sh` is there. (No Node needed: the built web app is in the repository.)

**3. The environment.**

```bash
cd ~/deid-lake-flow && ./setup.sh
```
It installs Python 3.10 and the app's exact package versions into `~/deid-lake-flow/.venv`, makes the app home
`~/deid-home` with its `config.yaml`, and ends with the machine check. Done when no line says `FAIL`; the `later`
lines (Spark NLP, Java) are for the text check (PHI Guard) and the deid, step 14. (To keep the app home somewhere else:
`export DEIDLAKE_HOME=/path` in `~/.bashrc` before this step, outside `~/deid-lake-flow`.)

**4. Start.**

```bash
cd ~/deid-lake-flow && PORT=8767 nohup ./run.sh > ~/deid-home/app.log 2>&1 &
```
Open `http://127.0.0.1:8767` in the browser. The app listens on this machine only. Stop it with
`pkill -f "server --port 8767"`.

**5. Config page → Database.** Choose **Snowflake** (or another database by URL, or a DuckDB file), fill in its
settings, **Save**, then **Test connection**. The settings are written to `~/deid-home/secrets/` and never shown again.
In **config.yaml** below, `scope:` lists the schemas and tables to work on (`MY_DB.MY_SCHEMA: []` = every table of it);
empty = everything the role sees.

Done when Test connection shows ✓ and the top bar no longer says "no database set". Nothing else is needed to explore:
no licence, no date shift, no Spark.

## B. Explore the database (read only: names, counts, relations)

**6. Understand page → Survey.** We know nothing yet, not even the names of the databases. Survey lists every
database and schema the connection sees, with its tables, views, rows and size (names and counts only, no table data).
Tick the schemas to look into, then **Use as scope** (written into `config.yaml`). Done when the scope is saved.

**7. Understand page → Discover**, then **Profile**. Discover reads the names and types of the tables and columns of
the scope only. Profile counts inside the database; only the numbers and the most frequent values come back. Done when
both jobs are `done` (the Jobs page shows the log).

**8. Understand page → Find relations.** Then:
- **to check**: confirm ✓ or reject ✗ each one.
- **names mislead**: read them. These are columns whose name promises a link that the values do not keep.
- **audit**: who made or changed a row (`CREATED_BY`, `..._MODIFIED_USERNAME` → a user table). They do not count for
  the roles unless you confirm one; nothing to do unless one is really about the row's subject.
- **Tables**: correct a role where it is wrong, and write a line on what a table is where it helps.
- **Diagram** page: look at the relations as boxes and arrows; drag a column onto a key to add one the search missed.

Find relations also reads the views of the scope's databases (any schema): a join written in a view is the strongest
hint, and its values are tested like any other. Done when the relations you expect are accepted. The patient and visit
roots are chosen later, after Classify, when the person columns are known.

**Several schemas side by side: Pipelines page.** A pipeline is a scope with its own results (catalog, profiles,
relations, classes, maps) under `pipelines/<name>/` in the app home; the first one, "default", is config.yaml's scope
and `work/`. Make one with **New pipeline**, choose its scope on the Understand page, and run its steps while another
pipeline runs its own. Each pipeline is a row of step boxes in run order: green done, blue running, red failed, amber
older than a step it reads from (run it again). Click a box to open the step there; the selector in the top bar says
which pipeline every page shows. Relations are found only between the tables of one pipeline.

## C. Decide every column

**9. Run page → Review → Classify.** Done when the job says how many columns go to review.

**10. (nothing to run)** Profile already read the least frequent and the longest values for the review (Config page → Profile turns them off).

**11. Review page.** Go table by table until every table shows "all approved". Use the keys `o n i m a t h f` to
decide, `p` to approve. Columns are never dropped: `m` (masked) keeps a column but hides its values.

**12. Review page → Build map.** Done when the Tables page shows the tables as "ready for deid".

## D. Deidentify (later, when every column is decided)

**13. Config page → Spark NLP and deid.**
1. **Licence**: upload the Spark NLP for Healthcare licence JSON.
2. **Date shift**: days and seconds. Save it once. Every table deidentified later uses it, so do not change it after
   the first deid (tables made with two shifts do not join on dates).

**14. Spark NLP for Healthcare** (the versions the licence names; Java must be there: `java -version`). Needed
for the text check (PHI Guard, while exploring) too, so it can come before the rest of D.
- **In the app**: Config page → Spark NLP for Healthcare → **Install**. It installs into the app's Python in the
  background and shows the log; the next job uses it, no restart. **Machine check → Check** shows the same lines as
  the check below.
- **Or in a terminal**:

```bash
pkill -f "server --port 8767"; cd ~/deid-lake-flow && ./setup.sh
PORT=8767 nohup ./run.sh > ~/deid-home/app.log 2>&1 &
```
Done when the check ends with `ready`. The licence's secret is used for the download and never printed.

**15. Tables page → Run**, one table at a time: map → check → deid → compare → verify.
- A **check BLOCK** stops the run before deid. Open the row to see why, fix the decision on the Review page, then
  Build map and Run again.
- **compare**: the share of PHI cells the deid changed. A PHI column that is "not changed" is a problem.
- **verify**: row counts, a scan for values that still look like PHI, the joins.

Done when the table's state is "deid done" with no BLOCK.

## E. Later

- **Update the app**: the version button in the top bar (it says `update ↑N` when GitHub has new commits) →
  **Update now**: git pull, the packages when they changed, and the app starts again by itself. By hand:
  `cd ~/deid-lake-flow && git pull && ./setup.sh`, then restart (step 4). `~/deid-home` and `.venv` stay.
- **Start over with the environment**: `rm -rf ~/deid-lake-flow/.venv && ./setup.sh`.
- **What version runs**: `git -C ~/deid-lake-flow log -1 --oneline`.
- **When something fails**: the Jobs page has every job's log, and `~/deid-home/app.log` has the server's.
