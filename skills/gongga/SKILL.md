---
name: gongga
description: Gongga's agent-facing control interface -- native server commands with their exact arguments and callable examples, the `gongga_cli` / `gongga-cli` / Python doors, caller and mode boundaries, and the `ask` convenience that delivers a question to another session and brings its turn's answer back. Read it before driving a session, channel, subscription, trajectory, or the server itself.
compatibility: the command schemas need nothing but the server; Python and `ask` need Python 3, the client at <home>/ship/skills/gongga/gongga.py, and the session context the harness exports (`$GONGGA_SESSION`, which a skill runner sets)
---

# Gongga: the agent's control interface

This is the single reference for the doors an agent uses to control Gongga: its own
turn and the turns of others, sessions, channels, trajectory, events, goals, state, and
the server process. The command sections list the arguments the server publishes
(`crates/server/src/commands.rs`, `server_catalog`) and a `gongga-cli` call for each.

It is not a second copy of SPEC: naming, `config` shapes and the last word on meaning
are SPEC's (`## Server Cmd`, `## Exec Permission`). Parallel work is the `subagent`
skill, replacing the server is the `evolve` skill, and `ls_skill` plus a skill call's
`skill` field are the `skill` skill's subject.

## Start here

| what you need | door | where its contract is |
|---|---|---|
| run a native server command from a model | the `gongga_cli` tool, or a configured tool row named after the command | the command sections below |
| run the same command from a shell | `gongga-cli '<json>'` | the same command sections |
| call Gongga from Python | `import gongga`; `connect()`, `call(...)`, or a catalog method | "The Python client inside a script", below |
| call a package skill function | `Cmd.skill` with the function name and keyword arguments | the `skill` skill |
| ask another session and receive its turn's answer | this skill's `ask(target, question)` | "The one convenience: `ask`", below |

Native server commands are command-layer operations, not entries in the tool list. A
model reaches them through `gongga_cli` or a configured named tool. That tool call is
still a tool call, so `chat` refuses it before lookup; the command's own semantics do not
widen the session's mode.

## Modes and permission boundaries

- **`all`** runs programs as the server's user. The harness still refuses a command
  shape that looks like a recursive delete of the home it runs in; that guard is a
  shape match and can be wrong in either direction.
- **`read`** is a write restriction, not a confidentiality boundary. On Windows its
  programs run with a write-restricted Low-integrity token and write-shaped tools are
  refused. Reads remain this user's reads, including SSH private keys and the home key;
  sockets and process visibility are not confined. A platform without this launcher
  refuses `read` instead of running unrestricted.
- **`chat`** refuses every tool call before lookup or execution and leaves the stored
  tool head unchanged. Native server commands are not tools, but any tool used to
  reach one is still refused.
- A session's mode is its `SessionConfig.mode`. Any caller that can run the command may
  set any session's mode: a mode is a tool permission, not a role, so a `read` or `chat`
  orchestrator still configures sessions and the harness.
- A channel on a peer runs as that peer's connecting user; the Windows restricted-token
  request does not cross the link.

Every mode change appends one explanatory notice after the stored head; it never
re-renders that head. SPEC `## Exec Permission` is the final contract.

## The rest of the surface

The command sections below are the detailed reference for the commands a session
uses to drive itself. These neighboring doors own the rest of the native catalog;
use their manuals rather than guessing a second shape here:

| area | door |
|---|---|
| discover, import and remove skills | the `skill` skill; `ls_skill`, `import_skill`, `del_skill` |
| parallel work and child sessions | the `subagent` skill |
| context handoff | the `handoff` skill |
| provider failures, roster and keys | the `providers` skill; `update_providers` |
| remote workspaces | the `remote` skill; `update_remotes` |
| shipped content, config, community content and catalogs | `update_ship`, `update_config`, `update_agents`, `update_skills` |
| live compaction and memory masks | the `live_compact`, `memorize` and `recall` tools |
| wall-clock jobs | `set_schedule`, `ls_schedule`, `del_schedule` in SPEC `## Server Cmd` |
| keepalive and raw provider recording | `mute_keepalive`, `set_raw_sse` |
| server replacement | the `evolve` skill; `request_evolve` |

## The commands, by subject

| subject | commands |
|---|---|
| a turn | `send_message`, `interrupt_session`, `cancel` |
| sessions | `new_session`, `set_session`, `del_session`, `ls_session`, `clone_session`, `sync_session`, `mark_path` |
| channels | `new_channel`, `new_channel_id`, `input_channel`, `ls_channel`, `rename_channel`, `del_channel` |
| reading | `get_trajectory`, `ls_outline`, `set_outline_mark`, `events` |
| subscriptions | `subscribe`, `ls_subscription`, `del_subscription`, `trigger_event` |
| goals | `set_goal`, `ls_goal`, `del_goal` |
| state | `set_state`, `get_state`, `ls_state`, `del_state` |
| paths | `list_paths` |

## How a command is called, and how its arguments are written

Four doors, one catalog:

1. **The `gongga_cli` tool** -- one tool that takes the command itself: call it with
   `cmd`, SPEC's `Cmd`, `{"name": "<cmd>", "args": {...}}`. The schema of what you are
   running is this file's, not the tool list's, and the server runs it with your session
   as the asking one. This is the door to reach for by default:

   ```json
   {"cmd": {"name": "ls_channel", "args": {"path": "/"}}}
   ```

2. **A tool call named after the command** -- a `[tool.<name>]` row the config offers by
   that command's own name. The schema is not in the tool list; it is in this file. The
   server routes the name to the command layer and runs it with your session as the
   asking one.
