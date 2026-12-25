"""The server's commands as Python functions: one per command, typed by SPEC's signature.

    from gongga import subscribe
    subscribe(pattern="^turn_end:child$", cmds=[{"name": "send_message", "args": {...}}])

Each function states the command's arguments and their types -- SPEC's `## Server Cmd`
and `## Python Cmd`, in Python -- and calls the server through this home's client
(`_client`). `schemas.py` writes the same signatures into `schema.json`, so the
harness reads the argument types of the command from this file and not from a table
of its own: one declaration, and the Python caller and the server read it.

A parameter left at `None` is not sent: nothing stated is the argument's default, which
is what the server reads from a call that omitted it.

# Invariant

Every argument the command's row declares is named here, with the type SPEC gives it;
`schemas.py --check` refuses a signature that moved without its `schema.json`, and the
server refuses a catalog argument this file does not type. A refusal from the server is
a `RuntimeError` carrying the server's own words.
"""

import typing

import _client
from gongga_types import Channel, Cmd, Pattern, Range, Session, Subscription

#: The JSON type of a value a command keeps as it was given: SPEC's `any`.
Value = str | int | float | bool | list | dict


def _run(name: str, **arguments):
    """One command through this home's client; a refusal is a `RuntimeError`.

    # Invariant

    A parameter left at `None` is left out of the call: stating `null` and stating
    nothing are different instructions to the server (`Given::Null` against
    `Given::Nothing`), and Python has one word for the default.
    """
    try:
        server = _client.connect()
    except _client.Unusable as unusable:
        raise RuntimeError(str(unusable)) from None
    stated = {key: value for key, value in arguments.items() if value is not None}
    reply = server.call(name, **stated)
    if not reply.ok:
        raise RuntimeError(reply.message)
    return reply.data if reply.data is not None else reply.message


def send_message(session: Session, message: str, continue_turn: bool = True):
    """Send a message to a session; `continue=False` writes context only."""
    return _run(
        "send_message",
        session=session,
        message=message,
        **{"continue": continue_turn},
    )


def mute_keepalive(session: Session = None, mute: bool = True):
    """Mute this session's keepalive timer until a message arrives."""
    return _run("mute_keepalive", session=session, mute=mute)


def set_raw_sse(enabled: bool):
    """Enable or disable raw SSE recording for subsequent model requests."""
    return _run("set_raw_sse", enabled=enabled)


def new_session(id: Session, config: dict, mode: str = None):
    """Create a session under a name nobody holds, and refuse the call when one already does."""
    return _run("new_session", id=id, config=config, mode=mode)


def set_session(
    id: Session, config: dict = None, mode: str = None, must_create: bool = None
):
    """Create the session if it does not exist, and apply the given settings to it."""
    return _run(
        "set_session",
        id=id,
        config=config,
        mode=mode,
        must_create=must_create,
    )


def list_paths(path: str = None):
    """List one directory, for a front-end completing `--cwd`."""
    return _run("list_paths", path=path)


def read_path(path: str, offset: str = None):
    """Read one chunk of a regular file for a front-end opening a path."""
    return _run("read_path", path=path, offset=offset)


def del_session(path: str):
    """Delete a session and everything under that path."""
    return _run("del_session", path=path)


def ls_session(path: str = None):
    """List sessions by the prefix of their name."""
    return _run("ls_session", path=path)


def interrupt_session(id: Session):
    """Stop the turn one session is running; what it received is kept."""
    return _run("interrupt_session", id=id)


def set_goal(prompt: str = None, session: Session = None, paused: bool = False):
    """Give a session a standing instruction, or change the state of the one it holds."""
    return _run("set_goal", prompt=prompt, session=session, paused=paused)


def ls_goal(path: str = None):
    """List the goals whose session names sit under a path."""
    return _run("ls_goal", path=path)


def del_goal(session: Session = None):
    """Drop a session's goal and stop continuing it."""
    return _run("del_goal", session=session)


