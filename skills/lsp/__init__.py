"""Ask the language server of a project, through one server command.

The process and the protocol belong to the harness. This package is the agent's door:
line-and-symbol positions in, places and text out. Every path names its machine the
way the file skill's paths do, and `cwd` is the directory a relative one stands in.
"""

import os as _os
import sys as _sys
import typing

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _HERE)
try:
    import _lsp
finally:
    _sys.path.remove(_HERE)


def definition(
    path: str,
    line: int,
    at: typing.Optional[str] = None,
    column: typing.Optional[int] = None,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
):
    """Where the symbol at one line is declared, as places an agent can read."""
    return _lsp.definition(path, line, at, column, language, cwd)


def references(
    path: str,
    line: int,
    at: typing.Optional[str] = None,
    column: typing.Optional[int] = None,
    declaration: bool = True,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
):
    """Every use of the symbol at one line, and its declaration when asked for."""
    return _lsp.references(path, line, at, column, declaration, language, cwd)


def hover(
    path: str,
    line: int,
    at: typing.Optional[str] = None,
    column: typing.Optional[int] = None,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
):
    """The type or documentation of the symbol at one line."""
    return _lsp.hover(path, line, at, column, language, cwd)


def document_symbols(
    path: str,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
):
    """The file's outline, flat and in document order, each symbol with its depth."""
    return _lsp.document_symbols(path, language, cwd)


def workspace_symbols(
    query: str,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
):
    """The project's symbols whose names match a query."""
    return _lsp.workspace_symbols(query, language, cwd)


def diagnostics(
    path: str,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
):
    """What the server finds wrong with the file as the disk holds it."""
    return _lsp.diagnostics(path, language, cwd)


def rename(
    path: str,
    line: int,
    new_name: str,
    at: typing.Optional[str] = None,
    column: typing.Optional[int] = None,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
):
    """Rename the symbol at one line everywhere the server says it is used."""
    return _lsp.rename(path, line, new_name, at, column, language, cwd)


def request(
    method: str,
    params: typing.Optional[dict] = None,
    language: typing.Optional[str] = None,
    cwd: typing.Optional[str] = None,
    wait: typing.Optional[int] = None,
):
    """Any LSP method, with the server's own result and no shaping."""
    return _lsp.request(method, params, language, cwd, wait)


def status(cwd: typing.Optional[str] = None):
    """The project's languages and the servers running for them; starts nothing."""
    return _lsp.status(cwd)


def stop(language: typing.Optional[str] = None, cwd: typing.Optional[str] = None):
    """End one language's server, or the project's; the next request starts it again."""
    return _lsp.stop(language, cwd)
