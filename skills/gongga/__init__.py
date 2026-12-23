"""Gongga's one convenience: ask another session a question and receive its answer.

The package publishes exactly one function; every other top-level name here carries a
leading `_`, because `gongga_skill`'s discovery publishes every callable that does not
and `__all__` is not consulted:

    ask(target, question)          -- deliver a question; a subscription of this session brings the answer back

The heavy lifting lives in the internal modules beside this file: `_client` (import the
harness's own client from this home, SKILL.md "The Python client inside a script") and
`ask_session`. The package runner loads a skill by executing its `__init__.py` (see
`skills/harness-python/gongga_skill.py::package`), which keeps no `sys.modules` entry for the package:
a relative import has no parent to resolve, so the siblings are reached by name while
the directory stands on `sys.path`.

The rest of this skill is the public command and Python-client reference, not more
functions: SKILL.md is the manual, and the commands themselves are called through
`gongga-cli` or the home's Python client.
"""

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))

_sys.path.insert(0, _HERE)
try:
    import ask_session as _ask_session
finally:
    _sys.path.remove(_HERE)


def ask(target: str, question: str):
    """Ask another session a question; its turn end sends the answer to this session.

    Args:
        target: the session to ask, by name; its turn's answer comes back here.
        question: what to ask it, sent as that session's message.

    Nothing is waited for here: the question goes to that session with `send_message`, and
    a subscription on its `turn_end` runs a `send_message` back whose message carries
    `{event.answer}` -- the turn's own words, which the server puts there. A refusal -- no
    such session, no way to reach the server, a workspace on another machine -- raises
    RuntimeError with the reason, and leaves nothing armed behind it.
    """
    try:
        return _ask_session.ask(target, question)
    except _ask_session._Refused as refused:
        raise RuntimeError(str(refused)) from None
