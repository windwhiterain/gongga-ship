---
name: file
description: Read and change a file on this machine or the session's remote with JSON arguments instead of a command line — `read` (Rust/Python declarations, TOML tables, Markdown headings, or a text page, and how much was not shown), `write` (a whole file, atomically), `edit` (replace the one span `old` matches, `old` and `new` as direct text, the removal measured). Use it whenever you would otherwise build a heredoc, a quoted `printf`, or a Python string literal to put text into a file; also use `edit` instead of re-writing a whole file for a small change.
---

# Files, called with JSON

One path in, one answer out. Call arguments arrive as the bytes they are; only
`read` of a recognized Rust or Python source file parses those bytes, and only to
extract declarations.

## `read`

With no paging arguments, Rust and Python files answer as declarations. Every
symbol carries its exact `signature`, attached `docstring`, and zero-based,
half-open `line_span`; bodies are not included. Rust doc comments and Python
docstring literals stay source text. `view="symbols"` asks for this explicitly.

TOML files answer the same way as their tables: each carries its `line_span` and
the `keys` it declares, and no value — a value is read by paging that span. A
document's keys outside any table come first, under the empty name. `tomllib`
parses it, so a file that is not TOML falls back to text the way a broken source
file does.

Markdown files answer as their headings: each carries its `level`, its
`signature` (the heading line) and the `line_span` of its section, up to the
next heading of the same or a higher level. A heading inside a fenced code
block is not one.

`view="text"`, or a nonzero `offset`/`limit`, returns the original page and the
facts a reader needs to know what it is *not* seeing: `total_lines`, `first`,
`returned`, `whole`. The page itself is `text`, decoded as strict UTF-8 -- a file
that is not UTF-8 is refused with the byte offset rather than shown as mojibake.
Unknown files return text; automatic parser failures also return text, with a
`fallback_reason`. An explicit symbol view reports the parser failure instead.

A read is not capped: `max_output` does not apply to it, and the page is what
`offset` and `limit` ask for (`limit` 0 is to the end of the file). Pass `offset`
and `limit` to page a large file; `first`, `returned`, `total_lines` and `whole`
say what the page covers.

A directory still answers with its entries instead of failing.

This skill is a uv project: its parser dependencies live in `pyproject.toml` and
`uv.lock`, so `uv run --project <this skill>` is the environment `read` uses.

## `write`

Replaces a whole file. It is atomic: a temp file beside the target, then a replace,
so no reader ever sees half a file, and a refusal changes nothing. A file that starts
with a BOM keeps it. Parent directories are created.

## `edit`

`old` and `new` are direct string arguments -- the text as the bytes it is, like
`write`'s `content` -- so code is never wrapped in a JSON structure:

- `old` is the text to find and must occur **exactly once**; the span it matches is
replaced by `new`. `new` may be empty, which deletes the span.
- The matcher has two tiers: exact, then one that ignores leading whitespace on each
line (the drift a model makes and a file never means). An `old` that matches nothing is
refused with the closest line and its number; nothing is written.
- An `old` the file repeats is refused with how many times it occurs -- in either tier,
never the first of several: add surrounding lines to pin one span, or pass `all=true`
(exact text only) to replace every occurrence.
- The change is applied to a copy and the file is written once, so a refused call leaves
the disk alone.
- `all=true` replaces every occurrence of `old` instead of insisting it occurs once.

The answer says what was destroyed: `tier`, `occurrences`, `removed_lines`,
`first_removed`, `last_removed`, `bytes_removed`. Read those numbers -- a span that
swallowed three hundred lines looks exactly like one that swallowed three, until they
are printed.

## Which machine

The **path names its machine**. `remote://whiting_main//home/whting/x` is that peer's
file -- note the two slashes: the name ends at the first `/` and the path is the peer's
own absolute one, which starts with `/` too. `remote://local//home/whting/x` and a bare
`/home/whting/x` are this machine's, and a bare path with no prefix belongs to the session's own machine
(`GONGGA_REMOTE`, the same default `exec` uses) -- so a session standing on a peer reads
and writes there with no extra argument. Any peer `~/.agents/remotes.toml` configures is
reachable from any session, so one call may look at another machine without the session
moving there; a name no table configures is refused, never a quiet fall back to here.

A **relative** path stands in the **calling session's** directory, and the machine that
holds that directory resolves it: a session placed on a peer reads and writes there with
no argument saying so, the same rule every other server command follows. These functions
take no `cwd` -- the session is the only statement of where a call stands -- so another
machine's file is spelled whole, and a session whose placement names a machine without a
directory has nowhere for a relative path to stand.

A `remote://` spelling is always a **whole** path: `remote://<name>/<absolute>`, never a
relative tail -- it would be looked for under a directory on this machine and then sent
there -- and never the bare machine. Spell it the way that machine does: `/home/you/x`,
or `C:/Users/you/x`, which for a peer means the two slashes.

The bytes travel through the peer's runner; the matching, the BOM and the
single atomic write are the same code on either machine.

## Calling it

```bash
gongga-cli '{"name":"edit","skill":"file","args":{"path":"src/main.rs","old":"fn big() {\n    todo!()\n}","new":"fn big() {\n    unimplemented!()\n}"}}'
```

Line endings and the BOM are the file's, not the caller's: CRLF stays CRLF, and a
refused call leaves the file byte-for-byte as it was.