3. **`gongga-cli '<json>'`** in a shell -- one JSON Cmd, `{"name": "<cmd>", "args":
   {...}}`. It prints one JSON line: the `cmd_result` envelope whose `v.event` is
   `{ok, result}`. Exit: `0` ran, `1` the server refused, `2`
   the line itself was wrong, `3` nothing answered.
4. **Python** -- `server.call("<cmd>", **arguments)`, one `Reply` per call. "The Python
   client", below.

**In the JSON form an argument is spelled by name, always.** The distinction between a
*named* argument (`--message <text>`) and a *positional* one (`<path>`) belongs to the
command line a person types in a window: there, positional arguments bind in the order
published, then named ones as `--name value`. The examples here are JSON, so neither
order nor spelling can go wrong.

**An argument is the JSON value its type says.** A boolean is `true`, a count is `70`,
an object stays an object -- `config` and a subscription `cmd` are objects, not JSON
text. A stated `null` is the empty value of that type (no remote, no directory, no
count) and is a different instruction from leaving the argument out, which takes its
default.

**`session` defaults to the caller.** SPEC writes `session: Session = caller()`: a window
fills a missing one from its sticky `session` entry (`set_sticky --type session --value
<name>`), and `gongga-cli`, `server.call` and the two tool doors pass the session the call
was run from (`$GONGGA_SESSION`). A call that names a session acts on that one.

**The server checks required arguments before it runs the command** and refuses with the
missing names: `send_message is missing required argument(s): session`. An argument the
catalog does not declare is refused with the names it does take: a session setting
outside `config` is named as not an argument, and `session settings belong in --config`.

**A path takes what is under it, by components.** Sessions, channels and subscriptions
are named by paths: `work/a` is under `work`, and `workab` is not. An empty path means
"every one" wherever a path is a filter.

## Sessions

### `send_message` -- put a message into a session and run a turn

| argument | spelling | required | meaning |
|---|---|---|---|
| `message` | named (`--message`) | yes | the text, with `@file(...)`, `@multimodal(...)`, `@skill(...)` resolved once before it is stored |
| `session` | named (`--session`), kind `session` | yes | the target; there is no implicit default, not even the caller |

A free session starts a turn now (`message accepted by <name>`). A session already
running gets the message at its next step boundary and is told to stop waiting
(`message queued for <name>; the running command has been told to stop waiting`). While
the server is stopping, the message is recorded for the next start instead.

```bash
gongga-cli '{"name":"send_message","args":{"session":"work/child","message":"the fix is in crates/server"}}'
```

### `new_session` -- start a session under a name nobody holds

| argument | spelling | required | meaning |
|---|---|---|---|
| `id` | named (`--id`), kind `session`, sticky | yes | the name; a path, rendered as a hierarchy |
| `config` | named (`--config`) | no | SPEC's `SessionConfig` as one JSON object |

SPEC's `new_session` is `set_session` that refuses a name already taken: refusing a name
in use is what the command means, and the refusal is explicit -- it never joins the other
session's trajectory.

#### The `config` object

One JSON object, SPEC's `SessionConfig`:

```json
{
  "model_config": {
    "model": {"provider": "deepseek-official", "model": "deepseek-flash"},
    "thinking": "high",
    "ctx_limit": "70%",
    "cache_tier": "1h"
  },
  "workspace": {"cwd": "C:/resource/gongga"},
  "dream": true,
  "harness_control": true
}
```

