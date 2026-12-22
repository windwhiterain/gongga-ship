#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 15 to version 16.

Version 16 removes the session mode `no-del-home`: it ran a session's programs as
a second local account that could read and write the user profile but not delete
anything, and an account that cannot delete cannot commit a cache either, so every
tool that cleans up after itself failed under it. The mode's own meaning -- every
right this user has -- is what `all` means, so a row carrying the retired word is
rewritten to `all` and the home's editor is free to drop the `[exec]` account. A
row that already holds `all`, or the NULL a session that never asked carries, is
left as it is, so the step is safe to run twice. A missing table or column is
skipped, because this step rewrites a word and cannot add one.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

RENAMES = (("no-del-home", "all"),)


def columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn):
    if "mode" not in columns(conn, "sessions"):
        print("15-to-16: no sessions.mode column; skipping")
        return
    for old, new in RENAMES:
        changed = conn.execute(
            "UPDATE sessions SET mode = ? WHERE mode = ?", (new, old)
        ).rowcount
        if changed:
            print(f"15-to-16: sessions.mode {old} -> {new} for {changed} row(s)")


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
