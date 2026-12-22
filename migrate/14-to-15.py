#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 14 to version 15.

Version 15 renames the session modes: `work` becomes `no-del-home` and `explore`
becomes `read`, because a mode now names the account a session's programs run
as, instead of a promise about writing that the harness could only remind
about. `no-del-home` keeps the behaviour `work` had -- the account the `[exec]`
table names, read and write, never delete -- and `read` keeps the refusal layer
`explore` had, now backed by the `[exec.read]` account's own rights. A row that
already holds a new word, or the NULL a session that never asked carries, is
left as it is, so the step is safe to run twice. A missing table or column is
skipped, because this step rewrites a word and cannot add one.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

RENAMES = (("work", "no-del-home"), ("explore", "read"))


def columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn):
    if "mode" not in columns(conn, "sessions"):
        print("14-to-15: no sessions.mode column; skipping")
        return
    for old, new in RENAMES:
        changed = conn.execute(
            "UPDATE sessions SET mode = ? WHERE mode = ?", (new, old)
        ).rowcount
        if changed:
            print(f"14-to-15: sessions.mode {old} -> {new} for {changed} row(s)")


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
