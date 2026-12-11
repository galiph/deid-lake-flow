# core

The deid logic of the original flat tool, copied by `tools/sync_core.py` (which applies this repo's patches and lists
them in its docstring). Edit the original and sync, or add the change as a patch to the script, so that a later sync
keeps it. `explore.py` is this repo's own stand-in (not synced) until the explore pages are ported (PLAN.md).

The modules import each other by flat names (`import review`): `deidlake.config.apply(cfg)` puts this folder on
`sys.path` and sets the folders they use (`DEID_LAKE_WORK`, `DEID_LAKE_OUT`, `DEID_LAKE_SHIFT`, `DEID_LAKE_CONNECTION`).
