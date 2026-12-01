"""The LSP skill's positions, file URIs and result shaping.

The server owns the process and the protocol. This module owns the agent's side: a
line and a symbol become an LSP position, and an LSP answer becomes places and text
an agent can read. Every I/O helper is the shipped `gongga_space`, so a peer's files
are read on the peer rather than through a same-named path here.
"""

import os
import pathlib
import re
import urllib.parse

import gongga
import gongga_space


class Refused(ValueError):
    """A call this skill will not make, said in one line to the caller."""


def _connect(wait=None):
    timeout = max(30.0, (wait or 30_000) / 1000.0 + 5.0)
    try:
        return gongga.connect(timeout=timeout)
    except (gongga.GonggaError, OSError) as error:
        raise Refused(str(error)) from None


def _call(method, params=None, language=None, cwd=None, wait=None):
    server = _connect(wait)
    try:
        arguments = {"method": method, "params": params or {}}
        for name, value in (("language", language), ("cwd", cwd), ("wait", wait)):
            if value is not None:
                arguments[name] = value
        reply = server.call("lsp_request", **arguments)
        if not reply.ok:
            raise Refused(reply.message)
        return reply.data
    except gongga.GonggaError as error:
        raise Refused(str(error)) from None
    finally:
        server.close()


def _command(name, **arguments):
    server = _connect()
    try:
        reply = server.call(name, **arguments)
        if not reply.ok:
            raise Refused(reply.message)
        return reply.data
    except gongga.GonggaError as error:
        raise Refused(str(error)) from None
    finally:
        server.close()


def _document(path, cwd):
    try:
        space, directory = gongga_space.space_for(cwd=cwd, path=path)
    except gongga_space.SpaceError as error:
        raise Refused(str(error)) from None
    tail = gongga_space.machine_of(path)[1]
    return space, space.resolve(tail, directory)


def _uri(space, path):
    if space.is_local:
        return pathlib.Path(path).as_uri()
    norm = path.replace("\\", "/")
    if re.match(r"^[A-Za-z]:", norm):
        return "file:///" + urllib.parse.quote(norm, safe="/:")
    return "file://" + urllib.parse.quote(norm, safe="/")


def _path(uri):
    parsed = urllib.parse.urlsplit(uri)
    path = urllib.parse.unquote(parsed.path)
    if re.match(r"^/[A-Za-z]:/", path):
        path = path[1:]
    return path


def _spelled(space, path):
    if space.name:
        return f"remote://{space.name}/{path}"
    return path


def _read(space, path):
    try:
        raw = space.read_bytes(path)
    except gongga_space.SpaceError as error:
        raise Refused(str(error)) from None
    bom = raw.startswith(b"\xef\xbb\xbf")
    if bom:
        raw = raw[3:]
    try:
        return raw.decode("utf-8"), bom
    except UnicodeDecodeError as error:
        raise Refused(f"{path} is not UTF-8: byte {error.start}") from None


def _lines(text):
    return text.splitlines(keepends=True)


def _content(line):
    return line.rstrip("\r\n")


def _utf16(text):
    return len(text.encode("utf-16-le")) // 2


def _codepoint(text, units):
    """The code-point index of a UTF-16 offset, refusing one outside the line."""
    used = 0
    for index, char in enumerate(text):
        if used == units:
            return index
        used += 2 if ord(char) > 0xFFFF else 1
    if used == units:
        return len(text)
    raise Refused(f"UTF-16 column {units} is past a line of {_utf16(text)} units")


