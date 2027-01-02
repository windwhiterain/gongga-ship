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
from gongga_types import (
    Channel,
    Cmd,
    Path,
    Pattern,
    Range,
    Schedule,
    Session,
    SessionConfig,
    SessionPath,
    Skill,
    Subscription,
)

#: The JSON type of a value a command keeps as it was given: SPEC's `any`.
Value = str | int | float | bool | list | dict


class PathEntry(typing.TypedDict):
    """One entry of a listed directory: its name, and whether it is a directory."""

    name: str
    dir: bool


class ListPaths(typing.TypedDict):
    """`list_paths`' answer: the directory really read, and the entries in it."""

    path: Path
    entries: list[PathEntry]


def _run(command: str, /, **arguments):
    """One command through this home's client; a refusal is a `RuntimeError`.

    # Invariant

    The command name is positional-only: a command whose own arguments name a `name`
    (`import_skill`, `del_skill`) passes it through `arguments` instead of colliding
    with this function's parameter. A parameter left at `None` is left out of the
    call: stating `null` and stating nothing are different instructions to the server
    (`Given::Null` against `Given::Nothing`), and Python has one word for the default.
    """
    try:
        server = _client.connect()
    except _client.Unusable as unusable:
        raise RuntimeError(str(unusable)) from None
    stated = {key: value for key, value in arguments.items() if value is not None}
    reply = server.call(command, **stated)
    if not reply.ok:
        raise RuntimeError(str(reply))
    return reply.result


def send_message(
    session: Session, message: typing.Annotated[str, "text"], continue_: bool = True
):
    """Send a message to a session; `continue=false` writes context only.

    Args:
        message: The message text.
        session: Target session. Required: there is no implicit default.
        continue: False writes the row into the session's context without starting a turn.
    """
    return _run(
        "send_message",
        session=session,
        message=message,
        **{"continue": continue_},
    )


def mute_keepalive(session: typing.Optional[Session] = None, mute: bool = True):
    """Mute this session's keepalive timer until a message arrives.

    Args:
        session: The session whose timer is muted. Omitted means the caller's session.
        mute: False clears the mute; omitted or true mutes the timer.
    """
    return _run("mute_keepalive", session=session, mute=mute)


def set_raw_sse(enabled: bool):
    """Enable or disable raw SSE recording for subsequent model requests.

    Args:
        enabled: Whether raw SSE responses should be written under <home>/raw-sse.
    """
    return _run("set_raw_sse", enabled=enabled)


def new_session(
    id: Session,
    config: typing.Annotated[SessionConfig, "json"],
):
    """Create a session under a name nobody holds, and refuse the call when one already does: the verb a caller uses to start its own.

    Args:
        id: Session to create.
        config: The session's settings as SPEC's SessionConfig, one JSON object: model_config (model as {provider, model}, thinking, ctx_limit like 70%, cache_tier, and the live_compact and prefix_cache_plan that belong to a model), workspace (cwd, worktree), dream, mode, harness_control. Every field is optional: a new session takes the configured defaults. cache_tier takes none to clear. `workspace.cwd` says both where the session works and which machine: `remote://<name>/<absolute path>` moves it to that peer. worktree is read when the session is created and never after: it makes a branch and a worktree of that name in the repository the cwd sits in, and the session works in it. mode is what this session may call: all (the default) runs tools as this server, with every right this user has; read runs programs with a Windows write-restricted Low-integrity token, so the write-shaped tools are refused outright and a program that writes anyway is still reported (reads remain this user's reads, including SSH private keys and the home key); chat refuses every tool call before it runs and keeps the request's tool head unchanged.
    """
    return _run("new_session", id=id, config=config)


def set_session(
    id: Session,
    config: typing.Optional[typing.Annotated[SessionConfig, "json"]] = None,
):
    """Create the session if it does not exist, and apply the given settings to it. Settings omitted now are left as they are.

    Args:
        id: Session to create or reconfigure.
        config: The session's settings to change, as SPEC's SessionConfig, one JSON object: model_config (model as {provider, model}, thinking, ctx_limit like 70%, cache_tier, and the live_compact and prefix_cache_plan that belong to a model), workspace (cwd, worktree), dream, mode, harness_control. Every field is optional: a set_session delta keeps what it does not name. cache_tier takes none to clear. `workspace.cwd` says both where the session works and which machine: `remote://<name>/<absolute path>` moves it to that peer. worktree is read when the session is created and never after: it makes a branch and a worktree of that name in the repository the cwd sits in, and the session works in it. mode is what this session may call: all (the default) runs tools as this server, with every right this user has; read runs programs with a Windows write-restricted Low-integrity token, so the write-shaped tools are refused outright and a program that writes anyway is still reported (reads remain this user's reads, including SSH private keys and the home key); chat refuses every tool call before it runs and keeps the request's tool head unchanged. A mode change appends one notice the agent reads at its next step boundary.
    """
    return _run("set_session", id=id, config=config)