| field | takes | notes |
|---|---|---|
| `model_config.model` | `{provider, model}`, or `{"model": "<provider>/<model>"}` | flattened to the `provider/model` path the session row stores; a provider with no model is refused, a model with no provider is looked up in the roster, which takes the first provider that has it |
| `model_config.thinking` | a level the model declares, or `default` | checked against the model this session runs on, so a typo fails now; `default` clears an earlier level |
| `model_config.ctx_limit` | `"70%"`, `"70"`, or `0` | percent of the model's context window; `0` means never notice. Needs the model to declare a window |
| `model_config.cache_tier` | a tier the model declares, or `none` | validated against the roster entry, so a tier from another provider is refused here |
| `workspace.cwd` | a path | says both where the session works and which machine: `remote://<name>/<absolute path>` puts it on that peer (a peer's own leading `/` doubles the separator: `remote://name//home/x`), a bare or `remote://local/<absolute path>` one on this machine — read on the machine it lands on, so moving to another machine does not carry the source's directory |
| `dream` | `true` / `false` | SPEC's `dream`: send a message at the step boundary when the cache's life is nearly over. Ordinary sessions default to `false`; server-created monitors default to `true` |
| `mode` | `"all"`, `"read"` or `"chat"` | SPEC's `mode`: which tools the session may run. `all` (the default) runs them as this server; `read` starts programs write-restricted; `chat` refuses every tool call. Any caller may set any mode |
| `harness_control` | `true` / `false` | default `true`. When `false`, harness commands may only affect this session namespace and its descendants; other sessions, channels, goals, schedules, instance state and server-wide commands are refused. Skill functions marked `harness_control=true` are refused when they have no `session` parameter; functions marked `false` remain callable. A function with a `session` parameter uses namespace containment instead: targets inside the caller namespace are allowed, targets outside are refused. A restricted session cannot grant itself `true` |

Every field is optional, at every level. For `new_session` an omitted field takes the
configured default; for `set_session` (next) it keeps what the session already had.

```bash
# a fresh session on my own model, in this checkout
gongga-cli '{"name":"new_session","args":{"id":"work/child","config":{"model_config":{"model":{"provider":"deepseek-official","model":"deepseek-flash"},"ctx_limit":"70%"},"workspace":{"cwd":"C:/resource/gongga"}}}}'
```

```bash
# read only: the account's own refusals, plus the tools'
gongga-cli '{"name":"new_session","args":{"id":"work/reader","config":{"mode":"read"}}}'
```

### `set_session` -- create the session if it does not exist, and apply settings

| argument | spelling | required | meaning |
|---|---|---|---|
| `id` | named (`--id`), kind `session`, sticky | yes | the session to create or re-tune |
| `config` | named (`--config`) | no | SPEC's `SessionConfig`, as a **delta**: omitted fields are kept |

What the command actually applies is a flat set of settings, and `config` is flattened
into exactly those (`crates/server/src/session_config.rs`); the flat names are internal
to that conversion, and a root argument other than `id` and `config` is refused.

Three rules that make the delta safe:

- **An omitted argument is a decision, not a default.** The session keeps what it had,
  at every level of the object.
- **`none` is a statement.** `cache_tier: "none"` clears it; leaving it out keeps it.
- **Writing a model re-defaults what belongs to a model.** A new model re-resolves the
  thinking level and validates the cache tier against itself.

Workspace changes are moves, not edits. A `cwd` is read on the destination's side, and a
`cwd` that names a machine is what moves the session there: `remote://build//home/build/x`
lands it on `build` in that directory, and a bare one keeps the machine it records. A move
asked for while a turn is running is queued and happens when that turn ends
(`move_pending` in the answer says so). Every mode change injects one notice the agent reads at its next step boundary,
and `read` -> `all` also opens the live-compact checkpoint SPEC asks for. The notice
is appended after the stored head: `chat` leaves that head unchanged and refuses
every tool call where it runs, with the refusal carrying the reason. Any caller may
set any session's mode: a mode is a tool permission, not a role.

The answer is:

```json
{"session": "work/child", "move_pending": false, "cwd": "C:/resource/gongga",
 "remote": null, "model": "deepseek-official/deepseek-flash", "context_limit": 70,
 "thinking_effort": "high", "mode": "all"}
```

```bash
gongga-cli '{"name":"set_session","args":{"id":"work/child","config":{"model_config":{"thinking":"low"},"dream":false}}}'
```

```bash
# mode is a SessionConfig field like any other
gongga-cli '{"name":"set_session","args":{"id":"work/child","config":{"mode":"read"}}}'
```

### `del_session` -- delete a session and everything under that path

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | named (`--path`), kind `session` | yes | one session, or a directory whose sessions all go |

Deletes the session's channels (their programs end), its background jobs, its
subscriptions, its pending task rows and its trajectory. A running turn is interrupted
first, so nothing is left owing a reply. A path deletes every session below it and
answers `deleted N session(s) under "<path>": ...`; a row it could not delete makes the
call a refusal (`ok=false`) with `N session(s) were left in place` naming each one.

```bash
gongga-cli '{"name":"del_session","args":{"path":"work/child"}}'
```

### `ls_session` -- list sessions by the prefix of their name

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | positional | no | the name prefix; omitted is every session |

No session argument: this is the server's whole list. The answer is a JSON array,
one row per session:

```json
[{"name": "work/child", "status": "Idle", "model": "deepseek-official/deepseek-flash",
  "cwd": "C:/resource/gongga", "context_limit": 70, "thinking_effort": "high",
  "created_at": "...", "updated_at": "..."}]
```

`status` is the server's own word for the session's turn and is what a waiter reads to
tell "still running" from "finished".

```bash
gongga-cli '{"name":"ls_session","args":{"path":"work/"}}'
```

### `clone_session` -- copy a trajectory into a free name

| argument | spelling | required | meaning |
|---|---|---|---|
| `source` | named (`--source`), kind `session` | yes | the session to copy; it keeps its own rows |
| `dest` | positional (`<dest>`) | yes | the name the copy takes; it must be free |

Row for row at the same `index`, so the copy reads exactly as the source does; its next
turn is its own. Row count and the last `index` are in the answer.

```bash
gongga-cli '{"name":"clone_session","args":{"source":"mentor","dest":"work/mentor-copy"}}'
```

### `sync_session` -- re-publish a session after its rows were written directly

| argument | spelling | required | meaning |
|---|---|---|---|
| `id` | named (`--id`), kind `session` | yes | the session whose state is re-sent |
| `trajectory` | positional (`<trajectory>`) | no | closed row range such as `-5:`, `5:10`, or `5:`; omitted is the whole transcript |

The rows are already durable. This republishes the session row, each requested row as
the event it was originally published as, and finally the transcript's end stamp. A stamp
that moved backwards is a cut: a window forgets what it drew and refills. A failed re-send
is a report, not an undo.

```bash
gongga-cli '{"name":"sync_session","args":{"id":"work/child","trajectory":"-5:"}}'
```

### `interrupt_session` -- stop the turn one session is running

| argument | spelling | required | meaning |
|---|---|---|---|
| `id` | positional (`<id>`), kind `session` | yes | whose turn stops |

A tool that is waiting returns early with a result, the stream stops, and everything
received is kept in the context. Nothing is owed to the next start: continuing a turn is
`cancel`'s flag, not this one's. Channels (background programs) keep running. An idle
session answers `is idle`; one that exists but is not running answers that there is
nothing to interrupt, which is still success.

```bash
gongga-cli '{"name":"interrupt_session","args":{"id":"work/child"}}'
```

### `cancel` -- interrupt every turn and shut the server down

| argument | spelling | required | meaning |
|---|---|---|---|
| `keep_alive` | named (`--keep_alive`) | no | `true` leaves every channel's program running for the next start to adopt |

This is the **server's** stop, not your turn's: every running turn is interrupted, the
stop is announced on the stream, and the process goes away.

- A session that is **not waiting** is flagged so the next start continues that turn.
- A session that **is waiting** is flagged to resume waiting for the time that is left.
- Without `keep_alive`, every channel's program is ended with the server. With it, they
  are detached and adopted on the next start; one that cannot be adopted produces a
  channel-end notice.

Background jobs a tool started (the detached ones) are released by this stop: they are
processes of their own, they outlive the server, and the next start adopts them. Any
other stop -- a signal, a killed process -- ends every one it started.

SPEC's rule that matters for you: the flag is all a restart gets. Nothing appends "you
were interrupted, continue", so anything the next start must know has to be in the
trajectory (a `send_message` to yourself) or in a file it will read.

```bash
gongga-cli '{"name":"cancel","args":{"keep_alive":true}}'
```

## Goals

A goal is a standing instruction one session keeps answering until somebody stops it:
SPEC's `## Goal`. The server starts the next turn for you every time one ends, so a goal
you never pause is a loop.

### `set_goal` -- give a session a standing instruction, or change its state

| argument | spelling | required | meaning |
|---|---|---|---|
| `prompt` | named (`--prompt`) | no | the standing instruction; omitted re-states only the state of the goal already there |
| `session` | named (`--session`), kind `session` | no | whose goal; omitted is the caller's own |
| `paused` | named (`--paused`) | no | omitted is `false`: the goal runs, and a paused one continues at once. `true` keeps the prompt and starts no turn |

A goal has two states, `running` and `paused`, and one of each per session. `paused` is
the switch; there is no token count and no look at how long it has run.

The switch is written on every call and defaults to `false`, so a `set_goal` that says
nothing about it asks for a running goal -- it does not leave a paused one paused.

**Pause it when the goal is done, or when you are blocked.** Those are the two answers the
goal notice asks for, and a turn that ends without pausing the goal starts another one.

Three things pause a goal, and you can only cause the third:

1. the goal's turn failed -- a provider refusal, a dead endpoint;
2. `interrupt_session` on that session;
3. your own `set_goal --paused true`.

`cancel` does not pause: it continues the turn it cut on the next start, so the goal that
turn serves stays running.

```bash
gongga-cli '{"name":"set_goal","args":{"session":"work/impl","prompt":"port the mask tests to the new store"}}'
gongga-cli '{"name":"set_goal","args":{"session":"work/impl","paused":true}}'
gongga-cli '{"name":"set_goal","args":{"session":"work/impl","paused":false}}'
```

### `ls_goal` -- list goals under a path

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | positional | no | only goals of sessions under this path; omitted lists them all |

One row per goal, so a session with no goal is not a row:

```json
[{"session": "work/impl", "prompt": "port the mask tests to the new store",
  "state": "running", "updated_at": 1795886015923}]
```

### `del_goal` -- drop a session's goal

| argument | spelling | required | meaning |
|---|---|---|---|
| `session` | named (`--session`), kind `session` | no | whose goal; omitted is the caller's own |

The turns it already answered stay in the trajectory. Deleting the session deletes its
goal too.

```bash
gongga-cli '{"name":"del_goal","args":{"session":"work/impl"}}'
```

## State

What a skill keeps for itself: one JSON document per `(namespace, key)`, on a session
or on the instance (the home). The server owns the envelope and nothing of a skill's
schema -- a document's shape lives in the skill's own value and code -- and the rows of
a session are dropped with that session. A skill's namespace is `skill/<name>`, and the
runner exports the name to the package as `$GONGGA_SKILL`.

### `set_state` -- keep one JSON value under a namespace and a key

| argument | spelling | required | meaning |
|---|---|---|---|
| `namespace` | positional (`<namespace>`) | yes | the owner's space; a skill's is `skill/<name>` |
| `key` | positional (`<key>`) | yes | the row's name inside it, `/`-separated segments (`tabs/1`) |
| `value` | named (`--value`), JSON | yes | the document, as any JSON value |
| `session` | named (`--session`), kind `session` | no | the session the row belongs to; omitted is the caller's own |
| `instance` | named (`--instance`) | no | `true` keeps the row on the instance; `session` must not be named with it |
| `rev` | named (`--rev`) | no | write only while the row is at this rev; `0` writes only while the key is absent |

Every write bumps `rev` and the answer carries the new one. A `rev` that is not the
row's refuses the write instead of overwriting it: read again, then write.

```bash
gongga-cli '{"name":"set_state","args":{"namespace":"skill/subagent","key":"subagent_config","value":{"model_config":{"model":{"provider":"deepseek-official","model":"deepseek-flash"}}},"session":"main"}}'
```

### `get_state` -- one stored value

| argument | spelling | required | meaning |
|---|---|---|---|
| `namespace` | positional (`<namespace>`) | yes | the space to read from |
| `key` | positional (`<key>`) | yes | the row to read |
| `session` | named (`--session`), kind `session` | no | the session whose row it is; omitted is the caller's own |
| `instance` | named (`--instance`) | no | read the instance's row instead |

The answer is `{namespace, session, key, value, rev, updated_at}`. A key that
holds no row is refused with a sentence saying so.

```bash
gongga-cli '{"name":"get_state","args":{"namespace":"skill/subagent","key":"subagent_config","session":"main"}}'
```

### `ls_state` -- list the keys of one namespace

| argument | spelling | required | meaning |
|---|---|---|---|
| `namespace` | positional (`<namespace>`) | yes | the space to list |
| `prefix` | positional (`<prefix>`) | no | only keys at or under this path; omitted lists every key of the scope |
| `session` | named (`--session`), kind `session` | no | the session whose rows to list; omitted is the caller's own |
| `instance` | named (`--instance`) | no | list the instance's rows instead |

One row per key, as `{key, rev, updated_at}`, in key order.

```bash
gongga-cli '{"name":"ls_state","args":{"namespace":"skill/subagent","session":"main"}}'
```

### `del_state` -- drop a key, or a whole namespace for one scope

| argument | spelling | required | meaning |
|---|---|---|---|
| `namespace` | positional (`<namespace>`) | yes | the space to drop from |
| `key` | positional (`<key>`) | no | the key, or the path whose keys all go; omitted drops every key of the namespace in that scope |
| `session` | named (`--session`), kind `session` | no | the session whose rows to drop; omitted is the caller's own |
| `instance` | named (`--instance`) | no | drop the instance's rows instead |

```bash
gongga-cli '{"name":"del_state","args":{"namespace":"skill/subagent","key":"subagent_config","session":"main"}}'
```

## Channels

A channel is a program owned by a session: it outlives the turn, keeps its working
directory and environment, and is named by a path in the session's namespace
(`/bash/default`). The `exec` tool is the usual door; these commands are the same layer.

### `new_channel` -- start a program under this session

| argument | spelling | required | meaning |
|---|---|---|---|
| `id` | positional (`<id>`) | yes | the name it is called by: a path in this session's namespace |
| `name` | positional (`<name>`) | yes | the program: a path, or a name the config's `[channel.<name>]` rows know (that row supplies the spawn words) |
| `cwd` | named (`--cwd`) | no | where its program runs, and so which machine: `remote://<name>/<absolute path>` there (a peer's own leading `/` doubles the separator: `remote://name//home/x`), a bare or `remote://local/<absolute path>` one here or in the session's own directory |
| `persistent` | named (`--persistent`) | no | `true` keeps the channel after command exit or a successful `until` match; without it either event ends the channel |
| `detached` | named (`--detached`) | no | `true` starts a channel no stop of this server ends; a later start adopts it, and `del_channel` or `del_session` still ends it |
| `session` | named (`--session`), kind `session` | yes | the owner; the channel starts in that session's directory and environment |

A name already in use is refused -- `exec` speaks to that one. The answer carries the
pid. `cwd` is the call's whole statement about placement: a path that names a machine is
that peer, and one that names none is the session's own machine. There is no second
argument to disagree with it. `persistent` and `detached` are read only at startup and
stay for the channel's life: `detached = true` makes any stop of this server spare the
channel, and the harness still lists, reads, writes, notices and ends it.

```bash
gongga-cli '{"name":"new_channel","args":{"id":"/bash/default","name":"bash","session":"work/child"}}'
```

### `new_channel_id` -- a channel name nobody holds

| argument | spelling | required | meaning |
|---|---|---|---|
| `prefix` | positional | no | the namespace to mint in: the id is `<prefix>/<n>`; omitted is `/channel` |
| `session` | named (`--session`), kind `session` | no | whose channels decide what is taken; omitted is the caller's |

`new_channel` refuses a name in use, so a caller that must start a channel under a fresh
name asks here instead of making one up: the server is the only party that can say what the
session already holds. `<n>` is the smallest integer whose `<prefix>/<n>` is free, so the
answer is stable until a channel of that name exists.

The answer is the name and its session: `{"id": "/probe/1", "session": "work/child"}`.

```bash
gongga-cli '{"name":"new_channel_id","args":{"prefix":"/probe"}}'
```

### `input_channel` -- write a line in, read the unread part of what comes back

| argument | spelling | required | meaning |
|---|---|---|---|
| `id` | positional (`<id>`) | yes | the channel to write into |
| `input` | positional (`<input>`) | yes | the words; the `[channel.<name>]` row decides how a line is framed |
| `session` | named (`--session`), kind `session` | yes | the owner |
| `wait` | named (`--wait`) | no | milliseconds to wait for output, default `30000`; a limit on waiting, not on the program |
| `until` | named (`--until`) | no | a marker to stop at; the window ends before it |

The answer is SPEC's `Result`:

```json
{"id": "/bash/default", "output": "...", "time": "0.412s", "matched": false, "exit": null}
```

What did not arrive stays unread for the next call. `matched` says whether `until` was
there, and `exit` is the program's exit status once it has ended.

```bash
gongga-cli '{"name":"input_channel","args":{"id":"/bash/default","input":"ls","session":"work/child","wait":"5000","until":"$ "}}'
```

### `ls_channel` -- a session's channels

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | positional | no | a name prefix; omitted is every channel the session has |
| `session` | named (`--session`), kind `session` | yes | whose channels |

The answer is a JSON array: `id`, `session`, `program`, `remote` (the machine it runs on), `pid`, `dir`,
`started_at`, `ended_at`, `exit`, and `unread` (the lines nobody has read). Nothing
matching answers a sentence instead.

```bash
gongga-cli '{"name":"ls_channel","args":{"session":"work/child"}}'
```

### `rename_channel` -- give a channel another name

| argument | spelling | required | meaning |
|---|---|---|---|
| `id` | positional (`<id>`) | yes | the name it has now |
| `new_id` | positional (`<new_id>`) | yes | the name it takes |
| `session` | named (`--session`), kind `session` | yes | the owner |

Nothing moves on disk: the name is the server's namespace, not a path. A name already
taken is refused.

```bash
gongga-cli '{"name":"rename_channel","args":{"id":"/bash/default","new_id":"/bash/main","session":"work/child"}}'
```

### `del_channel` -- end a channel's program, and forget the name

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | positional (`<path>`) | yes | one channel, or a path whose channels all go |
| `session` | named (`--session`), kind `session` | yes | the owner |

A channel that had already ended is only forgotten, which is still success.

```bash
gongga-cli '{"name":"del_channel","args":{"path":"/bash/main","session":"work/child"}}'
```

## Reading

### `get_trajectory` -- a range of the trajectory

| argument | spelling | required | meaning |
|---|---|---|---|
| `range` | positional (`<range>`) | no | which rows, as `begin:end` over row indexes; omitted is the whole trajectory |
| `session` | named (`--session`), kind `session` | yes | whose trajectory |
| `replay` | named (`--replay`) | no | `true` sends it as a window draws it, the answer still being written included |

How a range reads:

| written | means |
|---|---|
| `5` | row 5 only |
| `5:10` | rows 5 through 10, both ends inclusive |
| `5:` | from row 5 to the newest |
| `:10` | the first ten |
| `-1` | the newest row |
| `-5:` | the newest five |

A row index starts at 1 and a negative one counts back from the tail, so `0` is a
typo either way and is refused. A range past the end is fewer rows, not an error. The
answer is the rows, oldest first, as `{index, event}`: each event the one the row was
published as, and a row the stream is still writing has no `index`.

`replay: "true"` is the window's reading: rows as a window draws them, the operator's
own messages as input lines, and the answer still being written. A person reading does
not need it; anything that waits for an answer does.

```bash
gongga-cli '{"name":"get_trajectory","args":{"session":"mentor","range":"-5:"}}'
```

### `ls_outline` -- the session's history outline

| argument | spelling | required | meaning |
|---|---|---|---|
| `session` | named (`--session`), kind `session` | yes | whose outline |

One node per turn that ended with a final answer, in turn order: `turn`, `index`
(the transcript row of the turn's last assistant text row), `label` (the answer's
first non-empty line) and `marked` (whether the operator pinned the node as a key
node). The nodes are the session's `turn_end` records; a turn that ended without an
answer, or one recorded before the outline, states no node. The window draws the
outline beside the events and jumps to a node's row on a click; the key marks are
server state, shared by every client of the server.

```bash
gongga-cli '{"name":"ls_outline","args":{"session":"mentor"}}'
```

### `set_outline_mark` -- pin one outline node as a key node

| argument | spelling | required | meaning |
|---|---|---|---|
| `index` | named (`--index`), kind `int` | yes | the transcript row of the node's final answer |
| `session` | named (`--session`), kind `session` | no | whose outline node; omitted is the caller's session |
| `marked` | named (`--marked`), kind `bool` | no | `true` marks, `false` unmarks; omitted is `true` |

The mark is a row of `outline_marks`, server state: every client sees the same key
nodes, and the mark outlives a connection because the row it names is append-only.

```bash
gongga-cli '{"name":"set_outline_mark","args":{"session":"mentor","index":42,"marked":true}}'
```

### `mark_path` -- pin a path out of the archive

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | named (`--path`), kind `session` | no | the path to pin; omitted is the caller's own session's path |
| `marked` | named (`--marked`), kind `bool` | no | `true` pins, `false` unpins; omitted is `true` |

A mark is a path and never a session's own column: marking `work` marks `work/main`
and everything else under `work`, and the path need not name a session at all. The
marked path and every session under it are drawn in the session list's fixed bottom
section as a tree, and the archive sweep never moves a session a marked path covers
out of the live database into `archive.db`. The marks are server state, shared by
every client of the server and published in a greeting and in `ls_session`.

```bash
gongga-cli '{"name":"mark_path","args":{"path":"work","marked":true}}'
```

### `events` -- the server's event log as a cursor

| argument | spelling | required | meaning |
|---|---|---|---|
| `since` | named (`--since`) | no | rows after this log id, exclusive; omitted is from the beginning |
| `kind` | named (`--kind`) | no | only this kind, e.g. `turn_end`, `tool_result`, `step_timing` |
| `session` | named (`--session`), kind `session` | no | only rows about this session; rows that belong to no session are then left out |
| `limit` | named (`--limit`) | no | at most this many rows, oldest first; default `200`, at most `5000` |

The answer is the rows, oldest first, as `{index, event}`: each event a log record
`{id, index, session, kind, payload, at}`. Continue by passing the `id` you last saw as
`since`. There is no live tail here: a wait on what happens next is a `subscribe`.

```bash
gongga-cli '{"name":"events","args":{"since":"4711","kind":"turn_end","session":"work/child"}}'
```

## Subscriptions

A subscription names a pattern over events and the commands a match runs, in order. Arming
one answers at once; it never waits for a match.

### `subscribe` -- arm a subscription

| argument | spelling | required | meaning |
|---|---|---|---|
| `pattern` | positional (`<pattern>`) | yes | an unanchored regular expression over event names |
| `cmds` | positional (`<cmds>`) | yes | what a match runs, in order: one command, or a list of them. Each is a name, or the whole call as an object |
| `session` | positional | no | the session a match runs in; omitted is the calling session |
| `id` | named (`--id`) | no | the name it is armed and dropped by; arming a name again replaces what it held. Omitted is a free name, reported in the answer |
| `persistant` | named (`--persistant`) | no | `true` keeps it armed after a match, so every later match is news too; without it one match is the whole subscription |

The pattern is matched against an event's name -- a log row's `kind`, or one of the
stream's own names (`status`, `usage`, `sessions`, `log`, `cmd_result`) -- and against
`name:session` when the event is about a session, so `turn_end:work/child` is that one
session's turn ending. Anchors are yours to write: `^turn_end$` is exactly one name.

`persistant` is spelled this way in the argument and in `ls_subscription`'s answer; it
is not a typo to correct.

The answer:

```json
{"id": 3, "session": "work/child", "subscription": "done",
 "event": "turn_end:work/child", "cmds": ["send_message"], "persistant": false}
```

```bash
gongga-cli '{"name":"subscribe","args":{"pattern":"^turn_end:work/child$","cmds":[{"name":"send_message","args":{"session":"work/parent","message":"child finished:"}}],"id":"done"}}'
```

A match runs the commands in the named session through the same layer a tool call uses,
so anything in this file can be one. **The first refusal stops the rest**: a list is a
sequence, not a batch, so a later command may count on the earlier ones having run. The
`subscription` log row says how far it got (`ran`) as well as what stopped it.

**A string argument may name a field of the matched event.** `{event.answer}`,
`{event.outcome}`, `{event.session}`, `{event.name}`: the server puts the value there
before the command runs, so one `send_message` can carry what happened. A log row's
free-form fields sit at that level (`{event.answer}`, never `{event.payload.answer}`), and
the envelope's own keys (`id`, `index`, `kind`, `at`) are there too. Nothing else is a
reference -- other braces and words reach the command as written -- and a field the event
does not have is a refusal that lists the fields it does have, rather than a message that
quietly says `{event.answer}` where the answer should be.

### `ls_subscription` -- a session's armed subscriptions

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | positional | no | a name prefix; omitted is every one the session has |
| `session` | named (`--session`), kind `session` | yes | whose subscriptions |

Unlike `subscribe` and `del_subscription`, this one has **no caller fallback**: the
session must be named, because it lists for somebody specified. The answer is a JSON
array: `subscription`, `pattern`, `persistant`, `action`.

```bash
gongga-cli '{"name":"ls_subscription","args":{"session":"work/child"}}'
```

### `del_subscription` -- drop one, or every one under a path

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | positional (`<path>`) | yes | the name it was armed by, or the path whose subscriptions all go |
| `session` | named (`--session`), kind `session` | no | the session that armed it; omitted is the calling session |

A path that matches nothing is a refusal, not silence.

```bash
gongga-cli '{"name":"del_subscription","args":{"path":"done","session":"work/child"}}'
```

### `trigger_event` -- publish an event under a name of your choosing

| argument | spelling | required | meaning |
|---|---|---|---|
| `event` | positional (`<event>`) | yes | the name it is published under; every pattern matching it fires |

The row lands in the event log like any other, which is how a matcher sees it. Its
payload is empty.

```bash
gongga-cli '{"name":"trigger_event","args":{"event":"work/child:built"}}'
```

## Paths

### `list_paths` -- one directory, on the machine its path names

| argument | spelling | required | meaning |
|---|---|---|---|
| `path` | named (`--path`) | no | what to list: `remote://<name>/<absolute path>` for a peer (a peer's own leading `/` doubles the separator: `remote://name//home/x`), bare or `remote://local/<absolute path>` for this machine; empty is where that machine's shell starts |

For a front-end completing a `cwd`; an agent reads its own shell's directories better by
running `ls` in it. The answer is `{path, entries: [{name, dir}, ...]}`, where `path` is
the one it was asked for.

```bash
gongga-cli '{"name":"list_paths","args":{"path":"C:/resource"}}'
```

## The one convenience: `ask`

**Another session -- a mentor, a parent -- holds what you have already forgotten.**
Searching again is that whole search paid twice; one question is one turn. `ask` is the
only thing this skill publishes, and it does the steps nobody remembers: it arms a one-shot
subscription on the mentor's `turn_end` whose command is a `send_message` back to the asker
carrying `{event.answer}` -- the turn's own words -- and sends the question with
`send_message`.

**Nothing waits.** Not this function, and not the turn that asked it: the call is over as
soon as the question is sent. When the mentor's turn ends, that subscription's
`send_message` lands in your trajectory with the answer in it, and the subscription is
spent. No channel, no script, no process of its own: the answer is a row the server
writes, so a restart still delivers it.

Why nothing blocks: waiting is the `wait` tool's, not a command's -- and a command that
blocks holds the turn it was asked in. Measured, an `ask` that polled the trajectory in its
own process held a turn for 97 s and was ended by the very message it was waiting for. An
earlier version of this skill waited in a channel for the same reason; a subscription can
now carry the answer itself, so the channel went away.

The message names the event row and the row the question was asked at. The subscription is
one-shot, so it fires on the first turn end after it was armed: a mentor that was already
in the middle of a turn ends that one first. `send_message` reaches it at a step boundary,
so it often answers there too -- when it does not, those two rows are how you tell which
turn you were handed.

```python
import gongga_skill    # the home's `gongga_skill.py`, the contract a package is run through
where = gongga_skill.run(SKILL_DIR, "ask", {"target": "mentor", "question": "how did I write the snapshot step?"})
# asked mentor; its turn end sends you the answer (subscription `sub3`).
# You can read it yourself any time: gongga-cli '{"name":"get_trajectory","args":{"session":"mentor","range":"512:"}}'
```

```bash
# the same call as a process: one JSON request on the contract's stdin
uv run --no-project python "$GONGGA_HOME/ship/skills/gongga/gongga_skill.py" <<'JSON'
{"skill": "<the directory this SKILL.md is in>", "function": "ask", "args": {"target": "mentor", "question": "how did I write the snapshot step?"}}
JSON
```

In a window, or in any shell the server started, the shorter form is one command:

```bash
A() { gongga-cli "{\"name\":\"ask\",\"skill\":\"gongga\",\"args\":{\"target\":\"$1\",\"question\":\"$2\"}}"; }
A mentor "how did I write the snapshot step?"
```

Both forms are the same call: a function name and its named parameters. There is no
flag parser anywhere in the path -- nothing after the name is read back as words.

- **Two named parameters, `target` and `question`.** Nothing is positional, so a
  mixed-up order is not a way to send a session name as the question; a wrong key is
  refused by name. The shared `session` argument selects the caller and is not a
  parameter of `ask`.
- **Ask something specific.** Say what you want answered and why now. "Is this fine?"
  earns one word; the step that has you stuck earns an answer.
- **No `timeout`, no `poll`.** There is nothing to time here: the subscription is armed and the call is over. Waiting, if you want to wait, is the `wait` tool's.
- **Refusal** raises `RuntimeError` with the reason -- the package runner prints it and
  exits 1 -- and takes back what it had already set up: a subscription armed for a question
  that never went out is dropped again.
- **A workspace on another machine still works.** The subscription is armed in your own
  session and the answer is a message, not a file: nothing is read on the other machine's
disk.

| what | where it comes from |
| --- | --- |
| the subscription | `^turn_end:<mentor>$`, anchored so a child's turn is not the mentor's, armed one-shot in **your** session so a match runs your own `send_message` |
| the answer | `{event.answer}` -- the turn's own last words, put there by the server before the command runs. Nothing is read back from a trajectory, so a truncated answer is not a case |

What arrives is one message, and its first line says which turn it was:

```
mentor ended a turn (event row 9173); the question was asked at row 9160:

<what it said>
```

If the row is older than the question's, the mentor was mid-turn when you asked and that
turn ended first: its answer may be in the turn that follows. Read the trajectory
(`gongga-cli '{"name":"get_trajectory","args":{"session":"mentor","range":"<that row>:"}}'`) or ask again.

## Runtime layout

This directory is both the public `gongga` skill and the shared **uv project**
behind every package skill. `__init__.py` publishes only `ask`; the other modules
are imported by skill code, the command-line shim, the package runner, and PTC:

| module | role |
|---|---|
| `gongga.py` | HTTP client and dynamic command catalog |
| `gongga_cli.py` | one JSON `Cmd` per process |
| `gongga_skill.py` | package discovery, argument binding, execution and rendering |
| `gongga_types.py` | SPEC's declared Python shapes |
| `gongga_space.py` | path and space operations shared by skills |
| `schemas.py` | publisher for every skill's `schema.json` |

A target skill with its own `pyproject.toml` runs in that skill's uv environment.
The runner points `GONGGA_SKILL_LIB` here; a skill without a project uses this
project as its fallback. When the skills root is on `sys.path`, `import gongga`
loads this package: `__init__.py` delegates the client attributes to `gongga.py`
through `__getattr__`, while skill discovery still publishes only `ask`.

## The Python client inside a script

`gongga.py` is the Python form of the same command catalog. It is a library, not a
model-callable skill function: `connect()` returns a stateful `Client`, and `call()`
returns a `Reply`, neither of which is a JSON tool answer. A skill package or the PTC
kernel imports it directly; an arbitrary shell should usually use `gongga-cli` instead
of rebuilding a command line in Python.

```python
import gongga

with gongga.connect() as server:
    reply = server.call(
        "get_trajectory", session="mentor", range="-1:-1", replay="true"
    )
    if not reply.ok:
        raise gongga.GonggaError(str(reply), reply)
    print(reply.result)
```

The same call by catalog method raises on a refusal instead of returning a failed
`Reply`:

```python
with gongga.connect() as server:
    server.get_trajectory(session="mentor", range="-1:-1", replay="true")
    server.call("show", skill="multimodal", paths=["shot.png"]).raise_for_status()
```

| what you get | what it is |
|---|---|
| `gongga.connect()` | a connected `Client`, from `GONGGA_HTTP` / `GONGGA_KEY` or the home's key |
| `server.call(name, **arguments)` | one `Reply`, refused or not; `skill=` names a package function when the catalog row does not already carry it |
| `server.<command>(**arguments)` | the same call by a name in the greeting's catalog; a refusal raises `GonggaError` |
| `reply.ok` / `.result` | ran or refused, and the command's own return value -- a refusal's is the server's sentence |
| `reply.raise_for_status()` | raises `gongga.GonggaError` carrying the server's sentence |
| `server.catalog` / `server.server` / `server.http` | the published commands and the greeting's server and HTTP metadata |
| `gongga.Unreachable` | nothing answered at all, which is not a server refusal |
| `gongga.SessionConfig` and the other re-exported types | SPEC's declared shapes, beside the commands that take them |

`Client` takes its caller from `GONGGA_SESSION` unless a `session=` argument says whose
command this is. Close it with `server.close()` or use it as a context manager. The
runtime lives at `<home>/ship/skills/gongga`; `GONGGA_SKILL_LIB` points a skill
runner there. `_client.py` beside this file is the small loader used by `ask` when it
must also run from a shell that has only `GONGGA_HOME`.

**No `subprocess` plus `gongga-cli` inside a skill's script.** The command line is the
shape a person reads; a script wants the return value, and `Reply` already separates
success, refusal and the command's own value. Re-parsing printed JSON is a second copy
of one contract, and the copy is the one that falls behind.
