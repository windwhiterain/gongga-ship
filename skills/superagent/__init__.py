"""The chief's hand: dispatch one level down, and wait for what comes back.

    worker = dispatch(chief="main", item="docs", words="<the user's own words>",
                      acceptance="mbx fmt --check 绿")
    wait(chief="main", since=None, time=600000)     # the external chief's door

# Invariant

A super agent's ledger is the transcript itself: the chief's own session (or the
external harness's own conversation), the workers' sessions, and the server's event
log. This package keeps no store of its own and writes none: `dispatch` does what
`new_session` and `send_message` already do, and `wait` and `inbox` only read the
event log. The one thing it adds is the shape `superagent` gives a chief's work:
items are a level of the session tree (`<chief>/<item>/<n>`), and a worker sits one
level under the chief, never two.

The chief's two doors are one protocol and one event source. A chief that is a
harness session is told of a worker's turn end by `subagent`'s subscription: the
notice lands in its own session as a message. A chief outside the harness -- another
harness driving `gongga-cli` -- has no session to be told in, so it pulls the same
`turn_end` records from the event log with `wait` or `inbox`. Neither reads a
second stream.
"""

import os
import sys
import time as _clock

#: The skill root holding the sibling packages this one imports (`model_pool`,
#: `subagent`). A package is imported from the directory it sits in, so the root is
#: put on the path once instead of the caller's shell deciding it.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: One connection per process: the skill runner starts a process per call, and the
#: event log poll of `wait` keeps the first one for its whole life.
_CONNECTION = None

#: One poll step of `wait`, in seconds. It is how often the loop looks again, not a
#: limit on what arrives: a row written in between is read on the next look.
POLL = 1.0

#: The refusal `new_session` answers when the name is held. It is the one signal that
#: separates "that number is taken" from a real failure, so it is spelled once here.
TAKEN = "refuses to join it"


def _die(message):
    """A refusal: the sentence the caller reads instead of a half-done action."""
    raise RuntimeError(message)


def _server():
    global _CONNECTION
    if _CONNECTION is None:
        for directory in (
            None,
            os.environ.get("GONGGA_SKILL_LIB"),
            os.path.join(os.environ.get("GONGGA_HOME") or "", "ship", "skills", "gongga"),
        ):
            try:
                if directory and directory not in sys.path:
                    sys.path.insert(0, directory)
                import gongga
                break
            except ImportError:
                continue
        else:
            _die(
                "no gongga client to import: this needs GONGGA_HOME (a shell the "
                "server started has it) or GONGGA_SKILL_LIB"
            )
        _CONNECTION = gongga.connect()
    return _CONNECTION


def _call(server, name, **args):
    """One command, raising the server's own sentence when it refuses."""
    reply = server.call(name, **args)
    if not reply.ok:
        _die(str(reply))
    return reply.result


def _segment(value, label):
    """One name inside a session path: no `/`, not empty."""
    text = (value or "").strip().strip("/")
    if not text or "/" in text:
        _die(f"{label} is one path segment, not {value!r}")
    return text


def _number(server, base):
    """The first free number under `<base>/`, one past the numbers already there."""
    listed = server.call("ls_session", path=base + "/")
    rows = listed.result if listed.ok and isinstance(listed.result, list) else []
    taken = []
    for row in rows:
        tail = str(row.get("name", ""))[len(base) + 1:]
        if tail.isdigit():
            taken.append(int(tail))
    return max(taken) + 1 if taken else 1


def _config(tier, cwd):
    """The worker's `SessionConfig`: the drawn model and where it works.

    # Invariant

    A field `model_pool` answers as `None` is left out rather than sent: a stated
    `null` is a value the server validates (`ctx_limit` wants a percentage), while a
    key left out is the model's default. The dict is the whole statement.
    """
    config = {}
    if tier:
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        try:
            import model_pool
        except ImportError as missing:
            _die(f"no model_pool package beside this skill: {missing}")
        try:
            picked = model_pool.pick_config(tier)
        except SystemExit as refusal:
            _die(str(refusal) or f"model_pool has no model in tier {tier!r}")
        config["model_config"] = {
            key: value for key, value in dict(picked).items() if value is not None
        }
    if cwd:
        config["workspace"] = {"cwd": cwd}
    return config


def _brief(worker, chief, item, words, acceptance):
    """The worker's first message: the user's own words, whole, and how to work.

    # Invariant

    The user's wording is put in as it was given -- `dispatch` does not paraphrase,
    summarise or trim it -- because the worker is the one who must honour it, and a
    brief that rewrote it would spend the wrong constraint. The prose a worker is
    pointed at is the sub-skill `superagent/worker`: a reference in the first message
    is what puts its body in the worker's head, once.
    """
    parts = [
        f"你是 worker 会话 {worker}，属于事项 {chief}/{item}。做法见 @skill(superagent/worker)。",
        "用户原话（逐字）：\n" + words,
    ]
    if acceptance and acceptance.strip():
        parts.append("验收：\n" + acceptance)
    parts.append(
        "结束时在自己的回答里说清楚：改了哪些文件、跑了什么、输出是什么、还剩什么没做。"
    )
    return "\n\n".join(parts)