def list_paths(path: typing.Optional[Path] = None) -> ListPaths:
    """List one directory, for a front-end completing `--cwd`. The path names its machine, as every path does. Not a tool the model needs: the paths of a session's own shell are read by running `ls` in it.

    Args:
        path: The directory to list: `remote://<name>/<absolute path>` for a peer (a peer's own leading `/` doubles the separator: `remote://name//home/x`), bare or `remote://local/<absolute path>` for this machine. Empty is where the target's shell starts.
    """
    return _run("list_paths", path=path)


def read_path(path: Path, offset: typing.Optional[typing.Annotated[int, "int"]] = None):
    """Read one chunk of a regular file for a front-end opening a path. The path names its machine, as every path does. Never echoed into the command pane.

    Args:
        path: The absolute path to read, spelled as that machine spells it.
        offset: Byte offset to read from; omitted reads from the beginning.
    """
    return _run("read_path", path=path, offset=offset)


def del_session(path: SessionPath):
    """Delete a session and everything under that path: its shells, its channels and its transcript. A path that names a directory deletes every session below it.

    Args:
        path: Session to delete, or the directory whose sessions all go.
    """
    return _run("del_session", path=path)


def ls_session(path: typing.Optional[SessionPath] = None):
    """List sessions by the prefix of their name: what each runs, where it stands, and how full its context is.

    Args:
        path: The sessions whose name starts this way. Omitted is every one.
    """
    return _run("ls_session", path=path)


def interrupt_session(id: Session):
    """Stop the turn one session is running: a tool that is waiting is ended and its result handed back, the stream stops, and everything received is kept. Nothing is owed to a restart -- `cancel` is the verb that continues a turn, not this one. The session's dream timer is muted until its next message. Background jobs keep running.

    Args:
        id: Session whose turn should stop.
    """
    return _run("interrupt_session", id=id)


def set_goal(
    prompt: typing.Optional[typing.Annotated[str, "text"]] = None,
    session: typing.Optional[Session] = None,
    paused: bool = False,
):
    """Give a session a standing instruction, or change the state of the one it holds. A running goal is a chain the server keeps going: every turn it ends starts the next one until somebody pauses it, deletes it, or its session's turn fails or is interrupted. SPEC's `## Goal`.

    Args:
        prompt: The standing instruction to keep answering -- what to do, not how to start. It is stated once: the turns after the first one carry the goal notice, which asks where the goal stands and what is left of it.
        session: The session whose goal this is. Omitted means the caller's session.
        paused: Whether the goal is paused. Omitted is `false`: the goal runs, and a paused one continues at once with a fresh turn. `true` keeps the prompt and starts no turn.
    """
    return _run("set_goal", prompt=prompt, session=session, paused=paused)


def ls_goal(path: typing.Optional[SessionPath] = None):
    """List the goals whose session names sit under a path, as `{session, prompt, state, updated_at}`. A session with no goal is not a row.

    Args:
        path: Only goals of sessions named under this path, e.g. `work/` for every one of that subtree. Omitted lists every goal this home holds.
    """
    return _run("ls_goal", path=path)


def del_goal(session: typing.Optional[Session] = None):
    """Drop a session's goal and stop continuing it. The turns it already answered stay in the transcript.

    Args:
        session: The session whose goal to drop. Omitted means the caller's session.
    """
    return _run("del_goal", session=session)


def set_state(
    namespace: typing.Annotated[str, "path"],
    key: typing.Annotated[str, "path"],
    value: typing.Annotated[Value, "json"],
    session: typing.Optional[Session] = None,
    instance: typing.Optional[bool] = None,
    rev: typing.Optional[typing.Annotated[int, "n"]] = None,
):
    """Keep one JSON document under a namespace and a key, for a skill or another owner that has its own state: on a session, or on the instance. A skill's namespace is `skill/<name>`. Every write bumps the row's rev, which `rev` can pin as a compare-and-swap.

    Args:
        namespace: The owner's space: `skill/<name>` for a skill's own state.
        key: The row's name inside the namespace, as `/`-separated segments: `tabs/1` is a row of its own.
        value: The document to keep, as any JSON value: an object, an array, a string, a number, a boolean or null.
        session: The session the row belongs to. Omitted is the caller's own session.
        instance: `true` keeps the row on the instance rather than on a session; `session` must not be named with it.
        rev: Compare-and-swap: write only while the row is at this rev. `0` writes only while the key is not there yet.
    """
    return _run(
        "set_state",
        namespace=namespace,
        key=key,
        value=value,
        session=session,
        instance=instance,
        rev=rev,
    )


