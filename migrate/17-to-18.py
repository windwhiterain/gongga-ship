#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 17 to version 18.

Version 18 spells an assistant message's text part `input_text` in the wire item
a stored row sends. Versions 17 and older wrote `output_text`, which is the part
a response's output carries; a bare `{role, content}` input message admits only
input parts, and a strict Responses endpoint refuses the whole request. The step
rewrites the part type in `text` and `inject` rows whose wire item is an
assistant message. A home with no messages table, and a row whose wire item is
already `input_text`, are left as they are, so the step is safe to run twice.
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path


def tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row[0] for row in rows}


def migrate(conn):
    if "messages" not in tables(conn):
        print("17-to-18: no messages table; skipping")
        return
    # The append-only guard would reject every rewrite. Dropped for the duration
    # and put back from its own text, so a home gets the trigger it had.
    trigger = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = 'context_no_update'"
    ).fetchone()
    if trigger:
        conn.execute("DROP TRIGGER context_no_update")
    rewritten = 0
    try:
        rows = conn.execute(
            "SELECT id, content FROM messages "
            "WHERE kind IN ('text', 'inject') AND content LIKE '%\"output_text\"%'"
        ).fetchall()
        for row_id, content in rows:
            try:
                item = json.loads(content)
            except ValueError:
                continue
            if not isinstance(item, dict) or item.get("role") != "assistant":
                continue
            parts = item.get("content")
            if not isinstance(parts, list):
                continue
            touched = False
            for part in parts:
                if isinstance(part, dict) and part.get("type") == "output_text":
                    part["type"] = "input_text"
                    touched = True
            if not touched:
                continue
            conn.execute(
                "UPDATE messages SET content = ? WHERE id = ?",
                (json.dumps(item, ensure_ascii=False, separators=(",", ":")), row_id),
            )
            rewritten += 1
    finally:
        if trigger and trigger[0]:
            conn.execute(trigger[0])
    print(
        f"17-to-18: rewrote {rewritten} assistant message wire item(s)"
        if rewritten
        else "17-to-18: every assistant wire item already says input_text"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--home", required=True)
    parser.add_argument("--db", required=True)
    args = parser.parse_args()
    conn = sqlite3.connect(str(Path(args.db)))
    try:
        migrate(conn)
        conn.commit()
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
