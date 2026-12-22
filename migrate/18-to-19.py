#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 18 to version 19.

Version 19 adds the `state` table: what a skill keeps for itself, one row per
(namespace, session, key), the value an opaque JSON document. The table is the
server's envelope and carries no skill's schema -- that lives in the skill's own
value and code -- so no later version adds a column for a skill. A home that
already has the table is left as it is, so the step is safe to run twice.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

STATE = """CREATE TABLE IF NOT EXISTS state (
    namespace  TEXT NOT NULL,
    session    TEXT NOT NULL DEFAULT '',
    key        TEXT NOT NULL,
    value      TEXT NOT NULL,
    rev        INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (namespace, session, key)
)"""


def migrate(conn):
    conn.execute(STATE)
    print("18-to-19: added the state table")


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
