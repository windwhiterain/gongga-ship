#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 10 to version 11.

Every trajectory row now says who wrote it: `display.by` is `"harness"` for the
server's own words and `"operator"` for a person's. A row that states neither is read
by its kind, which is what this version stops having to do.

Two kinds carried both speakers and could not tell them apart: `inject` was "a message
that landed mid-turn" and `text` was "a message that opened a turn", so a person's
message queued behind a running turn was drawn as the harness talking, and a harness
notice that opened a turn was drawn as the operator's. This step writes the answer into
the rows that exist, using the evidence a row still carries:

* an `inject` row whose text is a channel-end `Result` object, or one already wrapped in
  `<harness>`, was the harness talking;
* any other `inject` row was a person's message;
* a `text` row was the operator's unless it was already wrapped, or unless the event log
  proves a heartbeat wrote it -- that one notice opened a turn of its own, at the
  instant its session logged `keepalive_notice`;
* a wrapper is removed from `text`, because the mark is the payload's from now on and a
  row that still carried `<harness>` would be drawn with the tag in it.

Only `display` changes. `content` is the bytes a request sent, and context has two
operations -- append and cut; a session that already read its history keeps the bytes it
read, and rewriting them would throw away the provider's cached prefix for that session
to no one's benefit.

Idempotent: a row that already states `by` is left alone, so a step that fails halfway
is finished by the next start.
"""

import argparse
import json
import sqlite3
import sys

BY_HARNESS = "harness"
BY_OPERATOR = "operator"
OPEN = "<harness>"
CLOSE = "</harness>"
# One heartbeat writes its event and its row back to back.
HEARTBEAT_WITHIN_MS = 2000


def tables(conn):
    return {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def wrapped(text):
    return text.startswith(OPEN) and text.endswith(CLOSE)


def unwrapped(text):
    """The words without a wrapper this version no longer writes into the text."""
    return text[len(OPEN) : -len(CLOSE)] if wrapped(text) else text


# The kinds whose words a reader draws: a row of one of these is marked with its
# author, because both readers -- the request and the window -- ask the payload.
MARKED = ("text", "inject", "thinking_mark", "error")


def channel_result(text):
    """Whether `text` is the `Result` a finished channel was noticed with."""
    if not text.startswith("{"):
        return False
    try:
        value = json.loads(text)
    except ValueError:
        return False
    return isinstance(value, dict) and "id" in value and "output" in value


def said_by_harness(kind, text):
    """Who wrote one row, from what the row itself still says."""
    if wrapped(text):
        return True
    if kind in ("thinking_mark", "error"):
        return True
    return kind == "inject" and channel_result(text)


def read(display):
    """One stored payload, or `None` for a row this version cannot read."""
    try:
        value = json.loads(display)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def heartbeat_sentences(conn, rows):
    """The exact sentences this home's own event log proves a heartbeat wrote.

    A heartbeat that opened a turn landed as a `text` row, so nothing in the row said
    who wrote it. What proves it is the event the same writer logged: `keepalive_notice`
    in that session, at that instant. Rows copied into an archive keep the source row's
    `created_at`, which is why a copy is found by its text -- the sentence the events
    proved is the sentence a copy of it carries.
    """
    if "events" not in tables(conn):
        return set()
    events = {}
    for session_id, created in conn.execute(
        "SELECT session_id, created_at FROM events WHERE kind = 'keepalive_notice'"
    ):
        events.setdefault(session_id, []).append(created)
    proved = set()
    for kind, text, session, created in rows:
        if kind != "text":
            continue
        for at in events.get(session, ()):
            if abs(at - created) < HEARTBEAT_WITHIN_MS:
                proved.add(unwrapped(text))
                break
    return proved


def migrate(conn, done):
    if "messages" not in tables(conn):
        return
    rows = []
    for row_id, kind, display, session, created in conn.execute(
        "SELECT id, kind, display, session_id, created_at FROM messages"
        f" WHERE kind IN ({', '.join('?' for _ in MARKED)})",
        MARKED,
    ).fetchall():
        value = read(display)
        if value is None or "by" in value:
            continue
        text = value.get("text")
        if not isinstance(text, str):
            continue
        rows.append((row_id, kind, text, session, created, value))
    if not rows:
        return
    heartbeats = heartbeat_sentences(conn, [(row[1], row[2], row[3], row[4]) for row in rows])
    if heartbeats:
        done.append(f"learned {len(heartbeats)} heartbeat sentence(s) from the event log")
    # The append-only trigger is this version's own invariant, and it is what refuses the
    # write below. Dropped for the duration and put back from its own text, so a home
    # gets the trigger it had rather than a second copy of a definition spelled here.
    trigger = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = 'context_no_update'"
    ).fetchone()
    if trigger:
        conn.execute("DROP TRIGGER context_no_update")
    try:
        by_harness = 0
        for row_id, kind, text, _, _, value in rows:
            harness = said_by_harness(kind, text) or unwrapped(text) in heartbeats
            value["by"] = BY_HARNESS if harness else BY_OPERATOR
            value["text"] = unwrapped(text)
            conn.execute(
                "UPDATE messages SET display = ? WHERE id = ?",
                (json.dumps(value, ensure_ascii=False, separators=(",", ":")), row_id),
            )
            by_harness += int(harness)
    finally:
        if trigger and trigger[0]:
            conn.execute(trigger[0])
    done.append(
        f"marked {by_harness} harness row(s) and {len(rows) - by_harness} operator row(s)"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--home", required=True)
    parser.add_argument("--db", required=True)
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    done = []
    try:
        migrate(conn, done)
        conn.commit()
    finally:
        conn.close()
    print("10-to-11: " + (", ".join(done) if done else "already version 11"))
    return 0


if __name__ == "__main__":
    sys.exit(main())