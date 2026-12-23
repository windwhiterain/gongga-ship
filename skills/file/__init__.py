"""Read and change one file here: one path in, one answer out.

A call is JSON, so nothing here parses words: `content`, `old` and `new` arrive as
the bytes they are, which is the whole reason these are functions and not programs.

## The three functions

`read` returns declarations for Rust and Python, or the original text page and
says how much was **not** shown, because a reader that cannot tell a whole
file from its first page will answer about code it never saw.

`write` replaces a whole file, atomically: a temp file beside it, then `os.replace`,
so a reader never sees half a file and a refused call leaves the disk alone.

`edit` changes a span and *proves* it found the bytes it was told to change. Its
`old` is a list of segments that must occur in order; the span from the first
segment's start to the last one's end is replaced by `new`, so the middle may be
elided -- that is the token saving -- while the two ends still anchor it. One
segment is the ordinary exact match, so there is one shape here and no special
case. Every hunk is applied to an in-memory copy and the file is written once: a
call that fails in its second hunk changes nothing.

What a hunk removed is reported, not assumed: `removed_lines`, and the first and
last of them, are how a caller sees that it replaced the three lines it meant and
not three hundred.
"""

import difflib
import importlib.util
import os
import tokenize

import gongga_space

#: `read` returns a page whose text is the payload the provider projection appends.
RESULT_UNESCAPE = {"read": "/output/text"}


