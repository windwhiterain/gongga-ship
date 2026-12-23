"""The command line, in Python: one server Cmd per process.

    gongga_cli.py '{"name":"<cmd>","args":{...}}'

SPEC's `Cmd := {name: str, args: dict[str, any], skill: Skill = none}`: the rpc layer
sends one server Cmd, checked under the server's schema, and prints what came back.
`skill` names the skill whose function `name` is; omitted, the command is the server's
own. There is no command-specific flag parsing and no client command here:
`set_sticky`, `set_render`, `connect_server`, `serve` are the client's own (SPEC
`## Client Cmd`), not a server's
answer. The server is the environment's (`GONGGA_HOME` / `GONGGA_HTTP` /
`GONGGA_KEY`), or the global `--home` / `--server` / `--key` flags ahead of the JSON;
`--server` states the `host:port` endpoint as `GONGGA_HTTP`.

A Cmd whose `skill` is set may name an `async def` function: the server refuses
those -- a command answers now -- and names this door, because the channel whose
program this process is is the one thing that may wait for one. Such a call runs
here: the skill is resolved by the server's own `ls_skill` walk, the package is
imported by the same contract the runner uses, the function is driven to
completion, and the process exits with what it answered. A function that is not
async travels to the server as any other Cmd does -- one contract, two doors.

Events go out one per line as JSON, in the order the server sent them. The exit
status is the command's, or a function run here its own: 0 ran, 1 the server
refused or the function failed, 2 the line itself was wrong, 3 nothing answered.
"""


import inspect
import json
import os
import re
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gongga
import gongga_skill


GLOBALS = {"--home": "GONGGA_HOME", "--server": "GONGGA_HTTP", "--key": "GONGGA_KEY"}


def native(path):
    r"""A `/c/...` path as this platform spells it.

    The shell this command line is typed into is bash, and bash hands its paths on
    as `/c/...`; a Windows program opens `C:\...`. One conversion, here, for the
    arguments that are paths -- the command's own words are never rewritten.
    """
    if os.name != "nt":
        return path
    drive = re.match(r"^/([A-Za-z])/(.*)$", path)
    if drive:
        return drive.group(1).upper() + ":\\" + drive.group(2).replace("/", "\\")
    return path


def globals_of(words):
    """The words split into this program's flags and the command's own.

    # Invariant

    Only the flags ahead of the command are read: `--home` after a command name is
    that command's argument, and the layer's own words are none of this file's
    business.
    """
    settings, i = {}, 0
    while i < len(words):
        word = words[i]
        name, separator, inline = word.partition("=")
        if name not in GLOBALS:
            break
        if not separator:
            i += 1
            if i >= len(words):
                raise ValueError(f"{name} needs a value")
            inline = words[i]
        settings[GLOBALS[name]] = native(inline) if name == "--home" else inline
        i += 1
    return settings, words[i:]


def dial():
    """The connection, or the reason there is none, said as this program's own words."""
    try:
        return gongga.connect()
    except gongga.Unreachable as unreachable:
        print(f"gongga-cli: {unreachable}", file=sys.stderr)
        return None
    except FileNotFoundError as missing:
        print(f"gongga-cli: no key to dial with: {missing}", file=sys.stderr)
        return None


def plain(path):
    """A listed path with the `remote://<machine>/` name taken off.

    # Invariant

    A row's `path` is spelled for the machine that holds it, and the program runs
    here: the part after the machine's name is the path this process opens, the
    same half the server's own skill call takes. A path that names no machine is
    already that path.
    """
    if not path.startswith("remote://"):
        return path
    _, separator, tail = path[len("remote://"):].partition("/")
    return tail if separator else path


def directory_of(client, skill):
    """Where the skill `skill` lives, asked of the walk the server already made.

    # Invariant

    `ls_skill` is the one resolver: its rows are the walk a call resolves against,
    in the same order, so the first row whose name is the whole skill names the
    directory that runs. No answer, no JSON, no such row: `None`, never a guess,
    and the call is left to travel to the server, whose refusal is the one a
    caller should read.
    """
    try:
        reply = client.call("ls_skill", path=skill)
        rows = json.loads(reply.message)
    except (ValueError, gongga.GonggaError):
        return None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict) or row.get("name") != skill:
            continue
        path = row.get("path")
        if isinstance(path, str) and path:
            return os.path.dirname(plain(path)) or None
    return None


