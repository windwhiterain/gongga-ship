#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 29 to version 30.

Version 30 moves the pin from a session to a path: `path_marks` holds one row per
marked path, a marked session row becomes a mark on that session's own name, and
`sessions.marked` is dropped. Every step is idempotent: the table is created only
when missing, the copy reads the column only while it is still there, and a column
that is already gone stays gone.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def migrate(conn):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'").fetchone() is None:
        print("29-to-30: no sessions table yet")
        return
    notes = []
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'path_marks'"
    ).fetchone()
    if exists is None:
        conn.execute("CREATE TABLE path_marks (path TEXT PRIMARY KEY)")
        notes.append("path_marks")
    columns = {row[1] for row in conn.execute("pragma table_info(sessions)")}
    if "marked" in columns:
        moved = conn.execute(
            "INSERT OR IGNORE INTO path_marks (path) SELECT name FROM sessions WHERE marked != 0"
        ).rowcount
        conn.execute("ALTER TABLE sessions DROP COLUMN marked")
        notes.append(f"paths marked: {moved}")
    if not notes:
        print("29-to-30: the path marks are already there")
        return
    print(f"29-to-30: {', '.join(notes)}")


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
