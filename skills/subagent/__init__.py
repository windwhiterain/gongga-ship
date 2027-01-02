"""Start a subagent: a session under the caller's own name, whose turns the caller hears about.

    config = self_config()                          # SPEC's SessionConfig, as the caller's row says
    config["model_config"] = pick_config("flash")    # what the child should change, on that object
    name = new_subagent(config, name="impl")         # -> <parent>/impl

# Invariant

A child differs from its caller only where the caller said so. `self_config` reads
the caller's own row and answers it as SPEC's nested `SessionConfig`, so naming a
different model, thinking level, context budget, cache tier, machine or directory
is a key set on one dict -- not a flag list this skill would have to keep in step
with the server's. The dict is the whole statement: what it does not name, the
child takes from the configured defaults.

SPEC's `## Skill: subagent` names four steps, and `new_subagent` does the first two,
because the second is worthless when it is a step somebody has to remember:

1. **A new session under the caller session's name.** `new_session` refuses a name
   that already exists (SPEC: it is `set_session` that must create), so choosing and
   claiming are one step: a probe followed by a create leaves a window in which
   another caller takes the name, and the loser silently joins the winner's
   trajectory.
2. **A subscription to that session's turn end.** Armed before this call answers, with
   the command that carries the news back. SPEC's `subscribe` puts a field of the
   matched event into a string argument, so the parent's own `send_message` says what
   the child said -- `{event.answer}` is the turn's answer, whole. No process of its
   own: the news is a row the server writes, so a restart still delivers it. A parent
   left to arm this itself would poll instead, which is the habit `subscribe` exists
   to replace.

The name is a path, `<parent>/<name>`, with `/2`, `/3`, ... added when it is taken:
two callers asking for `main/impl` get `main/impl` and `main/impl/2`, and neither
gets the other's context. `name` is itself one segment or a path of several
(`item/3`), so a caller that tiers its work places each tier in the session tree.
The parent is `GONGGA_SESSION`, which the server exports to every shell it starts.
There is no `parent` argument: a session that could name its parent could plant work
in somebody else's subtree.

The name is the answer, one string, so `name = new_subagent(config)` is the whole
interface -- the command line prints it, a caller keeps it. What a human wants to
know -- which name was skipped, which subscription was armed -- goes to stderr.

When the user has fixed the config, it is stated in that session's own `SessionConfig`:
the field `subagent_config`, which the server knows only because this package's
`schema.json` declares it (an operator sets it with `set_session --config`).
`new_configured_subagent` then starts a child from it with no config argument. That is
the whole point: the parent session works from a config instead of choosing one per
child. An optional `roles` table names the children whose config the user has already
decided: each entry overrides the config at the top-level keys it states, and
`new_configured_subagent(name, role=...)` picks one. A missing `roles` table uses
`config` instead. Without either one, no role copies the caller's config; `advisor`
draws from `sota`, and `worker` / `explorer` from `flash`. The prose a configured session
is pointed at is the sub-skill `subagent/config`.
"""

import json
import os
import re
import sqlite3
import sys
import typing

# The SPEC types the published `SubagentConfig` names: the same directory as this
# package's runner carries it, so the schema this file declares and the config the
# skill reads are one shape.
import gongga_types

if typing.TYPE_CHECKING:
    import gongga

#: The one connection this run talks through, dialled on first use (`_connection`).
_CONNECTION = None

# How many names to try before giving up. Each attempt is one round trip, and a
# parent with a thousand siblings is a bug in the caller, not a case to serve.
ATTEMPTS = 1000
# What the server says when it refuses a name that exists. Its answer is the only
# signal that separates "name taken" from a real failure, so it is named once, here.
TAKEN = "refuses to join it"



def _die(message):
    """A refusal, in the shape a caller can catch and a command line can print."""
    raise RuntimeError(message)


def _library():
    """The directory holding this home's `gongga.py`, or None when nothing names one.

    # Invariant

    The module beside *this* home, never an installed copy elsewhere: the client
    and the content are installed together, and the server exports the connection
    facts it uses. `GONGGA_SKILL_LIB` names it from a skill runner; a shell the
    server started has only `GONGGA_HOME` and finds the same `gongga` skill.
    """
    for directory in (
        os.environ.get("GONGGA_SKILL_LIB"),
        # The content's Python surface is the checkout's, in place: protocol 12 moved it
        # out of a home's `lib`, which an older build used to copy. Same lookup as
        # `gongga/_client.py`, the one other reader of this directory.
        os.path.join(os.environ.get("GONGGA_HOME") or "", "ship", "skills", "gongga"),
    ):
        if directory and os.path.isfile(os.path.join(directory, "gongga.py")):
            return directory
    return None