def set_state(
    namespace: str,
    key: str,
    value: Value,
    session: Session = None,
    instance: bool = None,
    rev: int = None,
):
    """Keep one JSON document under a namespace and a key: on a session, or on the instance."""
    return _run(
        "set_state",
        namespace=namespace,
        key=key,
        value=value,
        session=session,
        instance=instance,
        rev=rev,
    )


def get_state(namespace: str, key: str, session: Session = None, instance: bool = None):
    """Read one stored JSON document."""
    return _run(
        "get_state", namespace=namespace, key=key, session=session, instance=instance
    )


def ls_state(
    namespace: str,
    prefix: str = None,
    session: Session = None,
    instance: bool = None,
):
    """List the keys one namespace holds for a scope, in key order."""
    return _run(
        "ls_state",
        namespace=namespace,
        prefix=prefix,
        session=session,
        instance=instance,
    )


def del_state(
    namespace: str,
    key: str = None,
    session: Session = None,
    instance: bool = None,
):
    """Drop a key and everything under it, or the whole namespace for one scope."""
    return _run(
        "del_state",
        namespace=namespace,
        key=key,
        session=session,
        instance=instance,
    )


def set_alias(model: str, tool: str, parameter: str, alias: str):
    """Register one model's habitual argument name for one tool's parameter."""
    return _run(
        "set_alias", model=model, tool=tool, parameter=parameter, alias=alias
    )


def ls_alias(model: str = None):
    """List the argument aliases one model holds, or every alias this home holds."""
    return _run("ls_alias", model=model)


def del_alias(model: str, tool: str, parameter: str):
    """Drop one model's alias for one tool's parameter."""
    return _run("del_alias", model=model, tool=tool, parameter=parameter)


def cancel(keep_alive: bool = False):
    """Interrupt every running turn and shut the server down at once."""
    return _run("cancel", keep_alive=keep_alive)


def events(
    since: int = None, kind: str = None, session: Session = None, limit: int = None
):
    """Read the server's event log: one row per thing that happened, oldest first."""
    return _run("events", since=since, kind=kind, session=session, limit=limit)


def subscribe(
    pattern: Pattern,
    cmds: list[Cmd],
    session: Session = None,
    id: Subscription = None,
    persistant: bool = False,
    when: dict = None,
):
    """Arm a subscription: a match of `pattern` runs `cmds` in order, in `session`."""
    return _run(
        "subscribe",
        pattern=pattern,
        cmds=cmds,
        session=session,
        id=id,
        persistant=persistant,
        when=when,
    )


def ls_subscription(path: str = None, session: Session = None):
    """List a session's armed subscriptions."""
    return _run("ls_subscription", path=path, session=session)


def del_subscription(path: str, session: Session = None):
    """Drop one named subscription, or every one under a path."""
    return _run("del_subscription", path=path, session=session)


def set_schedule(
    id: str, time: int, days: int, cmds: list[Cmd], window: int = None
):
    """State a job that runs commands at an instant, and again every `days`."""
    return _run(
        "set_schedule",
        id=id,
        time=time,
        days=days,
        cmds=cmds,
        window=window,
    )


def ls_schedule(path: str = None):
    """List the scheduled jobs whose own id is below a path."""
    return _run("ls_schedule", path=path)


def del_schedule(id: str):
    """Stop the one scheduled job at an id."""
    return _run("del_schedule", id=id)


def trigger_event(event: str):
    """Publish one event under a chosen name, so the subscriptions whose pattern matches it fire."""
    return _run("trigger_event", event=event)


def evolve(
    verb: str,
    stamp: str = None,
    parts: str = None,
    owner: str = None,
    clean: bool = None,
    artifacts: bool = None,
):
    """Stage, swap, inspect or clean a successor build without reopening the window."""
    return _run(
        "evolve",
        verb=verb,
        stamp=stamp,
        parts=parts,
        owner=owner,
        clean=clean,
        artifacts=artifacts,
    )


def request_evolve(owner: str, parts: str, build: str, client: str, tui: str):
    """Ask one local UI to replace the selected client/UI processes from a staged build."""
    return _run(
        "request_evolve",
        owner=owner,
        parts=parts,
        build=build,
        client=client,
        tui=tui,
    )


