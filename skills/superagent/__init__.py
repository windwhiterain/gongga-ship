"""The chief's hand inside the harness: dispatch one level down, and see the roster.

    worker = dispatch(chief="main", item="docs", words="<the user's own words>",
                      acceptance="cargo fmt --check 绿")

# Invariant

A super agent's ledger is the transcript itself: the chief's own session, the
workers' sessions, and the server's event log. This package keeps no store of its
own and writes none: `dispatch` does what `new_session` and `send_message` already
do, and `ls` only reads the roster. The one thing it adds is the shape `superagent`
gives a chief's work: items are a level of the session tree (`<chief>/<item>/<n>`),
and a worker sits one level under the chief, never two.

This package is the chief that is itself a harness session: `dispatch` goes through
`subagent`, whose subscription delivers each worker's turn end into the chief's own
session. A chief outside the harness lives in the community skill of the same name.
"""

import os
import sys

#: The skill root holding the sibling packages this one imports (`model_pool`,
#: `subagent`). A package is imported from the directory it sits in, so the root is
#: put on the path once instead of the caller's shell deciding it.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: One connection per process.
_CONNECTION = None

#: The refusal `new_session` answers when the name is held.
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
    summarise or trim it -- because the worker is the one who must honour it. The
    prose a worker is pointed at is the sub-skill `superagent/worker`: a reference in
    the first message is what puts its body in the worker's head, once.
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
        chief: the chief's session path -- the caller's own `GONGGA_SESSION`.
        item: the work line's own name; it is the level between chief and worker.
        words: the user's own wording, put in the brief as it was given.
        acceptance: what being done means, stated for this task; may be empty.
        cwd: where the worker works, as SPEC's path; empty is the caller's own.
        tier: the model_pool tier the work calls for (flash, pro, sota); empty keeps
            the default model.

    # Invariant

    This is the harness session's door: `chief` must be the calling session, because
    the worker's turn end is delivered by `subagent`'s subscription into that very
    session -- a call that is not from its own chief has nowhere to be told and is
    refused rather than creating a worker nobody hears about.
    """
    chief = _segment(chief, "chief")
    item = _segment(item, "item")
    if not isinstance(words, str) or not words.strip():
        _die("words is the user's own wording and is required")
    if os.environ.get("GONGGA_SESSION") != chief:
        _die(
            f"dispatch is this session's own act: chief is {chief!r}, and this shell's "
            "session is not it; an external chief uses the community superagent skill"
        )
    server = _server()
    base = f"{chief}/{item}"
    number = _number(server, base)
    config = _config(tier, cwd)
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    import subagent
    worker = subagent.new_subagent(config, name=f"{item}/{number}")
    _call(
        server,
        "send_message",
        session=worker,
        message=_brief(worker, chief, item, words, acceptance),
    )
    return worker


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


# Per-function harness-control requirements; omitted functions default to true.
HARNESS_CONTROL = {"ls": False}
