#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 13 to version 14.

Version 14 renames the trajectory row counter from `seq` to `index` everywhere:
the bare `seq` column on `messages`, `events` and `drafts` becomes `index`, and every
compound column takes the same spelling -- `sessions.monitor_seq` and
`sessions.live_compact_origin_seq`, `steps.end_seq`, the five range columns on
`live_compact_checkpoints`, `live_compact_artifacts.message_seq`, the two
`memory_blocks` bounds, and `call_memories`' three columns.

SQLite's ALTER TABLE RENAME COLUMN also rewrites the indexes and triggers that
reference a renamed column, so the tail-protection trigger and the per-session
indexes keep working without being rebuilt. The step is idempotent: a column that
already carries the new name is left as it is, and a missing table is skipped.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

RENAMES = (
    ("sessions", "monitor_seq", "monitor_index"),
    ("sessions", "live_compact_origin_seq", "live_compact_origin_index"),
    ("messages", "seq", "index"),
    ("events", "seq", "index"),
    ("drafts", "seq", "index"),
    ("steps", "end_seq", "end_index"),
    ("live_compact_checkpoints", "segment_after_seq", "segment_after_index"),
    ("live_compact_checkpoints", "request_seq", "request_index"),
    ("live_compact_checkpoints", "round_start_seq", "round_start_index"),
    ("live_compact_checkpoints", "cutoff_seq", "cutoff_index"),
    ("live_compact_checkpoints", "result_seq", "result_index"),
    ("live_compact_artifacts", "message_seq", "message_index"),
    ("memory_blocks", "source_after_seq", "source_after_index"),
    ("memory_blocks", "cutoff_seq", "cutoff_index"),
    ("call_memories", "call_seq", "call_index"),
    ("call_memories", "start_seq", "start_index"),
    ("call_memories", "end_seq", "end_index"),
)


def columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn):
    for table, old, new in RENAMES:
        present = columns(conn, table)
        if not present:
            print(f"13-to-14: no {table} table; skipping {old}")
            continue
        if new in present:
            continue
        if old not in present:
            print(f"13-to-14: {table} has neither {old} nor {new}; skipping")
            continue
        # `index` is a SQLite keyword, so the bare target name needs quoting.
        conn.execute(f'ALTER TABLE {table} RENAME COLUMN {old} TO "{new}"')
        print(f"13-to-14: {table}.{old} -> {new}")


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
