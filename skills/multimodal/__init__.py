"""Print media references for the harness to attach to this turn.

Attaching a file is one reference written in a tool's output: the harness scans every
tool result for `@multimodal(<path>)`, copies each named file into the home, and
projects it into the provider face the model uses. A command that prints the line is
therefore enough, beside whatever else it prints, and no call of this package is
needed. This package is an optional helper that prints those references for files
whose bytes identify supported media; it never uploads or base64-encodes them.

    show(paths, check=False, fps=None)   # a list of paths, one reference line each

A path this call cannot show is reported on stderr, beside the answer rather than
inside it: prose among references is prose the harness would try to parse.
"""

import math as _math
import os as _os
import typing
import sys as _sys

import gongga_space


def _die(message):
    """A refusal, in the shape a caller can catch and a package runner can print."""
    raise RuntimeError(message)


def _note(message):
    """A path this call cannot show, said where the harness prints it beside the answer."""
    print(f"multimodal: {message}", file=_sys.stderr)


def _media_type(head):
    """The media type and modality stated by the file header.

    # Invariant

    The extension is never evidence. The server repeats detection on the whole
    file and keeps its stricter image checks; this is the skill-side refusal for
    names that are not media at all.
    """
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "image"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", "image"
    if head.startswith(b"BM"):
        return "image/bmp", "image"
    if len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp", "image"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return ("video/quicktime" if head[8:12] == b"qt  " else "video/mp4"), "video"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return ("video/webm" if b"webm" in head else "video/x-matroska"), "video"
    if len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"AVI ":
        return "video/x-msvideo", "video"
    if len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "audio/wav", "audio"
    if head.startswith(b"ID3") or (
        len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0
    ):
        return "audio/mpeg", "audio"
    if head.startswith(b"fLaC"):
        return "audio/flac", "audio"
    if head.startswith(b"OggS"):
        return "audio/ogg", "audio"
    return None


def _reference(path, session_space):
    """A local media file as a message in this session must spell it.

    # Invariant

    Bare here, where a bare path is this machine's; `remote://local/` in a session
    standing on a peer, where a bare path would be read on that peer. See
    `docs/notes/server-multimodal.md`.
    """
    return f"remote://local/{path}" if session_space.name else path


def show(
    paths: list,
    check: bool = False,
    cwd: typing.Optional[str] = None,
    fps: typing.Optional[float] = None,
):
    r"""Print `@multimodal(<path>[, fps = <float>])` reference lines for media files -- an optional helper.

    A reference written in any tool output already attaches that file: printing it
    costs no call. This function only checks the bytes and spells the path, and its
    answer is the same line. One line per readable media file in `paths`.

    Args:
        paths: the media files to name, each stating its machine like every other path.
        check: say what each file is instead of printing its reference.
        cwd: the directory a relative name stands in, and the machine it names.
        fps: optional video sampling frequency (MiniMax 0.2-5, default 2), written as `fps = <value>` on video references only.

    # Invariant

    One path rule with `read`/`write`/`edit` (`gongga_space.space_for`): a name that
    carries `remote://` names the machine the bytes are on, else a `cwd` that carries one
    does, else the session's own. `cwd` is also the directory a relative name is joined
    against, so a `cwd` on a peer reads a relative name there. A file a peer holds travels
    as `@multimodal(remote://<name>/<path>)`, which the harness fetches there; one this
    machine holds, in a session standing here, as `@multimodal(<path>)`. A session standing
    on a peer states the machine even for a file here (`remote://local/`), because a bare
    path is read where that session stands. A path is printed whole inside the
    parentheses, and the parser counts them, so an unbalanced parenthesis is refused.
    A path holding a comma is quoted (`"..."`) so the comma is never read as the `fps`
    separator. `fps` is a finite positive number on video only: a non-video path given
    `fps` is reported on stderr and gets no reference. The bytes are verified where the
    file is, a peer included, through the runner: a name nothing can be read for is
    reported on stderr and gets no reference.
    """
    if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
        _die('paths is a list of path strings, e.g. ["C:/media/clip.mp4"]')
    if not paths:
        _die("name at least one media file")
    if fps is not None and (
        isinstance(fps, bool)
        or not isinstance(fps, (int, float))
        or not _math.isfinite(fps)
        or fps <= 0
    ):
        _die("fps must be a finite number greater than 0 (MiniMax accepts 0.2-5, default 2)")
    session_space, _ = gongga_space.space_for(cwd=cwd)
    lines = []
    for given in paths:
        try:
            space, directory = gongga_space.space_for(cwd=cwd, path=given)
        except gongga_space.SpaceError as refused:
            _die(str(refused))
        stated, plain = gongga_space.machine_of(given)
        # A path this machine holds is this machine's, whatever session asked: a caller's
        # own file is here, and a reference naming the peer for it is one nothing can
        # read there. Only a path the call did not place, and that is here, is re-homed.
        if stated is None and space.name and _os.path.exists(plain) and _os.path.isabs(plain):
            space = gongga_space.Space.named(None)
        path = space.resolve(plain, directory)
        # Verified on the machine that holds it, a peer included: the harness reads the
        # bytes there when the reference is expanded, so a name nothing can be read for
        # is refused here rather than printed as a reference that expires silently.
        where = "" if space.is_local else f" on remote {space.name}"
        try:
            info = space.stat(path)
        except gongga_space.SpaceError as error:
            _note(f"cannot read {given}: {error}")
            continue
        if not info.get("exists") or not info.get("is_file"):
            _note(f"cannot read {given}: no file at {path}{where}")
            continue
        size = info.get("size", 0)
        if size == 0:
            _note(f"cannot read {given}: the file is empty ({path}{where})")
            continue
        try:
            head = space.read_bytes(path, limit=32)
        except gongga_space.SpaceError as error:
            _note(f"cannot read {given}: {error}")
            continue
        found = _media_type(head)
        if found is None:
            _note(
                f"{given} is not supported image, video or audio media; its header does not "
                f"identify a supported container (first bytes: {head[:8]!r})"
            )
            continue
        media, modality = found
        if check:
            lines.append(f"{given}: {modality}, {media}, {size} bytes")
            continue
        if fps is not None and modality != "video":
            _note(f"{given}: fps applies only to video, not {modality}")
            continue
        if path.count("(") != path.count(")"):
            _note(
                f"{given}: the path has an unbalanced parenthesis, and an @multimodal(...) "
                f"reference is read by counting them -- copy it under another name first"
            )
            continue
        reference = (
            _reference(path, session_space)
            if space.is_local
            else f"remote://{space.name}/{path}"
        )
        if "," in reference:
            reference = f'"{reference}"'
        rate = "" if fps is None else f", fps = {fps}"
        lines.append(f"@multimodal({reference}{rate})")

    if not lines:
        _die("no media was shown: every path was refused, and stderr says why")
    return "\n".join(lines)


# Per-function harness-control requirements; omitted functions default to true.
HARNESS_CONTROL = {"show": False}