def _position(space, path, line, at, column):
    if line < 1:
        raise Refused("line counts from one")
    if (at is None) == (column is None):
        raise Refused("give exactly one of `at` and `column`")
    text, _ = _read(space, path)
    lines = _lines(text)
    if line > len(lines):
        raise Refused(f"{path} has {len(lines)} lines, not line {line}")
    content = _content(lines[line - 1])
    if at is not None:
        if not at:
            raise Refused("`at` is the symbol's own text, so it cannot be empty")
        first = content.find(at)
        if first < 0:
            raise Refused(f"{at!r} is not on line {line} of {path}: {content.strip()}")
        columns = [match.start() + 1 for match in re.finditer(re.escape(at), content)]
        if len(columns) > 1:
            raise Refused(
                f"{at!r} occurs {len(columns)} times on line {line} of {path}, "
                f"at columns {columns}: give `column`"
            )
        character = first
    else:
        if column < 1:
            raise Refused("column counts from one")
        character = column - 1
        if character > len(content):
            raise Refused(f"column {column} is past line {line} of {path}")
    return {"line": line - 1, "character": _utf16(content[:character])}, text


def _params(space, path, position):
    return {"textDocument": {"uri": _uri(space, path)}, "position": position}


def _line_text(cache, space, path, line):
    if path not in cache:
        cache[path] = _read(space, path)[0]
    lines = _lines(cache[path])
    if line < 0 or line >= len(lines):
        raise Refused(f"{path} has no line {line + 1}")
    return _content(lines[line])


def _place(cache, space, uri, selected):
    path = _path(uri)
    if space.is_local:
        path = os.path.abspath(path)
    start = selected["start"]
    line = start["line"]
    content = _line_text(cache, space, path, line)
    column = _codepoint(content, start["character"]) + 1
    return {
        "path": _spelled(space, path),
        "line": line + 1,
        "column": column,
        "text": content.strip(),
    }


def _locations(cache, space, result):
    if result is None:
        return []
    if isinstance(result, dict):
        if "targetUri" in result:
            selected = result.get("targetSelectionRange") or result["targetRange"]
            return [_place(cache, space, result["targetUri"], selected)]
        if "uri" in result:
            return [_place(cache, space, result["uri"], result["range"])]
        raise Refused(f"the server's location is not one this skill reads: {result}")
    places = []
    for item in result:
        places.extend(_locations(cache, space, item))
    return places


def _range(cache, space, path, selected):
    if not selected:
        return None
    start, end = selected["start"], selected["end"]
    first = _line_text(cache, space, path, start["line"])
    last = _line_text(cache, space, path, end["line"])
    return {
        "line": start["line"] + 1,
        "column": _codepoint(first, start["character"]) + 1,
        "end_line": end["line"] + 1,
        "end_column": _codepoint(last, end["character"]) + 1,
    }


def _hover_contents(contents):
    if isinstance(contents, str):
        return contents
    if isinstance(contents, dict):
        return contents.get("value", "")
    if isinstance(contents, list):
        parts = []
        for item in contents:
            if isinstance(item, str):
                parts.append(item)
            elif item.get("kind") == "markdown":
                parts.append(item.get("value", ""))
            elif "language" in item:
                parts.append(f"```{item['language']}\n{item.get('value', '')}\n```")
            else:
                parts.append(item.get("value", ""))
        return "\n\n".join(parts)
    return str(contents)


def _hover(cache, space, path, result):
    if result is None:
        return None
    return {
        "text": _hover_contents(result.get("contents")),
        "range": _range(cache, space, path, result.get("range")),
    }


_KINDS = {
    1: "file", 2: "module", 3: "namespace", 4: "package", 5: "class", 6: "method",
    7: "property", 8: "field", 9: "constructor", 10: "enum", 11: "interface",
    12: "function", 13: "variable", 14: "constant", 15: "string", 16: "number",
    17: "boolean", 18: "array", 19: "object", 20: "key", 21: "null", 22: "enum member",
    23: "struct", 24: "event", 25: "operator", 26: "type parameter",
}


