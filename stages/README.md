# Stages

Every step of the app is a folder here: `stages/<category>/<stage>/`. The server reads them when it starts, so a new
step is a new folder (and a restart, or a Docker rebuild). The categories and their order are in `groups.yaml`.

```
stages/
  groups.yaml                 the categories: order, names
  catalog/discover/           Catalog · Discover
    stage.yaml                what the Run page shows: label, icon, settings form, text
    run.py                    the job
    build.py                  settings -> the job's params     (optional)
    progress.py               the job's log -> progress / result (optional)
```

## stage.yaml

```yaml
label: Profile
icon: "▤"
order: 20                      # place in its category
snowflake: true                # needs the Snowflake settings (a hint on the page)
spark: false                   # needs Spark NLP for Healthcare and the licence
optional: false                # a step the flow does not need: tagged so on the pages
fields:                        # the settings form
  - {key: scope, label: tables, type: scope, default: ""}
  - {key: restart, label: again, type: bool, default: false}
  - {key: table, label: table, type: table, required: true}
blurb: >
  The text on the card.
```

Field types: `text`, `int`, `float`, `select` (`options`), `textarea` (`rows`), `bool`, `table` (`MY_DB.MY_SCHEMA.MY_TABLE`), `scope` (the saved scope's schemas and tables to tick;
none ticked = the whole scope; the job gets `{"MY_DB.MY_SCHEMA": [] or [tables]}`, read with `common.scope_of`).

## run.py

Run as `python -m stages.<category>.<stage>.run --job runs/<time>_<step>/`:

```python
from deidlake.common import load_job, say, scope_of
job, P, cfg = load_job()        # the job folder, its params, config.yaml; sets up the core modules
import profiler                 # core modules only after load_job()
...
say("profile")("done")          # "[profile] done": the result line the job list shows
```

Exit code 0 = done, anything else = failed. A line `[<step>] 3/10 ...` gives a progress bar.
