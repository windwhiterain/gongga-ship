#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 22 to version 23.

Version 23 generalizes image attachments to image, video and audio. Stored rows
name the list `attachments`, and every entry states its modality. The physical
`pictures` and `uploads` tables keep their names: they already store arbitrary
media bytes and MIME types, so renaming them would only churn the schema.
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path


def rewrite(value):
    if not isinstance(value, dict) or not isinstance(value.get("images"), list):
        return value, False
    attachments = value.pop("images")
    for attachment in attachments:
        if isinstance(attachment, dict) and "modality" not in attachment:
            media_type = attachment.get("media_type", "")
            kind = media_type.split("/", 1)[0]
            attachment["modality"] = kind if kind in {"image", "video", "audio"} else "image"
    value["attachments"] = attachments
    return value, True


def migrate(conn):
    # Invariant: messages stay append-only for every API. This one-time schema
    # migration alone may rewrite their stored attachment shape, so it preserves
    # the exact trigger definition, drops it only for the rewrite, and restores it
    # before the transaction commits.
    trigger = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = 'context_no_update'"
    ).fetchone()
    if trigger:
        conn.execute("DROP TRIGGER context_no_update")
    try:
        changed = 0
        for table, key in (("messages", "display"), ("pending_tasks", "payload")):
            rows = conn.execute(f"SELECT id, {key} FROM {table}").fetchall()
            for row_id, raw in rows:
                try:
                    value = json.loads(raw)
                except json.JSONDecodeError as error:
                    raise RuntimeError(f"{table} row {row_id} has invalid JSON: {error}") from error
                value, updated = rewrite(value)
                if updated:
                    conn.execute(
                        f"UPDATE {table} SET {key} = ? WHERE id = ?",
                        (json.dumps(value, ensure_ascii=False, separators=(",", ":")), row_id),
                    )
                    changed += 1
    finally:
        if trigger and trigger[0]:
            conn.execute(trigger[0])
    print(f"22-to-23: rewrote {changed} attachment row(s)")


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
