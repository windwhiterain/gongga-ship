---
name: lsp
description: Ask the language server of a project where a symbol is declared, where it is used, what type it has, what its outline is, or what is wrong with a file -- and rename it everywhere the server says it is used. The project's manifests choose the language, the project's own file may choose the server, and the first question starts it. Use this instead of grep when a project names a language server for the code you are reading.
compatibility: Needs Python 3, the home's Python client, and a server with lsp_request, ls_lsp and del_lsp. The language servers themselves are the environment's: the community file names them, and the project chooses among them.
---

# Language server

A language server answers questions about code that a text search cannot: the
declaration behind a use, every semantic use of a symbol, its type, its outline, and
the errors the compiler or type checker finds. The harness keeps one server per
project and language, starts it on the first question, and shares it with every
session working in that project.

## Which server answers

The community's `language-servers.toml` says which manifests make a project speak a
language (`Cargo.toml` for Rust, `pyproject.toml` for Python), which servers may serve
that language, and how each starts. The project's own `.agents/lsp.toml` may name one
of them:

```toml
python = "pyright"
```

That file is read in the project's root and is not searched for above it. The project
itself is found from the file you ask about, or from `cwd`, by walking up to its
checkout's root. A workspace member does not start a second server for the workspace.

If the project names no server for a language, its servers are tried in order until
one starts. If the path speaks several languages, say `language`; an unanswered
question is refused with the languages it found. A language is chosen by the project's
manifests, never by the extension of the file you happen to name.

## Positions

`line` counts from one. Give exactly one of:

- `at`: the symbol's own text on that line, such as `Channels::start`. The line must
  contain it once; a repeated symbol is refused with the columns it is at.
- `column`: the symbol's column on that line, counting from one.

The package translates that into the server's UTF-16 position. Answers use one-based
`line` and `column`, and every place carries the line's `text`, so read the line it
names before acting on it.

## The disk is what the server knows

The harness sends each document as the disk holds it before asking about it. Write the
file first, then ask. The first question on a large project may wait for its index. A
direct skill call waits for the server's answer; when you need a bounded wait, run the
server command through `exec` as a channel, as below.

## Functions

- `definition(path, line, at=None, column=None, language=None, cwd=None)` -- where the
  symbol is declared.
- `references(path, line, at=None, column=None, declaration=True, language=None,
  cwd=None)` -- every use, and the declaration when `declaration` is true.
- `hover(path, line, at=None, column=None, language=None, cwd=None)` -- the type or
  documentation.
- `document_symbols(path, language=None, cwd=None)` -- the file's outline, flat, each
  symbol with its `depth`.
- `workspace_symbols(query, language=None, cwd=None)` -- the project's symbols whose
  names match.
- `diagnostics(path, language=None, cwd=None)` -- errors, warnings, information and
  hints for the file as the disk holds it.
- `rename(path, line, new_name, at=None, column=None, language=None, cwd=None)` --
  asks the server for the symbol's new name and applies its workspace edit. The answer
  lists every file changed and how many edits each took. Read the diff afterwards.
- `request(method, params=None, language=None, cwd=None)` -- any LSP method, with the
  server's own result and no shaping.
- `status(cwd=None)` -- the project's languages and the servers running for them. It
  starts nothing.
- `stop(language=None, cwd=None)` -- end one language's server, or the project's. The
  next question starts it again.

Every function takes `cwd`, the project's directory when it is not the session's own.
A path may name its machine as `remote://<peer>/...`; the files are read on that
machine and the server runs there.

## Waiting through a channel

A server command has no `wait` argument. `exec` owns waiting: `bin = "gongga_cli"`
selects the command route, and `args` are the words `gongga-cli` takes. Start the
command with `wait: 0`, then read the same channel until it ends.

```json
{
  "bin": "gongga_cli",
  "args": ["{\"name\":\"lsp_request\",\"args\":{\"method\":\"textDocument/definition\",\"params\":{}}}"],
  "id": "/lsp/definition/1",
  "wait": 0
}
```

A later call names only the channel and its wait:

```json
{"id": "/lsp/definition/1", "wait": 30000}
```

The command keeps running when the first call's wait ends. The channel's answer is
the command's answer, and deleting the channel stops the command.

## Rename is a write

`rename` is for a work session, not an explore-only one. It computes every file's new
text before writing any of them, applies each file's edits from the end backwards, and
leaves the disk alone if a file cannot be read or the server's edits overlap. A rename
that asks for a file operation beyond text edits is refused without changing anything.
