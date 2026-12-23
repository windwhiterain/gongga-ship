"""Read a session and hand off its trajectory.

Handing off is a decision about work only the agent has seen, so the server does
not take it: it measures the context and says so (`Context notice`), and these
functions are how the agent hands off once its materials are in order.

    read(after=None, limit=40, preview=False)   # the messages that are actually sent
    handoff(note, mentor=None, *, continue_)    # archive, verify, cut; continue explicitly

Both read the caller's own session from `GONGGA_SESSION`, which the server exports
to every shell it starts. There is no `session` parameter: a caller that may name
any session is a caller that can empty someone else's trajectory, and no check on
the name is as strong as not having the parameter.

`handoff` empties the current session after copying the whole trajectory into a
mentor session, verifying the copy, injecting the mentor's answer-only role, and
cutting every row of the original (context only has append/cut). Nothing is kept,
not even the call this handover runs: its answer is cut with it, so the note is the
whole of the continuation's new context. `continue_` is required: true starts that
continuation's turn; false leaves the note as context without opening a turn. A
mentor is already an archive and cannot hand off again.

The note is a message: it goes to the session with `send_message`, exactly as an
operator's would, so the server reads it as a first user message -- its references
become index roots, and nothing has to teach the server what a note is.

Reading returns what a conversation is made of -- the model's own messages and
anything injected into the session. Tool calls, tool results and reasoning are
left out: they are most of the rows and least of the meaning.

Every top-level name that is not one of the two above carries a leading `_`, because
the package runner publishes every callable that does not (see
`skills/file/gongga_skill.py::functions`).
"""

import json as _json
import os as _os
import sqlite3 as _sqlite3
import subprocess as _subprocess
import sys as _sys
import time as _time
import typing as _typing

from gongga_skill import python_command as _python_command

#: The continuation's opening instructions are the note a caller reads first.
RESULT_UNESCAPE = {"handoff": "/output/you"}

DEFAULT_LIMIT = 40
PREVIEW_CHARS = 120
# The first five indexes of a session are the head: instructions, the tool set,
# agents.md, the index and the card. Ordinary rows start after them, and an
# archive's copied trajectory is ordinary rows.
HEAD_SLOTS = 5
# The server writes are short but frequent; give a racing write time to clear
# instead of failing the one operation that must not fail halfway.
BUSY_TIMEOUT_MS = 5000
# The command layer, exported by the server to every shell it starts.
COMMAND_VARIABLE = "GONGGA_CLI"


def _die(message):
    """A refusal, in the shape a caller can catch and a package runner can print."""
    raise RuntimeError(message)


def _caller():
    """The session whose shell this is, or a refusal that names the missing export."""
    name = (_os.environ.get("GONGGA_SESSION") or "").strip()
    if not name:
        _die(
            "GONGGA_SESSION is not set: only a shell the server started knows which "
            'session it belongs to (check with: echo "$GONGGA_SESSION")'
        )
    return name


def _connect():
    """The home's database, read-write, with the row factory `session` and `read` use.

    # Invariant

    The server exports its home into the shell; a session running elsewhere is
    already a mistake worth naming rather than guessing at.
    """
    home = _os.environ.get("GONGGA_HOME")
    if not home:
        _die(
            "GONGGA_HOME is not set. This edits the running server's database, so it "
            "only works from a shell that server started; check with: "
            'echo "$GONGGA_HOME" (and $GONGGA_SERVER for the URL)'
        )
    path = _os.path.join(home, "gongga.db")
    if not _os.path.exists(path):
        _die(f"no database at {path}")
    conn = _sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = _sqlite3.Row
    conn.execute(f"pragma busy_timeout = {BUSY_TIMEOUT_MS}")
    return conn


def _session_id(conn, name):
    row = conn.execute("select id from sessions where name = ?", (name,)).fetchone()
    if row is None:
        known = [r["name"] for r in conn.execute("select name from sessions")]
        _die(f"no session named {name!r}; this home has: {', '.join(known) or 'none'}")
    return row["id"]


def _body(row):
    """The text of a stored message row, as `get_trajectory` renders it."""
    try:
        value = _json.loads(row["display"])
    except ValueError:
        return ""
    return value.get("text") or ""