def get_state(
    namespace: typing.Annotated[str, "path"],
    key: typing.Annotated[str, "path"],
    session: typing.Optional[Session] = None,
    instance: typing.Optional[bool] = None,
):
    """Read one stored JSON document: the answer is `{namespace, session, key, value, rev, updated_at}`. A key that holds no row is refused, naming the scope.

    Args:
        namespace: The space to read from.
        key: The row to read.
        session: The session whose row it is. Omitted is the caller's own session.
        instance: `true` reads the instance's row instead of a session's.
    """
    return _run(
        "get_state", namespace=namespace, key=key, session=session, instance=instance
    )


def ls_state(
    namespace: typing.Annotated[str, "path"],
    prefix: typing.Optional[typing.Annotated[str, "path"]] = None,
    session: typing.Optional[Session] = None,
    instance: typing.Optional[bool] = None,
):
    """List the keys one namespace holds for a scope, in key order, as `{key, rev, updated_at}` -- the values are `get_state`'s.

    Args:
        namespace: The space to list.
        prefix: Only keys at or under this path; omitted lists every key of the scope.
        session: The session whose rows to list. Omitted is the caller's own session.
        instance: `true` lists the instance's rows instead of a session's.
    """
    return _run(
        "ls_state",
        namespace=namespace,
        prefix=prefix,
        session=session,
        instance=instance,
    )


def del_state(
    namespace: typing.Annotated[str, "path"],
    key: typing.Optional[typing.Annotated[str, "path"]] = None,
    session: typing.Optional[Session] = None,
    instance: typing.Optional[bool] = None,
):
    """Drop a key and everything under it, or the whole namespace for one scope when no key is named. Rows of a session go with the session too.

    Args:
        namespace: The space to drop from.
        key: The key, or the path whose keys all go; omitted drops every key of the namespace in that scope.
        session: The session whose rows to drop. Omitted is the caller's own session.
        instance: `true` drops the instance's rows instead of a session's.
    """
    return _run(
        "del_state",
        namespace=namespace,
        key=key,
        session=session,
        instance=instance,
    )


def set_alias(
    model: typing.Annotated[str, "model"],
    tool: typing.Annotated[str, "name"],
    parameter: typing.Annotated[str, "name"],
    alias: typing.Annotated[str, "name"],
):
    """Register one model's habitual argument name for one tool's parameter: a call by that model stating the alias is read as the parameter. The alias belongs to the model, never to a provider: every route selling that model shares it. One alias per (model, tool, parameter); registering again overwrites. The alias must not be a name the tool already declares. A new session's tool schema notes the alias; a session already running accepts it through the call layer at once.

    Args:
        model: The model the habit belongs to, by its own id (e.g. `deepseek-flash`); a `provider/model` the roster places names the same model.
        tool: The tool whose parameter is aliased.
        parameter: The parameter the tool declares.
        alias: The habitual name to accept for it; must not be a parameter the tool already declares.
    """
    return _run(
        "set_alias", model=model, tool=tool, parameter=parameter, alias=alias
    )


def set_session_alias(
    tool: typing.Annotated[str, "name"],
    parameter: typing.Annotated[str, "name"],
    alias: typing.Annotated[str, "name"],
    session: typing.Optional[Session] = None,
):
    """Register one model's habitual argument name for one tool's parameter, for the model a session runs on: a call by that model stating the alias is read as the parameter. The model is read from the session's row, so the model never names itself, and the alias is kept under that model's own id, shared by every route selling it. One alias per (model, tool, parameter); registering again overwrites. The alias must not be a name the tool already declares. A new session's tool schema notes the alias; a session already running accepts it through the call layer at once.

    Args:
        tool: The tool whose parameter is aliased.
        parameter: The parameter the tool declares.
        alias: The habitual name to accept for it; must not be a parameter the tool already declares.
        session: The session whose model the alias belongs to. Omitted is the caller's own session.
    """
    return _run(
        "set_session_alias",
        tool=tool,
        parameter=parameter,
        alias=alias,
        session=session,
    )


def ls_alias(model: typing.Optional[typing.Annotated[str, "model"]] = None):
    """List the argument aliases one model holds, or every alias this home holds when no model is named.

    Args:
        model: The model whose aliases to list, by its own id; a `provider/model` the roster places names the same model. Omitted lists every model's.
    """
    return _run("ls_alias", model=model)