def environment(skill):
    """The world the package is imported in: the one the runner would give it.

    # Invariant

    `GONGGA_SKILL_LIB` and `GONGGA_SKILL` are the runner's two facts, and
    `PYTHONPATH` is the community root the runner sets, so a package imported
    here resolves `gongga` and the community's Python the way the server's runner
    resolves them. The inherited `PYTHONPATH` is not kept, for the runner's own
    reason: shells do not carry this path, a skill's subprocesses do.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    os.environ["GONGGA_SKILL_LIB"] = here
    os.environ["GONGGA_SKILL"] = skill
    private = os.environ.get("GONGGA_AGENTS_HOME") or os.path.join(
        os.path.expanduser("~"), ".agents"
    )
    community = os.environ.get("GONGGA_AGENTS_DIR") or os.path.join(
        private, "gongga-agents"
    )
    os.environ["PYTHONPATH"] = community
    if community not in sys.path:
        sys.path.append(community)


def entry_of(directory, function):
    """The function the package at `directory` publishes under `function`.

    # Invariant

    Importing the package is the one reading of which functions are async: a schema
    can be stale, and this process is about to run the function, so it asks the
    package itself. `None` -- no package, an import that failed, a name it does not
    publish -- leaves the call to the server, whose runner reports each of those in
    its own words.
    """
    try:
        module = gongga_skill.package(directory)
    except Exception:
        return None
    if module is None:
        return None
    return gongga_skill.functions(module).get(function)


def locally(client, skill, function, args):
    """Run `function` of `skill` in this process when it is async, else `None`.

    # Invariant

    A command never blocks on a coroutine function: the server refuses one and
    names this door, so the wait belongs to the channel whose program this process
    is. The skill is resolved by the server's walk, the package by the contract the
    runner uses, and the answer by the same rendering; anything that says the
    function is not async returns `None` and the call travels to the server
    unchanged.
    """
    directory = directory_of(client, skill)
    if directory is None:
        return None
    environment(skill)
    entry = entry_of(directory, function)
    if entry is None or not inspect.iscoroutinefunction(entry):
        return None
    try:
        answer = gongga_skill.run(directory, function, args)
        text, code = gongga_skill.render(answer)
    except (gongga_skill.Refused, ValueError) as refused:
        # What the caller wrote does not fit the function: the runner's own one
        # line, because it is the same contract that found the mistake.
        print(f"gongga-cli: {refused}", file=sys.stderr)
        return 2
    except Exception:
        # The skill itself failed; its traceback is the answer, as the runner's is.
        traceback.print_exc()
        return 1
    if text:
        sys.stdout.write(text)
        sys.stdout.flush()
    return 0 if code is None else code


def main(argv):
    try:
        settings, argv = globals_of(argv)
    except ValueError as refused:
        print(f"gongga-cli: {refused}", file=sys.stderr)
        return 2
    os.environ.update(settings)
    # SPEC's Cmd := {name, args}: one JSON object, no command-line flags.
    if len(argv) != 1:
        print('gongga-cli reads one JSON object: {"name":"<cmd>","args":{...}}', file=sys.stderr)
        return 2
    try:
        cmd = json.loads(argv[0])
    except ValueError:
        print(f"gongga-cli: not a JSON object: {argv[0]!r}", file=sys.stderr)
        return 2
    if not isinstance(cmd, dict) or not isinstance(cmd.get("name"), str):
        print('gongga-cli: a Cmd is {"name":"<cmd>","args":{...}}', file=sys.stderr)
        return 2
    name, args = cmd["name"], cmd.get("args") or {}
    if not isinstance(args, dict):
        print('gongga-cli: "args" must be an object', file=sys.stderr)
        return 2
    skill = cmd.get("skill")
    if skill is not None and not isinstance(skill, str):
        print('gongga-cli: "skill" is a skill\'s name, a string', file=sys.stderr)
        return 2
    client = dial()
    if client is None:
        return 3
    try:
        if skill is not None:
            ran = locally(client, skill, name, args)
            if ran is not None:
                return ran
        reply = client.call(name, skill=skill, **args)
    except gongga.Unreachable as unreachable:
        print(f"gongga-cli: {unreachable}", file=sys.stderr)
        return 3
    finally:
        client.close()
    for event in reply.events:
        print(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
    result = {
        "t": "cmd_result",
        "ok": reply.ok,
        "message": reply.message,
        "data": reply.data,
    }
    print(json.dumps({"t": "event", "v": {"event": result}}, ensure_ascii=False, separators=(",", ":")))
    return 0 if reply.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
