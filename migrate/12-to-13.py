#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 12 to version 13.

Version 13 drops `steps.start_seq`. A step is named by its row id: `turn` restarts
with the server and `step` with each turn, and neither names one step across runs.
`start_seq` was the seq the next message would take, which is not a fact about the
step; once rows were removed the same number was computed again, and two steps of one
session could claim one `(turn, step, start_seq)`, so the second was refused its row.
The rows a step wrote carry its `turn` and `step` themselves.

The column belongs to a UNIQUE constraint, which SQLite cannot drop in place, so the
table is rebuilt without it. The step is idempotent: a table without the column is
left as it is.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

STEPS = (
    """CREATE TABLE IF NOT EXISTS steps_held (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    turn       INTEGER NOT NULL,
    step       INTEGER NOT NULL,
    end_seq    INTEGER,
    completed  INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
    created_at INTEGER NOT NULL
)""",
    "CREATE INDEX IF NOT EXISTS steps_by_session ON steps(session_id, id)",
    """CREATE UNIQUE INDEX IF NOT EXISTS steps_one_incomplete
    ON steps(session_id) WHERE completed = 0""",
)


def migrate(conn):
    columns = {row[1] for row in conn.execute("PRAGMA table_info(steps)")}
    if not columns:
        print("12-to-13: no steps table; nothing to migrate")
        return
    if "start_seq" not in columns:
        return
    conn.execute(STEPS[0])
    conn.execute(
        "INSERT INTO steps_held (id, session_id, turn, step, end_seq, completed, created_at) "
        "SELECT id, session_id, turn, step, end_seq, completed, created_at FROM steps"
    )
    conn.execute("DROP TABLE steps")
    conn.execute("ALTER TABLE steps_held RENAME TO steps")
    for statement in STEPS[1:]:
        conn.execute(statement)
    print("12-to-13: dropped steps.start_seq")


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