def del_alias(
    model: typing.Annotated[str, "model"],
    tool: typing.Annotated[str, "name"],
    parameter: typing.Annotated[str, "name"],
):
    """Drop one model's alias for one tool's parameter. Later calls must state the parameter's own name again.

    Args:
        model: The model the alias belongs to, by its own id.
        tool: The tool whose parameter's alias goes.
        parameter: The parameter whose alias goes.
    """
    return _run("del_alias", model=model, tool=tool, parameter=parameter)


def cancel(keep_alive: bool = False):
    """Interrupt every running turn and shut the server down at once. SPEC: every running session that is not waiting is flagged, and the next start continues it. This is the only stop that lets background jobs go: they are processes of their own, outlive this server and are adopted on the next start. Any other stop -- a signal, a killed process -- ends every job it started with it. Channels are ended too unless `keep_alive` asks for them: their programs are processes of their own, and one left running is adopted by the next start instead of the session losing the shell it was using.

    Args:
        keep_alive: `true` leaves every channel's program running so the next start adopts it; a channel that is not kept ends with this server.
    """
    return _run("cancel", keep_alive=keep_alive)


def events(
    since: typing.Optional[typing.Annotated[int, "id"]] = None,
    kind: typing.Optional[typing.Annotated[str, "kind"]] = None,
    session: typing.Optional[Session] = None,
    limit: typing.Optional[typing.Annotated[int, "n"]] = None,
):
    """Read the server's event log: one row per thing that happened, oldest first, as `{index, event}` -- the event a `record` of `{id, index, session, kind, payload, at}`. A cursor, not a transcript -- keep the last row's `id` and ask again from there.

    Args:
        since: Return rows after this log id, exclusive. Omit for the whole log; pass the `id` of the previous answer's last row to continue where it stopped.
        kind: Only this kind of row, e.g. `turn_end`, `turn_failed`, `turn_interrupted`, `tool_result`, `step_timing`.
        session: Only rows about this session. Rows that belong to no session (a start, a migration, an evolve request) are left out when a session is named explicitly; the caller's own session, applied when none is named, still shows them.
        limit: At most this many rows, oldest first. The default is 200.
    """
    return _run("events", since=since, kind=kind, session=session, limit=limit)


def subscribe(
    pattern: typing.Annotated[Pattern, "pattern"],
    cmds: typing.Annotated[list[Cmd], "cmds"],
    session: typing.Optional[Session] = None,
    id: typing.Optional[Subscription] = None,
    persistant: bool = False,
    when: typing.Optional[typing.Annotated[dict, "object"]] = None,
):
    """Name a subscription over the event stream and ask for it to be armed. It answers at once -- it does not wait for a match. A match runs `cmds` in `session`: one command or several, in order, the same door the `gongga_cli` tool uses.

    Args:
        pattern: A regex, matched against an event's name -- a log row's `kind` (`turn_end`, `turn_failed`, `turn_interrupted`, `tool_result`, `context_notice`) or another event's own (`status`, `usage`, `sessions`, `log`, `cmd_result`) -- and against `name:session` when the event is about a session, so `turn_end:child` is one session's successful turn. Unanchored, so write `^turn_end$` for exactly one name.
        cmds: What a match runs, in order: one command, or a list of them. Each is a command's name, or the whole call as an object, `{"name": "send_message", "args": {"message": "hi"}}`. A string argument may name a field of the event that matched -- `{event.answer}`, `{event.session}` -- which is put there before the command runs; the first refusal stops the rest.
        session: The session a match runs in. A tool call leaves it to the caller, which is the session it is arm ing from.
        id: The name it is armed and dropped by. Arming a name again replaces what it held. Omit it to be given one, which `ls_subscription` reports.
        persistant: `true` keeps the subscription armed after it fires, so every later match is news too. Without it one match is the whole subscription.
        when: Extra conditions on the matched event, an object of event field to the value it must equal -- `{"outcome": "done", "mode": "all"}` fires only for a turn that ended done in all mode. Every stated field must match; a field the event does not have fails the match.
    """
    return _run(
        "subscribe",
        pattern=pattern,
        cmds=cmds,
        session=session,
        id=id,
        persistant=persistant,
        when=when,
    )


def ls_subscription(path: typing.Optional[Subscription] = None, session: typing.Optional[Session] = None):
    """List a session's armed subscriptions: the name each is dropped by, its pattern, and the command a match runs.

    Args:
        path: The subscriptions whose name starts this way. Omitted is every one the session has.
        session: Session whose subscriptions to list. Omitted is the caller's own session.
    """
    return _run("ls_subscription", path=path, session=session)


