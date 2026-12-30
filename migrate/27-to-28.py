#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 27 to version 28.

Version 28 adds the session pin and the outline's key marks to the database:
`sessions.marked` (whether the operator pinned the row, which also keeps it from
being archived), `sessions.active_at` (when a client last watched the session, so a
watch counts as activity) and the `outline_marks` table (one row per marked
transcript row of a session, shared by every client). Every step is idempotent: a
column that is already there stays, and the table is created only when missing.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def migrate(conn):
    added = []
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'").fetchone() is None:
        print("27-to-28: no sessions table yet")
        return
    columns = {row[1] for row in conn.execute("pragma table_info(sessions)")}
    if "marked" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN marked INTEGER NOT NULL DEFAULT 0")
        added.append("sessions.marked")
    if "active_at" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN active_at INTEGER")
        added.append("sessions.active_at")
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'outline_marks'"
    ).fetchone()
    if exists is None:
        conn.execute(
            "CREATE TABLE outline_marks ("
            "session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, "
            "[index] INTEGER NOT NULL, "
            "PRIMARY KEY (session_id, [index]))"
        )
        added.append("outline_marks")
    if not added:
        print("27-to-28: the session pin and the outline marks are already there")
        return
    print(f"27-to-28: added {', '.join(added)}")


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
