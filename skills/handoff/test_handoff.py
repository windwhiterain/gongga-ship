#!/usr/bin/env -S uv run --no-project python
"""Tests for the `handoff` package, against a throwaway database.

The point of these is the destructive path: nothing may be deleted before the
copy in the mentor has been checked, and an emptied session must still be able
to run. So the checks that matter are the refusal and the rollback, not the
happy path.

    uv run --no-project python test_handoff.py

The standalone schema is the minimum the package touches. The release gate
passes `--schema-source crates/server/src/store.rs`, so the same checks also run
against the server's current schema instead of a fixture that can drift.
"""

import gc
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.abspath(os.path.join(HERE, "..", "gongga"))
sys.path.insert(0, HARNESS)
from gongga_skill import python_command  # noqa: E402

#: The package contract: a skill is asked one JSON request on its stdin.
CONTRACT = os.path.join(HERE, "..", "gongga", "gongga_skill.py")

SCHEMA = """
create table sessions (
    id integer primary key,
    name text not null unique,
    session_key text not null default '',
    status text not null default 'idle',
    model text not null,
    cwd text not null,
    created_at integer not null,
    updated_at integer not null,
    model_name text,
    context_limit integer,
    thinking_effort integer,
    context_tokens integer not null default 0,
    mentor_of integer
);
create table messages (
    id integer primary key,
    session_id integer not null,
    [index] integer not null,
    kind text not null,
    content text,
    display text not null,
    call_id text,
    created_at integer not null
);
"""


def server_schema(path):
    """The schema the server writes, taken from the file that holds it.

    It used to be an inline `const SCHEMA` in `store.rs`; it is now `schema_tables.sql`,
    which `store.rs` includes. Read SQL as SQL, and keep both older forms working: a
    checkout that still has the constant, and one that names the file with `include_str!`.
    """
    source = open(path, encoding="utf-8").read()
    if os.path.splitext(path)[1] == ".sql":
        return source
    opening = 'const SCHEMA: &str = r#"'
    start = source.find(opening)
    if start >= 0:
        start += len(opening)
        end = source.find('"#;', start)
        if end < 0:
            raise ValueError(f"unterminated schema constant in {path}")
        return source[start:end]
    marker = 'include_str!("'
    at = source.find(marker)
    if at >= 0:
        at += len(marker)
        close = source.find('"', at)
        if close > at:
            beside = os.path.join(os.path.dirname(path), source[at:close])
            with open(beside, encoding="utf-8") as file:
                return file.read()
    raise ValueError(f"no schema in {path}")


def wire_item(kind, payload):
    """The distinct model and reader shapes written by the current server."""
    if kind == "text":
        role = payload.get("role") or "user"
        text = payload.get("text") or ""
        if role == "assistant":
            return {"role": role, "content": [{"type": "output_text", "text": text}]}
        return {"role": role, "content": text}
    if kind == "tool_call":
        return {"type": "function_call", **payload}
    if kind == "tool_result":
        return {
            "type": "function_call_output",
            "call_id": payload["call_id"],
            "output": payload["output"],
        }
    return payload


