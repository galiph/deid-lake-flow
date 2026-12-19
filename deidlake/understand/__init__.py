"""Understand: make sense of a database nobody has explained, before anything is decided about it.

    source.py      one way to read any database: Snowflake, a DuckDB file, or anything SQLAlchemy reaches
    dialect.py     the SQL pieces databases spell differently (sampling, TOP / LIMIT, regex, TRANSLATE)
    profile.py     Discover and Profile written once for every database, counted inside it (Snowflake: core)
    relations.py   which column points to which: declared keys, names, and the values themselves (measured inside
                   the database: no value leaves it)
    graph.py       what the relations say about the tables: hubs, lookups, events, bridges, the patient and visit roots
    store.py       the files under <work_dir>/understand/ and the person's decisions on them

Everything here reads names, types, counts and value shapes; the only values it touches are the ones the database
compares for it (value overlap) and the profile's most frequent values, which stay in the work dir like the rest.
"""
