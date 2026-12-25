name: ptc
description: Implementation reference for the persistent Python PTC kernel — the uv environment, the sentinel-framed REPL driver, and how run_code drives the ptc channel through exec. Usage lives in the ptc tool's summary.
---

# PTC implementation

How the persistent Python kernel is built. For how to call it, read the `ptc` tool's
summary; this file is the machinery behind it.

## The call path

`ptc` tool → `run_code` command → `exec` on the `ptc` channel. `run_code`
(`__init__.py`) is a thin wrapper: it calls
`gongga.connect().call("exec", bin="gongga-ptc.cmd", input=json({"code": code}),
persistent=True, id=..., wait=..., cwd=..., session=...)`; `cwd` is passed only when
the call gave one, and it picks the kernel's machine and directory exactly as a
channel's `cwd` does. So a cell is one JSON-framed
write to the channel, and reading/polling is the ordinary `exec(id=...)` — there is no
second read verb.

## The channel

`[channel.ptc]` (shipped config) spawns the kernel through the `gongga-ptc` shim and
frames each cell with a per-write sentinel:

```
write = "{{input}}\n{{sentinel}}\n"
until = "{{sentinel}}"
exit_from_marker = true
```

The request line is the JSON cell; the marker line carries the sentinel. The driver
answers with one JSON result line, then `<sentinel><status>` (0 ok, 1 error). The
sentinel matching `until` is what ends a read; `exit_from_marker` reads the status.

## The launcher

The `gongga-ptc` / `gongga-ptc.cmd` shims (written into the home's `bin` beside
`gongga-cli`, `shell_command.rs`) run `uv run --project <home ptc skill> python -m
gongga_repl`, for a shell that starts the kernel by hand. A `ptc` tool call does not
name the shim: the server builds the session's skill set and its uv environment on the
machine the channel's `cwd` picks — this server or a peer — and starts that
generation's interpreter as `-u -m gongga_repl`. The channel's environment carries
`GONGGA_PTC_SKILLS` naming the set root, so the kernel imports every skill the session
can reach from there.

## The environment

`gongga_ptc_env.py` builds a uv environment under the device's root (`GONGGA_HOME`: the
home here, `<peer home>/.gongga` on a peer), seeded with the session's skill set: the
runtime's `gongga`/`ptc` copies and a copy of every package skill. Package skills with a
`pyproject.toml` are editable-installed into it; bare packages are path-injected from
the set root. A skill that cannot import is reported in the result's `unavailable`
object (name → reason), never silently skipped. `GONGGA_UV` names the uv to run — the
harness resolved it, because a peer's uv lives beside the home's `bin` where uv does
not put itself on a child's PATH. A changed environment is rebuilt as a new generation
beside the live one, which is never deleted while a kernel runs; a fingerprint that
already has a generation reuses it. `gongga` is installed in the same environment;
`gongga.connect()` reads `GONGGA_HTTP` and calls commands over the HTTP cmd door as
this session.

## The driver

`gongga_repl.py` keeps one namespace and one asyncio loop for the life of the channel.
Per cell it: registers the source in `linecache` as `<ptc-cell-N>` (so tracebacks show
the line); rewrites a trailing expression into an assignment so its value is returned
(also bound to `_`); compiles with `PyCF_ALLOW_TOP_LEVEL_AWAIT` and drives a coroutine
to completion on the persistent loop; captures stdout/stderr and any structured error
(name/value/traceback). It prints `PTC_READY` on the protocol fd at startup, then for
each cell the JSON result (`stdout`, `stderr`, `result`, `error`, `unavailable`) and the
sentinel+status. Output is buffered until the cell completes, then emitted at once; an
error does not end the kernel.
