#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 28 to version 29.

Version 29 adds `channels.input_closed` to the database: whether a channel's stdin
has already been closed. A non-persistent channel has one write, and the call that
writes it ends the stream, so a later write is refused here instead of being handed
to a relay that has no stdin left for it. Every step is idempotent: a column that is
already there stays.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def migrate(conn):
    added = []
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'channels'").fetchone() is None:
        print("28-to-29: no channels table yet")
        return
    columns = {row[1] for row in conn.execute("pragma table_info(channels)")}
    if "input_closed" not in columns:
        conn.execute("ALTER TABLE channels ADD COLUMN input_closed INTEGER NOT NULL DEFAULT 0")
        added.append("channels.input_closed")
    if not added:
        print("28-to-29: the channel's closed input is already recorded")
        return
    print(f"28-to-29: added {', '.join(added)}")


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