def _symbols(cache, space, path, result):
    rows = []

    def walk(items, depth):
        for item in items or []:
            if "location" in item:
                place = _place(cache, space, item["location"]["uri"], item["location"]["range"])
                rows.append({
                    "name": item["name"],
                    "kind": _KINDS.get(item.get("kind"), "unknown"),
                    "detail": item.get("detail", ""),
                    "depth": depth,
                    "container": item.get("containerName", ""),
                    **place,
                })
                continue
            selected = item.get("selectionRange") or item["range"]
            place = _place(cache, space, _uri(space, path), selected)
            rows.append({
                "name": item["name"],
                "kind": _KINDS.get(item.get("kind"), "unknown"),
                "detail": item.get("detail", ""),
                "depth": depth,
                **place,
                "end_line": item["range"]["end"]["line"] + 1,
            })
            walk(item.get("children"), depth + 1)

    walk(result, 0)
    return rows


def _workspace_symbols(cache, space, result):
    rows = []
    for item in result or []:
        location = item.get("location", {})
        if "uri" not in location:
            continue
        place = _place(cache, space, location["uri"], location["range"])
        rows.append({
            "name": item["name"],
            "kind": _KINDS.get(item.get("kind"), "unknown"),
            "container": item.get("containerName", ""),
            **place,
        })
    return rows


def _diagnostics(cache, space, path, result):
    items = result.get("items", []) if isinstance(result, dict) else (result or [])
    rows = []
    for item in items:
        selected = item.get("range")
        row = {
            "severity": {1: "error", 2: "warning", 3: "information", 4: "hint"}.get(
                item.get("severity"), "information"
            ),
            "message": item.get("message", ""),
            "source": item.get("source", ""),
            "code": item.get("code", ""),
        }
        if selected:
            row.update(_range(cache, space, path, selected))
        related = []
        for other in item.get("relatedInformation") or []:
            location = other.get("location", {})
            if "uri" in location:
                place = _place(cache, space, location["uri"], location["range"])
                related.append({
                    "path": place["path"],
                    "line": place["line"],
                    "message": other.get("message", ""),
                })
        if related:
            row["related"] = related
        rows.append(row)
    return {"path": _spelled(space, path), "diagnostics": rows}


def _offset(starts, lines, position):
    """A position as a code-point offset in the whole text."""
    line = position["line"]
    if line < 0 or line >= len(lines):
        raise Refused(f"an edit names line {line + 1}, past a file of {len(lines)} lines")
    content = _content(lines[line])
    index = _codepoint(content, position["character"])
    return starts[line] + index


def _word(text, position):
    lines = _lines(text)
    content = _content(lines[position["line"]])
    index = _codepoint(content, position["character"])
    for match in re.finditer(r"[A-Za-z_][A-Za-z0-9_]*", content):
        if match.start() <= index <= match.end():
            return match.group(0)
    return ""


def _rename_edit(space, uri, edits, pending, expected=None):
    path = _path(uri)
    if space.is_local:
        path = os.path.abspath(path)
    text, bom = _read(space, path)
    if expected is not None and text != expected:
        raise Refused(f"{path} changed while the rename was in flight; nothing was changed")
    lines = _lines(text)
    starts = [0]
    for held in lines:
        starts.append(starts[-1] + len(held))
    spans = []
    for edit in edits:
        start = _offset(starts, lines, edit["range"]["start"])
        end = _offset(starts, lines, edit["range"]["end"])
        if end < start:
            raise Refused(f"{path}: an edit ends before it starts")
        spans.append((start, end, edit.get("newText", "")))
    spans.sort(key=lambda span: (span[0], span[1]))
    for previous, current in zip(spans, spans[1:]):
        if current[0] < previous[1]:
            raise Refused(f"{path}: the server's edits overlap; nothing was changed")
    changed = text
    for start, end, replacement in reversed(spans):
        changed = changed[:start] + replacement + changed[end:]
    pending.append((space, path, changed.encode("utf-8"), bom, len(spans)))


