#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 16 to version 17.

Version 17 gives every scheduled job an interval. `schedules.window_ms` says how far
past a fire's instant that fire is still owed: waking inside `[fire_at, fire_at +
window_ms]` runs it, late, and waking outside it drops the fire instead. The column
arrives NULL, and NULL is a job that never says when the fire stops being owed --
which is what every job stated before this version meant -- so a row written by an
older build keeps the behaviour it was given rather than growing a bound nobody
asked for. A home with no `schedules` table, and a table that already holds the
column, are left as they are, so the step is safe to run twice.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row[0] for row in rows}


def columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn):
    if "schedules" not in tables(conn):
        print("16-to-17: no schedules table; skipping")
        return
    if "window_ms" in columns(conn, "schedules"):
        print("16-to-17: schedules.window_ms is already there; nothing to add")
        return
    conn.execute("ALTER TABLE schedules ADD COLUMN window_ms INTEGER")
    print("16-to-17: added schedules.window_ms, NULL for every job already stated")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--home", required=True)
    parser.add_argument("--db", required=True)
    args = parser.parse_args()
    conn = sqlite3.connect(str(Path(args.db)))
    try:
        with conn:
            migrate(conn)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