def del_subscription(path: Subscription, session: typing.Optional[Session] = None):
    """Drop one named subscription: the caller's own, unless the call says whose.

    Args:
        path: The name it was armed by, or the path whose subscriptions all go.
        session: Session that armed it. The caller's own when the call says nothing.
    """
    return _run("del_subscription", path=path, session=session)


def set_schedule(
    id: Schedule,
    time: typing.Annotated[int, "ms"],
    days: typing.Annotated[int, "days"],
    cmds: typing.Annotated[list[Cmd], "cmds"],
    window: typing.Optional[typing.Annotated[int, "ms"]] = None,
):
    """State a job that runs commands at a wall-clock instant, and again every `days`. The id is the job: calling this again with the same id states that job again rather than adding a second one. `window` says how long past that instant the fire may still run. The job outlives this call, a restart and a `cancel`, until `del_schedule` stops it. SPEC's `## Server Cmd`.

    Args:
        id: The job's own name: a path, so `/wake/1` and `wake/1/` are one job. It is the id `ls_schedule` lists and `del_schedule` stops by.
        time: Milliseconds from this call until the first fire. The job stores the instant it names, so a restart waits only what is left of it.
        days: The period in whole days. `0` fires once and the job is done.
        window: Milliseconds past the instant a fire is still owed: the fire's interval is `[fire, fire + window]`, and waking outside it drops that fire -- nothing runs, and a repeating job's next fire keeps its own instant. Omitted is no bound, so the fire runs however late the machine wakes.
        cmds: What a fire runs, in order: one command, or a list of them, each a command's name or the whole call as an object. The commands run in the caller's session, and an argument of sticky kind `session` one leaves out is stated as that session; the first refusal stops the rest -- the same rule `subscribe` gives its own list.
    """
    return _run(
        "set_schedule",
        id=id,
        time=time,
        days=days,
        cmds=cmds,
        window=window,
    )


def ls_schedule(path: typing.Optional[Schedule] = None):
    """List the scheduled jobs whose own id is below a path: each job's id, its session, when it next fires, its period, and the commands it runs.

    Args:
        path: The jobs whose id starts this way -- what is *below* the path, so `/wake` names `/wake/1`. Omitted is every job.
    """
    return _run("ls_schedule", path=path)


def del_schedule(path: Schedule):
    """Stop the one scheduled job *at* an id: no job below it goes with it, and a fire already running is not undone, only a later one.

    Args:
        path: The job's id, as `set_schedule` and `ls_schedule` report it.
    """
    return _run("del_schedule", path=path)


def trigger_event(event: typing.Annotated[str, "name"]):
    """Publish one event under a chosen name, so the subscriptions whose pattern matches it fire. The row lands in the event log like any other, which is how a matcher sees it.

    Args:
        event: The name the event is published under; a subscription's pattern is matched against it.
    """
    return _run("trigger_event", event=event)


def evolve(
    verb: typing.Literal["stage", "swap", "status", "clean"],
    stamp: typing.Optional[typing.Annotated[str, "stamp"]] = None,
    parts: typing.Optional[list[typing.Literal["server", "client", "ui"]]] = None,
    owner: typing.Optional[typing.Annotated[str, "pid"]] = None,
    clean: typing.Optional[bool] = None,
    artifacts: typing.Optional[bool] = None,
):
    """Replace the running server, client, or TUI with a build of this checkout, without reopening the window. `stage` builds and copies the binaries aside; `swap` (with `stamp`) proves the successor on a snapshot of the home, starts it outside this server, then cancels -- the turn is preserved and the successor resumes it. `status` reports what is staged and who is waiting; `clean` ends superseded successors. ui includes client; client/UI needs an owner TUI pid.

    Args:
        verb: stage: build and stage a handover; swap: apply a staged handover; status: report what is staged and who is waiting; clean: end abandoned successors.
        stamp: The stage to swap, as `stage` reports it. Only the newest stage may take the home.
        parts: The parts to replace, as a list: server, client, ui. ui includes client. Omitted is server.
        owner: The Windows pid of the TUI that owns the client to replace; omitted is this server's own --parent.
        clean: stage: the successor runs `cargo clean` after the old server is gone, before it binds.
        artifacts: clean: also delete the staged files of every stamp but the current one.
    """
    return _run(
        "evolve",
        verb=verb,
        stamp=stamp,
        parts=parts,
        owner=owner,
        clean=clean,
        artifacts=artifacts,
    )


