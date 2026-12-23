#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 23 to version 24.

Version 24 makes channel persistence explicit. New channels default to
non-persistent and end after their first successful `until` match. Channels that
already existed were persistent under the old contract, so their rows keep that
behaviour across the upgrade.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def columns(conn, table):
    return {row[1] for row in conn.execute(f"pragma table_info({table})")}


def migrate(conn):
    added = "persistent" not in columns(conn, "channels")
    if added:
        conn.execute(
            "ALTER TABLE channels ADD COLUMN persistent INTEGER NOT NULL DEFAULT 0"
        )
        print("23-to-24: added channels.persistent")
        # Every row that predates the column was started under the persistent-by-default
        # contract. New rows take the schema's default of zero. The update belongs to
        # the step that added the column, so running this migrator twice cannot turn a
        # later non-persistent channel into a persistent one.
        changed = conn.execute("UPDATE channels SET persistent = 1").rowcount
        print(f"23-to-24: kept {changed} existing channel(s) persistent")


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
