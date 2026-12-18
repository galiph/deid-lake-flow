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

**1. Java** (Spark needs it).

```bash
java -version
```
Done when it prints a version (8, 11 or 17). If not: `sudo apt install -y openjdk-11-jre-headless`.

**2. uv** (it makes the app's own Python environment; nothing of another environment is touched).

```bash
command -v uv || curl -LsSf https://astral.sh/uv/install.sh | sh
```
Then open a new shell. Done when `uv --version` prints a version.

**3. The code.**

```bash
git clone https://github.com/galiph/deid-lake-flow.git ~/deid-lake-flow
```
Done when `~/deid-lake-flow/setup.sh` is there. (No Node needed: the built web app is in the repository.)

**4. The environment.**

```bash
cd ~/deid-lake-flow && ./setup.sh
```
It installs Python 3.10 and the app's exact package versions into `~/deid-lake-flow/.venv`, makes the app home
`~/deid-home` with its `config.yaml`, and ends with the machine check. Done when the only failed lines are `pyspark`,
`sparknlp` and `sparknlp_jsl`: they come with the licence in step 7. (To keep the app home somewhere else:
`export DEIDLAKE_HOME=/path` in `~/.bashrc` before this step, outside `~/deid-lake-flow`.)

**5. Start.**

```bash
cd ~/deid-lake-flow && PORT=8767 nohup ./run.sh > ~/deid-home/app.log 2>&1 &
```
Open `http://127.0.0.1:8767` in the browser. The app listens on this machine only. Stop it with
`pkill -f "server --port 8767"`.

**6. Config page**, in this order:
1. **Snowflake settings** (account, user, the way to sign in, role, warehouse). Written to `secrets/` and never
   shown again.
2. **Licence**: upload the Spark NLP for Healthcare licence JSON.
3. **Date shift**: days and seconds. Save it once. Every table deidentified later uses it, so do not change it after
   the first deid (tables made with two shifts do not join on dates).
4. **config.yaml**: `scope:` lists the schemas and tables to work on (`MY_DB.MY_SCHEMA: []` = every table of it).
   Leave `source: kind: snowflake`.

Done when the top bar shows no "no licence" or "no date shift".

**7. Spark NLP for Healthcare** (the versions the licence names).

```bash
pkill -f "server --port 8767"; cd ~/deid-lake-flow && ./setup.sh
PORT=8767 nohup ./run.sh > ~/deid-home/app.log 2>&1 &
```
Done when the check ends with `ready`. The licence's secret is used for the download and never printed.

## B. Understand the database

**8. Run page → Catalog → Discover**, then **Profile**. Discover reads names and types only. Profile counts inside
Snowflake; only aggregates come back. Done when both jobs are `done` (the Jobs page shows the log).

**9. Understand page → Find relations.** Then:
- **to check**: confirm ✓ or reject ✗ each one.
- **names mislead**: read them. These are columns whose name promises a link that the values do not keep.
- **Roots**: confirm the patient root (and the visit root), or choose another table.
- **Tables**: correct a role where it is wrong, and write a line on what a table is where it helps.

Done when the tree from the patient holds the tables you expect, and "Not linked to the patient" holds only code lists
and tables that really have no patient.

## C. Decide every column

**10. Run page → Review → Classify.** Done when the job says how many columns go to review.

**11. Run page → Rare values** (optional; it gives the review the least frequent values).

**12. Review page.** Go table by table until every table shows "all approved". Use the keys `o n i m a t h f` to
decide, `p` to approve. Columns are never dropped: `m` (masked) keeps a column but hides its values.

**13. Review page → Build map.** Done when the Tables page shows the tables as "ready for deid".

## D. Deidentify

**14. Tables page → Run**, one table at a time: map → check → deid → compare → verify.
- A **check BLOCK** stops the run before deid. Open the row to see why, fix the decision on the Review page, then
  Build map and Run again.
- **compare**: the share of PHI cells the deid changed. A PHI column that is "not changed" is a problem.
- **verify**: row counts, a scan for values that still look like PHI, the joins.

Done when the table's state is "deid done" with no BLOCK.

## E. Later

- **Update the app**: `cd ~/deid-lake-flow && git pull && ./setup.sh` (a package may have changed), then restart
  (step 5). `~/deid-home` and `.venv` stay; only what changed is installed.
- **Start over with the environment**: `rm -rf ~/deid-lake-flow/.venv && ./setup.sh`.
- **What version runs**: `git -C ~/deid-lake-flow log -1 --oneline`.
- **When something fails**: the Jobs page has every job's log, and `~/deid-home/app.log` has the server's.
