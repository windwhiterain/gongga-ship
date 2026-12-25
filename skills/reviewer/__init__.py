"""Review a session's turn: a `@reviewer` subagent checks the work against SPEC.

    review()                     # manual: review this session's latest turn
    review(answer="...")         # the auto watch passes the turn's answer

The reviewer is a subagent named `<caller>/@reviewer`, created once and reused. Its
first message carries `@skill(reviewer)` so this prose rides its prompt; every review
sends the turn's answer (or a request to read the latest turn) to it. Its passing
verdict returns to the caller as context, not as a new turn, so a pass starts nothing;
its failing verdict is a `send_message` to the caller with `continue = true`, which
starts the caller's turn to fix the work -- that turn's end is reviewed again.

A session opts in through `reviewer_config` in its `SessionConfig`:

    set_session --config '{"reviewer_config": {"auto": true, "config": {...}}}'

`auto: true` arms the watch declared below, which calls `review` with each done turn's
answer while the session is in `all` mode. `config` is the `SessionConfig` the reviewer
child starts with; what it omits, the child takes from the caller's own settings.

# Invariant

The reviewer reports; it does not edit. The child never inherits `reviewer_config`, so a
review is never itself reviewed. The verdict watch builds context only
(`continue = false`): a passing verdict starts no turn, so a pass cannot loop. A failing
verdict is not this watch's: the reviewer itself sends the caller `send_message` with
`continue = true` (SKILL.md), which starts the caller's turn to fix the work.
"""

import os
import re
import sys
import typing

import gongga_types

#: The skills root this package sits in, so the `subagent` skill beside it is importable:
#: creating the child and reading the caller's config are that skill's already, reused
#: here rather than copied.
_SKILLS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SKILLS_ROOT not in sys.path:
    sys.path.insert(0, _SKILLS_ROOT)
import subagent  # noqa: E402  (the sibling skill: new_subagent, self_config, _command)

#: The config field this skill declares for a session's `SessionConfig`.
CONFIG_KEY = "reviewer_config"

#: The reviewer child's name segment under the caller.
REVIEWER = "@reviewer"

#: The mention that injects this skill's prose into the child's first message.
SKILL_MENTION = "@skill(reviewer)"

#: What this skill adds to a session's `SessionConfig`: the server reads it through the
#: `session_config` member of this package's generated `schema.json`.
SESSION_CONFIG = {CONFIG_KEY: gongga_types.ReviewerConfig}

#: The watch this skill declares: the server arms it when `reviewer_config.auto` is true,
#: and disarms it when cleared. It fires only for a turn that ended `done` in `all` mode.
SUBSCRIPTIONS = {
    "review_on_turn_end": {
        "event": "turn_end",
        "function": "review",
        "args": {"answer": "{event.answer}"},
        "when": {"outcome": "done", "mode": "all"},
        "enabled_by": "reviewer_config.auto",
    }
}


def _die(message):
    """A refusal, in the shape a caller can catch and a command line can print."""
    raise RuntimeError(message)


def _exists(name):
    """Whether the server publishes a session of this exact name."""
    try:
        subagent._published(name)
        return True
    except RuntimeError:
        return False


def _child_config(caller):
    """The config the reviewer child starts with: the caller's, less the opt-in.

    # Invariant

    The child inherits the caller's workspace and model so it reviews the same work,
    minus `reviewer_config` itself: a reviewer that inherited the opt-in would review
    its own reviews without end. What `reviewer_config.config` states overrides the
    inherited settings at the top-level keys it names.
    """
    base = subagent.self_config(caller)
    kept = base.pop(CONFIG_KEY, None) or {}
    override = kept.get("config") if isinstance(kept.get("config"), dict) else {}
    return {**base, **override}


def _ensure_child(caller, child_config):
    """The reviewer child's name and whether this call created it."""
    child = f"{caller}/{REVIEWER}"
    if _exists(child):
        return child, False
    return subagent.new_subagent(child_config, REVIEWER), True


def _arm_verdict(caller, child):
    """Hear the child's verdict as context, not as a turn.

    # Invariant

    `continue = false` builds the verdict into the caller's context without starting a
    turn: a passing verdict must not start one, because that turn would end and be
    reviewed again, forever. The name is the child's, so this replaces the watch
    `new_subagent` armed with the same shape but `continue = true`. A failing verdict
    starts the caller's turn deliberately, through the reviewer's own `send_message`
    with `continue = true` (SKILL.md), never through this watch.
    """
    pattern = f"^turn_end:{re.escape(child)}$"
    action = {
        "name": "send_message",
        "args": {
            "session": caller,
            "continue": False,
            "message": (
                f"{child} reviewed your turn ({{event.outcome}}):\n\n{{event.answer}}"
            ),
        },
    }
    ok, said, _ = subagent._command(
        {
            "name": "subscribe",
            "args": {
                "pattern": pattern,
                "cmds": [action],
                "id": child,
                "session": caller,
                "persistant": "true",
            },
        }
    )
    if not ok:
        _die(f"could not arm the verdict watch for {child}: {said}")


def review(answer: typing.Optional[str] = None) -> str:
    """Hand a turn of this session to its `@reviewer` subagent and answer where it went.

    Args:
        answer: the turn's answer to review -- the auto watch passes `{event.answer}`;
            omitted, the reviewer reads this session's latest turn itself.

    `answer` is the turn's answer -- the auto watch passes `{event.answer}`. Omitted, the
    reviewer is asked to read this session's latest turn itself. The reviewer is created
    on the first review and reused after; its passing verdict returns to this session as
    context, and its failing verdict starts a turn here through the `send_message` it
    sends this session.
    """
    caller = subagent._caller()
    child_config = _child_config(caller)
    child, first = _ensure_child(caller, child_config)
    _arm_verdict(caller, child)
    if answer is None:
        task = (
            f"Review the latest turn of session {caller}. Read it back with "
            f"get_trajectory(session={caller!r}, range='-40:-1'), inspect the work in "
            "that session's cwd, and report your verdict."
        )
    else:
        task = f"Review this turn answer from session {caller}:\n\n{answer}"
    message = f"{SKILL_MENTION}\n\n{task}" if first else task
    ok, said, _ = subagent._command(
        {"name": "send_message", "args": {"session": child, "message": message}}
    )
    if not ok:
        _die(f"could not send the review to {child}: {said}")
    return f"review sent to {child}"