def read(
    after: _typing.Optional[int] = None,
    limit: _typing.Optional[int] = DEFAULT_LIMIT,
    preview: bool = False,
):
    """The messages this session actually sends, newest `limit` of them, as JSON text.

    Args:
        after: a row index; only rows past it are read, and nothing is the start.
        limit: how many newest messages; 0 or None is every row.
        preview: flatten each message to one line, which is what choosing a cut wants.

    `after` is a row index: only rows past it are read, and nothing is the
    beginning of the trajectory. `limit` of 0 or None is every row. `preview`
    flattens each message to one line, which is what choosing a cut wants.
    """
    session = _caller()
    conn = _connect()
    sid = _session_id(conn, session)
    after = 0 if after is None else after
    limit = DEFAULT_LIMIT if limit is None else limit

    rows = conn.execute(
        """select [index], kind, display from messages
            where session_id = ? and kind = 'text' and [index] > ?
            order by [index]""",
        (sid, after),
    ).fetchall()
    # Only the tail: the newest messages are where a cut gets chosen.
    rows = rows[-limit:] if limit else rows

    messages = []
    for row in rows:
        text = _body(row)
        role = "user"
        try:
            role = _json.loads(row["display"]).get("role") or "user"
        except ValueError:
            pass
        shown = text
        if preview:
            flat = text.replace("\n", " ").replace("\r", " ")
            shown = flat[:PREVIEW_CHARS]
            if len(flat) > PREVIEW_CHARS:
                shown += f"... ({len(text)} chars)"
        messages.append(
            {"index": row["index"], "role": role, "chars": len(text), "text": shown}
        )

    live = conn.execute(
        "select count(*) from messages where session_id = ? and kind = 'text' and [index] > ?",
        (sid, after),
    ).fetchone()[0]
    last = conn.execute(
        "select coalesce(max([index]), 0) from messages where session_id = ?", (sid,)
    ).fetchone()[0]
    conn.close()

    return _json.dumps(
        {
            "session": session,
            "last_index": last,
            "live_messages": live,
            "shown_messages": len(messages),
            "messages": messages,
        },
        ensure_ascii=False,
        indent=2,
    )


def _command_layer():
    """This server's own command, as the shell it started was given it."""
    return _os.environ.get(COMMAND_VARIABLE)


#: The layer's own program, beside the contract a skill process is started as.
LAYER = "gongga_cli.py"


def _posix_script(path):
    """Whether `path` is a `#!` script: a shell starts one, `CreateProcess` cannot.

    # Invariant

    Read off the file, never off its name: a home's `bin/gongga-cli` carries no
    extension on any platform, and what makes it a POSIX program is its first two
    bytes.
    """
    try:
        with open(path, "rb") as program:
            return program.read(2) == b"#!"
    except OSError:
        return False


def _layer_beside_contract():
    """The command layer of the install this process is running as, or `""`.

    # Invariant

    Not a second guess at where the layer lives: the content install puts
    `gongga_cli.py` beside the contract (`gongga_skill.py`) a skill is started
    with, and `python` is what runs both (see `crates/skill/src/package.rs`).
    This process was started as that contract, so `sys.argv[0]` names the
    directory holding the layer the home's shim also starts.
    """
    running = _os.path.abspath(_sys.argv[0]) if _sys.argv and _sys.argv[0] else ""
    return _os.path.join(_os.path.dirname(running), LAYER) if running else ""


def _command_words(cli, command):
    """The argv that runs `command` through the command layer `cli` names.

    # Invariant

    The command is one argument and never a command line. Every program that
    could read one as text -- `cmd /C`, an msys `bash` -- takes `%`, `&`, `|`,
    `^` or a backslash as its own syntax, and a note is prose carrying all of
    them; `CreateProcess` passes an argument's bytes through unchanged, so the
    JSON is safe in exactly one place, as an argument.
    """
    if _os.name != "nt" or not _posix_script(cli):
        return [cli, command]
    # Windows, and `cli` is a `#!` script: POSIX starts it and `CreateProcess`
    # answers `WinError 193`, so the layer runs through uv on the program beside
    # the contract. A home holding one without the other is an install that did
    # not land whole, and the shim is still named, so the refusal says which file
    # would not start.
    layer = _layer_beside_contract()
    if layer and _os.path.isfile(layer):
        return _python_command(layer, command)
    return [cli, command]


