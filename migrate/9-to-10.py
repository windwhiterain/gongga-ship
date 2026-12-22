#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 9 to version 10.

Version 10 removes the Rust store-schema revision. The home's `version` file is
therefore the only migration version, and this step owns every schema change and
historical row repair that the removed Rust pass performed. Repair is step-scoped:
old rows are grouped into steps, only a step that violates a repair invariant is
repaired, and every step is marked complete only after those invariants hold. It
runs before the server opens the database and is idempotent: a failed step is run
again.
"""

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import quote

SCHEMA = r"""
CREATE TABLE IF NOT EXISTS sessions (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    status     TEXT NOT NULL DEFAULT 'idle',
    -- The model this session runs on, `provider/model_name`. Not the model's own
    -- name: a name alone does not say who serves it.
    model      TEXT NOT NULL,
    -- The name a row was created with, before `model` carried the provider too.
    -- Only a row that predates that spelling reads it; nothing writes it now.
    model_name TEXT,
    cwd        TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    -- Per-session overrides given by `set_session`. NULL means "the server's
    -- configuration", so a session that never asked is indistinguishable from
    -- one created before these columns existed. `model` holds the whole model,
    -- `provider/model_name`; `model_name` above is the row's own name for it.
    context_limit INTEGER,
    -- How hard the model should think, in the roster's spelling. NULL means the
    -- model's own default, which is what a session that never asked should get.
    thinking_effort TEXT,
    -- Input tokens the provider reported for the last request this session
    -- made. Not an estimate: it is the number the provider billed, which is the
    -- only honest answer to "how full is the context". Surviving a restart is
    -- the point -- the first request of the next run needs a size to compare
    -- against, and no amount of character counting would give a better one.
    context_tokens INTEGER NOT NULL DEFAULT 0,
    -- Complete tape positions, including spans hidden by the memory view.
    tape_tokens INTEGER,
    -- Incremented by the reset trigger, so a notice queued for an older trajectory
    -- stays obsolete even when the in-flight request writes its old usage back.
    context_generation INTEGER NOT NULL DEFAULT 0,
    -- What of that the provider served from its prefix cache: SPEC's
    -- `cached (in n%, latest)` is a share of the same number. NULL is a provider
    -- that does not report it, which is not the same as nothing cached.
    cached_tokens INTEGER,
    -- Output tokens per second, and milliseconds to the first token, of the last
    -- completed request: SPEC's `tps (latest)` and `ttft (latest)`, kept beside the
    -- context so a window attached now has the numbers without replaying a turn.
    tps REAL,
    ttft_ms INTEGER,
    -- The endpoint this session's shells run on, as a named remote from the
    -- server's config. NULL is this machine, and it is fixed once the session has run.
    remote TEXT,
    -- The branch and worktree this session was born in, by name. NULL is a session
    -- that made none, and it is fixed for the life of the row: the worktree comes
    -- and goes with the session that asked for it. See `docs/notes/server-worktree.md`.
    worktree TEXT,
    -- What that worktree holds, as the repository saw it when its turn last ended:
    -- NULL until something asked. `merged` is its branch reachable from the main line,
    -- `changed` is anything the main line does not have. See `docs/notes/server-worktree.md`.
    worktree_merged INTEGER,
    worktree_changed INTEGER,
    -- The last row of this session a monitor turn was given. A turn writes its
    -- user row before it starts, so `seq` only grows: this column is the whole
    -- record of "this failure has been reported", and it survives a restart.
    monitor_seq INTEGER NOT NULL DEFAULT 0,
    -- The tier every request of this session sends, in the roster's spelling.
    -- NULL picks the shortest tier the roster declares, so a row written before
    -- this column existed reads what a session that never asked reads.
    cache_tier TEXT,
    -- Whether a periodic time notice keeps this session's prefix warm. Off by
    -- default: a session that never asked starts no timer of its own.
    cache_keepalive INTEGER NOT NULL DEFAULT 0,
    -- What this session is for, in `explore`'s spelling. NULL is `work`, so a row
    -- written before this column existed reads what a session that never asked
    -- reads. See `docs/notes/server-explore.md`.
    mode TEXT,
    -- Whether the server asks this session to fold its own context, and how far its
    -- context may grow between checkpoints. NULL follows the home's `[agent]`
    -- setting: the switch is a session's own, the default is the file's, and a
    -- session that never asked reads the file.
    live_compact INTEGER,
    live_compact_interval_tokens INTEGER,
    live_compact_mode TEXT,
    live_compact_origin_seq INTEGER,
    live_compact_baseline_tokens INTEGER,
    live_compact_interval_effective INTEGER,
    -- Whether this session's head carries the one-shot meta plan. NULL follows the
    -- home's `[agent] prefix_cache_plan`; read once, when the head is stamped.
    prefix_cache_plan INTEGER,
    -- When this session's last turn ended, and nothing else. NULL is a session
    -- that has not finished a turn yet, which the list orders by `created_at`.
    -- Its own column rather than `updated_at`, which a tuning change rewrites:
    -- the list is ordered by this, so writing it anywhere else would move a row
    -- for a reason the operator did not give.
    ended_at INTEGER,
    -- SPEC's canceled flag: `cancel` cut this session's turn, and the next start
    -- continues it. Raised by `cancel` on a session that was running and not
    -- inside `wait`, cleared by the start that claims the turn. Its own column
    -- because a flag in the process is a flag a stop cannot leave behind, and a
    -- pending row is not the same fact: a turn can owe work with no row to say so.
    canceled INTEGER NOT NULL DEFAULT 0,
    -- SPEC's waiting flag, with the time it was waiting for: a stop that finds a
    -- session inside `wait` does not continue it at once, it continues that wait
    -- for the time that was left. Epoch milliseconds, NULL for a session that is
    -- not waiting. The same reason `canceled` is a column: a stop ends the
    -- process, and a deadline only it knew would be a wait nobody resumes.
    waiting_until INTEGER,
    -- SPEC's Dreaming: the session this row is a disposable dream of, by id.
    -- NULL is an ordinary session. No foreign key: a dream goes through the
    -- delete machinery, which ends its channels and subscriptions too, and a
    -- source's delete discards its dreams the same way.
    -- See `docs/notes/server-dream.md`.
    dream_of INTEGER,
    -- The checkpoint generation this row's dreaming concerns: on a source, the
    -- generation its last dream was spawned for; on a dream, the generation it
    -- was spawned for. NULL is a row that has never dreamed.
    dreamed_checkpoint_id INTEGER,
    -- When a heartbeat prompted this session to hand off. Non-NULL mutes every
    -- later heartbeat until a genuine user prompt arrives. Only `send_message`
    -- from a client clears it: the handoff's own note arrives from a tool.
    keepalive_handoff_at INTEGER,
    -- The session this row is an archive of, by id: its trajectory, copied row for
    -- row by the `handoff` skill. NULL is an ordinary session. An archive is told its
    -- size and never asked to hand off -- it holds the trajectory, so a hand-off of it
    -- writes a second copy of the same size instead of making anything smaller.
    mentor_of INTEGER,
    -- The longest this session has ever waited for a provider's answer to begin,
    -- in milliseconds: NULL until an attempt has measured one. The next request
    -- allows twice this, so a session that once needed 181 seconds is not cut off
    -- at 180 again. A timeout counts, as the wait it lasted -- that is what makes
    -- the ladder climb. Cleared when the session changes model, whose latency is a
    -- different fact. See `docs/notes/server-llm.md`.
    answer_headers_ms INTEGER
);
CREATE INDEX IF NOT EXISTS sessions_by_status ON sessions(status);