def request_evolve(
    owner: typing.Annotated[str, "pid"],
    parts: typing.Annotated[str, "server,client,ui"],
    client: Path,
    tui: Path,
):
    """Ask one local UI to replace the selected client/UI processes from a staged pair. The request is an event-log record, so the wire protocol does not change.

    Args:
        owner: The Windows pid of the TUI that owns the client to replace.
        parts: Comma-separated selection: server,client,ui. ui includes client.
        client: Absolute path to the staged gongga-client binary.
        tui: Absolute path to the staged gongga-tui binary beside the client.
    """
    return _run(
        "request_evolve",
        owner=owner,
        parts=parts,
        client=client,
        tui=tui,
    )


def update_providers():
    """Re-read providers.toml and keys.toml, then republish the model table and command catalog. Call it after editing either file.

    """
    return _run("update_providers")


def update_skills():
    """Re-read the skill declarations and republish the command catalog. Call it after editing a skill; the harness calls it after it writes them.

    """
    return _run("update_skills")


def update_config():
    """Re-read config.toml and refresh the tool registry and prompt templates derived from it. Republish the command catalog only when it changed. Call it after editing the config.

    """
    return _run("update_config")


def update_remotes():
    """Re-read this machine's remotes file and publish any changed names. Call it after editing a remote; the file is never watched.

    """
    return _run("update_remotes")


def update_ship():
    """Fetch and settle the shipped content, then re-read the skills it installed and republish the catalog.

    """
    return _run("update_ship")


def update_agents():
    """Sync the community checkout, link its skills and republish the command catalog. Call it after changing community files.

    """
    return _run("update_agents")


def new_channel(
    name: typing.Annotated[str, "name"],
    cwd: typing.Optional[Path] = None,
    id: typing.Optional[Channel] = None,
    persistent: bool = False,
    detached: bool = False,
    session: typing.Optional[Session] = None,
):
    """Start a program under this session and give it a name: the command layer's own door to what the `exec` tool does.

    Args:
        id: The name it is called by: a path in this session's namespace.
        name: The program, as a `[channel.<name>]` row names it.
        cwd: Where its program runs, and so which machine: a `remote://<name>/<absolute path>` there (a peer's own leading `/` doubles the separator: `remote://name//home/x`), a bare or omitted one the session's own directory. A relative directory is read from the session's directory.
        persistent: `true` keeps the channel after command exit or a successful `until` match; without it either event ends the channel. Timeout and interruption never end it. Read only at startup; later calls inherit it.
        detached: `true` starts a channel no stop of this server ends (`cancel`, a signal, the server closing); a later start adopts it. The harness still lists, reads, writes, notices and ends it. Read only at startup; stays for the channel's life.
        session: Session that owns it. Omitted is the caller's own session.
    """
    return _run(
        "new_channel",
        name=name,
        cwd=cwd,
        id=id,
        persistent=persistent,
        detached=detached,
        session=session,
    )


def new_channel_id(prefix: typing.Optional[Path] = None, session: typing.Optional[Session] = None):
    """A channel name nobody holds: the first `<prefix>/<n>` in this session that is free. Ask here before `new_channel`, which refuses a name already in use.

    Args:
        prefix: The namespace to mint in: the id is `<prefix>/<n>` for the smallest free n. Omitted is `/channel`.
        session: Session whose channels decide what is taken. Omitted is the caller's.
    """
    return _run("new_channel_id", prefix=prefix, session=session)


def input_channel(
    id: Channel,
    input: typing.Annotated[str, "input"],
    session: typing.Optional[Session] = None,
    wait: typing.Optional[typing.Annotated[int, "ms"]] = None,
    until: typing.Optional[typing.Annotated[str, "text"]] = None,
):
    """Write a line into a channel and answer with the part of what it said that nobody had read. A non-persistent channel ends after command exit or a successful `until` match; timeout and interruption leave it running.

    Args:
        id: The channel to write into.
        input: The words to write. A `[channel.<name>]` row decides the framing.
        session: Session that owns it. Omitted is the caller's own session.
        wait: How long to wait for the answer, in milliseconds. A limit on waiting, not on the program: what has not arrived stays unread for the next call. Defaults to 30000.
        until: A marker to stop at. The window ends before it, and `matched` says whether it was there.
    """
    return _run(
        "input_channel",
        id=id,
        input=input,
        session=session,
        wait=wait,
        until=until,
    )