def _command_result(stdout):
    """The terminal outcome of the one command the command layer ran, as its events report it.

    # Invariant

    A line is an envelope, not the event: the layer prints what the wire said, and
    an event reaches a client inside one -- `{"t": "event", "v": {"index": n,
    "event": {...}}}`, or `"row"` for one only this connection is handed. Both
    shapes are read, so a reader that meets either the layer's own lines or a bare
    outcome still answers with the outcome.
    """
    for line in stdout.splitlines():
        try:
            envelope = _json.loads(line)
        except ValueError:
            continue
        if not isinstance(envelope, dict):
            continue
        if envelope.get("t") == "cmd_result":
            return envelope
        if envelope.get("t") not in ("event", "row"):
            continue
        carried = envelope.get("v")
        event = carried.get("event") if isinstance(carried, dict) else None
        if isinstance(event, dict) and event.get("t") == "cmd_result":
            return event
    return None


def _send_note(session, note, continue_turn):
    """Puts the handoff note in the session as an ordinary message.

    # Invariant

    A failure here never loses the note: it is printed, which is what the call's
    result carries into the continuation's own trajectory -- the session is already
    empty, so that result is the only copy left.

    Answers what the command said it did, because whether a message is delivered now
    or at the next step boundary is the server's answer, not this function's.

    The command layer is spawned rather than imported: it is how a session talks to
    its server from a shell, and this is one command. On Windows what `GONGGA_CLI`
    names is a `#!` script that only a shell can start, and no shell reads the note
    back unchanged, so there the layer is started as the program it is -- see
    `_command_words`.
    """
    cli = _command_layer()
    detail = None
    if not cli:
        detail = (
            f"{COMMAND_VARIABLE} is not set: only a shell the server started has it "
            f'(check with: echo "${COMMAND_VARIABLE}")'
        )
    else:
        words = _command_words(
            cli,
            _json.dumps({
                "name": "send_message",
                "args": {
                    "session": session,
                    "message": note,
                    "continue": continue_turn,
                },
            }),
        )
        try:
            sent = _subprocess.run(words, capture_output=True, text=True)
        except OSError as error:
            sent = None
            # Which program would not start is the whole of the diagnosis a
            # launcher failure leaves behind.
            detail = f"{error} (started {words[0]!r})"
        if sent is not None:
            outcome = _command_result(sent.stdout)
            if sent.returncode == 0 and outcome is not None and outcome.get("ok"):
                return outcome.get("message") or ""
            detail = (
                (outcome or {}).get("message")
                or (sent.stderr or "").strip()
                or f"the command exited {sent.returncode}"
            )
    _die(
        f"the trajectory was copied to a mentor and emptied, but the note could not be "
        f"sent to {session!r} ({detail}). It is repeated here because this result is now "
        f"the only place it exists; continue from it, and from now on carry it as your "
        f"own message:\n\n{note}"
    )


def _continuation_message(session, mentor, continue_turn):
    """What the continuation reads before its own note, in the same message."""
    if not continue_turn:
        return (
            f"You archived `{session}` into `{mentor}` and wrote the handoff note into this "
            "session's context without opening a turn. The agent loop ends here; the turn "
            "keeps that context. Send a message when you want the continuation to run."
        )
    return (
        f"You are continuing `{session}` with a fresh context, and `{mentor}` holds the complete trajectory. "
        "This session is empty: everything below this paragraph is the handoff note the session "
        "you continue wrote for you, and it carries the current objective, state, failed attempts, "
        "and next action. Everything before it remains readable in the mentor.\n"
        f"  read it:  gongga-cli '{_json.dumps({'name': 'get_trajectory', 'args': {'session': mentor, 'range': '1:'}})}'\n"
        f"  ask it:   gongga-cli '{_json.dumps({'name': 'ask', 'skill': 'gongga', 'args': {'target': mentor, 'question': '<your question>'}})}'\n"
        "Ask before you redo. The mentor holds the earlier attempts, the failures and why they "
        "failed, so one question costs one turn where a repeated search costs the whole search "
        "again. The call does not wait: it delivers the question, arms a ping on the mentor's turn "
        "end, and prints the trajectory range the answer starts at; the mentor also sends its "
        "answer to this session, so keep working and read it when it lands.\n"
        "Nothing about the task changed and no clean state is required: continue the current work "
        "from the note's next action.\n"
        "The note separates what was observed from what was concluded: a claim marked as settled "
        "carries the command and the output that settle it. Anything it lists as `未结案` is yours "
        "to finish -- it is not a fact, and asking the mentor is cheaper than trusting it."
    )


