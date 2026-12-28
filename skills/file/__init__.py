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
`old` and `new` are direct string arguments -- the text as the bytes it is, like
`write`'s `content` -- so a caller never wraps code in a JSON structure. `old` must
occur exactly once; the span it matches is replaced by `new`. The change is applied
to an in-memory copy and the file is written once, so a refused call leaves the
disk alone.

What the edit removed is reported, not assumed: `removed_lines`, and the first and
last of them, are how a caller sees that it replaced the three lines it meant and
not three hundred.
"""

import difflib
import importlib.util
import os
import tokenize

import gongga_space

#: `read` returns a page whose text is the payload the provider projection appends.
RESULT_UNESCAPE = {"read": "/message/text"}


class _PageLines(int):
    """The page size an omitted `limit` names; an int, so the signature states 2000."""


#: Lines a `read` page returns when the caller states no `limit`.
READ_PAGE_LINES = _PageLines(2000)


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


def _span(text, old):
    """Where `old` sits, as (start, end, tier), or why it does not.

    `old` must occur exactly once, so a call that names text the file repeats is
    refused and told how many times it occurs. `exact` and `indent` are the two
    tiers: the second ignores leading whitespace, which is the drift a model makes
    and a file never means.
    """
    found = _span_exact(text, old)
    if found is not None:
        return found[0], found[1], "exact"
    found = _span_indent(text, old)
    if found is not None:
        return found[0], found[1], "indent"
    raise Refused(_hint(text, old))


def _span_exact(text, old):
    where = text.find(old)
    if where < 0:
        return None
    if text.find(old, where + 1) >= 0:
        count = text.count(old)
        raise Refused(
            f"`old` occurs {count} times in the file; add surrounding lines to it, "
            f"or pass all=true to replace every occurrence: {_short(old)}"
        )
    return where, where + len(old)


def _span_indent(text, old):
    """The span an `old` that only drifted in leading whitespace pins.

    Invariant: the same one `_span_exact` keeps -- the needle must match one place,
    and a needle this tier finds more than once is refused with how many places it
    matches. The first of several is never taken: a refusal changes nothing, while a
    silent first match writes over the wrong span.
    """
    lines = _lines(text)
    at, _ = _offsets(lines)
    needle = [line.strip() for line in old.splitlines()]
    hits = [
        first for first in range(len(lines) - len(needle) + 1)
        if [segment.strip() for segment in lines[first:first + len(needle)]] == needle
    ]
    if not hits:
        return None
    if len(hits) > 1:
        raise Refused(
            f"`old` matches {len(hits)} places in the file once leading whitespace is "
            "ignored; pass the exact bytes, or add surrounding lines to pin one span: "
            f"{_short(old)}"
        )
    end_line = hits[0] + len(needle)
    start = at[hits[0]]
    end = at[end_line] if end_line < len(at) else len(text)
    return start, end


def _short(segment):
    first = segment.splitlines()[0] if segment.splitlines() else segment
    return repr(first[:80])


def _hint(text, old):
    """The sentence an `old` that matched nothing gets: where the closest line is."""
    wanted = (old.splitlines() or [""])[0].strip()
    lines = _lines(text)
    best, at = 0.0, None
    for index, line in enumerate(lines):
        ratio = difflib.SequenceMatcher(None, wanted, line.strip()).ratio()
        if ratio > best:
            best, at = ratio, index
    where = f"the closest line is {at + 1}: {lines[at].rstrip()!r}" if at is not None else ""
    return (
        f"no match for {_short(old)} (the file has {len(lines)} lines); {where}. "
        "Read the file again and pass what is there now; nothing was changed."
    )


def read(
    path: str,
    offset: int = 0,
    limit: int = READ_PAGE_LINES,
    view: str = "auto",
):
    """A source file's declarations, or a page of its original text. A read is not
    capped: the page is what `offset` and `limit` ask for, and `limit` defaults to
    2000 lines.

    Args:
        path: the file to read, or a directory to list; a `remote://` prefix names the
            machine.
        offset: the first line of the page, zero-based; a nonzero value always asks for
            text.
        limit: how many lines of the page; default 2000; 0 is to the end of the file.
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
    defaulted = limit is READ_PAGE_LINES
    page_limit = int(limit)
    space, directory = _space(path)
    path = gongga_space.machine_of(path)[1]
    try:
        path = space.resolve(path, directory)
        info = space.stat(path)
        if info.get("is_dir"):
            entries = space.list_dir(path)
            page = entries[:page_limit] if page_limit > 0 else entries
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
            and (defaulted or page_limit == 0)
        )
        if structured:
            try:
                language, parser, symbols = _source.symbols(path, text)
            except (SyntaxError, ValueError, tokenize.TokenError) as refused:
                if view == "symbols":
                    raise Refused(f"could not read {path} as symbols: {refused}") from None
                return _text_page(path, text, lines, offset, page_limit, str(refused))
            if not symbols and text.strip() and view == "auto":
                return _text_page(path, text, lines, offset, page_limit, "no declarations")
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
        return _text_page(path, text, lines, offset, page_limit)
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
    old: str,
    new: str,
    all: bool = False,
):
    """Replace the one span `old` anchors, in one write, or change nothing.

    Args:
        path: the file to change; a `remote://` prefix names the machine.
        old: the text to find, as the bytes it is; it must occur exactly once.
        new: the text that replaces it, as the bytes it is; empty deletes the span.
        all: replace every occurrence of `old` instead of insisting it occurs once.

    The path names its machine -- `remote://<peer>/…` for a peer, bare or
    `remote://local/…` for this one -- and a relative path stands in the calling
    session's directory, on the machine that session is placed on.
    """
    space, directory = _space(path)
    path = gongga_space.machine_of(path)[1]
    try:
        path = space.resolve(path, directory)
        text, bom = _load(space, path)
        if not isinstance(old, str) or not old:
            raise Refused("edit needs `old`: a non-empty string, the text to find")
        if not isinstance(new, str):
            raise Refused("edit needs `new` as a string")
        if all:
            count = text.count(old)
            if count == 0:
                raise Refused(_hint(text, old))
            start = text.find(old)
            removed = count * len(old)
            text = text.replace(old, new)
            done = _measured(1, "exact", count, start, removed)
        else:
            start, end, tier = _span(text, old)
            removed_text = text[start:end]
            text = text[:start] + new + text[end:]
            done = _measured(1, tier, 1, start, len(removed_text), removed_text)
        _store(space, path, text, bom)
        return {
            "path": path,
            "bytes": len(text.encode("utf-8")),
            "lines": len(_lines(text)),
            "edits": [done],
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
