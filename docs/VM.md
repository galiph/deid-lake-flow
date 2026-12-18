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

**1. The Python with Spark NLP for Healthcare.** The one the deid runs with; Java must be there too.

```bash
PY=/path/to/that/python          # e.g. ~/miniconda3/envs/<env>/bin/python
$PY -c "import pyspark, sparknlp, sparknlp_jsl; print('ok')"
java -version
```
Done when it prints `ok` and a Java version.

**2. The code.**

```bash
git clone https://github.com/galiph/deid-lake-flow.git ~/deid-lake-flow
```
Done when `~/deid-lake-flow/run.sh` is there. (No Node needed: the built web app is in the repository.)

**3. The Python packages of the app** (into the same Python as step 1).

```bash
$PY -m pip install -r ~/deid-lake-flow/requirements.txt
```

**4. The app home.** Nothing to do: the first start makes `~/deid-home` and writes `~/deid-home/config.yaml`. (To
keep it somewhere else: `export DEIDLAKE_HOME=/path` in `~/.bashrc`, outside `~/deid-lake-flow`.)

**5. Check.**

```bash
cd ~/deid-lake-flow && $PY -m deidlake.doctor --port 8767
```
Done when the last line is `ready`. Each failed line says what to do.

**6. Start.**

```bash
mkdir -p ~/deid-home && cd ~/deid-lake-flow && PY=$PY PORT=8767 nohup ./run.sh > ~/deid-home/app.log 2>&1 &
```
Open `http://127.0.0.1:8767` in the browser. The app listens on this machine only. Stop it with
`pkill -f "server --port 8767"`.

**7. Config page**, in this order:
1. **Snowflake settings** (account, user, the way to sign in, role, warehouse). Written to `secrets/` and never
   shown again.
2. **Licence**: upload the Spark NLP for Healthcare licence JSON.
3. **Date shift**: days and seconds. Save it once. Every table deidentified later uses it, so do not change it after
   the first deid (tables made with two shifts do not join on dates).
4. **config.yaml**: `scope:` lists the schemas and tables to work on (`MY_DB.MY_SCHEMA: []` = every table of it).
   Leave `source: kind: snowflake`.

Done when the top bar shows no "no licence" or "no date shift".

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

- **Update the app**: `cd ~/deid-lake-flow && git pull`, then `$PY -m pip install -r requirements.txt` (in case a
  package was added), then restart (step 6). `~/deid-home` stays as it is.
- **What version runs**: `git -C ~/deid-lake-flow log -1 --oneline`.
- **When something fails**: the Jobs page has every job's log, and `~/deid-home/app.log` has the server's.