def _mentor_message(continuation):
    """The mentor's duty while the continuation carries on the current work."""
    return (
        f"You are now the mentor of `{continuation}`: its complete trajectory was copied "
        "into this session row for row, and it is continuing the current work there. "
        "Only answer its questions. Do not start work, change files, or hand off: a mentor "
        "cannot hand off again. Read its questions with "
        f"`gongga-cli '{_json.dumps({'name': 'get_trajectory', 'args': {'session': continuation, 'range': '1:'}})}'`, "
        f"reply with `gongga-cli '{_json.dumps({'name': 'send_message', 'args': {'message': '<your answer>', 'session': continuation}})}'`. "
        "Put the whole answer in your own turn as well: that turn is what the continuation's "
        "`ask` reads, and a message alone leaves that reader with your receipt."
    )


def _established(conn, name):
    """Whether `name` is a session that already holds rows.

    A mentor an earlier handover used is an archive, not a scratch pad: handing
    off into it again would put two archives in one trajectory, and the continuation
    reads that trajectory from its first row.
    """
    row = conn.execute("select id from sessions where name = ?", (name,)).fetchone()
    if row is None:
        return False
    count = conn.execute(
        "select count(*) from messages where session_id = ?", (row["id"],)
    ).fetchone()[0]
    return count > 0


def _free_name(conn, wanted):
    """`wanted` itself when it holds no rows, else `wanted/2`, `wanted/3`, ...

    A segment is added rather than a suffix, because a name is a path: the archive
    of the second handover belongs under the first one's name, where the tree in
    the session list already shows it.
    """
    if not _established(conn, wanted):
        return wanted
    n = 2
    while _established(conn, f"{wanted}/{n}"):
        n += 1
    return f"{wanted}/{n}"


def _ensure_mentor(conn, name, source):
    """The mentor's id, creating the session with the continuation's model and directory.

    A mentor is an ordinary session: the agent reads it and talks to it with the
    same commands every client has, which is the whole reason it is a session and
    not a file. `name` is already the free one -- see `_free_name`.
    """
    row = conn.execute("select id from sessions where name = ?", (name,)).fetchone()
    if row is not None:
        return row["id"], False
    now = int(_time.time() * 1000)
    # `model_name` is the bare name and is NOT NULL; `model` is the pair. A row
    # written without the first failed the constraint outright.
    bare = str(source["model"]).split("/")[-1]
    # `mentor_of` is the session this row archives: it is how the server knows an
    # archive keeps the trajectory and is never asked to hand it off.
    conn.execute(
        """insert into sessions (session_key, name, status, model_name, model, cwd,
                                 created_at, updated_at, mentor_of)
            values ('gongga-' || lower(hex(randomblob(16))), ?, 'idle', ?, ?, ?, ?, ?, ?)""",
        (name, bare, source["model"], source["cwd"], now, now, source["id"]),
    )
    return (
        conn.execute("select id from sessions where name = ?", (name,)).fetchone()["id"],
        True,
    )