CREATE TABLE IF NOT EXISTS steps (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    turn       INTEGER NOT NULL,
    step       INTEGER NOT NULL,
    start_seq  INTEGER NOT NULL,
    end_seq    INTEGER,
    completed  INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
    created_at INTEGER NOT NULL,
    UNIQUE (session_id, turn, step, start_seq)
);
CREATE INDEX IF NOT EXISTS steps_by_session ON steps(session_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS steps_one_incomplete
    ON steps(session_id) WHERE completed = 0;

-- SPEC's Goal: the standing instruction a session keeps answering. One row per
-- session, so the table's primary key is the session and a second `set_goal` is an
-- update of the same goal rather than a second one. No foreign key: `del_session`
-- drops the row in its own transaction, with the rows keyed by the session's name.
-- See `docs/notes/server-goal.md`.
CREATE TABLE IF NOT EXISTS goals (
    session_id INTEGER PRIMARY KEY,
    prompt     TEXT NOT NULL,
    state      TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- A session's rows can still be deleted -- by the agent, from a shell, through the
-- `handoff` skill, and only after the whole trajectory has been copied into a mentor
-- session and the copy checked row for row. The server's own hands stay off the
-- trajectory.
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq        INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    -- The entry as the LLM API takes it: one standard Responses input item, sent verbatim.
    -- NULL is the marker for a row no request is built from -- a notice, the prompt in force,
    -- an item whose binary payload was gone before it could be replayed.
    content    TEXT,
    -- What the reader needs: the payload as it was written, never sent.
    display    TEXT NOT NULL,
    -- The tool this row calls or answers, so a request can pair them without
    -- opening the item's bytes. NULL for every other kind of row.
    call_id    TEXT,
    -- Which turn and step wrote this row, so a step is a range and not a walk.
    -- NULL for a row that stands in no step: the prompt in force, a notice, and
    -- the user's line, which opens a turn before the turn has a number.
    turn       INTEGER,
    step       INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_session ON messages(session_id, seq);
-- A call and its answer are paired by their number, and a start asks that of every
-- call in every session: without this the question is a scan of the session per
-- call, which is minutes of a large home's start. See `docs/notes/server-store.md`.
CREATE INDEX IF NOT EXISTS messages_by_call ON messages(session_id, call_id, kind);
CREATE INDEX IF NOT EXISTS messages_by_step ON messages(session_id, turn, step);
CREATE INDEX IF NOT EXISTS messages_by_latest_step
    ON messages(session_id, seq, turn, step)
   WHERE turn IS NOT NULL AND step IS NOT NULL;

CREATE TABLE IF NOT EXISTS tool_calls (
    id          INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    call_id     TEXT NOT NULL,
    name        TEXT NOT NULL,
    arguments   TEXT NOT NULL,
    output      TEXT,
    status      TEXT NOT NULL,
    started_at  INTEGER NOT NULL,
    finished_at INTEGER
);
CREATE INDEX IF NOT EXISTS tool_calls_by_call ON tool_calls(session_id, call_id);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER,
    seq        INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_session ON events(session_id, seq);
-- Monitor sweeps ask either for one kind after a cursor or for one session's latest
-- event of a kind. Both answers are index seeks, not scans of the event log.
CREATE INDEX IF NOT EXISTS events_by_kind_id ON events(kind, id);
CREATE INDEX IF NOT EXISTS events_by_session_kind_id ON events(session_id, kind, id);

-- What a kind of monitor has already been handed. A table of its own because the
-- two kinds count different things -- a trajectory's row for one, the event log's
-- id for the other -- and neither belongs in a column named after a session.
-- See `docs/notes/server-monitor.md`.
CREATE TABLE IF NOT EXISTS monitor_state (
    kind  TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);

-- What a stream has said so far, while it is saying it. Not the trajectory: a row
-- here is rewritten as chunks arrive and deleted when the finished item is appended,
-- which is how half a message survives a process that is killed mid-stream. At the
-- next start every draft becomes a row marked `interrupted`, so the reader keeps what
-- it saw and the trajectory keeps what it was sent. See `docs/notes/server-store.md`.
CREATE TABLE IF NOT EXISTS drafts (
    session_id INTEGER NOT NULL,
    item_id    TEXT NOT NULL,
    -- The turn and the request within it that streamed this item. A provider reuses an
    -- id, so the id alone would be one row for two items -- and the second item would
    -- inherit the first's number, and the block drawn under it.
    turn       INTEGER NOT NULL,
    step       INTEGER NOT NULL DEFAULT 0,
    -- The trajectory row this item is written as, reserved when its stream began: a
    -- reader keys the block by it, and the row that settles the item takes the same
    -- number. 0 is a draft written before numbers were reserved.
    seq        INTEGER NOT NULL DEFAULT 0,
    part       TEXT NOT NULL,
    text       TEXT NOT NULL,
    -- The provider's own summary of the thought, when it streamed one: a different
    -- field of the same item, never merged into `text`.
    summary    TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (session_id, item_id, turn, step)
);

-- Work that was in flight when the process stopped. `cancel` leaves these rows
-- in place on purpose, and the next start replays them.
CREATE TABLE IF NOT EXISTS pending_tasks (
    id         INTEGER PRIMARY KEY,
    session    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS pending_by_session ON pending_tasks(session);

-- Processes started with `bash --detached`. They outlive the shell, the
-- session and a `cancel`, so this table is how the next run finds what a cancel
-- let go: a server that ends any other way takes its jobs with it, and the rows
-- it left name processes that are gone.
CREATE TABLE IF NOT EXISTS detached_jobs (
    id         INTEGER PRIMARY KEY,
    session    TEXT NOT NULL,
    name       TEXT NOT NULL DEFAULT '',
    shell      TEXT NOT NULL,
    job        INTEGER NOT NULL,
    pid        INTEGER NOT NULL,
    cmd        TEXT NOT NULL,
    log        TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    -- Whether the session has been told this job ended. Exactly one notice per job,
    -- across restarts: the watcher sets it, and adoption reads it.
    noticed    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS detached_by_session ON detached_jobs(session);

-- A tool call that did not wait for its answer used to be a row here. The two 
-- arguments that made one (`background`, `timeout_ms`) are gone: a call that does
-- not wait is a channel, read later. A table an older build wrote is dropped.
DROP TABLE IF EXISTS tool_jobs;

-- What the prefix cache has learnt about the order things are emitted in, one row per
-- owner -- the unit whose requests share bytes, which is a session's directory. Not one
-- per caller and not one per session: two sessions of one directory must plan from the
-- same orderings or their heads differ. See `docs/notes/server-prefix-cache.md`.
-- What a request of a model was measured at: characters written against the tokens
-- the provider counted. The ratio is the only honest way to cost an item.
CREATE TABLE IF NOT EXISTS token_ratio (
    model  TEXT PRIMARY KEY,
    chars  INTEGER NOT NULL,
    tokens INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS prefix_layout (
    owner  TEXT PRIMARY KEY,
    layout TEXT NOT NULL
);

-- What a session asked to be told about: a named pattern over the event
-- stream, who hears about a match, and what runs when it fires. `persistent`
-- decides whether a subscription survives its own match. See
-- `docs/notes/server-subscriptions.md`.
CREATE TABLE IF NOT EXISTS subscriptions (
    id         INTEGER PRIMARY KEY,
    session    TEXT NOT NULL,
    name       TEXT NOT NULL DEFAULT '',
    pattern    TEXT NOT NULL,
    persistent INTEGER NOT NULL,
    bash       TEXT,
    cmd        TEXT,
    python     TEXT,
    code       TEXT,
    action     TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS subscriptions_by_session ON subscriptions(session);

-- SPEC's `set_schedule`: commands at an instant, again every `days`, in the
-- session that stated them. `id` is the job's own name -- a path, and the primary key,
-- so a second `set_schedule` with one id is an update of that row. `generation` counts
-- the statements of a job, and a wait fires only if the row still says the number it was
-- armed for. `fire_at` is an epoch instant, not a delay, so a restart re-arms what is
-- left of the wait. See `docs/notes/server-schedule.md`.
CREATE TABLE IF NOT EXISTS schedules (
    id         TEXT PRIMARY KEY,
    session    TEXT NOT NULL,
    generation INTEGER NOT NULL,
    fire_at    INTEGER NOT NULL,
    days       INTEGER NOT NULL,
    cmds       TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS schedules_by_session ON schedules(session);



CREATE TABLE IF NOT EXISTS channels (
    id           INTEGER PRIMARY KEY,
    -- The session holding it; NULL is a channel the harness itself holds.
    session      TEXT,
    path         TEXT NOT NULL,
    program      TEXT NOT NULL,
    remote       TEXT,
    dir          TEXT NOT NULL,
    pid          INTEGER NOT NULL,
    started_at   INTEGER NOT NULL,
    upto         INTEGER NOT NULL DEFAULT 0,
    -- When this channel was last written to: what a call's `time` is measured
    -- from. NULL until the first write, so the program's start stands then.
    wrote_at     INTEGER,
    -- What a caller is waiting for, and whether one is: the marker a call has to
    -- see (`''` for the end alone), or NULL for nobody waiting.
    wait_marker  TEXT,
    -- The marker this channel's last write ended its reply with: SPEC's "sticky
    -- value", so a read that writes nothing still knows where a reply ends.
    until_sentinel TEXT NOT NULL DEFAULT '',
    -- Whether a `cancel` was asked to keep this channel alive. A state, not a
    -- moment: the flag is written by `cancel(keep_alive)`, read by whoever comes
    -- next, and cleared only when the relay is adopted or the channel ends.
    -- Without it a later stop that did not ask -- a window leaving, a signal --
    -- ends what an earlier one kept, and `keep_alive` would mean only "until the
    -- next stop". See `docs/notes/server-channel.md`.
    detached INTEGER NOT NULL DEFAULT 0,
    -- The relay's own pid, which is not the program's: `pid` is what the program
    -- runs as, read from the relay's `status`. A successor that only has `pid`
    -- can see the program is gone but cannot find the relay to adopt, so a kept
    -- channel would be unadoptable. `NULL` is a row written before this column.
    relay_pid INTEGER,
    -- When the relay started, to prove a pid is still the same process. A pid is
    -- only unique until it is recycled, and adoption arms a job that kills on
    -- close, so a recycled pid would make this server's death somebody else's.
    relay_started_at INTEGER,
    start_error TEXT,
    UNIQUE (session, path)
);


-- The pictures a message named, copied into this home: the row names the copy by
-- id, and the bytes live beside the database. See `docs/notes/server-pictures.md`.
CREATE TABLE IF NOT EXISTS pictures (
    id         INTEGER PRIMARY KEY,
    path       TEXT NOT NULL,
    media_type TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pictures_path ON pictures(path);

-- The provider file a copy was uploaded as, and when that file expires. The row a
-- request is built from never holds a provider id: it holds the copy, and the id is
-- looked up here, because a provider deletes its files and a trajectory may not.
-- See `docs/notes/server-pictures.md`.
CREATE TABLE IF NOT EXISTS uploads (
    scope      TEXT NOT NULL,
    copy       INTEGER NOT NULL REFERENCES pictures(id) ON DELETE CASCADE,
    file_id    TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (scope, copy)
);
CREATE INDEX IF NOT EXISTS uploads_by_id ON uploads(file_id);



CREATE TRIGGER IF NOT EXISTS session_context_reset
AFTER UPDATE OF context_tokens ON sessions
WHEN NEW.context_tokens = 0 AND OLD.context_tokens <> 0
BEGIN
    UPDATE sessions
       SET context_generation = context_generation + 1
     WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS context_no_update
BEFORE UPDATE ON messages
BEGIN
    SELECT RAISE(ABORT, 'context is append only: no API may change a written row');
END;

CREATE TRIGGER IF NOT EXISTS context_cut_tail_only
BEFORE DELETE ON messages
WHEN OLD.seq < (SELECT MAX(seq) FROM messages WHERE session_id = OLD.session_id)
     AND EXISTS(SELECT 1 FROM sessions WHERE id = OLD.session_id)
BEGIN
    SELECT RAISE(ABORT, 'context may only be cut at its tail');
END;



CREATE TABLE IF NOT EXISTS live_compact_checkpoints (
    id                INTEGER PRIMARY KEY,
    session_id        INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    segment_after_seq INTEGER NOT NULL,
    request_seq       INTEGER NOT NULL,
    round_start_seq   INTEGER NOT NULL,
    cutoff_seq        INTEGER NOT NULL,
    result_seq        INTEGER NOT NULL,
    created_at        INTEGER NOT NULL,
    kind              TEXT NOT NULL DEFAULT 'cut'
);
CREATE INDEX IF NOT EXISTS live_compact_checkpoints_by_session
    ON live_compact_checkpoints(session_id, id);
CREATE TABLE IF NOT EXISTS live_compact_artifacts (
    session_id   INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    message_seq  INTEGER NOT NULL,
    checkpoint_id INTEGER NOT NULL REFERENCES live_compact_checkpoints(id) ON DELETE CASCADE,
    PRIMARY KEY (session_id, message_seq)
);



CREATE TABLE IF NOT EXISTS memory_state (
    session_id          INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    view_generation     INTEGER NOT NULL DEFAULT 0 CHECK (view_generation >= 0),
    next_unmasked_order INTEGER NOT NULL DEFAULT 0 CHECK (next_unmasked_order >= 0),
    unmasked_count      INTEGER NOT NULL DEFAULT 0 CHECK (unmasked_count >= 0),
    unmasked_tokens     INTEGER CHECK (unmasked_tokens IS NULL OR unmasked_tokens >= 0),
    unmasked_ctx_limit  INTEGER CHECK (unmasked_ctx_limit IS NULL OR unmasked_ctx_limit >= 0),
    unmasked_ctx_streak INTEGER NOT NULL DEFAULT 0 CHECK (unmasked_ctx_streak >= 0)
);

CREATE TABLE IF NOT EXISTS memory_blocks (
    checkpoint_id   INTEGER PRIMARY KEY REFERENCES live_compact_checkpoints(id) ON DELETE CASCADE,
    session_id      INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    source_after_seq INTEGER NOT NULL,
    cutoff_seq      INTEGER NOT NULL,
    summary         TEXT NOT NULL,
    token_count     INTEGER CHECK (token_count IS NULL OR token_count >= 0),
    unmasked_order  INTEGER,
    created_at      INTEGER NOT NULL,
    CHECK (unmasked_order IS NULL OR unmasked_order >= 0)
);
CREATE INDEX IF NOT EXISTS memory_blocks_by_session
    ON memory_blocks(session_id, checkpoint_id);
CREATE UNIQUE INDEX IF NOT EXISTS memory_blocks_unmasked_fifo
    ON memory_blocks(session_id, unmasked_order)
    WHERE unmasked_order IS NOT NULL;

CREATE TABLE IF NOT EXISTS call_memories (
    memory_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    call_key      INTEGER NOT NULL,
    call_seq      INTEGER NOT NULL,
    start_seq     INTEGER NOT NULL,
    end_seq       INTEGER NOT NULL,
    visible_order INTEGER,
    token_count   INTEGER,
    updated_at    INTEGER NOT NULL,
    UNIQUE(session_id, call_seq, start_seq)
);
CREATE INDEX IF NOT EXISTS call_memories_by_key
    ON call_memories(session_id, call_key);

CREATE TRIGGER IF NOT EXISTS call_memories_count_insert
AFTER INSERT ON call_memories
WHEN NEW.visible_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;

CREATE TRIGGER IF NOT EXISTS call_memories_count_delete
AFTER DELETE ON call_memories
WHEN OLD.visible_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;

CREATE TRIGGER IF NOT EXISTS call_memories_count_mask
AFTER UPDATE OF visible_order ON call_memories
WHEN OLD.visible_order IS NOT NULL AND NEW.visible_order IS NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;

CREATE TRIGGER IF NOT EXISTS call_memories_count_unmask
AFTER UPDATE OF visible_order ON call_memories
WHEN OLD.visible_order IS NULL AND NEW.visible_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;

CREATE TABLE IF NOT EXISTS memory_view_events (
    id            INTEGER PRIMARY KEY,
    session_id    INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    checkpoint_id INTEGER NOT NULL REFERENCES memory_blocks(checkpoint_id) ON DELETE CASCADE,
    action        TEXT NOT NULL CHECK (action IN ('mask', 'unmask')),
    cause         TEXT NOT NULL,
    generation    INTEGER NOT NULL CHECK (generation >= 0),
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS memory_view_events_by_session
    ON memory_view_events(session_id, id);
CREATE INDEX IF NOT EXISTS memory_view_events_by_checkpoint
    ON memory_view_events(checkpoint_id, id);

CREATE TRIGGER IF NOT EXISTS memory_blocks_count_insert
AFTER INSERT ON memory_blocks
WHEN NEW.unmasked_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;
CREATE TRIGGER IF NOT EXISTS memory_blocks_count_delete
AFTER DELETE ON memory_blocks
WHEN OLD.unmasked_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;
CREATE TRIGGER IF NOT EXISTS memory_blocks_count_mask
AFTER UPDATE OF unmasked_order ON memory_blocks
WHEN OLD.unmasked_order IS NOT NULL AND NEW.unmasked_order IS NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;
CREATE TRIGGER IF NOT EXISTS memory_blocks_count_unmask
AFTER UPDATE OF unmasked_order ON memory_blocks
WHEN OLD.unmasked_order IS NULL AND NEW.unmasked_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;
"""
BASE_SCHEMA = r"""
CREATE TABLE IF NOT EXISTS sessions (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    status     TEXT NOT NULL DEFAULT 'idle',
    -- The model this session runs on, `provider/model_name`. Not the model's own
    -- name: a name alone does not say who serves it.
    model      TEXT NOT NULL,
    -- The name a row was created with, before `model` carried the provider too.
    -- Only a row that predates that spelling reads it; nothing writes it now.
    model_name TEXT,
    cwd        TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    -- Per-session overrides given by `set_session`. NULL means "the server's
    -- configuration", so a session that never asked is indistinguishable from
    -- one created before these columns existed. `model` holds the whole model,
    -- `provider/model_name`; `model_name` above is the row's own name for it.
    context_limit INTEGER,
    -- How hard the model should think, in the roster's spelling. NULL means the
    -- model's own default, which is what a session that never asked should get.
    thinking_effort TEXT,
    -- Input tokens the provider reported for the last request this session
    -- made. Not an estimate: it is the number the provider billed, which is the
    -- only honest answer to "how full is the context". Surviving a restart is
    -- the point -- the first request of the next run needs a size to compare
    -- against, and no amount of character counting would give a better one.
    context_tokens INTEGER NOT NULL DEFAULT 0,
    -- Complete tape positions, including spans hidden by the memory view.
    tape_tokens INTEGER,
    -- Incremented by the reset trigger, so a notice queued for an older trajectory
    -- stays obsolete even when the in-flight request writes its old usage back.
    context_generation INTEGER NOT NULL DEFAULT 0,
    -- What of that the provider served from its prefix cache: SPEC's
    -- `cached (in n%, latest)` is a share of the same number. NULL is a provider
    -- that does not report it, which is not the same as nothing cached.
    cached_tokens INTEGER,
    -- Output tokens per second, and milliseconds to the first token, of the last
    -- completed request: SPEC's `tps (latest)` and `ttft (latest)`, kept beside the
    -- context so a window attached now has the numbers without replaying a turn.
    tps REAL,
    ttft_ms INTEGER,
    -- The endpoint this session's shells run on, as a named remote from the
    -- server's config. NULL is this machine, and it is fixed once the session has run.
    remote TEXT,
    -- The branch and worktree this session was born in, by name. NULL is a session
    -- that made none, and it is fixed for the life of the row: the worktree comes
    -- and goes with the session that asked for it. See `docs/notes/server-worktree.md`.
    worktree TEXT,
    -- What that worktree holds, as the repository saw it when its turn last ended:
    -- NULL until something asked. `merged` is its branch reachable from the main line,
    -- `changed` is anything the main line does not have. See `docs/notes/server-worktree.md`.
    worktree_merged INTEGER,
    worktree_changed INTEGER,
    -- The last row of this session a monitor turn was given. A turn writes its
    -- user row before it starts, so `seq` only grows: this column is the whole
    -- record of "this failure has been reported", and it survives a restart.
    monitor_seq INTEGER NOT NULL DEFAULT 0,
    -- The tier every request of this session sends, in the roster's spelling.
    -- NULL picks the shortest tier the roster declares, so a row written before
    -- this column existed reads what a session that never asked reads.
    cache_tier TEXT,
    -- Whether a periodic time notice keeps this session's prefix warm. Off by
    -- default: a session that never asked starts no timer of its own.
    cache_keepalive INTEGER NOT NULL DEFAULT 0,
    -- What this session is for, in `explore`'s spelling. NULL is `work`, so a row
    -- written before this column existed reads what a session that never asked
    -- reads. See `docs/notes/server-explore.md`.
    mode TEXT,
    -- Whether the server asks this session to fold its own context, and how far its
    -- context may grow between checkpoints. NULL follows the home's `[agent]`
    -- setting: the switch is a session's own, the default is the file's, and a
    -- session that never asked reads the file.
    live_compact INTEGER,
    live_compact_interval_tokens INTEGER,
    live_compact_mode TEXT,
    live_compact_origin_seq INTEGER,
    live_compact_baseline_tokens INTEGER,
    live_compact_interval_effective INTEGER,
    -- Whether this session's head carries the one-shot meta plan. NULL follows the
    -- home's `[agent] prefix_cache_plan`; read once, when the head is stamped.
    prefix_cache_plan INTEGER,
    -- When this session's last turn ended, and nothing else. NULL is a session
    -- that has not finished a turn yet, which the list orders by `created_at`.
    -- Its own column rather than `updated_at`, which a tuning change rewrites:
    -- the list is ordered by this, so writing it anywhere else would move a row
    -- for a reason the operator did not give.
    ended_at INTEGER,
    -- SPEC's canceled flag: `cancel` cut this session's turn, and the next start
    -- continues it. Raised by `cancel` on a session that was running and not
    -- inside `wait`, cleared by the start that claims the turn. Its own column
    -- because a flag in the process is a flag a stop cannot leave behind, and a
    -- pending row is not the same fact: a turn can owe work with no row to say so.
    canceled INTEGER NOT NULL DEFAULT 0,
    -- SPEC's waiting flag, with the time it was waiting for: a stop that finds a
    -- session inside `wait` does not continue it at once, it continues that wait
    -- for the time that was left. Epoch milliseconds, NULL for a session that is
    -- not waiting. The same reason `canceled` is a column: a stop ends the
    -- process, and a deadline only it knew would be a wait nobody resumes.
    waiting_until INTEGER,
    -- SPEC's Dreaming: the session this row is a disposable dream of, by id.
    -- NULL is an ordinary session. No foreign key: a dream goes through the
    -- delete machinery, which ends its channels and subscriptions too, and a
    -- source's delete discards its dreams the same way.
    -- See `docs/notes/server-dream.md`.
    dream_of INTEGER,
    -- The checkpoint generation this row's dreaming concerns: on a source, the
    -- generation its last dream was spawned for; on a dream, the generation it
    -- was spawned for. NULL is a row that has never dreamed.
    dreamed_checkpoint_id INTEGER,
    -- When a heartbeat prompted this session to hand off. Non-NULL mutes every
    -- later heartbeat until a genuine user prompt arrives. Only `send_message`
    -- from a client clears it: the handoff's own note arrives from a tool.
    keepalive_handoff_at INTEGER,
    -- The session this row is an archive of, by id: its trajectory, copied row for
    -- row by the `handoff` skill. NULL is an ordinary session. An archive is told its
    -- size and never asked to hand off -- it holds the trajectory, so a hand-off of it
    -- writes a second copy of the same size instead of making anything smaller.
    mentor_of INTEGER,
    -- The longest this session has ever waited for a provider's answer to begin,
    -- in milliseconds: NULL until an attempt has measured one. The next request
    -- allows twice this, so a session that once needed 181 seconds is not cut off
    -- at 180 again. A timeout counts, as the wait it lasted -- that is what makes
    -- the ladder climb. Cleared when the session changes model, whose latency is a
    -- different fact. See `docs/notes/server-llm.md`.
    answer_headers_ms INTEGER
);
CREATE INDEX IF NOT EXISTS sessions_by_status ON sessions(status);

CREATE TABLE IF NOT EXISTS steps (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    turn       INTEGER NOT NULL,
    step       INTEGER NOT NULL,
    start_seq  INTEGER NOT NULL,
    end_seq    INTEGER,
    completed  INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
    created_at INTEGER NOT NULL,
    UNIQUE (session_id, turn, step, start_seq)
);
CREATE INDEX IF NOT EXISTS steps_by_session ON steps(session_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS steps_one_incomplete
    ON steps(session_id) WHERE completed = 0;

-- SPEC's Goal: the standing instruction a session keeps answering. One row per
-- session, so the table's primary key is the session and a second `set_goal` is an
-- update of the same goal rather than a second one. No foreign key: `del_session`
-- drops the row in its own transaction, with the rows keyed by the session's name.
-- See `docs/notes/server-goal.md`.
CREATE TABLE IF NOT EXISTS goals (
    session_id INTEGER PRIMARY KEY,
    prompt     TEXT NOT NULL,
    state      TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- A session's rows can still be deleted -- by the agent, from a shell, through the
-- `handoff` skill, and only after the whole trajectory has been copied into a mentor
-- session and the copy checked row for row. The server's own hands stay off the
-- trajectory.
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq        INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    -- The entry as the LLM API takes it: one standard Responses input item, sent verbatim.
    -- NULL is the marker for a row no request is built from -- a notice, the prompt in force,
    -- an item whose binary payload was gone before it could be replayed.
    content    TEXT,
    -- What the reader needs: the payload as it was written, never sent.
    display    TEXT NOT NULL,
    -- The tool this row calls or answers, so a request can pair them without
    -- opening the item's bytes. NULL for every other kind of row.
    call_id    TEXT,
    -- Which turn and step wrote this row, so a step is a range and not a walk.
    -- NULL for a row that stands in no step: the prompt in force, a notice, and
    -- the user's line, which opens a turn before the turn has a number.
    turn       INTEGER,
    step       INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_session ON messages(session_id, seq);
-- A call and its answer are paired by their number, and a start asks that of every
-- call in every session: without this the question is a scan of the session per
-- call, which is minutes of a large home's start. See `docs/notes/server-store.md`.

CREATE TABLE IF NOT EXISTS tool_calls (
    id          INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    call_id     TEXT NOT NULL,
    name        TEXT NOT NULL,
    arguments   TEXT NOT NULL,
    output      TEXT,
    status      TEXT NOT NULL,
    started_at  INTEGER NOT NULL,
    finished_at INTEGER
);
CREATE INDEX IF NOT EXISTS tool_calls_by_call ON tool_calls(session_id, call_id);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER,
    seq        INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_session ON events(session_id, seq);
-- Monitor sweeps ask either for one kind after a cursor or for one session's latest
-- event of a kind. Both answers are index seeks, not scans of the event log.
CREATE INDEX IF NOT EXISTS events_by_kind_id ON events(kind, id);
CREATE INDEX IF NOT EXISTS events_by_session_kind_id ON events(session_id, kind, id);

-- What a kind of monitor has already been handed. A table of its own because the
-- two kinds count different things -- a trajectory's row for one, the event log's
-- id for the other -- and neither belongs in a column named after a session.
-- See `docs/notes/server-monitor.md`.
CREATE TABLE IF NOT EXISTS monitor_state (
    kind  TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);

-- What a stream has said so far, while it is saying it. Not the trajectory: a row
-- here is rewritten as chunks arrive and deleted when the finished item is appended,
-- which is how half a message survives a process that is killed mid-stream. At the
-- next start every draft becomes a row marked `interrupted`, so the reader keeps what
-- it saw and the trajectory keeps what it was sent. See `docs/notes/server-store.md`.
CREATE TABLE IF NOT EXISTS drafts (
    session_id INTEGER NOT NULL,
    item_id    TEXT NOT NULL,
    -- The turn and the request within it that streamed this item. A provider reuses an
    -- id, so the id alone would be one row for two items -- and the second item would
    -- inherit the first's number, and the block drawn under it.
    turn       INTEGER NOT NULL,
    step       INTEGER NOT NULL DEFAULT 0,
    -- The trajectory row this item is written as, reserved when its stream began: a
    -- reader keys the block by it, and the row that settles the item takes the same
    -- number. 0 is a draft written before numbers were reserved.
    seq        INTEGER NOT NULL DEFAULT 0,
    part       TEXT NOT NULL,
    text       TEXT NOT NULL,
    -- The provider's own summary of the thought, when it streamed one: a different
    -- field of the same item, never merged into `text`.
    summary    TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (session_id, item_id, turn, step)
);

-- Work that was in flight when the process stopped. `cancel` leaves these rows
-- in place on purpose, and the next start replays them.
CREATE TABLE IF NOT EXISTS pending_tasks (
    id         INTEGER PRIMARY KEY,
    session    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS pending_by_session ON pending_tasks(session);

-- Processes started with `bash --detached`. They outlive the shell, the
-- session and a `cancel`, so this table is how the next run finds what a cancel
-- let go: a server that ends any other way takes its jobs with it, and the rows
-- it left name processes that are gone.
CREATE TABLE IF NOT EXISTS detached_jobs (
    id         INTEGER PRIMARY KEY,
    session    TEXT NOT NULL,
    name       TEXT NOT NULL DEFAULT '',
    shell      TEXT NOT NULL,
    job        INTEGER NOT NULL,
    pid        INTEGER NOT NULL,
    cmd        TEXT NOT NULL,
    log        TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    -- Whether the session has been told this job ended. Exactly one notice per job,
    -- across restarts: the watcher sets it, and adoption reads it.
    noticed    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS detached_by_session ON detached_jobs(session);

-- A tool call that did not wait for its answer used to be a row here. The two 
-- arguments that made one (`background`, `timeout_ms`) are gone: a call that does
-- not wait is a channel, read later. A table an older build wrote is dropped.
DROP TABLE IF EXISTS tool_jobs;

-- What the prefix cache has learnt about the order things are emitted in, one row per
-- owner -- the unit whose requests share bytes, which is a session's directory. Not one
-- per caller and not one per session: two sessions of one directory must plan from the
-- same orderings or their heads differ. See `docs/notes/server-prefix-cache.md`.
-- What a request of a model was measured at: characters written against the tokens
-- the provider counted. The ratio is the only honest way to cost an item.
CREATE TABLE IF NOT EXISTS token_ratio (
    model  TEXT PRIMARY KEY,
    chars  INTEGER NOT NULL,
    tokens INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS prefix_layout (
    owner  TEXT PRIMARY KEY,
    layout TEXT NOT NULL
);

-- What a session asked to be told about: a named pattern over the event
-- stream, who hears about a match, and what runs when it fires. `persistent`
-- decides whether a subscription survives its own match. See
-- `docs/notes/server-subscriptions.md`.
CREATE TABLE IF NOT EXISTS subscriptions (
    id         INTEGER PRIMARY KEY,
    session    TEXT NOT NULL,
    name       TEXT NOT NULL DEFAULT '',
    pattern    TEXT NOT NULL,
    persistent INTEGER NOT NULL,
    bash       TEXT,
    cmd        TEXT,
    python     TEXT,
    code       TEXT,
    action     TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS subscriptions_by_session ON subscriptions(session);

-- SPEC's `set_schedule`: commands at an instant, again every `days`, in the
-- session that stated them. `id` is the job's own name -- a path, and the primary key,
-- so a second `set_schedule` with one id is an update of that row. `generation` counts
-- the statements of a job, and a wait fires only if the row still says the number it was
-- armed for. `fire_at` is an epoch instant, not a delay, so a restart re-arms what is
-- left of the wait. See `docs/notes/server-schedule.md`.
CREATE TABLE IF NOT EXISTS schedules (
    id         TEXT PRIMARY KEY,
    session    TEXT NOT NULL,
    generation INTEGER NOT NULL,
    fire_at    INTEGER NOT NULL,
    days       INTEGER NOT NULL,
    cmds       TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS schedules_by_session ON schedules(session);



CREATE TABLE IF NOT EXISTS channels (
    id           INTEGER PRIMARY KEY,
    -- The session holding it; NULL is a channel the harness itself holds.
    session      TEXT,
    path         TEXT NOT NULL,
    program      TEXT NOT NULL,
    remote       TEXT,
    dir          TEXT NOT NULL,
    pid          INTEGER NOT NULL,
    started_at   INTEGER NOT NULL,
    upto         INTEGER NOT NULL DEFAULT 0,
    -- When this channel was last written to: what a call's `time` is measured
    -- from. NULL until the first write, so the program's start stands then.
    wrote_at     INTEGER,
    -- What a caller is waiting for, and whether one is: the marker a call has to
    -- see (`''` for the end alone), or NULL for nobody waiting.
    wait_marker  TEXT,
    -- The marker this channel's last write ended its reply with: SPEC's "sticky
    -- value", so a read that writes nothing still knows where a reply ends.
    until_sentinel TEXT NOT NULL DEFAULT '',
    -- Whether a `cancel` was asked to keep this channel alive. A state, not a
    -- moment: the flag is written by `cancel(keep_alive)`, read by whoever comes
    -- next, and cleared only when the relay is adopted or the channel ends.
    -- Without it a later stop that did not ask -- a window leaving, a signal --
    -- ends what an earlier one kept, and `keep_alive` would mean only "until the
    -- next stop". See `docs/notes/server-channel.md`.
    detached INTEGER NOT NULL DEFAULT 0,
    -- The relay's own pid, which is not the program's: `pid` is what the program
    -- runs as, read from the relay's `status`. A successor that only has `pid`
    -- can see the program is gone but cannot find the relay to adopt, so a kept
    -- channel would be unadoptable. `NULL` is a row written before this column.
    relay_pid INTEGER,
    -- When the relay started, to prove a pid is still the same process. A pid is
    -- only unique until it is recycled, and adoption arms a job that kills on
    -- close, so a recycled pid would make this server's death somebody else's.
    relay_started_at INTEGER,
    start_error TEXT,
    UNIQUE (session, path)
);


-- The pictures a message named, copied into this home: the row names the copy by
-- id, and the bytes live beside the database. See `docs/notes/server-pictures.md`.
CREATE TABLE IF NOT EXISTS pictures (
    id         INTEGER PRIMARY KEY,
    path       TEXT NOT NULL,
    media_type TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pictures_path ON pictures(path);

-- The provider file a copy was uploaded as, and when that file expires. The row a
-- request is built from never holds a provider id: it holds the copy, and the id is
-- looked up here, because a provider deletes its files and a trajectory may not.
-- See `docs/notes/server-pictures.md`.
CREATE TABLE IF NOT EXISTS uploads (
    scope      TEXT NOT NULL,
    copy       INTEGER NOT NULL REFERENCES pictures(id) ON DELETE CASCADE,
    file_id    TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (scope, copy)
);
CREATE INDEX IF NOT EXISTS uploads_by_id ON uploads(file_id);
"""
LIVE_SCHEMA = r"""
CREATE TABLE IF NOT EXISTS live_compact_checkpoints (
    id                INTEGER PRIMARY KEY,
    session_id        INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    segment_after_seq INTEGER NOT NULL,
    request_seq       INTEGER NOT NULL,
    round_start_seq   INTEGER NOT NULL,
    cutoff_seq        INTEGER NOT NULL,
    result_seq        INTEGER NOT NULL,
    created_at        INTEGER NOT NULL,
    kind              TEXT NOT NULL DEFAULT 'cut'
);
CREATE INDEX IF NOT EXISTS live_compact_checkpoints_by_session
    ON live_compact_checkpoints(session_id, id);
CREATE TABLE IF NOT EXISTS live_compact_artifacts (
    session_id   INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    message_seq  INTEGER NOT NULL,
    checkpoint_id INTEGER NOT NULL REFERENCES live_compact_checkpoints(id) ON DELETE CASCADE,
    PRIMARY KEY (session_id, message_seq)
);
"""
MEMORY_SCHEMA = r"""
CREATE TABLE IF NOT EXISTS memory_state (
    session_id          INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    view_generation     INTEGER NOT NULL DEFAULT 0 CHECK (view_generation >= 0),
    next_unmasked_order INTEGER NOT NULL DEFAULT 0 CHECK (next_unmasked_order >= 0),
    unmasked_count      INTEGER NOT NULL DEFAULT 0 CHECK (unmasked_count >= 0),
    unmasked_tokens     INTEGER CHECK (unmasked_tokens IS NULL OR unmasked_tokens >= 0),
    unmasked_ctx_limit  INTEGER CHECK (unmasked_ctx_limit IS NULL OR unmasked_ctx_limit >= 0),
    unmasked_ctx_streak INTEGER NOT NULL DEFAULT 0 CHECK (unmasked_ctx_streak >= 0)
);

CREATE TABLE IF NOT EXISTS memory_blocks (
    checkpoint_id   INTEGER PRIMARY KEY REFERENCES live_compact_checkpoints(id) ON DELETE CASCADE,
    session_id      INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    source_after_seq INTEGER NOT NULL,
    cutoff_seq      INTEGER NOT NULL,
    summary         TEXT NOT NULL,
    token_count     INTEGER CHECK (token_count IS NULL OR token_count >= 0),
    unmasked_order  INTEGER,
    created_at      INTEGER NOT NULL,
    CHECK (unmasked_order IS NULL OR unmasked_order >= 0)
);
CREATE INDEX IF NOT EXISTS memory_blocks_by_session
    ON memory_blocks(session_id, checkpoint_id);
CREATE UNIQUE INDEX IF NOT EXISTS memory_blocks_unmasked_fifo
    ON memory_blocks(session_id, unmasked_order)
    WHERE unmasked_order IS NOT NULL;

CREATE TABLE IF NOT EXISTS call_memories (
    memory_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    call_key      INTEGER NOT NULL,
    call_seq      INTEGER NOT NULL,
    start_seq     INTEGER NOT NULL,
    end_seq       INTEGER NOT NULL,
    visible_order INTEGER,
    token_count   INTEGER,
    updated_at    INTEGER NOT NULL,
    UNIQUE(session_id, call_seq, start_seq)
);
CREATE INDEX IF NOT EXISTS call_memories_by_key
    ON call_memories(session_id, call_key);

CREATE TRIGGER IF NOT EXISTS call_memories_count_insert
AFTER INSERT ON call_memories
WHEN NEW.visible_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;

CREATE TRIGGER IF NOT EXISTS call_memories_count_delete
AFTER DELETE ON call_memories
WHEN OLD.visible_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;

CREATE TRIGGER IF NOT EXISTS call_memories_count_mask
AFTER UPDATE OF visible_order ON call_memories
WHEN OLD.visible_order IS NOT NULL AND NEW.visible_order IS NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;

CREATE TRIGGER IF NOT EXISTS call_memories_count_unmask
AFTER UPDATE OF visible_order ON call_memories
WHEN OLD.visible_order IS NULL AND NEW.visible_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;

CREATE TABLE IF NOT EXISTS memory_view_events (
    id            INTEGER PRIMARY KEY,
    session_id    INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    checkpoint_id INTEGER NOT NULL REFERENCES memory_blocks(checkpoint_id) ON DELETE CASCADE,
    action        TEXT NOT NULL CHECK (action IN ('mask', 'unmask')),
    cause         TEXT NOT NULL,
    generation    INTEGER NOT NULL CHECK (generation >= 0),
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS memory_view_events_by_session
    ON memory_view_events(session_id, id);
CREATE INDEX IF NOT EXISTS memory_view_events_by_checkpoint
    ON memory_view_events(checkpoint_id, id);

CREATE TRIGGER IF NOT EXISTS memory_blocks_count_insert
AFTER INSERT ON memory_blocks
WHEN NEW.unmasked_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;
CREATE TRIGGER IF NOT EXISTS memory_blocks_count_delete
AFTER DELETE ON memory_blocks
WHEN OLD.unmasked_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;
CREATE TRIGGER IF NOT EXISTS memory_blocks_count_mask
AFTER UPDATE OF unmasked_order ON memory_blocks
WHEN OLD.unmasked_order IS NOT NULL AND NEW.unmasked_order IS NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count - 1
     WHERE session_id = OLD.session_id;
END;
CREATE TRIGGER IF NOT EXISTS memory_blocks_count_unmask
AFTER UPDATE OF unmasked_order ON memory_blocks
WHEN OLD.unmasked_order IS NULL AND NEW.unmasked_order IS NOT NULL
BEGIN
    UPDATE memory_state
       SET unmasked_count = unmasked_count + 1
     WHERE session_id = NEW.session_id;
END;
"""

CHANNELS_DDL = """
CREATE TABLE channels_held (
    id INTEGER PRIMARY KEY,
    session TEXT,
    path TEXT NOT NULL,
    program TEXT NOT NULL,
    remote TEXT,
    dir TEXT NOT NULL,
    pid INTEGER NOT NULL,
    started_at INTEGER NOT NULL,
    upto INTEGER NOT NULL DEFAULT 0,
    wrote_at INTEGER,
    wait_marker TEXT,
    until_sentinel TEXT NOT NULL DEFAULT '',
    detached INTEGER NOT NULL DEFAULT 0,
    relay_pid INTEGER,
    relay_started_at INTEGER,
    start_error TEXT,
    UNIQUE (session, path)
)
"""

DRAFTS_DDL = """
CREATE TABLE drafts_by_item (
    session_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    turn INTEGER NOT NULL,
    step INTEGER NOT NULL DEFAULT 0,
    seq INTEGER NOT NULL DEFAULT 0,
    part TEXT NOT NULL,
    text TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (session_id, item_id, turn, step)
)
"""

def execute_script(conn, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            conn.execute(statement)
            statement = ""
    if statement.strip():
        conn.execute(statement)


def tables(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def columns(conn, table):
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def primary_key(conn, table):
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})") if row[5]]


def add_column(conn, table, column, ddl, done):
    if column not in columns(conn, table):
        conn.execute(ddl)
        done.append(f"{table}.{column}")


def drop_column(conn, table, column, done, optional=False):
    if column not in columns(conn, table):
        return
    try:
        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    except sqlite3.OperationalError:
        if not optional:
            raise
        return
    done.append(f"dropped {table}.{column}")


def rename_column(conn, table, old, new, done):
    have = columns(conn, table)
    if old in have and new not in have:
        conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
        done.append(f"{table}.{old} -> {new}")


def prompt_value(path):
    if not path.is_file():
        return None
    try:
        import tomllib

        with path.open("rb") as source:
            value = tomllib.load(source).get("prompts", {}).get("interrupted_call")
        return value if isinstance(value, str) else None
    except (ImportError, OSError, ValueError):
        match = re.search(
            r"(?ms)^\s*interrupted_call\s*=\s*(?:'''(.*?)'''|\"\"\"(.*?)\"\"\"|"
            r"\"([^\"\n]*)\"|'([^'\n]*)')",
            path.read_text(encoding="utf-8"),
        )
        return next((value for value in match.groups() if value is not None), None) if match else None


def interrupted_call(home):
    text = prompt_value(home / "ship" / "config" / "config.toml")
    if text is None:
        text = "tool call interrupted"
    override = prompt_value(home / "config.toml")
    if override is not None:
        text = override
    return f"<harness>{text}</harness>"


def message_insert(conn, session_id, kind, content, display, call_id, created_at, seq=None, turn=None, step=None):
    have = columns(conn, "messages")
    names = ["session_id", "seq", "kind", "content", "display"]
    if seq is None:
        placeholders = [
            "?",
            "(SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE session_id = ?)",
            "?",
            "?",
            "?",
        ]
        values = [session_id, session_id, kind, content, display]
    else:
        placeholders = ["?", "?", "?", "?", "?"]
        values = [session_id, seq, kind, content, display]
    if "call_id" in have:
        names.append("call_id")
        placeholders.append("?")
        values.append(call_id)
    if "turn" in have:
        names.append("turn")
        placeholders.append("?")
        values.append(turn)
    if "step" in have:
        names.append("step")
        placeholders.append("?")
        values.append(step)
    names.append("created_at")
    placeholders.append("?")
    values.append(created_at)
    conn.execute(
        f"INSERT INTO messages ({', '.join(names)}) VALUES ({', '.join(placeholders)})",
        values,
    )


def settle_handover(conn, done):
    if "handover" not in columns(conn, "sessions"):
        return
    notes = conn.execute(
        "SELECT id, handover FROM sessions WHERE handover IS NOT NULL AND TRIM(handover) <> ''"
    ).fetchall()
    now = int(time.time() * 1000)
    for session_id, note in notes:
        display = json.dumps({"role": "user", "text": note}, ensure_ascii=False, separators=(",", ":"))
        content = json.dumps({"role": "user", "content": note}, ensure_ascii=False, separators=(",", ":"))
        message_insert(conn, session_id, "inject", content, display, None, now)
    conn.execute("ALTER TABLE sessions DROP COLUMN handover")
    done.append(f"settled {len(notes)} handover note(s)")


def seal_calls(conn, home, done, session_id, start_seq, end_seq):
    rows = conn.execute(
        "SELECT c.session_id, c.call_id, c.display FROM messages c "
        "WHERE c.session_id = ? AND c.seq BETWEEN ? AND ? "
        "AND c.kind = 'tool_call' AND c.call_id IS NOT NULL AND NOT EXISTS ("
        "SELECT 1 FROM messages r WHERE r.session_id = c.session_id "
        "AND r.kind = 'tool_result' AND r.call_id = c.call_id) "
        "ORDER BY c.session_id, c.seq",
        (session_id, start_seq, end_seq),
    ).fetchall()
    now = int(time.time() * 1000)
    output = interrupted_call(home)
    for session_id, call_id, display in rows:
        try:
            call = json.loads(display)
        except (TypeError, ValueError):
            call = {}
        if not isinstance(call, dict):
            call = {}
        payload = {
            "call_id": call_id,
            "output": output,
            "images": [],
            "step": call.get("step"),
            "ok": False,
            "elapsed_ms": 0,
            "tool": call.get("name") if isinstance(call.get("name"), str) else "",
        }
        if "turn" in call:
            payload["turn"] = call["turn"]
        content = json.dumps(
            {"type": "function_call_output", "call_id": call_id, "output": output},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        message_insert(conn, session_id, "tool_result", content, encoded, call_id, now)
        if "tool_calls" in tables(conn):
            conn.execute(
                "UPDATE tool_calls SET output = ?, status = 'cancelled', finished_at = ? "
                "WHERE session_id = ? AND call_id = ?",
                (output, now, session_id, call_id),
            )
    if rows:
        done.append(f"sealed {len(rows)} interrupted call(s)")
    return len(rows)


def wire_item(kind, value, home):
    if not isinstance(value, dict):
        value = {}
    text = lambda key: value.get(key) if isinstance(value.get(key), str) else ""
    if kind in {"system", "tools", "instructions", "agents_md", "index", "info", "notice", "live_compact_request"}:
        return None
    if kind in {"text", "inject"}:
        role = text("role")
        if role == "assistant":
            return {"role": "assistant", "content": [{"type": "output_text", "text": text("text")}]}
        return {"role": role, "content": text("text")}
    if kind == "error":
        return {"role": "user", "content": f"<harness>{text('text')}</harness>"}
    if kind == "reasoning":
        item = value.get("item")
        if isinstance(item, dict):
            return item
        item = {"type": "reasoning", "content": [], "summary": []}
        encrypted = value.get("encrypted")
        if isinstance(encrypted, str):
            item["encrypted_content"] = encrypted
        else:
            summary = text("summary")
            if not summary.strip():
                return None
            item["summary"] = [{"type": "summary_text", "text": summary}]
        if isinstance(value.get("item_id"), str):
            item["id"] = value["item_id"]
        return item
    if kind == "tool_call":
        return {
            "type": "function_call",
            "call_id": text("call_id"),
            "name": text("name"),
            "arguments": text("arguments"),
        }
    if kind == "thinking_mark":
        return {"role": "user", "content": text("text")}
    if kind == "tool_result":
        return {"type": "function_call_output", "call_id": text("call_id"), "output": text("output")}
    if kind == "builtin_call":
        item = value.get("item")
        if not isinstance(item, dict):
            return None
        item = dict(item)
        blob = item.get("result_blob")
        if isinstance(blob, str):
            safe = quote(blob, safe="._-") or "item"
            path = home / "blobs" / f"{safe}.json"
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            item["result"] = payload
            item.pop("result_blob", None)
            return item
        if value.get("replayable", True) is False:
            return None
        return item
    return None


def backfill_wire_items(conn, home, done, session_id, start_seq, end_seq):
    rows = conn.execute(
        "SELECT id, kind, display FROM messages "
        "WHERE session_id = ? AND seq BETWEEN ? AND ? AND content IS NULL ORDER BY id",
        (session_id, start_seq, end_seq),
    ).fetchall()
    changed = 0
    for row_id, kind, display in rows:
        try:
            value = json.loads(display)
        except (TypeError, ValueError):
            value = None
        item = wire_item(kind, value, home)
        if item is None:
            continue
        content = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        call_id = value.get("call_id") if isinstance(value, dict) else None
        conn.execute("UPDATE messages SET content = ?, call_id = ? WHERE id = ?", (content, call_id, row_id))
        changed += 1
    if changed:
        done.append(f"backfilled {changed} wire item(s)")
    return changed


def repair_reasoning_items(conn, done, session_id, start_seq, end_seq):
    rows = conn.execute(
        "SELECT id, content FROM messages "
        "WHERE session_id = ? AND seq BETWEEN ? AND ? "
        "AND kind = 'reasoning' AND content IS NOT NULL ORDER BY id",
        (session_id, start_seq, end_seq),
    ).fetchall()
    changed = 0
    for row_id, content in rows:
        try:
            item = json.loads(content)
        except (TypeError, ValueError):
            continue
        if not isinstance(item, dict) or item.get("type") != "reasoning":
            continue
        dirty = False
        for key in ("content", "summary"):
            if not isinstance(item.get(key), list):
                item[key] = []
                dirty = True
        if dirty:
            conn.execute(
                "UPDATE messages SET content = ? WHERE id = ?",
                (json.dumps(item, ensure_ascii=False, separators=(",", ":")), row_id),
            )
            changed += 1
    if changed:
        done.append(f"repaired {changed} reasoning item(s)")
    return changed


def backfill_steps(conn, done, session_id, start_seq, end_seq):
    changed = conn.execute(
        "UPDATE messages SET turn = json_extract(display, '$.turn'), "
        "step = json_extract(display, '$.step') "
        "WHERE session_id = ? AND seq BETWEEN ? AND ? AND json_valid(display) "
        "AND ((turn IS NULL AND json_extract(display, '$.turn') IS NOT NULL) "
        "OR (step IS NULL AND json_extract(display, '$.step') IS NOT NULL))",
        (session_id, start_seq, end_seq),
    ).rowcount
    if changed:
        done.append(f"backfilled {changed} step label(s)")
    return changed


def settle_step_drafts(conn, home, done, session_id, turn, step, start_seq, end_seq):
    rows = conn.execute(
        "SELECT item_id, seq, part, text, summary FROM drafts "
        "WHERE session_id = ? AND (seq BETWEEN ? AND ? OR (seq = 0 AND turn = ? AND step = ?)) "
        "ORDER BY (seq = 0), seq, updated_at, item_id",
        (session_id, start_seq, end_seq, turn, step),
    ).fetchall()
    changed = 0
    now = int(time.time() * 1000)
    for item_id, at, part, text, summary in rows:
        if not text.strip() and not summary.strip():
            continue
        if part == "output":
            display = {
                "role": "assistant",
                "text": text,
                "interrupted": True,
                "item_id": item_id,
                "turn": turn,
                "step": step,
            }
            kind = "text"
        elif part == "reasoning":
            parts = lambda value, name: [] if not value.strip() else [{"type": name, "text": value}]
            item = {
                "type": "reasoning",
                "content": parts(text, "reasoning_text"),
                "summary": parts(summary, "summary_text"),
            }
            if item_id:
                item["id"] = item_id
            display = {
                "item": item,
                "summary": summary if not text.strip() else text,
                "interrupted": True,
                "item_id": item_id,
                "turn": turn,
                "step": step,
            }
            kind = "reasoning"
        else:
            continue
        content = wire_item(kind, display, home)
        if content is None:
            continue
        encoded = json.dumps(display, ensure_ascii=False, separators=(",", ":"))
        wire = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
        if at > 0 and not conn.execute(
            "SELECT EXISTS(SELECT 1 FROM messages WHERE session_id = ? AND seq = ?)",
            (session_id, at),
        ).fetchone()[0]:
            message_insert(conn, session_id, kind, wire, encoded, None, now, seq=at, turn=turn, step=step)
        else:
            message_insert(conn, session_id, kind, wire, encoded, None, now, turn=turn, step=step)
        changed += 1
    conn.execute(
        "DELETE FROM drafts WHERE session_id = ? AND (seq BETWEEN ? AND ? OR (seq = 0 AND turn = ? AND step = ?))",
        (session_id, start_seq, end_seq, turn, step),
    )
    if changed:
        done.append(f"settled {changed} draft(s)")
    return changed


def repair_step_range(conn, home, done, session_id, turn, step, start_seq, end_seq):
    repaired = settle_step_drafts(conn, home, done, session_id, turn, step, start_seq, end_seq)
    repaired += seal_calls(conn, home, done, session_id, start_seq, end_seq)
    repaired += backfill_steps(conn, done, session_id, start_seq, end_seq)
    repaired += backfill_wire_items(conn, home, done, session_id, start_seq, end_seq)
    repaired += repair_reasoning_items(conn, done, session_id, start_seq, end_seq)
    drafts_left = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM drafts WHERE session_id = ? AND (seq BETWEEN ? AND ? OR (seq = 0 AND turn = ? AND step = ?)))",
        (session_id, start_seq, end_seq, turn, step),
    ).fetchone()[0]
    calls_left = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM messages c WHERE c.session_id = ? AND c.seq BETWEEN ? AND ? "
        "AND c.kind = 'tool_call' AND c.call_id IS NOT NULL AND NOT EXISTS ("
        "SELECT 1 FROM messages r WHERE r.session_id = c.session_id AND r.kind = 'tool_result' "
        "AND r.call_id = c.call_id))",
        (session_id, start_seq, end_seq),
    ).fetchone()[0]
    wire_left = conn.execute(
        "SELECT kind, display FROM messages "
        "WHERE session_id = ? AND seq BETWEEN ? AND ? AND content IS NULL",
        (session_id, start_seq, end_seq),
    ).fetchall()
    for kind, display in wire_left:
        try:
            value = json.loads(display)
        except (TypeError, ValueError):
            value = None
        if wire_item(kind, value, home) is not None:
            raise RuntimeError("step repair left a row without its wire item")
    reasoning_left = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM messages WHERE session_id = ? AND seq BETWEEN ? AND ? "
        "AND kind = 'reasoning' AND content IS NOT NULL "
        "AND json_extract(content, '$.type') = 'reasoning' "
        "AND (COALESCE(json_type(content, '$.content'), '') <> 'array' "
        "OR COALESCE(json_type(content, '$.summary'), '') <> 'array'))",
        (session_id, start_seq, end_seq),
    ).fetchone()[0]
    steps_left = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM messages WHERE session_id = ? AND seq BETWEEN ? AND ? "
        "AND json_valid(display) AND ((turn IS NULL AND json_extract(display, '$.turn') IS NOT NULL) "
        "OR (step IS NULL AND json_extract(display, '$.step') IS NOT NULL)))",
        (session_id, start_seq, end_seq),
    ).fetchone()[0]
    if drafts_left or calls_left or reasoning_left or steps_left:
        raise RuntimeError("step repair left an unfinished trajectory invariant")
    return repaired


def migrate_steps(conn, home, done):
    if "steps" not in tables(conn):
        return
    if conn.execute("SELECT COUNT(*) FROM steps").fetchone()[0]:
        return
    rows = conn.execute(
        "SELECT session_id, seq, turn, step FROM messages "
        "WHERE turn IS NOT NULL AND step IS NOT NULL "
        "UNION ALL "
        "SELECT session_id, seq, turn, step FROM drafts "
        "WHERE turn IS NOT NULL AND step IS NOT NULL "
        "ORDER BY session_id, seq"
    ).fetchall()
    groups = []
    current = None
    for session_id, seq, turn, step in rows:
        key = (session_id, turn, step)
        if current is None or current["key"] != key:
            current = {"key": key, "start": seq, "end": seq}
            groups.append(current)
        else:
            current["start"] = min(current["start"], seq)
            current["end"] = max(current["end"], seq)
    repaired_steps = 0
    for group in groups:
        session_id, turn, step = group["key"]
        start_seq, end_seq = group["start"], group["end"]
        conn.execute(
            "INSERT INTO steps (session_id, turn, step, start_seq, end_seq, completed, created_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?)",
            (session_id, turn, step, start_seq, end_seq, int(time.time() * 1000)),
        )
        step_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        repaired = repair_step_range(conn, home, done, session_id, turn, step, start_seq, end_seq)
        last_seq = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM messages WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        conn.execute(
            "UPDATE steps SET end_seq = ?, completed = 1 WHERE id = ?",
            (max(end_seq, last_seq), step_id),
        )
        if repaired:
            repaired_steps += 1
    if groups:
        done.append(f"registered {len(groups)} step(s), repaired {repaired_steps}")


def widen_channel_session(conn, done):
    if "channels" not in tables(conn):
        return
    info = list(conn.execute("PRAGMA table_info(channels)"))
    session = next((row for row in info if row[1] == "session"), None)
    if session is None or session[3] == 0:
        return
    conn.execute("DROP TABLE IF EXISTS channels_held")
    conn.execute(CHANNELS_DDL)
    wanted = set(columns(conn, "channels_held"))
    common = [column for column in columns(conn, "channels") if column in wanted]
    names = ", ".join(common)
    conn.execute(f"INSERT INTO channels_held ({names}) SELECT {names} FROM channels")
    conn.execute("DROP TABLE channels")
    conn.execute("ALTER TABLE channels_held RENAME TO channels")
    done.append("widened channels.session")


def migrate_memory(conn, done):
    conn.execute("DROP TABLE IF EXISTS call_memory_rows")
    if "kind" not in columns(conn, "live_compact_checkpoints"):
        conn.execute("ALTER TABLE live_compact_checkpoints ADD COLUMN kind TEXT NOT NULL DEFAULT 'cut'")
        done.append("live_compact_checkpoints.kind")
    have = columns(conn, "call_memories") if "call_memories" in tables(conn) else []
    legacy = "call_memories" in tables(conn) and ("start_seq" not in have or "end_seq" not in have)
    if legacy:
        for name in (
            "call_memories_count_insert",
            "call_memories_count_delete",
            "call_memories_count_mask",
            "call_memories_count_unmask",
        ):
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.execute("DROP INDEX IF EXISTS call_memories_by_key")
        conn.execute("ALTER TABLE call_memories RENAME TO call_memories_legacy")
    execute_script(conn, MEMORY_SCHEMA)
    if "call_memories_legacy" in tables(conn):
        conn.execute(
            "INSERT OR IGNORE INTO call_memories "
            "(memory_id, session_id, call_key, call_seq, start_seq, end_seq, visible_order, token_count, updated_at) "
            "WITH round AS ("
            "SELECT l.memory_id, l.session_id, l.call_key, l.call_seq, "
            "COALESCE((SELECT MIN(m.seq) FROM messages m "
            "WHERE m.session_id = l.session_id AND m.kind = 'reasoning' AND m.content IS NOT NULL "
            "AND m.seq > (SELECT COALESCE(MAX(seq), 0) FROM messages "
            "WHERE session_id = l.session_id AND kind = 'tool_call' AND seq < l.call_seq) "
            "AND m.seq < l.call_seq), l.call_seq) AS start_seq, "
            "l.visible_order, l.token_count, l.updated_at FROM call_memories_legacy l) "
            "SELECT memory_id, session_id, call_key, call_seq, start_seq, call_seq, "
            "visible_order, token_count, updated_at FROM round"
        )
        conn.execute("DROP TABLE call_memories_legacy")
        conn.execute(
            "UPDATE memory_state SET unmasked_count = "
            "(SELECT COUNT(*) FROM memory_blocks b WHERE b.session_id = memory_state.session_id "
            "AND b.unmasked_order IS NOT NULL) + "
            "(SELECT COUNT(*) FROM call_memories c WHERE c.session_id = memory_state.session_id "
            "AND c.visible_order IS NOT NULL)"
        )
        done.append("rebuilt legacy call_memories")
    for table, column, ddl in (
        ("memory_blocks", "token_count", "ALTER TABLE memory_blocks ADD COLUMN token_count INTEGER"),
        ("memory_state", "unmasked_tokens", "ALTER TABLE memory_state ADD COLUMN unmasked_tokens INTEGER"),
        ("memory_state", "unmasked_ctx_limit", "ALTER TABLE memory_state ADD COLUMN unmasked_ctx_limit INTEGER"),
        ("memory_state", "unmasked_ctx_streak", "ALTER TABLE memory_state ADD COLUMN unmasked_ctx_streak INTEGER NOT NULL DEFAULT 0"),
    ):
        add_column(conn, table, column, ddl, done)
    conn.execute("DROP TABLE IF EXISTS file_reads")
    conn.execute("DROP TABLE IF EXISTS file_ranges")


def migrate(conn, home):
    if "sessions" not in tables(conn):
        print("9-to-10: no sessions table; nothing to migrate")
        return
    done = []
    conn.execute("BEGIN")
    execute_script(conn, BASE_SCHEMA)
    conn.execute("DROP TRIGGER IF EXISTS context_no_update")

    add_column(conn, "drafts", "seq", "ALTER TABLE drafts ADD COLUMN seq INTEGER NOT NULL DEFAULT 0", done)
    add_column(conn, "drafts", "step", "ALTER TABLE drafts ADD COLUMN step INTEGER NOT NULL DEFAULT 0", done)
    add_column(conn, "drafts", "summary", "ALTER TABLE drafts ADD COLUMN summary TEXT NOT NULL DEFAULT ''", done)
    if "turn" not in primary_key(conn, "drafts"):
        conn.execute("DROP TABLE IF EXISTS drafts_by_item")
        conn.execute(DRAFTS_DDL)
        conn.execute(
            "INSERT INTO drafts_by_item (session_id, item_id, turn, step, seq, part, text, summary, updated_at) "
            "SELECT session_id, item_id, turn, step, seq, part, text, summary, updated_at FROM drafts"
        )
        conn.execute("DROP TABLE drafts")
        conn.execute("ALTER TABLE drafts_by_item RENAME TO drafts")
        done.append("rebuilt drafts by item")

    rename_column(conn, "sessions", "llm", "provider", done)
    rename_column(conn, "prefix_layout", "session", "owner", done)
    rename_column(conn, "sessions", "interrupted", "canceled", done)
    rename_column(conn, "sessions", "model", "model_name", done)
    drop_column(conn, "sessions", "monitor_attempts", done)
    rename_column(conn, "sessions", "provider", "model", done)
    for column, ddl in (
        ("model", "ALTER TABLE sessions ADD COLUMN model TEXT"),
        ("model_name", "ALTER TABLE sessions ADD COLUMN model_name TEXT"),
        ("context_limit", "ALTER TABLE sessions ADD COLUMN context_limit INTEGER"),
        ("context_tokens", "ALTER TABLE sessions ADD COLUMN context_tokens INTEGER NOT NULL DEFAULT 0"),
        ("tape_tokens", "ALTER TABLE sessions ADD COLUMN tape_tokens INTEGER"),
        ("context_generation", "ALTER TABLE sessions ADD COLUMN context_generation INTEGER NOT NULL DEFAULT 0"),
        ("thinking_effort", "ALTER TABLE sessions ADD COLUMN thinking_effort TEXT"),
        ("cached_tokens", "ALTER TABLE sessions ADD COLUMN cached_tokens INTEGER"),
        ("tps", "ALTER TABLE sessions ADD COLUMN tps REAL"),
        ("remote", "ALTER TABLE sessions ADD COLUMN remote TEXT"),
        ("worktree", "ALTER TABLE sessions ADD COLUMN worktree TEXT"),
        ("worktree_merged", "ALTER TABLE sessions ADD COLUMN worktree_merged INTEGER"),
        ("worktree_changed", "ALTER TABLE sessions ADD COLUMN worktree_changed INTEGER"),
        ("ttft_ms", "ALTER TABLE sessions ADD COLUMN ttft_ms INTEGER"),
        ("monitor_seq", "ALTER TABLE sessions ADD COLUMN monitor_seq INTEGER NOT NULL DEFAULT 0"),
        ("cache_tier", "ALTER TABLE sessions ADD COLUMN cache_tier TEXT"),
        ("cache_keepalive", "ALTER TABLE sessions ADD COLUMN cache_keepalive INTEGER NOT NULL DEFAULT 0"),
        ("mode", "ALTER TABLE sessions ADD COLUMN mode TEXT"),
        ("live_compact", "ALTER TABLE sessions ADD COLUMN live_compact INTEGER"),
        ("live_compact_interval_tokens", "ALTER TABLE sessions ADD COLUMN live_compact_interval_tokens INTEGER"),
        ("live_compact_mode", "ALTER TABLE sessions ADD COLUMN live_compact_mode TEXT"),
        ("live_compact_origin_seq", "ALTER TABLE sessions ADD COLUMN live_compact_origin_seq INTEGER"),
        ("live_compact_baseline_tokens", "ALTER TABLE sessions ADD COLUMN live_compact_baseline_tokens INTEGER"),
        ("live_compact_interval_effective", "ALTER TABLE sessions ADD COLUMN live_compact_interval_effective INTEGER"),
        ("prefix_cache_plan", "ALTER TABLE sessions ADD COLUMN prefix_cache_plan INTEGER"),
        ("dream_of", "ALTER TABLE sessions ADD COLUMN dream_of INTEGER"),
        ("dreamed_checkpoint_id", "ALTER TABLE sessions ADD COLUMN dreamed_checkpoint_id INTEGER"),
        ("keepalive_handoff_at", "ALTER TABLE sessions ADD COLUMN keepalive_handoff_at INTEGER"),
        ("mentor_of", "ALTER TABLE sessions ADD COLUMN mentor_of INTEGER"),
        ("answer_headers_ms", "ALTER TABLE sessions ADD COLUMN answer_headers_ms INTEGER"),
        ("ended_at", "ALTER TABLE sessions ADD COLUMN ended_at INTEGER"),
        ("canceled", "ALTER TABLE sessions ADD COLUMN canceled INTEGER NOT NULL DEFAULT 0"),
        ("waiting_until", "ALTER TABLE sessions ADD COLUMN waiting_until INTEGER"),
    ):
        add_column(conn, "sessions", column, ddl, done)
    drop_column(conn, "sessions", "memory_max_unmasked_blocks", done, optional=True)

    widen_channel_session(conn, done)
    for column, ddl in (
        ("wait_marker", "ALTER TABLE channels ADD COLUMN wait_marker TEXT"),
        ("detached", "ALTER TABLE channels ADD COLUMN detached INTEGER NOT NULL DEFAULT 0"),
        ("relay_pid", "ALTER TABLE channels ADD COLUMN relay_pid INTEGER"),
        ("relay_started_at", "ALTER TABLE channels ADD COLUMN relay_started_at INTEGER"),
        ("wrote_at", "ALTER TABLE channels ADD COLUMN wrote_at INTEGER"),
        ("until_sentinel", "ALTER TABLE channels ADD COLUMN until_sentinel TEXT NOT NULL DEFAULT ''"),
        ("start_error", "ALTER TABLE channels ADD COLUMN start_error TEXT"),
    ):
        add_column(conn, "channels", column, ddl, done)

    conn.execute(
        "UPDATE sessions SET ended_at = (SELECT MAX(m.created_at) FROM messages m "
        "WHERE m.session_id = sessions.id) WHERE ended_at IS NULL AND EXISTS ("
        "SELECT 1 FROM messages m WHERE m.session_id = sessions.id)"
    )
    add_column(conn, "messages", "call_id", "ALTER TABLE messages ADD COLUMN call_id TEXT", done)
    settle_handover(conn, done)

    add_column(conn, "detached_jobs", "name", "ALTER TABLE detached_jobs ADD COLUMN name TEXT NOT NULL DEFAULT ''", done)
    add_column(conn, "detached_jobs", "noticed", "ALTER TABLE detached_jobs ADD COLUMN noticed INTEGER NOT NULL DEFAULT 0", done)
    conn.execute("UPDATE detached_jobs SET name = shell || '-' || job WHERE name = ''")
    conn.execute("DROP TABLE IF EXISTS detached_calls")

    if "step" not in columns(conn, "messages"):
        conn.execute("ALTER TABLE messages ADD COLUMN turn INTEGER")
        conn.execute("ALTER TABLE messages ADD COLUMN step INTEGER")
        conn.execute(
            "UPDATE messages SET turn = json_extract(display, '$.turn'), "
            "step = json_extract(display, '$.step') WHERE json_valid(display) "
            "AND (json_extract(display, '$.turn') IS NOT NULL OR json_extract(display, '$.step') IS NOT NULL)"
        )
        done.append("added messages.turn and messages.step")

    if "ended_at" in columns(conn, "channels"):
        conn.execute("DELETE FROM channels WHERE ended_at IS NOT NULL")
        conn.execute("ALTER TABLE channels DROP COLUMN ended_at")
    if "exit" in columns(conn, "channels"):
        conn.execute("ALTER TABLE channels DROP COLUMN exit")
    add_column(conn, "subscriptions", "name", "ALTER TABLE subscriptions ADD COLUMN name TEXT NOT NULL DEFAULT ''", done)
    for column in ("bash", "cmd", "python", "code", "action"):
        add_column(conn, "subscriptions", column, f"ALTER TABLE subscriptions ADD COLUMN {column} TEXT", done)

    for column in ("live_compact_requested", "live_compact_started"):
        drop_column(conn, "sessions", column, done)
    conn.execute(
        "DELETE FROM pending_tasks WHERE kind = 'inject' "
        "AND json_extract(payload, '$.live_compact') IS NOT NULL"
    )
    execute_script(conn, LIVE_SCHEMA)
    migrate_memory(conn, done)
    migrate_steps(conn, home, done)
    execute_script(conn, SCHEMA)
    conn.commit()
    print("9-to-10: " + (", ".join(done) if done else "already version 10"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--home", required=True)
    parser.add_argument("--db", required=True)
    args = parser.parse_args()
    conn = sqlite3.connect(str(Path(args.db)))
    try:
        migrate(conn, Path(args.home))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
