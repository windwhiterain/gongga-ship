#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 21 to version 22.

Version 22 gives a session a `harness_control` permission. When false, harness
commands may only affect resources inside that session's own namespace. The
column defaults to true so existing sessions keep their operator behaviour.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def columns(conn, table):
    return {row[1] for row in conn.execute(f"pragma table_info({table})")}


def migrate(conn):
    if "harness_control" not in columns(conn, "sessions"):
        conn.execute(
            "ALTER TABLE sessions ADD COLUMN harness_control INTEGER NOT NULL DEFAULT 1"
        )
        print("21-to-22: added sessions.harness_control")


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