def _load_source():
    spec = importlib.util.spec_from_file_location(
        "gongga_file_source", os.path.join(os.path.dirname(__file__), "source.py")
    )
    if spec is None or spec.loader is None:
        raise Refused("the file skill's source reader is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Refused(ValueError):
    """A call this file will not make, said in one line to the caller."""


_source = _load_source()


def _space(path=None):
    """The machine this call's path lives on, and the directory a relative one resolves in.

    # Invariant

    One rule with every other skill that takes a path (`gongga_space.space_for`), leaving
    out the one statement a call cannot make here: the machine is the path's when it
    carries `remote://`, else the calling session's own -- so a session placed on a peer
    reads and writes there with no argument saying so, and a file on another machine is
    spelled whole. A `remote://` spelling is a machine and a whole path. See
    `docs/notes/server-space.md`.
    """
    try:
        return gongga_space.space_for(path=path)
    except gongga_space.SpaceError as refused:
        raise Refused(str(refused)) from None


def _load(space, path):
    """The file as text, and whether it opens with a BOM."""
    raw = space.read_bytes(path)
    bom = raw.startswith(b"\xef\xbb\xbf")
    if bom:
        raw = raw[3:]
    try:
        return raw.decode("utf-8"), bom
    except UnicodeDecodeError as bad:
        raise Refused(
            f"{path} is not UTF-8: byte {bad.start} is {raw[bad.start:bad.start + 1]!r}. "
            "Nothing was changed."
        ) from None


def _store(space, path, text, bom):
    data = text.encode("utf-8")
    space.write_bytes(path, (b"\xef\xbb\xbf" + data) if bom else data)


def _lines(text):
    """The text as lines that keep their own endings, so CRLF survives."""
    return text.splitlines(keepends=True)


def _offsets(lines):
    at, total = [], 0
    for line in lines:
        at.append(total)
        total += len(line)
    return at, total


def _span(text, segments):
    """Where `segments` sit, as (start, end, tier), or why they do not.

    Each segment must occur exactly once after the previous one ended, so a call
    that names a line the file repeats is refused and told how many times it
    occurs. `exact` and `indent` are the two tiers: the second ignores leading
    whitespace, which is the drift a model makes and a file never means.
    """
    found = _span_exact(text, segments)
    if found is not None:
        return found[0], found[1], "exact"
    found = _span_indent(text, segments)
    if found is not None:
        return found[0], found[1], "indent"
    raise Refused(_hint(text, segments))


def _span_exact(text, segments):
    start, at = None, 0
    for index, segment in enumerate(segments):
        where = text.find(segment, at)
        if where < 0:
            return None
        if text.find(segment, where + 1) >= 0:
            count = text.count(segment)
            raise Refused(
                f"segment {index + 1} occurs {count} times in the file; "
                f"add surrounding lines to the segment or pass its span as more segments: "
                f"{_short(segment)}"
            )
        if start is None:
            start = where
        at = where + len(segment)
    return start, at


def _span_indent(text, segments):
    lines, at, _ = _lines(text), None, 0
    at, _ = _offsets(lines)
    starts = []
    cursor = 0
    for index, segment in enumerate(segments):
        needle = [line.strip() for line in segment.splitlines()]
        got = None
        for line in range(cursor, len(lines)):
            window = [line.strip() for line in lines[line:line + len(needle)]]
            if window == needle:
                got = line
                break
        if got is None:
            return None
        starts.append(got)
        cursor = got + len(needle)
    first, last = starts[0], starts[-1]
    end_line = last + len(segments[-1].splitlines())
    start = at[first]
    end = at[end_line] if end_line < len(at) else len(text)
    return start, end


def _short(segment):
    first = segment.splitlines()[0] if segment.splitlines() else segment
    return repr(first[:80])


def _hint(text, segments):
    """The sentence a hunk that matched nothing gets: where the closest line is."""
    wanted = (segments[0].splitlines() or [""])[0].strip()
    lines = _lines(text)
    best, at = 0.0, None
    for index, line in enumerate(lines):
        ratio = difflib.SequenceMatcher(None, wanted, line.strip()).ratio()
        if ratio > best:
            best, at = ratio, index
    where = f"the closest line is {at + 1}: {lines[at].rstrip()!r}" if at is not None else ""
    return (
        f"no span starts with {_short(segments[0])} (the file has {len(lines)} lines); {where}. "
        "Read the file again and pass what is there now; nothing was changed."
    )


def read(
    path: str,
    offset: int = 0,
    limit: int = 0,
    view: str = "auto",
):
    """A source file's declarations, or a page of its original text.

    Args:
        path: the file to read, or a directory to list; a `remote://` prefix names the
            machine.
        offset: the first line of the page, zero-based; a nonzero value always asks for
            text.
        limit: how many lines of the page; 0 is to the end of the file.
        view: `auto`, `symbols` or `text` -- the declaration view, or the original text.

    `view="auto"` returns symbols for Rust and Python, tables for TOML and the heading
    outline for Markdown when no page is asked for. `view="symbols"` requires that
    declaration view; `view="text"` keeps the original paged text. A nonzero `offset` or
    `limit` always asks for text.

    A directory answers with its entries instead of failing: the same call that reads a
    file lists a directory, because a reader that has to choose a different verb for
    "what is here" gets the choice wrong.

    The path names its machine -- `remote://<peer>/…` for a peer, bare or
    `remote://local/…` for this one -- and a relative path stands in the calling
    session's directory, on the machine that session is placed on.
    """
    if view not in {"auto", "symbols", "text"}:
        raise Refused("read `view` is one of `auto`, `symbols`, or `text`")
    space, directory = _space(path)
    path = gongga_space.machine_of(path)[1]
    try:
        path = space.resolve(path, directory)
        info = space.stat(path)
        if info.get("is_dir"):
            entries = space.list_dir(path)
            page = entries[: int(limit)] if int(limit) > 0 else entries
            return {
                "path": path,
                "is_directory": True,
                "total_entries": len(entries),
                "returned": len(page),
                "entries": page,
            }
        text, _ = _load(space, path)
        lines = _lines(text)
        suffix = os.path.splitext(path)[1].lower()
        structured = view == "symbols" or (
            view == "auto"
            and suffix in {".rs", ".py", ".toml", ".md", ".markdown"}
            and int(offset) == 0
            and int(limit) == 0
        )
        if structured:
            try:
                language, parser, symbols = _source.symbols(path, text)
            except (SyntaxError, ValueError, tokenize.TokenError) as refused:
                if view == "symbols":
                    raise Refused(f"could not read {path} as symbols: {refused}") from None
                return _text_page(path, text, lines, offset, limit, str(refused))
            if not symbols and text.strip() and view == "auto":
                return _text_page(path, text, lines, offset, limit, "no declarations")
            return {
                "path": path,
                "view": "symbols",
                "language": language,
                "parser": parser,
                "total_lines": len(lines),
                "bytes": len(text.encode("utf-8")),
                "bodies_included": False,
                "symbols": symbols,
            }
        return _text_page(path, text, lines, offset, limit)
    finally:
        space.close()


def _text_page(path, text, lines, offset, limit, fallback_reason=None):
    first = max(0, min(int(offset), len(lines)))
    count = len(lines) - first if int(limit) <= 0 else min(int(limit), len(lines) - first)
    answer = {
        "path": path,
        "view": "text",
        "total_lines": len(lines),
        "first": first,
        "returned": count,
        "whole": first == 0 and count == len(lines),
        "bytes": len(text.encode("utf-8")),
        "text": "".join(lines[first:first + count]),
    }
    if fallback_reason is not None:
        answer["fallback_reason"] = fallback_reason
    return answer


def write(
    path: str,
    content: str,
):
    """Replace a whole file with `content`, creating its directory if it is new.

    Args:
        path: the file to replace; a `remote://` prefix names the machine.
        content: the whole new file, as the bytes it is.

    The path names its machine -- `remote://<peer>/…` for a peer, bare or
    `remote://local/…` for this one -- and a relative path stands in the calling
    session's directory, on the machine that session is placed on.
    """
    if not isinstance(content, str):
        raise Refused(f"write takes `content` as a string, and this one is {type(content).__name__}")
    space, directory = _space(path)
    path = gongga_space.machine_of(path)[1]
    try:
        path = space.resolve(path, directory)
        existed = space.stat(path)["exists"]
        bom = b""
        if existed:
            head = space.read_bytes(path, 3)
            bom = b"\xef\xbb\xbf" if head == b"\xef\xbb\xbf" else b""
        data = bom + content.encode("utf-8")
        space.write_bytes(path, data)
        return {
            "path": path,
            "bytes": len(data),
            "replaced": existed,
            "lines": len(_lines(content)),
        }
    finally:
        space.close()


def edit(
    path: str,
    edits: list[dict],
    all: bool = False,
):
    """Replace the span each hunk anchors, in one write, or change nothing.

    Args:
        path: the file to change; a `remote://` prefix names the machine.
        edits: one hunk or a list of them, each `{"old": …, "new": …}`; `old` is a
            list of segments that must occur in order.
        all: replace every occurrence of one segment instead of the one match.

    The path names its machine -- `remote://<peer>/…` for a peer, bare or
    `remote://local/…` for this one -- and a relative path stands in the calling
    session's directory, on the machine that session is placed on.
    """
    space, directory = _space(path)
    path = gongga_space.machine_of(path)[1]
    try:
        path = space.resolve(path, directory)
        text, bom = _load(space, path)
        if isinstance(edits, dict):
            edits = [edits]
        if not isinstance(edits, list) or not edits:
            raise Refused("edit takes `edits`: a list of hunks, each with `old` and `new`")
        done = []
        for index, hunk in enumerate(edits, 1):
            if not isinstance(hunk, dict):
                raise Refused(f"hunk {index} is not an object with `old` and `new`")
            old = hunk.get("old")
            new = hunk.get("new")
            if not isinstance(new, str):
                raise Refused(f"hunk {index} needs `new` as a string")
            segments = [old] if isinstance(old, str) else old
            if not isinstance(segments, list) or not segments or any(not (isinstance(s, str) and s) for s in segments):
                raise Refused(f"hunk {index} needs `old`: a string, or a list of non-empty strings")
            if all and len(segments) > 1:
                raise Refused(
                    "`all` replaces every occurrence of one segment; name one segment, "
                    "or drop `all` -- an elided span has no repeat to speak of"
                )
            if all:
                count = text.count(segments[0])
                if count == 0:
                    raise Refused(_hint(text, segments))
                start = text.find(segments[0])
                removed = count * len(segments[0])
                text = text.replace(segments[0], new)
                done.append(_measured(index, "exact", count, start, removed))
                continue
            start, end, tier = _span(text, segments)
            removed_text = text[start:end]
            text = text[:start] + new + text[end:]
            done.append(_measured(index, tier, 1, start, len(removed_text), removed_text))
        _store(space, path, text, bom)
        return {
            "path": path,
            "bytes": len(text.encode("utf-8")),
            "lines": len(_lines(text)),
            "edits": done,
        }
    finally:
        space.close()


def _measured(index, tier, count, start, removed_len, removed_text=None):
    row = {"index": index, "tier": tier, "occurrences": count, "bytes_removed": removed_len}
    if removed_text is None:
        return row
    gone = _lines(removed_text)
    row["removed_lines"] = len(gone)
    row["first_removed"] = gone[0].rstrip() if gone else ""
    row["last_removed"] = gone[-1].rstrip() if gone else ""
    return row


# Per-function harness-control requirements; omitted functions default to true.
HARNESS_CONTROL = {'read': False}