def handoff(note: str, mentor: _typing.Optional[str] = None, *, continue_: bool):
    """Archive this session's trajectory in `mentor`, verify it, empty this one.

    Args:
        note: what the continuation should know; `@file(...)` references stay.
        mentor: the child the archive goes to; omitted, `<session>/mentor`.
        continue_: required; true only when work remains and the continuation should
            run now, false when the task is complete, paused, or only being archived.

    `mentor` is where the archive goes, and it is always a child of this session:
    `<session>/mentor` when omitted, and a name under this session's own path when
    given. A child that already holds a trajectory is not reused -- `2`, `3`, ... is
    added under it -- so one archive never becomes two.

    Answers what the handover did as JSON text, including `you`: the instructions the
    continuation reads as this call's result. `continue_` must be explicit: true only
    when work remains and the continuation should run now; false when the task is
    complete, paused, or only being archived.
    """
    if not isinstance(continue_, bool):
        _die("continue must be a boolean: true starts the continuation's turn")
    continue_turn = continue_
    session = _caller()
    # A segment, not a prefix: the archive hangs under the session it came from,
    # where the session list already draws it as a child.
    mentor = mentor if mentor else f"{session}/mentor"
    # An archive is written where the caller can see it and nowhere else. The
    # rule is structural -- under this session's path -- so it needs no list of
    # reserved names: `@monitor` handing off gets `@monitor/mentor`, which
    # is its own child, and nobody can make it write outside its own subtree.
    under = f"{session}/"
    if not mentor.startswith(under) or mentor == under:
        _die(
            f"mentor {mentor!r} is not under {session!r}: an archive is a child of the "
            f"session that made it, e.g. {session}/mentor. Writing one anywhere else "
            "would put this trajectory in a session nobody asked for."
        )
    if not note.strip():
        _die(
            "refusing to hand off with an empty note: the mentor holds the archive, "
            "but this note is what the continuation actually sends"
        )

    conn = _connect()
    # The mentor a handover makes room for: the asked-for name when nothing holds it,
    # otherwise the next one under it. Never the session being emptied -- `mentor`
    # is held under this session's own path, which cannot be the session itself --
    # and never an archive an earlier handover left behind.
    mentor = _free_name(conn, mentor)
    sid = _session_id(conn, session)
    source = conn.execute(
        "select id, model, cwd, context_tokens, context_limit, mentor_of from sessions where id = ?",
        (sid,),
    ).fetchone()
    if source["mentor_of"] is not None:
        conn.close()
        _die(
            f"{session} is a mentor session; a mentor cannot hand off. Its trajectory is "
            "already the archive a continuation reads."
        )
    rows = conn.execute(
        """select [index], kind, content, display, call_id, created_at
            from messages where session_id = ? order by [index]""",
        (sid,),
    ).fetchall()
    if not rows:
        conn.close()
        _die(f"{session} has no trajectory to hand off; nothing was written")

    # The server runs a call the moment it streams, so the last row is this call and its
    # answer does not exist yet. The archive gets the call and, after the copied rows, the
    # answer that closes it -- an archive whose last call has no answer is one nobody can
    # ask. The learner keeps nothing: the server refuses the answer to a call its
    # trajectory no longer holds, which is what leaves the note as its whole context.
    in_flight = rows[-1] if rows[-1]["kind"] == "tool_call" else None
    call_in_flight = (
        _json.loads(in_flight["content"])["call_id"] if in_flight is not None else None
    )
    through = rows[-1]["index"]
    marker = (
        f"[handoff] `{session}` handed off through index {through} ({len(rows)} rows). "
        "The continuation may read this mentor with get_trajectory and ask it with "
        "send_message."
    )

    with conn:
        mid, created = _ensure_mentor(conn, mentor, source)
        # Slots 1 through 5 are the head the server stamps on a session's first
        # request. An archive is a session too, so its trajectory starts past them,
        # the way the server's own append reserves them.
        base = max(
            conn.execute(
                "select coalesce(max([index]), 0) from messages where session_id = ?", (mid,)
            ).fetchone()[0],
            HEAD_SLOTS,
        )
        now = int(_time.time() * 1000)
        conn.execute(
            """insert into messages (session_id, [index], kind, content, display, call_id, created_at)
                values (?, ?, 'text', ?, ?, NULL, ?)""",
            (
                mid,
                base + 1,
                _json.dumps({"role": "user", "content": marker}),
                _json.dumps({"role": "user", "text": marker}),
                now,
            ),
        )
        for offset, row in enumerate(rows):
            conn.execute(
                """insert into messages (session_id, [index], kind, content, display, call_id, created_at)
                    values (?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid,
                    base + 2 + offset,
                    row["kind"],
                    row["content"],
                    row["display"],
                    row["call_id"],
                    row["created_at"],
                ),
            )

        # The archive is checked before the original is touched: a handoff that
        # deleted first would turn a half-written copy into lost work.
        copied = conn.execute(
            """select kind, content, display, call_id from messages
                where session_id = ? and [index] > ? order by [index]""",
            (mid, base + 1),
        ).fetchall()
        if len(copied) != len(rows):
            _die(f"the copy has {len(copied)} row(s) and the original has {len(rows)}")
        for got, original in zip(copied, rows):
            if (got["kind"], got["content"], got["display"], got["call_id"]) != (
                original["kind"],
                original["content"],
                original["display"],
                original["call_id"],
            ):
                _die(
                    f"the copy differs at index {original['index']}; nothing was deleted "
                    f"(mentor {mentor} holds {len(copied)} copied row(s))"
                )

        # The copied call is a question with no answer, in a session that will now
        # be read back as a trajectory. Give it its result before the role notice.
        if in_flight is not None:
            call_id = _json.loads(in_flight["display"])["call_id"]
            output = _mentor_message(session)
            conn.execute(
                """insert into messages (session_id, [index], kind, content, display, call_id, created_at)
                    values (?, ?, 'tool_result', ?, ?, ?, ?)""",
                (
                    mid,
                    base + 2 + len(rows),
                    _json.dumps(
                        {
                            "type": "function_call_output",
                            "call_id": call_id,
                            "output": output,
                        }
                    ),
                    _json.dumps({"call_id": call_id, "attachments": [], "output": output}),
                    call_id,
                    now,
                ),
            )

        # The archive is a session too, and this is its first instruction as a
        # mentor. It is an injection rather than a turn: the mentor waits for a
        # question, and the next request sends this row with the archived transcript.
        notice = _mentor_message(session)
        conn.execute(
            """insert into messages (session_id, [index], kind, content, display, call_id, created_at)
                values (?, ?, 'inject', ?, ?, NULL, ?)""",
            (
                mid,
                base + 2 + len(rows) + (1 if in_flight is not None else 0),
                _json.dumps({"role": "user", "content": notice}),
                _json.dumps({"role": "user", "text": notice}),
                now,
            ),
        )

        # Context only has append/cut, and a cut may only take the tail: the
        # `context_cut_tail_only` trigger aborts deleting any row below the
        # session's newest. So the trajectory is cut one row at a time, newest first,
        # and every row goes -- the call this handover runs included. Its answer is
        # the one the server refuses to append, which is what leaves the note as the
        # only row the continuation reads.
        for row in reversed(rows):
            conn.execute(
                "delete from messages where session_id = ? and [index] = ?",
                (sid, row["index"]),
            )
        # context_tokens counted a trajectory that no longer exists: leaving it
        # would have the server measure this session as still full and remind on
        # every single step.
        conn.execute(
            "update sessions set context_tokens = 0, updated_at = ? where id = ?",
            (now, sid),
        )
        # What this handover did, in the table the server keeps its own events in,
        # so "how many times did this session compact" is a count of rows rather
        # than an inference from two columns and a mentor's name. Same
        # transaction as the action, so a failed handover cannot leave a row
        # claiming it happened; read by nothing that decides what is sent, so a
        # wrong row is a wrong report, not a wrong turn.
        try:
            conn.execute(
                """create table if not exists events (
                    id         INTEGER PRIMARY KEY,
                    session_id INTEGER,
                    [index]        INTEGER NOT NULL,
                    kind       TEXT NOT NULL,
                    payload    TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )"""
            )
            conn.execute(
                """insert into events (session_id, [index], kind, payload, created_at)
                    values (?, (select coalesce(max([index]), 0) + 1 from events), 'handover', ?, ?)""",
                (
                    sid,
                    _json.dumps(
                        {
                            "mechanism": "handoff",
                            "mentor": mentor,
                            "mentor_created": created,
                            "rows": len(rows),
                            "through_index": through,
                            "call_in_flight": call_in_flight,
                            "note_chars": len(note),
                            "context_tokens": source["context_tokens"],
                            "context_limit": source["context_limit"],
                        }
                    ),
                    now,
                ),
            )
        except _sqlite3.Error as error:
            # The handover is the work; the row is the record of it. A home too
            # old to have the table, or a write that fails, must not undo the
            # copy -- and it must not be silent either.
            print(
                f"warning: handoff succeeded but was not recorded ({error})",
                file=_sys.stderr,
            )

    conn.close()

    # The session is empty now, so this is the first user message it will carry. Sent
    # from here rather than written into the database: `send_message` expands the
    # note's references and is what the server knows as a first prompt, and a session
    # emptied under a running turn takes it as one -- written now, not queued behind
    # what the cut trajectory left waiting. The opening instructions travel inside it,
    # because the call they used to answer went with the trajectory.
    opening = _continuation_message(session, mentor, continue_turn)
    delivery = _send_note(session, f"{opening}\n\n{note}", continue_turn)

    return _json.dumps(
        {
            "session": session,
            "mentor": mentor,
            "mentor_created": created,
            "rows_copied": len(rows),
            "through_index": through,
            "call_in_flight": call_in_flight,
            "mentor_rows": len(copied) + 2 + (1 if in_flight is not None else 0),
            "deleted": len(rows),
            "note_chars": len(note),
            "note_delivery": delivery,
            "you": opening,
        },
        ensure_ascii=False,
        indent=2,
    )


# Per-function harness-control requirements; omitted functions default to true.
HARNESS_CONTROL = {'read': False}
