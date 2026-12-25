"""Gongga's one convenience: ask another session a question and receive its answer.

The package publishes exactly one function; every other top-level name here carries a
leading `_`, because `gongga_skill`'s discovery publishes every callable that does not
and `__all__` is not consulted:

    ask(target, question)          -- deliver a question; a subscription of this session brings the answer back

The heavy lifting lives in the internal modules beside this file: `_client` (import the
harness's own client from this home, SKILL.md "The Python client inside a script") and
`ask_session`. The package runner loads a skill by executing its `__init__.py` (see
`skills/gongga/gongga_skill.py::package`), which keeps no `sys.modules` entry for the package:
a relative import has no parent to resolve, so the siblings are reached by name while
the directory stands on `sys.path`.

The rest of this skill is the public command and Python-client reference, not more
functions: SKILL.md is the manual, and the commands themselves are called through
`gongga-cli` or the home's Python client.
"""

import importlib.util as _importlib_util
import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _HERE)

# The runtime is a sibling module, while this directory is also importable as the
# `gongga` package. Load it under a private name so `import gongga` keeps working
# from both a skill runner and PTC.
_spec = _importlib_util.spec_from_file_location(
    f"{__name__}._runtime", _os.path.join(_HERE, "gongga.py")
)
if _spec is None or _spec.loader is None:
    raise ImportError(f"no loader for {_os.path.join(_HERE, 'gongga.py')}")
_runtime = _importlib_util.module_from_spec(_spec)
_spec.loader.exec_module(_runtime)


def __getattr__(name):
    """Delegate the Python client API without publishing it as skill functions."""
    if name.startswith("_"):
        raise AttributeError(name)
    try:
        return getattr(_runtime, name)
    except AttributeError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None


def __dir__():
    return sorted(set(globals()) | set(dir(_runtime)))


# Invariant
#
# `gongga_skill.functions` reads `vars(module)`, not `__getattr__`: only `ask` is a
# public callable here, while `connect`, `Client`, `Reply` and the SPEC types stay
# available to Python imports.

try:
    import ask_session as _ask_session
    # The server's commands, one function each: the Python API this skill publishes so
    # `schemas.py` writes their signatures into `schema.json` -- the declaration the
    # harness reads the commands' argument types from.
    from commands import *  # noqa: F403  (every command is the package's own function)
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