def ls_channel(path: typing.Optional[Channel] = None, session: typing.Optional[Session] = None):
    """List a session's channels: the name each one is called, what it runs, and how much of what it said nobody has read.

    Args:
        path: The channels whose name starts this way. Omitted is every channel the session has.
        session: Session whose channels to list. Omitted is the caller's own session.
    """
    return _run("ls_channel", path=path, session=session)


def del_channel(path: typing.Optional[Channel] = None, session: typing.Optional[Session] = None):
    """End a channel's program and forget the name, and do the same for every channel under that path. A channel that had already ended is only forgotten.

    Args:
        path: Channel to end, or the path whose channels all go.
        session: Session that owns it. Omitted is the caller's own session.
    """
    return _run("del_channel", path=path, session=session)


def rename_channel(id: Channel, new_id: str, session: typing.Optional[Session] = None):
    """Give a channel another name. Nothing on disk moves: the name is this server's, not a path.

    Args:
        id: The name it has now.
        new_id: The name it takes.
        session: Session that owns it. Omitted is the caller's own session.
    """
    return _run("rename_channel", id=id, new_id=new_id, session=session)


def get_trajectory(
    range: typing.Optional[typing.Annotated[Range, "begin:end"]] = None,
    session: typing.Optional[Session] = None,
    replay: bool = False,
):
    """Read the transcript: a range of row indexes, oldest first, as `{index, event}` -- each event the one the row was published as; a row that is not stored yet has no `index`.

    Args:
        range: Which rows, as a closed range of row indexes: `-1` the newest row, `-5:` the newest five, `5:10` rows 5 through 10, `:10` the first ten, `5:` from 5 on. A negative number counts from the end; both ends inclusive, a missing end means the newest, and a range past the end is just the rows that exist. Omitted is the whole transcript.
        session: Session to read. Omitted is the caller's own session.
        replay: `true` sends the transcript as a window draws it: the rows a window shows, the operator's own messages as their own lines, and the answer still being written. A window that reconnected asks this way; a person reading asks without it.
    """
    return _run(
        "get_trajectory", range=range, session=session, replay=replay
    )


def ls_outline(session: typing.Optional[Session] = None):
    """Read the session's history outline: one node per turn that ended with a final answer, in turn order. A node names the transcript row of the turn's last assistant text row (`index`), the turn number, the answer's first non-empty line (`label`), and whether the operator marked it as a key node (`marked`). The window draws these beside the events; a click on a node jumps to its row.

    Args:
        session: Session whose outline to read. Omitted is the caller's own session.
    """
    return _run("ls_outline", session=session)


def set_outline_mark(
    index: int,
    session: typing.Optional[Session] = None,
    marked: bool = True,
):
    """Mark or unmark one history outline node as a key node. The mark is server state, shared by every client of the server; key nodes are listed in the outline's own section.

    Args:
        index: The transcript row of the node's final answer: the node's identity.
        session: The session whose outline node this marks. Omitted is the caller's own session.
        marked: True marks the node as key, False unmarks it. Omitted is true.
    """
    return _run("set_outline_mark", index=index, session=session, marked=marked)


def mark_path(
    path: typing.Optional[SessionPath] = None,
    marked: bool = True,
):
    """Pin or unpin one path. A marked path and every session under it are drawn in the list's own bottom section as a tree, and the archive sweep never moves a session the path covers out of the live database. The path need not name a session: a group nothing sits under yet is a path like any other.

    Args:
        path: The path to pin or unpin; a session's name or a prefix of one. Omitted is the caller's own session's path.
        marked: True pins the path, False unpins it. Omitted is true.
    """
    return _run("mark_path", path=path, marked=marked)


def clone_session(
    source: Session,
    dest: typing.Annotated[str, "name"],
    dream_of: bool = False,
):
    """Copy a session's transcript into a name that is free, row for row, at the same `index`. The copy reads exactly as the source does; a turn it runs later is its own.

    Args:
        source: The session to copy. It keeps its own rows: a clone reads the source, it does not take anything away.
        dest: The name the copy takes. It must be free: a copy that joined an existing transcript would be two conversations under one name.
        dream_of: True marks the copy as a dreamer: its true turn end discards it, so it must never delete itself mid-turn.
    """
    return _run("clone_session", source=source, dest=dest, dream_of=dream_of)


def sync_session(
    id: Session,
    trajectory: typing.Optional[typing.Annotated[Range, "begin:end"]] = None,
):
    """Re-send a session's state as deltas after its rows were written directly: the session row, then each row in the range as the event it was published as, then where the transcript ends. A stamp that moved backwards is a cut, which a window answers by forgetting and refilling.

    Args:
        id: The session to re-sync. Its rows are already written; this only tells every window what changed.
        trajectory: Which rows to re-send, as a closed range of row indexes: `-5:` the newest five, `5:10` rows 5 through 10, `5:` from 5 on. A negative number counts from the end; both ends inclusive. Omitted is the whole transcript.
    """
    return _run("sync_session", id=id, trajectory=trajectory)