def _module():
    """The harness's own client module, imported from the home that serves this shell."""
    directory = _library()
    if directory is None:
        _die(
            "no gongga.py to import: this needs GONGGA_HOME (a shell the server "
            "started has it) or GONGGA_SKILL_LIB"
        )
    if directory not in sys.path:
        sys.path.insert(0, directory)
    try:
        import gongga
    except Exception as unusable:
        _die(f"could not import {os.path.join(directory, 'gongga.py')}: {unusable}")
    return gongga


def _connection(gongga):
    """This home's server, dialled once and kept for the length of the run.

    # Invariant

    One connection for the whole run: a spawn is several calls (the create, the
    subscription, an undo), and a greeting before each is a round trip before each.
    A connection the server has since dropped fails its call, which is a refusal the
    caller sees -- not something to paper over by redialling.
    """
    global _CONNECTION
    if _CONNECTION is None:
        try:
            _CONNECTION = gongga.connect()
        except gongga.Unreachable as unreachable:
            _die(str(unreachable))
        except OSError as missing:
            _die(f"no key to dial with: {missing}")
    return _CONNECTION


def _command(cmd):
    """Runs one Cmd, returning (accepted, its result as text, the result itself).

    # Invariant

    In process, through the home's own client -- never through a command line. On
    Windows `gongga-cli` on PATH is the client, whose answer to a command is that
    the command belongs to `gongga-cli`; reading printed lines back would also make
    this a second copy of a contract `gongga.connect` already answers with a
    `Reply`. An argument travels as the wire spells it, so SPEC's `config` and
    `subscribe`'s `cmd` are dicts here.

    A refusal is the caller's answer too: `result` is the server's own sentence, so
    "it ran and said no" and "it said yes" keep one shape.
    """
    gongga = _module()
    server = _connection(gongga)
    try:
        reply = server.call(cmd["name"], **cmd.get("args", {}))
    except gongga.Unreachable as unreachable:
        _die(str(unreachable))
    except OSError as missing:
        _die(f"no key to dial with: {missing}")
    return reply.ok, str(reply), reply.result


def _caller():
    """The session whose shell this is, or a refusal that names the missing export."""
    name = (os.environ.get("GONGGA_SESSION") or "").strip()
    if not name:
        _die(
            "GONGGA_SESSION is not set: only a shell the server started knows which "
            'session it belongs to (check with: echo "$GONGGA_SESSION")'
        )
    return name