def update_providers():
    """Re-read providers.toml and keys.toml, then republish the model table and catalog."""
    return _run("update_providers")


def update_skills():
    """Re-read the skill declarations and republish the command catalog."""
    return _run("update_skills")


def update_config():
    """Re-read config.toml and refresh the tool registry and prompt templates."""
    return _run("update_config")


def update_remotes():
    """Re-read this machine's remotes file and publish any changed names."""
    return _run("update_remotes")


def update_ship():
    """Fetch and settle the shipped content, then re-read the skills it installed."""
    return _run("update_ship")


def update_agents():
    """Sync the community checkout, link its skills and republish the catalog."""
    return _run("update_agents")


def new_channel(
    name: str,
    cwd: str = None,
    id: Channel = None,
    persistent: bool = False,
    session: Session = None,
):
    """Start a program under this session and give it a name."""
    return _run(
        "new_channel",
        name=name,
        cwd=cwd,
        id=id,
        persistent=persistent,
        session=session,
    )


def new_channel_id(prefix: str = None, session: Session = None):
    """A channel name nobody holds: the first `<prefix>/<n>` in this session that is free."""
    return _run("new_channel_id", prefix=prefix, session=session)


def input_channel(
    id: Channel,
    input: str,
    session: Session = None,
    wait: int = None,
    until: str = None,
):
    """Write a line into a channel and answer with the part of what it said nobody had read."""
    return _run(
        "input_channel",
        id=id,
        input=input,
        session=session,
        wait=wait,
        until=until,
    )


def ls_channel(path: str = None, session: Session = None):
    """List a session's channels: the name each one is called and what it runs."""
    return _run("ls_channel", path=path, session=session)


def del_channel(id: Channel = None, session: Session = None):
    """End a channel's program and forget the name, or every channel under that path."""
    return _run("del_channel", id=id, session=session)


def rename_channel(id: Channel, new_id: str, session: Session = None):
    """Give a channel another name; nothing on disk moves."""
    return _run("rename_channel", id=id, new_id=new_id, session=session)


def get_trajectory(
    range: Range = None, session: Session = None, replay: bool = False
):
    """Read a range of the transcript, oldest first."""
    return _run(
        "get_trajectory", range=range, session=session, replay=replay
    )


def clone_session(id: Channel, new_id: str, dream_of: bool = False):
    """Copy a session's transcript into a name that is free, row for row."""
    return _run("clone_session", id=id, new_id=new_id, dream_of=dream_of)


def sync_session(id: Session, trajectory: Range = None):
    """Re-send a session's state as deltas after its rows were written directly."""
    return _run("sync_session", id=id, trajectory=trajectory)


def list_skills(session: Session = None):
    """Every skill a session can open, for a front-end's completion."""
    return _run("list_skills", session=session)


def ls_skill(path: str = None, session: Session = None):
    """List the skills a session can open, one row per skill, under `path`."""
    return _run("ls_skill", path=path, session=session)


def import_skill(path: str, name: str = None, session: Session = None):
    """Import a skill at any path into this session's own namespace."""
    return _run("import_skill", path=path, name=name, session=session)


def del_skill(name: str, session: Session = None):
    """Remove one import from this session's namespace; installed layers are untouched."""
    return _run("del_skill", name=name, session=session)


def live_compact(
    settled: str, next: str = None, continue_turn: bool = True, session: Session = None
):
    """Fold the transcript at this call in cut mode: `settled` accumulates, `next` is the open work."""
    return _run(
        "live_compact",
        settled=settled,
        next=next,
        session=session,
        **{"continue": continue_turn},
    )


def memorize(summary: str, session: Session = None):
    """Commit a mask checkpoint: summarize the segment since the previous checkpoint."""
    return _run("memorize", summary=summary, session=session)


def recall(ids: list[str], session: Session = None):
    """Unmask the original spans of memory blocks in mask mode, by id."""
    return _run("recall", ids=ids, session=session)
