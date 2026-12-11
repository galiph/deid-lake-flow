"""The logic of the original flat tool, copied by tools/sync_core.py. Its modules import each other by flat names
(import review), so deidlake.config.apply() puts this folder on sys.path; import them only after apply()."""
