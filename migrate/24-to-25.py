#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 24 to version 25.

Version 25 registers a model's habitual argument names: one alias per
(model, tool, parameter), read at the tool-call layer and annotated into a
new session's tool schema. The table starts empty; no existing row changes.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def migrate(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS model_aliases (
            model     TEXT NOT NULL,
            tool      TEXT NOT NULL,
            parameter TEXT NOT NULL,
            alias     TEXT NOT NULL,
            PRIMARY KEY (model, tool, parameter),
            UNIQUE (model, tool, alias)
        )
        """
    )
    print("24-to-25: model_aliases ready")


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