---
name: multimodal
description: Attach an image, video or audio file by writing `@multimodal(<path>)` (or `@multimodal(<path>, fps = <float>)` for a video sampling rate on MiniMax) in any tool output -- a command that prints the line is enough, and it can ride beside the command's own work in the same call. `show(paths, check=false, fps=null)` is only an optional helper that checks the bytes and spells the reference. If a user message already contains `@multimodal(...)`, the media is already in your input: inspect it directly and do not call `show` or `read` to open it again. Remote sessions print `@multimodal(remote://<name>/<path>)` so the harness reads on the named machine.
compatibility: Needs Python 3
---

# Attach media

One line of text in a tool's output attaches a file, and that is the whole
protocol:

```
@multimodal(C:/media/shot.png)
```

The harness scans every tool result for `@multimodal(<path>)` -- a shell command's
output as much as a skill's answer. It reads the file on the machine the path
names, keeps an immutable copy in the home, and sends the copy in the modality and
content-part shape the selected provider face supports.

So the ordinary way is to print the line from work you are already doing:
`ls out && echo "@multimodal(C:/out/frame.png)"`, or the last line of a script.
Nothing has to be waited for, and no second call is needed.

**Write `@multimodal(<path>)`.** A bare `@C:\...\clip.mp4` is not a reference and is
left as text. Do not paste base64 into a tool answer.

## Video sampling rate: `fps`

A video reference can add a second member, `fps = <float>`:

```
@multimodal(C:/media/clip.mp4, fps = 5)
```

`fps` is the video sampling frequency: how many frames per second of video duration
the provider extracts for the visual encoder. Omitted, MiniMax's default (`2`)
applies. On MiniMax the allowed range is `0.2` to `5`; the harness only requires a
finite number greater than `0` and never clamps it, so an out-of-range value is
refused by MiniMax itself.

`fps` is sent only on MiniMax video parts (`source.fps` on Anthropic Messages,
`video_url.fps` on Chat Completions). Rules that keep a reference parseable:

- `fps` belongs to **video** only: on an image or audio file the harness refuses
  the attachment (with a note in tool results) rather than dropping `fps` silently.
- Bad `fps` syntax (non-number, `<= 0`, unknown keyword, repeated `fps`) is not a
  reference at all and stays literal text. One trailing comma before `)` is fine.
- A path containing a comma must be quoted:
  `@multimodal("C:/media/a,b.mp4", fps = 2)`. Paths with spaces or parentheses
  need no quotes as long as parentheses balance.

**An attachment already present in a user message is already model input.** Do not
call `show`, `read`, or any other tool to open it again, and do not claim that you lack
a visual view merely because a tool cannot decode the file. Inspect the supplied image,
video or audio directly. Print a new reference only for a file that is not already in
the conversation.

## `show`, the optional helper

`show` prints those reference lines for a list of paths: it reads each file's header
to refuse a name whose bytes are not media, and it spells the path the way the
session's machine space requires. It attaches nothing by itself -- its answer is the
same `@multimodal(...)` line, which is what the harness picks up. Reach for it when
paths need checking or the machine spelling is in doubt; do not spend a separate call
on it when a command is already running that could print the line.

This skill is a Python package. A call is a function name and JSON arguments:

```
show     # paths is a list of files; optional fps adds `fps = <fps>` to video lines
```

```bash
# `session` is supplied by the harness; these are show's own arguments.
R() { gongga-cli "{\"name\":\"$1\",\"skill\":\"multimodal\",\"args\":$2}"; }
R show '{"paths":["/path/to/shot.png"]}'
R show '{"paths":["clip.mp4"],"fps":5}'
R show '{"paths":["clip.mp4","voice.wav"],"check":true}'
```

Relative paths use the call's `cwd`, or the session directory when it is omitted.
`check=true` reports the detected modality, MIME type and byte size without printing
a reference.

## Remote paths

A bare path in a tool's output is read on the machine that printed it, in that tool's
directory; `remote://<name>/<path>` names another machine outright. When the session
stands on a peer, `show` does not read the file locally: it spells the reference for
that space and prints, for example:

```
@multimodal(remote://build//home/build/shot.png)
```

The harness fetches the bytes on `build`. A file on this machine, named from a session
standing on a peer, is written `@multimodal(remote://local/C:/path/to/file)`. The
machine prefix is part of the path, not an extra argument. Parentheses in a path are
counted as a group; an unbalanced path is refused rather than printed as a broken
reference.

## What is accepted

The bytes decide, never the extension:

- images: PNG, JPEG, GIF, WebP and BMP, with the server's structural image checks;
- video: MP4, QuickTime, WebM, Matroska and AVI containers;
- audio: WAV, MP3, FLAC and Ogg containers.

The bytes are read where the file is, a peer included: a file on another machine is
checked through the runner, so a name written wrong there is reported on stderr and
gets no reference instead of printing one that never expands. A missing, unreadable,
empty or unrecognized file is reported on stderr and gets no reference. The server
remains the authority on the whole file: a truncated image that passes this skill's
header check is still refused when the message or tool result is expanded.

## How the provider receives it

| Provider face | Image | Audio | Video |
| --- | --- | --- | --- |
| OpenAI Responses | `input_image`, file id or inline | `input_audio` for WAV or MP3 | explicit text notice; this face has no video input part |
| Chat Completions | `image_url` | `input_audio` for WAV or MP3 | `video_url`: `ms://<file-id>` on Kimi, `mm_file://<file_id>` on MiniMax (with `fps` when stated), inline `data:` elsewhere |
| Anthropic Messages | `image` base64 | explicit text notice | `type="video"` with `mm_file://<file_id>` on MiniMax (`source.fps` when stated); explicit text notice on every other endpoint |

The roster's `modalities` decides whether the model accepts the file's modality. An
explicit list without that modality refuses the attachment before it is copied; an
omitted list means the roster has no opinion. A face that has no part for a modality
keeps a sentence naming the file instead of sending a field the provider never
promised to read.

Video on Kimi and MiniMax and images on Responses are uploaded through the provider's
Files API before the request names their file id. If an image upload fails, its saved
bytes go inline; if a Kimi or MiniMax video upload fails, the request says so in a
text notice rather than sending bytes that face would reject. The transcript records
the home's copy id (plus `fps` when stated), never a provider file id, so an expired
provider upload can be created again without changing what the row says.

## Verify delivery

Printing a reference is not proof that the model received it. Ask a question about the
image, a frame or the sound in the next turn. A capability refusal, unsupported
provider-face projection or upload failure is reported by the harness rather than
silently treated as successful delivery.