def list_skills(session: typing.Optional[Session] = None):
    """Every skill a session can open, for a front-end's completion: `name` is what a skill call's `skill` and `@skill(...)` take, `path` is the `SKILL.md` it names, and `bucket` says which root it came from.

    Args:
        session: Whose skills: its directory is the `project` layer, and the machine it stands on decides whether that layer is read at all. Omitted is the caller's own session.
    """
    return _run("list_skills", session=session)


def ls_skill(path: typing.Optional[Skill] = None, session: typing.Optional[Session] = None):
    """List the skills a session can open, one row per skill, under `path`. A row's `id` is the skill's own name, and `bucket` says which layer it came from: `session` for the session's own imports, `project` for the checkout's own, `harness` for the home's, `general` for the machine's. A path is either a skill's name or a bucket's word, so `ls_skill harness` is every skill the home installed and no path is every skill there is.

    Args:
        path: Where to look: a skill's name, or a bucket's word (`session`, `harness`, `general`, `project`), or nothing for all of them. Matched by component, so `har` matches nothing.
        session: Whose skills: its directory is the `project` layer, and the machine it stands on decides whether that layer is read at all. Omitted is the caller's own session.
    """
    return _run("ls_skill", path=path, session=session)


def import_skill(
    path: Path,
    name: typing.Optional[typing.Annotated[str, "name"]] = None,
    session: typing.Optional[Session] = None,
):
    """Import a skill at any path into this session's own namespace: the directory must hold a readable SKILL.md. The import is a row of this session only -- it shadows an installed name here and nowhere else, and `del_skill` takes it back. A second import of the same name states it again with the new path.

    Args:
        path: The directory holding SKILL.md, in any path spelling: a bare path is read where the session stands, `remote://<name>/<absolute path>` on that machine (so a peer's own `/home/x` is `remote://name//home/x`).
        name: The address the import answers to. Omitted is the name the header declares, else the directory's own.
        session: Whose namespace the import enters. Omitted is the caller's own session.
    """
    return _run("import_skill", path=path, name=name, session=session)


def del_skill(name: typing.Annotated[str, "name"], session: typing.Optional[Session] = None):
    """Remove one import from this session's namespace. Installed layers are untouched: a name the import shadowed resolves to the installed skill again. `ls_skill session` lists what can be removed.

    Args:
        name: The import's own address, as `ls_skill session` spells it.
        session: Whose namespace the import leaves. Omitted is the caller's own session.
    """
    return _run("del_skill", name=name, session=session)


def live_compact(
    settled: typing.Annotated[str, "text"],
    next: typing.Optional[typing.Annotated[str, "text"]] = None,
    continue_: bool = True,
    session: typing.Optional[Session] = None,
):
    """Fold the transcript at this call in cut mode: `settled` accumulates, `next` is the open work cut at the next checkpoint. A tool call is one invocation surface; the model reaches it through gongga_cli.

    Args:
        settled: The closed record of what a later turn cannot recover: decisions, paths, identifiers, facts. Accumulates across checkpoints; keep it short.
        next: The tasks still to do, stored as a user turn after the checkpoint and cut at the next one. Omit when nothing is open.
        continue: False writes the checkpoint without starting another request; omitted is true.
        session: The session it runs as; omitted is the caller's own.
    """
    return _run(
        "live_compact",
        settled=settled,
        next=next,
        session=session,
        **{"continue": continue_},
    )


def memorize(
    summary: typing.Annotated[str, "text"], session: typing.Optional[Session] = None
):
    """Commit a mask checkpoint: summarize the segment since the previous checkpoint without cutting the canonical tape. Reached through gongga_cli.

    Args:
        summary: A short summary of the segment: decisions, paths, identifiers, facts. The original span stays on the tape but becomes masked after the commit.
        session: The session it runs as; omitted is the caller's own.
    """
    return _run("memorize", summary=summary, session=session)


def recall(
    ids: typing.Annotated[list[str], "id"], session: typing.Optional[Session] = None
):
    """Unmask the original spans of memory blocks in mask mode, by id. The harness bounds the unmasked set and reports automatic displacement. Reached through gongga_cli.

    Args:
        ids: Memory ids returned by memorize, in the order they take effect.
        session: The session it runs as; omitted is the caller's own.
    """
    return _run("recall", ids=ids, session=session)