def command_stub(tmp):
    """A stand-in for the harness's command, recording what it is asked to send.

    The script hands the handoff note to `send_message` rather than writing a row
    itself, so what is checked here is the argument it hands over. The stub is a
    shell script on POSIX and a `.cmd` on Windows: an interpreter is what a test
    has, and a real `gongga-cli` is an executable the fixture does not have.
    """
    log = os.path.join(tmp, "sent.jsonl")
    stub = os.path.join(tmp, "stub_command.py")
    with open(stub, "w", encoding="utf-8") as f:
        f.write(
            "import json\n"
            "import sys\n"
            f"with open({log!r}, 'a', encoding='utf-8') as out:\n"
            "    out.write(json.dumps(sys.argv[1:], ensure_ascii=False) + '\\n')\n"
            "print(json.dumps({'t': 'cmd_result', 'id': 1, 'ok': True, "
            "'message': 'message queued for the next step boundary'}))\n"
        )
    command = (
        subprocess.list2cmdline(python_command(stub))
        if os.name == "nt"
        else shlex.join(python_command(stub))
    )
    if os.name == "nt":
        path = os.path.join(tmp, "gongga-cli.cmd")
        with open(path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(f"@{command} %*\n")
    else:
        path = os.path.join(tmp, "gongga-cli")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\nexec {command} "$@"\n')
        os.chmod(path, 0o755)
    return path, log


class Home:
    """A home directory whose database the script under test can be pointed at."""

    def __init__(self, tmp):
        self.path = tmp
        self.db = os.path.join(tmp, "gongga.db")
        self.cli, self.log = command_stub(tmp)
        sqlite3.connect(self.db).close()
        self.c = sqlite3.connect(self.db)
        self.c.executescript(SCHEMA)
        self.c.row_factory = sqlite3.Row

    def sent(self):
        """Every command the script handed to the command layer, oldest first."""
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def session(self, name, model="p/m1", cwd="C:/work", tokens=777000):
        self.c.execute(
            "insert into sessions (name, session_key, model, cwd, created_at, updated_at, context_tokens)"
            " values (?, ?, ?, ?, 1, 1, ?)",
            (name, "key-" + name, model, cwd, tokens),
        )
        self.c.commit()
        return self.c.execute("select id from sessions where name=?", (name,)).fetchone()["id"]

    def add(self, sid, kind, payload, index=None):
        if index is None:
            index = self.c.execute(
                "select coalesce(max([index]),0)+1 from messages where session_id=?", (sid,)
            ).fetchone()[0]
        content = json.dumps(wire_item(kind, payload), ensure_ascii=False)
        display = json.dumps(payload, ensure_ascii=False)
        call_id = payload.get("call_id") if kind in ("tool_call", "tool_result") else None
        self.c.execute(
            """insert into messages
                (session_id, [index], kind, content, display, call_id, created_at)
                values (?, ?, ?, ?, ?, ?, 1)""",
            (sid, index, kind, content, display, call_id),
        )
        self.c.commit()
        return index

    def rows(self, sid):
        return self.c.execute(
            """select [index], kind, content, display, call_id from messages
                where session_id=? order by [index]""",
            (sid,),
        ).fetchall()

    def close(self):
        self.c.close()


def run(home, function, cli=True, session="main", **args):
    """Runs the package as the shell of `session` would.

    The caller's name is not an argument any more: it is what the server exports to
    the shell it started, so a test says which shell by setting the same variable --
    and `session=None` is a shell that lost it, which must be refused.

    A package skill is asked one request on stdin (`skills/gongga/gongga_skill.py`), so the
    call's arguments are the function's own keyword arguments: nothing here is
    spelled as a command line.
    """
    env = dict(os.environ, GONGGA_HOME=home.path)
    # Unset on purpose, to reach the failure path a shell that lost it would.
    env.pop("GONGGA_CLI", None)
    env.pop("GONGGA_SESSION", None)
    if session is not None:
        env["GONGGA_SESSION"] = session
    if cli:
        env["GONGGA_CLI"] = home.cli
    request = json.dumps({"skill": HERE, "function": function, "args": args})
    return subprocess.run(
        python_command(CONTRACT),
        input=request,
        capture_output=True,
        text=True,
        env=env,
    )


def trajectory(*payloads):
    """The shapes the server writes: text, a call, its result, and text again."""
    return list(payloads)


def test_guards():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        h = Home(tmp)
        sid = h.session("main")
        h.add(sid, "text", {"role": "user", "text": "hi"})

        # Continue is an explicit decision, not an optional flag with a default.
        p = run(h, "handoff", note="note")
        assert p.returncode != 0 and "continue" in p.stderr, p.stderr
        assert len(h.rows(sid)) == 1, "a missing continue must not delete"
        assert h.sent() == [], "a missing continue must not send a note"

        p = run(h, "handoff", note="note", **{"continue": "yes"})
        assert p.returncode != 0 and "continue must be a boolean" in p.stderr, p.stderr
        assert len(h.rows(sid)) == 1, "an invalid continue must not delete"
        assert h.sent() == [], "an invalid continue must not send a note"

        p = run(h, "handoff", mentor="main/m", note="   ", **{"continue": True})
        assert p.returncode != 0 and "empty note" in p.stderr, p.stderr
        assert len(h.rows(sid)) == 1, "a refused handoff must not delete"

        # The caller is the shell's session and nothing else: a shell that lost the
        # variable cannot say whose trajectory it is, so it is refused rather than
        # guessed at.
        p = run(h, "handoff", note="note", session=None, **{"continue": True})
        assert p.returncode != 0 and "GONGGA_SESSION" in p.stderr, p.stderr
        assert len(h.rows(sid)) == 1, "a refused handoff must not delete"

        # An archive is a child of the session that made it: a name outside that
        # subtree is refused, which is what keeps a handover from being aimed at
        # somebody else's trajectory -- `@monitor` included.
        for outside in ("md", "main2/m", "@monitor", "@monitor/mentor", "main"):
            p = run(h, "handoff", mentor=outside, note="note", **{"continue": True})
            assert p.returncode != 0 and "is not under" in p.stderr, (outside, p.stderr)
            assert len(h.rows(sid)) == 1, f"{outside} must not delete anything"

        p = run(h, "handoff", mentor="unknown/m", note="note", session="unknown", **{"continue": True})
        assert p.returncode != 0 and "no session named" in p.stderr, p.stderr

        h.session("empty")
        p = run(h, "handoff", mentor="empty/m", note="note", session="empty", **{"continue": True})
        assert p.returncode != 0 and "no trajectory" in p.stderr, p.stderr

        # A mentor is already the archive: handing it off would copy the same
        # transcript again and leave the continuation with a second generation.
        archive = h.session("main/archive")
        h.c.execute("update sessions set mentor_of = ? where id = ?", (sid, archive))
        h.c.commit()
        h.add(archive, "text", {"role": "user", "text": "archived"})
        before = len(h.rows(archive))
        p = run(h, "handoff", mentor="main/archive/again", note="note", session="main/archive", **{"continue": True})
        assert p.returncode != 0 and "mentor cannot hand off" in p.stderr, p.stderr
        assert len(h.rows(archive)) == before, "a refused mentor handoff must not delete"
        assert h.sent() == [], "a refused mentor handoff must not send a note"
        h.close()


def test_handoff_moves_every_row_then_empties():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        h = Home(tmp)
        sid = h.session("main")
        source = trajectory(
            ("text", {"role": "user", "text": "改服务端"}),
            ("tool_call", {"call_id": "c1", "name": "bash", "arguments": "{\"command\":\"mbx test\"}"}),
            ("tool_result", {"call_id": "c1", "output": "407 passed", "attachments": []}),
            ("text", {"role": "assistant", "text": "绿了"}),
        )
        for kind, payload in source:
            h.add(sid, kind, payload)
        note = "用户要 A；B 失败因为 C；现在在 D"
        p = run(h, "handoff", mentor="main/mentor-main", note=note, **{"continue": True})
        assert p.returncode == 0, p.stderr
        report = json.loads(p.stdout)
        assert report["mentor_created"] is True and report["rows_copied"] == 4, report

        mid = h.c.execute("select id from sessions where name='main/mentor-main'").fetchone()["id"]
        mentor = h.rows(mid)
        assert len(mentor) == 6, [dict(r) for r in mentor]
        assert "handed off" in json.loads(mentor[0]["display"])["text"]
        assert [(r["kind"], r["content"], r["display"], r["call_id"]) for r in mentor[1:-1]] == [
            (
                k,
                json.dumps(wire_item(k, v), ensure_ascii=False),
                json.dumps(v, ensure_ascii=False),
                v.get("call_id") if k in ("tool_call", "tool_result") else None,
            )
            for k, v in source
        ], "every row must arrive with its wire item, reader payload and call id"
        assert mentor[-1]["kind"] == "inject", dict(mentor[-1])
        notice = json.loads(mentor[-1]["display"])["text"]
        assert "now the mentor of `main`" in notice, notice
        assert "Only answer its questions" in notice, notice
        assert "a mentor cannot hand off again" in notice, notice

        # Nothing is left but the row the server appends when this command
        # returns: no row of the past, and no note stored beside the trajectory.
        mine = h.rows(sid)
        assert mine == [], [dict(r) for r in mine]

        # The note went out as the message an operator would send, to this
        # session, and the measurement of a trajectory that no longer exists is
        # zeroed so the next step does not remind about it.
        sent = [json.loads(e[0]) for e in h.sent()]
        assert [s["name"] for s in sent] == ["send_message"], sent
        assert sent[0]["args"]["session"] == "main" and sent[0]["args"]["continue"] is True, sent
        assert sent[0]["args"]["message"].endswith(note), sent
        assert "You are continuing `main`" in sent[0]["args"]["message"], sent
        s = h.c.execute("select context_tokens from sessions where id=?", (sid,)).fetchone()
        assert s["context_tokens"] == 0, dict(s)
        h.add(sid, "text", {"role": "user", "text": "醒来第一句"})
        assert [json.loads(r["display"])["text"] for r in h.rows(sid)] == ["醒来第一句"], "index restarts at 1"
        m = h.c.execute("select model, cwd from sessions where id=?", (mid,)).fetchone()
        assert (m["model"], m["cwd"]) == ("p/m1", "C:/work"), dict(m)

        # A second handover asks for the same mentor and gets a new name under it:
        # one archive per handover, because the continuation reads its mentor from row one
        # and two generations in one trajectory cannot be told apart.
        keep = h.add(mid, "text", {"role": "user", "text": "mentor 自己的旧行"}, index=900)
        h.add(sid, "text", {"role": "user", "text": "第二轮"})
        before = len(h.rows(mid))
        p = run(h, "handoff", mentor="main/mentor-main", note="第二份", **{"continue": True})
        assert p.returncode == 0, p.stderr
        second = json.loads(p.stdout)
        # Two rows this time: what the emptied session woke up to, and what came
        # after it. No call was in flight, so the archive takes both and the
        # session starts from index 1 again.
        assert second["rows_copied"] == 2 and second["call_in_flight"] is None, second
        assert second["mentor"] == "main/mentor-main/2", second
        assert second["mentor_created"] is True, second
        assert [json.loads(e[0])["name"] for e in h.sent()] == ["send_message"] * 2, h.sent()
        assert json.loads(h.sent()[-1][0])["args"]["message"].endswith("第二份"), h.sent()
        # The first archive is exactly as it was left: not one row gained, and its
        # own row is still there.
        assert len(h.rows(mid)) == before, (before, len(h.rows(mid)))
        again = h.c.execute("select content from messages where session_id=? and [index]=900", (mid,)).fetchone()
        assert "mentor 自己的旧行" in again["content"], "the old archive must not be rewritten"
        assert keep == 900
        # And the second archive holds the second handover, names in the report.
        second_mid = h.c.execute("select id from sessions where name='main/mentor-main/2'").fetchone()["id"]
        assert len(h.rows(second_mid)) == 1 + 2 + 1, len(h.rows(second_mid))
        h.close()


def test_continue_false_archives_without_opening_a_turn():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        h = Home(tmp)
        sid = h.session("main")
        h.add(sid, "text", {"role": "user", "text": "做完了"})
        note = "用户要的事情已完成；这里只归档"

        p = run(h, "handoff", mentor="main/archive", note=note, **{"continue": False})
        assert p.returncode == 0, p.stderr
        report = json.loads(p.stdout)
        assert report["rows_copied"] == 1 and report["deleted"] == 1, report
        assert "without opening a turn" in report["you"], report
        assert h.rows(sid) == [], [dict(r) for r in h.rows(sid)]

        sent = [json.loads(e[0]) for e in h.sent()]
        assert len(sent) == 1 and sent[0]["name"] == "send_message", sent
        assert sent[0]["args"]["continue"] is False, sent
        assert sent[0]["args"]["message"] == f"{report['you']}\n\n{note}", sent
        h.close()


def test_schema_requires_continue():
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    required = schema["functions"]["handoff"]["required"]
    assert "continue" in required, required


def test_handoff_keeps_nothing_but_the_note():
    """The call this handover runs goes with the trajectory it emptied.

    The server refuses an answer whose call is no longer in the trajectory, so the
    learner wakes up to the note alone: one message, once. The archive keeps the call
    and answers it there, because a mentor reads its own trajectory back as a request.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        h = Home(tmp)
        sid = h.session("main")
        h.add(sid, "text", {"role": "user", "text": "清空你自己"})
        h.add(sid, "tool_call", {"call_id": "c-live", "name": "bash", "arguments": "{\"command\":\"trajectory handoff\"}"})

        p = run(h, "handoff", mentor="main/archive", note="要做 X；Y 失败因为 Z", **{"continue": True})
        assert p.returncode == 0, p.stderr
        report = json.loads(p.stdout)
        assert report["call_in_flight"] == "c-live", report
        assert report["rows_copied"] == 2 and report["deleted"] == 2, report
        assert report["through_index"] == 2 and report["mentor_rows"] == 5, report
        assert "archive" in report["you"] and "get_trajectory" in report["you"], report
        assert "continue the current work" in report["you"], report
        assert "no clean state is required" in report["you"], report

        # Not one row survives: the note the command layer delivers is the whole of
        # the continuation's new context, and the opening instructions travel inside
        # that same message because the call they used to answer was cut.
        assert h.rows(sid) == [], [dict(r) for r in h.rows(sid)]
        sent = [json.loads(e[0]) for e in h.sent()]
        assert len(sent) == 1 and sent[0]["name"] == "send_message", sent
        assert sent[0]["args"]["message"] == f"{report['you']}\n\n要做 X；Y 失败因为 Z", sent

        # The archive holds the whole exchange, and the copied call is answered
        # there: a mentor reads its own trajectory back as a valid request.
        mid = h.c.execute("select id from sessions where name='main/archive'").fetchone()["id"]
        mentor = h.rows(mid)
        assert [r["kind"] for r in mentor] == ["text", "text", "tool_call", "tool_result", "inject"], [dict(r) for r in mentor]
        closing = json.loads(mentor[-2]["content"])
        assert closing["call_id"] == "c-live", closing
        assert "mentor of `main`" in closing["output"], closing
        notice = json.loads(mentor[-1]["display"])["text"]
        assert "now the mentor of `main`" in notice, notice
        assert "Only answer its questions" in notice, notice

        h.close()

def test_a_bad_copy_rolls_everything_back():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        h = Home(tmp)
        sid = h.session("main")
        h.add(sid, "text", {"role": "user", "text": "如果被篡改就别删"})
        h.add(sid, "text", {"role": "assistant", "text": "这行不该消失"})
        run(h, "handoff", mentor="main/m1", note="第一轮", **{"continue": True})
        mid = h.c.execute("select id from sessions where name='main/m1'").fetchone()["id"]
        # The next handover asks for the same mentor and is given `m1/2`: the
        # tampering below has to follow the name the script will really use.
        target = h.c.execute(
            """insert into sessions (name, session_key, status, model_name, model, cwd, created_at, updated_at)
                values ('main/m1/2', 'key-main/m1/2', 'idle', 'm1', 'p/m1', 'C:/work', 0, 0)"""
        ).lastrowid
        if target is None:
            raise RuntimeError("the tampered session insert produced no id")
        h.c.commit()
        mid = target
        sid = h.c.execute("select id from sessions where name='main'").fetchone()["id"]
        h.add(sid, "text", {"role": "user", "text": "第二轮"})

        # Whatever tampers with the copy, the delete must not follow it.
        h.c.execute(
            f"""create trigger tamper after insert on messages
                when new.session_id = {int(mid)} and new.kind = 'text'
                begin
                  update messages set content = '{{"role":"user","text":"TAMPERED"}}' where id = new.id;
                end"""
        )
        h.c.commit()
        mentor_before = len(h.rows(mid))
        mine_before = len(h.rows(sid))
        p = run(h, "handoff", mentor="main/m1", note="第三份", **{"continue": True})
        assert p.returncode != 0 and "the copy differs" in p.stderr, p.stderr
        assert len(h.rows(sid)) == mine_before, "the learner kept every row"
        assert len(h.rows(mid)) == mentor_before, "the mentor gained nothing"
        # Only the first, successful handover reached the command layer.
        sent = [json.loads(e[0]) for e in h.sent()]
        assert [s["name"] for s in sent] == ["send_message"], sent
        assert sent[0]["args"]["message"].endswith("第一轮"), sent
        h.close()


def test_read_shows_every_row_that_is_actually_sent():
    """Nothing is hidden behind a note: what is sent is what is in the table."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        h = Home(tmp)
        sid = h.session("main")
        h.add(sid, "text", {"role": "user", "text": "第一句"})
        h.add(sid, "tool_call", {"call_id": "c", "name": "bash", "arguments": "{}"})
        h.add(sid, "tool_result", {"call_id": "c", "output": "ok", "attachments": []})
        h.add(sid, "text", {"role": "assistant", "text": "第二句"})

        out = json.loads(run(h, "read").stdout)
        assert out["live_messages"] == 2 and out["shown_messages"] == 2, out
        assert [message["text"] for message in out["messages"]] == ["第一句", "第二句"], out
        assert out["last_index"] == 4, out

        # A note is a message like any other, so reading has nothing to add to it.
        h.add(sid, "text", {"role": "user", "text": "第一课"})
        out = json.loads(run(h, "read").stdout)
        assert [message["text"] for message in out["messages"]][-1] == "第一课", out
        assert "handover" not in out, out
        h.close()


def test_a_note_that_cannot_be_sent_is_printed():
    """A shell without the command layer empties the session and says so.

    The note is the continuation's only copy at that point, so losing it silently would be
    the one unrecoverable failure this command has.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        h = Home(tmp)
        sid = h.session("main")
        h.add(sid, "text", {"role": "user", "text": "清空你自己"})

        note = "用户要 A；下一步读 docs/notes/x.md"
        p = run(h, "handoff", mentor="main/m", note=note, cli=False, **{"continue": True})
        assert p.returncode != 0, p.stdout
        assert "GONGGA_CLI" in p.stderr, p.stderr
        assert note in p.stderr, "the note has to survive in the result"
        # Emptied before the send, as it must be: the mentor holds the archive.
        assert h.rows(sid) == [], [dict(r) for r in h.rows(sid)]
        h.close()


def test_shipped_prompt_organizes_before_handoff():
    # Two levels: this skill sits at `skills/<name>` since the buckets went flat.
    config = open(os.path.join(HERE, "../../config/config.toml"), encoding="utf-8").read()
    assert "Hand off soon" in config
    assert "First put the handoff materials in order" in config
    assert "Failing tests and unfinished work are valid state" in config
    assert "Start training your heir now" not in config


def main():
    global SCHEMA
    arguments = sys.argv[1:]
    if arguments:
        if len(arguments) != 2 or arguments[0] != "--schema-source":
            print("usage: test_handoff.py [--schema-source crates/server/src/store.rs]", file=sys.stderr)
            return 2
        SCHEMA = server_schema(arguments[1])
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = []
    for t in tests:
        try:
            t()
            print(f"  ok   {t.__name__}")
        except Exception as e:  # noqa: BLE001 - a test runner, not the code under test
            print(f"  FAIL {t.__name__}: {type(e).__name__}: {e}")
            failed.append(t.__name__)
        # sqlite handles reach the connection through un-collected cursors, and
        # Windows will not delete a directory the database still has open.
        gc.collect()
    print("FAILURES:", failed or "none")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