def _published(name):
    """One session row, read read-only from this home's own database.

    # Invariant

    A read-only select of the stored row, not a command round trip: a session's stated
    config is its own, and this skill runs on the server's machine beside the database.
    `config_of_session` stays the one mapper from row to `SessionConfig`; this only reads
    the columns that mapper names, including `extensions` (the skill-declared fields,
    `subagent_config` among them) that no session-list command returns. `mode=ro`, so it
    never writes the home; it reads the stored settings, not the server's live tuning.
    """
    home = os.environ.get("GONGGA_HOME") or os.path.join(os.path.expanduser("~"), ".gongga")
    db = os.path.join(home, "gongga.db").replace("\\", "/")
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    except sqlite3.Error as error:
        _die(f"could not open {db} read-only: {error}")
    try:
        row = conn.execute(
            "SELECT model, thinking_effort, context_limit, cache_tier, "
            "live_compact, live_compact_interval_tokens, live_compact_mode, "
            "prefix_cache_plan, cwd, remote, cache_keepalive, extensions, mode "
            "FROM sessions WHERE name = ?",
            (name,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        _die(f"the server publishes no session named {name}")
    (model, thinking, context_limit, cache_tier, lc_enabled, lc_interval, lc_mode,
     plan, cwd, remote, keepalive, extensions, mode) = row
    published = {
        "model": model,
        "thinking_effort": thinking,
        "context_limit": context_limit,
        "cache_tier": cache_tier,
        "cwd": cwd,
        "remote": remote,
        "dream": bool(keepalive),
        "mode": mode,
    }
    if lc_enabled is not None:
        published["live_compact"] = {
            "enabled": bool(lc_enabled),
            "interval_tokens": lc_interval,
            "mode": lc_mode,
        }
    if plan is not None:
        published["state"] = {"prefix_cache_plan": bool(plan)}
    if extensions:
        try:
            published["config"] = json.loads(extensions)
        except ValueError:
            published["config"] = {}
    return published


def self_config(target: typing.Optional[str] = None) -> "gongga.SessionConfig":
    """The caller's own settings as SPEC's `SessionConfig`, ready to change.

    Args:
        target: the session whose row to read; omitted, this shell's own.

    `target` is for a caller reading somebody else's row; the default is this
    shell's own session, `GONGGA_SESSION`. A setting the session does not state is
    left out of the dict rather than written as `None`, so "unchanged" and "the
    model's default" stay one thing to the caller and to the server.
    """
    gongga = _module()
    name = (target or "").strip() or _caller()
    return gongga.config_of_session(_published(name))


#: The shell the callback runs in. Its own: the same name is the same queue, and a
#: callback behind the parent's long command is news that arrives minutes late.
def _subscribe(name):
    """Arms the caller's ears for `name`'s turn ends, returning what was armed.

    # Invariant

    The pattern is anchored at both ends. `subscribe` matches unanchored, so
    `turn_end:main/impl` would also fire for `main/impl/2`: a parent with two
    children would hear about the wrong one and wait on the right one for nothing.
    The name is a session's, not a regex's, so it is escaped before it is a pattern.

    The action carries what the child said: SPEC's `subscribe` puts a field of the
    matched event into a string argument, so `{event.answer}` is that turn's own answer
    -- the whole of it, since the server stores no head of it. It is one `send_message`
    to the parent and no process of its own: the news is a row the server writes, which
    a restart still delivers.
    """
    pattern = f"^turn_end:{re.escape(name)}$"
    parent = os.environ.get("GONGGA_SESSION", "")
    action = {
        "name": "send_message",
        "args": {
            "session": parent,
            "message": (
                f"{name} finished its turn ({{event.outcome}}, "
                f"{{event.steps}} step(s), {{event.elapsed_ms}}ms):\n\n{{event.answer}}"
            ),
        },
    }
    accepted, refused, armed = _command(
        {
            "name": "subscribe",
            "args": {
                "pattern": pattern,
                "cmds": [action],
                "id": name,
                "session": parent,
                "persistant": "true",
            },
        }
    )
    if not accepted:
        return None, refused
    held = armed.get("subscription") if isinstance(armed, dict) else None
    return pattern, f"subscription `{held or name}` armed"


#: The field this skill declares in a session's `SessionConfig`: the server knows
#: that name only because `SESSION_CONFIG` below declares it.
CONFIG_KEY = "subagent_config"

#: The role table's key inside that field: a role name to the SessionConfig that
#: overrides the kept child config.
ROLES_KEY = "roles"


#: The role names a session may state; the schema's `roles` object is closed to them.
ROLES = ("advisor", "worker", "explorer")


class SubagentRoles(typing.TypedDict, total=False):
    """SPEC's `SubagentConfig.roles`: the three roles a config may name, each optional."""

    advisor: gongga_types.SessionConfig
    worker: gongga_types.SessionConfig
    explorer: gongga_types.SessionConfig


class SubagentConfig(typing.TypedDict, total=False):
    """What a session's configured children start from.

    # Invariant

    `config` is SPEC's `SessionConfig` the child starts with; `roles` names the
    overrides of it, a role's entry replacing the top-level keys of `config` it states.
    `roles` is the closed object `SubagentRoles`: one of `advisor`, `worker`, `explorer`,
    each optional. `config` is a `SessionConfig`, which carries this field in turn: a
    child may be given a `subagent_config` of its own, and Python's `typing` recursion
    through `get_type_hints` keeps that check finite.
    """

    config: gongga_types.SessionConfig
    roles: SubagentRoles


#: What this skill adds to a session's `SessionConfig`. The server checks values
#: against these Python annotations (`gongga_skill.check_session_config`) and reads
#: the declared field names from `schema.json`'s `session_config` member.
SESSION_CONFIG = {"subagent_config": SubagentConfig}


def _pool_config(tier):
    """The ModelConfig that `model_pool` draws inside `tier`.

    # Invariant

    A default role has no model of its own to copy. The pool is the one authority
    for that choice, and a refusal or an unreadable answer stops the spawn instead
    of silently leaving the child on its parent's model.
    """
    accepted, answered, _result = _command(
        {"name": "pick_config", "args": {"tier": tier}}
    )
    if not accepted:
        _die(f"model_pool could not choose a {tier} model: {answered}")
    try:
        config = json.loads(answered)
    except (TypeError, ValueError) as unusable:
        _die(f"model_pool answered no {tier} ModelConfig: {answered} ({unusable})")
    if not isinstance(config, dict):
        _die(f"model_pool answered no {tier} ModelConfig: {answered}")
    return config


def new_configured_subagent(name: str = "worker", role: typing.Optional[str] = None):
    """Start a subagent with the config this session's `SessionConfig` states; answer its name.

    Args:
        name: one or more `/`-separated segments the child's session name is built from;
            the whole of it is one path below the caller.
        role: advisor, worker or explorer; a missing roles table uses config, or the model
            pool when config is absent.

    # Invariant

    No config argument: the caller names only the child's `name` and an optional `role`.
    When `subagent_config.roles` exists, a role picks one of `advisor`,
    `worker`, `explorer` that it states, whose keys override `config`; a role that object
    does not state is refused. When the whole `roles` table is absent, `config` is the
    child config instead, with no error for the missing table.

    Without a configured `config`, no role copies the caller's own config. An explicit
    `advisor` draws from the pool's `sota` tier, and `worker` or `explorer` draws from
    `flash`. The pool's refusal is the spawn's refusal; there is no parent-model
    fallback for a role that named a tier.
    """
    parent = _caller()
    own = self_config(parent)
    kept = own.get(CONFIG_KEY)
    wanted = (role or "").strip()
    if wanted and wanted not in ROLES:
        _die(f"{wanted!r} is not a subagent role: the roles are {', '.join(ROLES)}")
    base = kept.get("config") if isinstance(kept, dict) else None
    config = dict(base) if isinstance(base, dict) else dict(own)
    roles = kept.get(ROLES_KEY) if isinstance(kept, dict) else None
    if isinstance(roles, dict):
        if wanted:
            if wanted not in roles:
                _die(
                    f"{parent} states no subagent role {wanted!r}: it states "
                    f"{', '.join(sorted(roles)) or 'none'} of {', '.join(ROLES)}"
                )
            override = roles[wanted]
            if not isinstance(override, dict):
                _die(f"the config of role {wanted!r} is not a SessionConfig object")
            config = {**config, **override}
        return new_subagent(config, name)
    if wanted and not isinstance(base, dict):
        tier = "sota" if wanted == "advisor" else "flash"
        config["model_config"] = _pool_config(tier)
    return new_subagent(config, name)


def new_subagent(config: dict, name: str = "worker"):
    """Create the child session and arm its turn-end subscription; answer its name.

    Args:
        config: SPEC's `SessionConfig` as one dict -- `self_config()` with this child's
            own settings set on it.
        name: one or more `/`-separated segments the child's session name is built from;
            the whole of it is one path below the caller.

    `config` is SPEC's `SessionConfig` as one dict -- in practice `self_config()`
    with the keys this child should differ in set on it, which is how a child gets
    a model its caller does not run. `name` is one segment or a path of several, and
    the child is `<parent>/<name>`: the caller's levels are kept as written, and `/2`
    and onwards are added as the last segment while that whole name is taken. The name
    answered is the one that was taken, not the one asked for.

    # Invariant

    A name is a path of one or more segments, so a caller that tiers its work names the
    tier it owns (`<item>/<n>`) and the session tree states it. The number appended to
    a taken name is a segment of its own below the whole path, never a rewrite of a
    level the caller chose. An empty segment is refused here rather than passed on: the
    server's own `checked_path` refuses it too, and refusing it here quotes the
    argument instead of a session name.
    """
    if not isinstance(config, dict):
        _die(
            f"a config is SPEC's SessionConfig, one dict, not {type(config).__name__}: "
            "start from self_config()"
        )
    asked = (name or "").strip().strip("/")
    segments = [piece.strip() for piece in asked.split("/")] if asked else []
    if not segments or any(not piece for piece in segments):
        _die(
            f"a name is one or more /-separated segments, not {name!r}: "
            "the path is built from it"
        )
    named = "/".join(segments)
    parent = _caller()
    # Sent as the object it is: SPEC's `Cmd.args` is `dict[str, any]` end to end, so the
    # server reads `config` as the table it was given. Serialised here it would arrive as
    # a string and be refused. Nothing is dropped or nulled on the way: an absent key is
    # what "the default" means, and a stated `null` is a statement of its own.
    try:
        json.dumps(config)
    except (TypeError, ValueError) as unusable:
        _die(f"the config is not JSON: {unusable}")
    payload = config

    for attempt in range(ATTEMPTS):
        child = f"{parent}/{named}" if attempt == 0 else f"{parent}/{named}/{attempt + 1}"
        accepted, message, _data = _command(
            {"name": "new_session", "args": {"id": child, "config": payload}}
        )
        if TAKEN in message:
            print(f"new_subagent: {child} is taken; trying the next segment", file=sys.stderr)
            continue
        if not accepted:
            _die(f"could not create a session: {message or 'no answer from the server'}")
        pattern, said = _subscribe(child)
        if pattern is None:
            # A child nobody hears from is worse than no child: it runs work the
            # parent will never be told is finished. Undo it, and say what is left
            # behind if the undo fails too.
            _, undone, _data = _command({"name": "del_session", "args": {"path": child}})
            _die(
                f"could not subscribe {parent} to {child}'s turn ends ({said}); "
                + (
                    f"deleted {child} again, nothing was created"
                    if undone.startswith("deleted")
                    else f"and could not delete {child}: it exists and is unheard"
                )
            )
        print(f"new_subagent: {said}", file=sys.stderr)
        return child
    _die(f"gave up after {ATTEMPTS} names under {parent}/{named}: nothing was created")


# Per-function harness-control requirements; omitted functions default to true.
HARNESS_CONTROL = {'self_config': False}
