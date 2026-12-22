#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 11 to version 12.

Persist the provider-affinity key on each session. Existing sessions keep the
key they already sent on the wire; clones copy their source's key so they can
reuse the prefix that source warmed. The step is idempotent.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def migrate(conn):
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(sessions)")
    }
    if not columns:
        print("11-to-12: no sessions table; nothing to migrate")
        return
    if "session_key" not in columns:
        conn.execute(
            "ALTER TABLE sessions ADD COLUMN session_key TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        "UPDATE sessions SET session_key = 'gongga-' || id "
        "WHERE session_key IS NULL OR session_key = ''"
    )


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
