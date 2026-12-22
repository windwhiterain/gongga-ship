#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 20 to version 21.

Version 21 gives a session its own skill namespace: `sessions.skills` holds the
skills the session imported by `import_skill`, one JSON array of {name, path}
objects, so an import is a row of that session only -- it shadows an installed
name there and nowhere else, and the session's delete takes it along. This step
adds that column; a home already carrying it is left as it is, so the step is
safe to run twice.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def columns(conn, table):
    return {row[1] for row in conn.execute(f"pragma table_info({table})")}


def migrate(conn):
    if "skills" not in columns(conn, "sessions"):
        conn.execute("ALTER TABLE sessions ADD COLUMN skills TEXT")
        print("20-to-21: added sessions.skills")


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