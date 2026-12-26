#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 25 to version 26.

Version 26 makes detachment a channel's own startup property. The flag that
`cancel --keep_alive` wrote is renamed `keep_alive`, and `detached` now says the
channel was started detached and stays for its whole life.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def columns(conn, table):
    return {row[1] for row in conn.execute(f"pragma table_info({table})")}


def migrate(conn):
    names = columns(conn, "channels")
    if "detached" in names and "keep_alive" not in names:
        conn.execute("ALTER TABLE channels RENAME COLUMN detached TO keep_alive")
        print("25-to-26: renamed channels.detached to channels.keep_alive")
    if "detached" not in columns(conn, "channels"):
        conn.execute(
            "ALTER TABLE channels ADD COLUMN detached INTEGER NOT NULL DEFAULT 0"
        )
        print("25-to-26: added channels.detached")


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