def _apply_workspace_edit(space, edit, origin, expected):
    if not isinstance(edit, dict):
        raise Refused("the server's rename answer is not a workspace edit")
    pending = []
    for uri, edits in (edit.get("changes") or {}).items():
        path = _path(uri)
        if space.is_local:
            path = os.path.abspath(path)
        _rename_edit(space, uri, edits, pending, expected if path == origin else None)
    for change in edit.get("documentChanges") or []:
        if "textDocument" not in change:
            raise Refused("this rename asks for a file operation; nothing was changed")
        document = change["textDocument"]
        uri = document["uri"]
        path = _path(uri)
        if space.is_local:
            path = os.path.abspath(path)
        _rename_edit(space, uri, change.get("edits", []), pending, expected if path == origin else None)
    if not pending:
        raise Refused("the server's workspace edit changes no file")
    written = []
    for held_space, path, data, bom, count in pending:
        held_space.write_bytes(path, (b"\xef\xbb\xbf" if bom else b"") + data)
        written.append({"path": _spelled(held_space, path), "edits": count})
    return {"files": written, "edits": sum(row["edits"] for row in written)}


def definition(path, line, at=None, column=None, language=None, cwd=None):
    space, resolved = _document(path, cwd)
    position, text = _position(space, resolved, line, at, column)
    result = _call("textDocument/definition", _params(space, resolved, position), language, cwd)
    return {"places": _locations({resolved: text}, space, result)}


def references(path, line, at=None, column=None, declaration=True, language=None, cwd=None):
    space, resolved = _document(path, cwd)
    position, text = _position(space, resolved, line, at, column)
    params = _params(space, resolved, position)
    params["context"] = {"includeDeclaration": declaration}
    result = _call("textDocument/references", params, language, cwd)
    return {"places": _locations({resolved: text}, space, result)}


def hover(path, line, at=None, column=None, language=None, cwd=None):
    space, resolved = _document(path, cwd)
    position, text = _position(space, resolved, line, at, column)
    result = _call("textDocument/hover", _params(space, resolved, position), language, cwd)
    return _hover({resolved: text}, space, resolved, result)


def document_symbols(path, language=None, cwd=None):
    space, resolved = _document(path, cwd)
    result = _call("textDocument/documentSymbol", {"textDocument": {"uri": _uri(space, resolved)}}, language, cwd)
    return _symbols({resolved: _read(space, resolved)[0]}, space, resolved, result)


def workspace_symbols(query, language=None, cwd=None):
    result = _call("workspace/symbol", {"query": query}, language, cwd)
    space, _ = gongga_space.space_for(cwd=cwd)
    return _workspace_symbols({}, space, result)


def diagnostics(path, language=None, cwd=None):
    space, resolved = _document(path, cwd)
    result = _call("textDocument/diagnostic", {"textDocument": {"uri": _uri(space, resolved)}}, language, cwd)
    return _diagnostics({resolved: _read(space, resolved)[0]}, space, resolved, result)


def rename(path, line, new_name, at=None, column=None, language=None, cwd=None):
    if not new_name:
        raise Refused("`new_name` is the symbol's new name, so it cannot be empty")
    space, resolved = _document(path, cwd)
    position, text = _position(space, resolved, line, at, column)
    cache = {resolved: text}
    params = _params(space, resolved, position)
    old_name = at or _word(text, position)
    try:
        prepared = _call("textDocument/prepareRename", params, language, cwd)
    except Refused as error:
        if "code -32601" not in str(error):
            raise
        prepared = None
    if isinstance(prepared, dict):
        old_name = prepared.get("placeholder") or old_name
    params["newName"] = new_name
    edit = _call("textDocument/rename", params, language, cwd)
    return {"symbol": {"old": old_name, "new": new_name}, **_apply_workspace_edit(space, edit, resolved, text)}


def request(method, params=None, language=None, cwd=None, wait=None):
    return _call(method, params, language, cwd, wait)


def status(cwd=None):
    return _command("ls_lsp", cwd=cwd)


def stop(language=None, cwd=None):
    return _command("del_lsp", language=language, cwd=cwd)
