# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
The Snowflake connection settings come from the environment, not from a variable in the notebook.
Every part of the tool that talks to Snowflake calls connection.connect().

One environment variable per setting, the setting's name in capitals after SNOWFLAKE_:
    SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER, SNOWFLAKE_PASSWORD, SNOWFLAKE_ROLE, SNOWFLAKE_WAREHOUSE, ...

Where to write them: into the file ~/deid_lake/connection.env, one per line:
    SNOWFLAKE_ACCOUNT=...
    SNOWFLAKE_USER=...
    SNOWFLAKE_PASSWORD=...
This file is read at every connect, so a notebook that is already running, the review app and
the background jobs all see it at once; nothing has to be restarted. Empty lines and lines that
start with # are skipped, quotes around a value are removed, "export " in front is allowed
(so the shell can read the same file: set -a; . ~/deid_lake/connection.env; set +a).
update.py never touches the file. It is made readable for its owner only.
Variables that are really set in the environment of the process win over the file. Another file
can be named in DEID_LAKE_CONNECTION.

In a notebook:
    import connection
    connection.names()     # which settings were found (no values)
    connection.test()      # connects and prints the role
"""

import functools
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "connection.env")
PREFIX = "SNOWFLAKE_"
_given = {}    # settings handed over the old way, as the first argument of a function (see old_call)


def _name(text):
    """account for SNOWFLAKE_ACCOUNT; "" for a name that does not start with SNOWFLAKE_."""
    text = text.strip()
    if text.startswith("export "):
        text = text[7:].strip()
    return text[len(PREFIX):].lower() if text.startswith(PREFIX) else ""


def _file(path):
    out = {}
    if not os.path.exists(path):
        return out
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    with open(path) as f:
        for number, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, value = line.split("=", 1) if "=" in line else (line, "")
            if not _name(name) or not _name(name).replace("_", "").isalnum() or not value.strip():
                # no "=", no value, or another name. Nothing of the line is shown: it may hold a value
                raise RuntimeError(f"{path}, line {number}: every line must look like SNOWFLAKE_ACCOUNT=...")
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if _name(name) and value:
                out[_name(name)] = value
    return out


def load(path=None):
    """The settings as a dict for snowflake.connector.connect(**settings). Raises when there are none."""
    path = path or os.environ.get("DEID_LAKE_CONNECTION") or PATH
    out = _file(path)
    out.update({_name(name): value for name, value in os.environ.items() if name.startswith(PREFIX) and value})
    out = out or dict(_given)
    if not out:
        raise RuntimeError(f"no connection settings: write SNOWFLAKE_ACCOUNT=..., SNOWFLAKE_USER=... (one per line) "
                           f"into {path}")
    return out


def connect():
    """A new Snowflake connection with the settings of load()."""
    import snowflake.connector

    return snowflake.connector.connect(**load())


def names(path=None):
    """Print which settings were found, without their values."""
    print(", ".join(sorted(load(path))))


def test():
    """Connect and print the role, to see that the settings work."""
    with connect() as conn, conn.cursor() as cur:
        print("connected, role:", cur.execute("SELECT CURRENT_ROLE()").fetchone()[0])


def _settings(value):
    return isinstance(value, dict) and any(str(k).lower() in ("account", "user") and isinstance(v, str) for k, v in value.items())


def old_call(func):
    """
    Keeps notebooks written before this file working: func(CONNECTION_PARAMETERS, ...) still runs.
    The settings in front are taken off; they are used only when the environment has none.
    """
    @functools.wraps(func)
    def run(*args, **options):
        if args and _settings(args[0]):
            _given.clear()
            _given.update(args[0])
            args = args[1:]
        return func(*args, **options)
    return run
