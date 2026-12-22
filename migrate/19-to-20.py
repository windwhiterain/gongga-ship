#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 19 to version 20.

Version 20 moves a skill's own settings out of the `state` table and into the
session's `SessionConfig`: `sessions.extensions` holds the fields installed skills
declare, one JSON object keyed by field name, so a skill adding a field needs no
column of its own. This step adds that column and carries the subagent skill's kept
`subagent_config` rows over -- the value it kept was the child config flat plus a
`roles` table, and what `SessionConfig.subagent_config` states is one object with
those two parts. A home already carrying the column is left as it is, so the step is
safe to run twice.
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

FIELD = "subagent_config"


def columns(conn, table):
    return {row[1] for row in conn.execute(f"pragma table_info({table})")}


def tables(conn):
    return {
        row[0]
        for row in conn.execute("select name from sqlite_master where type = 'table'")
    }


def move_state(conn):
    """Every kept `subagent_config` state row, into its session's `extensions`."""
    moved = 0
    rows = list(
        conn.execute(
            "select session, value from state "
            "where namespace = 'skill/subagent' and key = ? and session != ''",
            (FIELD,),
        )
    )
    for session, text in rows:
        try:
            kept = json.loads(text)
        except (TypeError, ValueError):
            continue
        if not isinstance(kept, dict):
            continue
        roles = kept.get("roles")
        subagent = {
            "config": {key: value for key, value in kept.items() if key != "roles"},
            "roles": roles if isinstance(roles, dict) else {},
        }
        row = conn.execute(
            "select extensions from sessions where name = ?", (session,)
        ).fetchone()
        if row is None:
            continue
        try:
            extensions = json.loads(row[0]) if row[0] else {}
        except (TypeError, ValueError):
            extensions = {}
        if not isinstance(extensions, dict):
            extensions = {}
        extensions[FIELD] = subagent
        conn.execute(
            "update sessions set extensions = ? where name = ?",
            (json.dumps(extensions), session),
        )
        conn.execute(
            "delete from state where namespace = 'skill/subagent' and key = ? and session = ?",
            (FIELD, session),
        )
        moved += 1
    return moved


def migrate(conn):
    if "extensions" not in columns(conn, "sessions"):
        conn.execute("ALTER TABLE sessions ADD COLUMN extensions TEXT")
        print("19-to-20: added sessions.extensions")
    if "state" not in tables(conn):
        return
    moved = move_state(conn)
    if moved:
        print(f"19-to-20: moved {moved} kept subagent config(s) into sessions.extensions")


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