def dispatch(chief, item, words, acceptance="", cwd="", tier="worker"):
    """Start one worker under the chief for one item, send it the brief, answer its name.

    Args:
        chief: the chief's session path -- a name it owns, with no `/`.
        item: the work line's own name; it is the level between chief and worker.
        words: the user's own wording, put in the brief as it was given.
        acceptance: what being done means, stated for this task; may be empty.
        cwd: where the worker works, as SPEC's path; empty is the caller's own.
        tier: the model_pool tier the work calls for (flash, pro, sota); empty keeps
            the default model.

    A chief that is a harness session (`GONGGA_SESSION` names it) gets the worker's
    turn end as a message through `subagent`'s subscription; any other chief arms no
    watch and reads the event log with `wait` instead. The worker is created, the
    brief sent, and the name answered -- in that order, so a failure leaves either
    nothing or a named session whose brief it can resend.
    """
    chief = _segment(chief, "chief")
    item = _segment(item, "item")
    if not isinstance(words, str) or not words.strip():
        _die("words is the user's own wording and is required")
    server = _server()
    base = f"{chief}/{item}"
    number = _number(server, base)
    config = _config(tier, cwd)
    if os.environ.get("GONGGA_SESSION") == chief:
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        import subagent
        worker = subagent.new_subagent(config, name=f"{item}/{number}")
    else:
        worker = f"{base}/{number}"
        for attempt in range(64):
            accepted = server.call("new_session", id=worker, config=config)
            if accepted.ok:
                break
            if TAKEN not in str(accepted):
                _die(str(accepted))
            number += 1
            worker = f"{base}/{number}"
        else:
            _die(f"no free number under {base}/")
    _call(
        server,
        "send_message",
        session=worker,
        message=_brief(worker, chief, item, words, acceptance),
    )
    return worker


def inbox(chief, since=None):
    """Read the worker notices the chief has not read yet, and answer the new cursor.

    Args:
        chief: the chief's name; only sessions under it are reported.
        since: the cursor the previous answer gave; omitted starts at the newest event.

    The rows are the event log's own `turn_end` records, each as `{id, session,
    outcome, answer}`. The cursor is the last row's log id, and passing it back is
    how the chief sees only what it has not seen. It answers at once.
    """
    chief = _segment(chief, "chief")
    server = _server()
    cursor = _cursor(since)
    rows, cursor = _drain(server, cursor, chief + "/")
    return {"since": cursor, "events": rows}


def wait(chief, since=None, time=None):
    """Wait for the next worker turn end under the chief, then answer what arrived.

    Args:
        chief: the chief's name; only sessions under it are reported.
        since: the cursor the previous answer gave; omitted starts at the newest event.
        time: how long to wait, in milliseconds; omitted waits until one arrives.

    # Invariant

    This is the external chief's door: a harness session is told of a turn end by
    its subscription and waits with the `wait` tool, so calling this from a session
    is refused rather than blocking a step the server is running. It polls the event
    log (`POLL`) and never the sessions themselves: a row written between two looks
    is read on the next one, and a wait that ends with nothing returns an empty list
    and the cursor unchanged.
    """
    chief = _segment(chief, "chief")
    if os.environ.get("GONGGA_SESSION"):
        _die(
            "wait is the external chief's door: a session is told of a turn end by "
            "its subscription and waits with the wait tool"
        )
    server = _server()
    cursor = _cursor(since)
    deadline = None if time is None else _clock.time() + max(0.0, time / 1000.0)
    while True:
        rows, cursor = _drain(server, cursor, chief + "/")
        if rows:
            return {"since": cursor, "events": rows}
        if deadline is not None and _clock.time() >= deadline:
            return {"since": cursor, "events": []}
        _clock.sleep(POLL)


def ls(chief, item=""):
    """List the sessions under a chief, one row each, as `ls_session` states them.

    Args:
        chief: the chief's name.
        item: one item to list under it; omitted lists every item.

    It is the chief's roster: which workers exist, whether each is busy or idle, and
    which model and directory it runs with.
    """
    chief = _segment(chief, "chief")
    path = chief + "/"
    if item:
        path = path + _segment(item, "item") + "/"
    server = _server()
    rows = _call(server, "ls_session", path=path)
    return [row for row in rows if row.get("name") != chief]


def _now():
    """The id of the newest event: where a cursor starts when none is given.

    # Invariant

    Read from the home's own `gongga.db` with a read-only connection -- the one
    query the event log publishes no command for ("what is the last id"). A home
    this process cannot reach (a server named over the wire) has no local log, so a
    cursor there starts at `0` and the caller passes back what the first call gives.
    """
    import sqlite3

    home = os.environ.get("GONGGA_HOME") or os.path.expanduser("~/.gongga")
    path = os.path.join(home, "gongga.db")
    if not os.path.isfile(path):
        return 0
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = db.execute("select coalesce(max(id), 0) from events").fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return 0
    return int(row[0]) if row else 0


def _cursor(since):
    """The event-log id to read after: as given, or the newest one now."""
    if since is None or since == "":
        return _now()
    if isinstance(since, int) and not isinstance(since, bool) and since >= 0:
        return since
    _die(f"since is an event-log id, not {since!r}")


def _drain(server, cursor, prefix):
    """Every `turn_end` row under `prefix` after `cursor`, and the cursor after them."""
    rows = []
    while True:
        page = server.call("events", since=cursor, kind="turn_end")
        if not page.ok:
            _die(str(page))
        batch = page.result or []
        for row in batch:
            event = row.get("event") or {}
            session = event.get("session") or ""
            if not session.startswith(prefix):
                continue
            payload = event.get("payload") or {}
            rows.append(
                {
                    "id": event.get("id"),
                    "session": session,
                    "outcome": payload.get("outcome"),
                    "answer": payload.get("answer"),
                }
            )
            cursor = max(cursor, int(event.get("id") or cursor))
        if len(batch) < 200:
            return rows, cursor


# Per-function harness-control requirements; omitted functions default to true.
HARNESS_CONTROL = {"inbox": False, "ls": False, "wait": False}
