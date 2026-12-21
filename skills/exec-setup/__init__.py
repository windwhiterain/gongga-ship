"""Make the local account a mode's channels run as.

The privileged work is the native `setup.ps1` beside this file; this package
reads the home's `[exec]` tables and dispatches to it. The server calls the
package's `__main__.py` when a channel's account is pending, and the three
functions here are the same operations for an operator:

    setup(mode, home)   # create the user, password file, rights and stamp
    check(mode, home)   # what setup would do, without changing anything
    remove(mode, home)  # take setup's work back out

`mode` is `read`, the only mode that names an account; `home` is the Gongga home
whose `ship/config/config.toml` states it. `setup` needs
`[exec.setup] create = true`, because the config is the operator's permission.
The backend is Windows-only today: `check` answers `supported: false` elsewhere,
and the two writing operations refuse as `unsupported`. See
`docs/notes/server-exec.md`.
"""

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))

_sys.path.insert(0, _HERE)
try:
    import _setup as _implementation
finally:
    _sys.path.remove(_HERE)


def setup(mode: str, home: str) -> dict:
    """Make the account, its password file and its rights, and write the stamp.

    Args:
        mode: the mode whose account this is, as `[exec.<mode>]` names it (`read`).
        home: the Gongga home whose `[exec]` table states the account and its file.

    Refuses without `[exec.setup] create = true`, and on a machine that is not
    Windows. `ssh = "copy"` is refused until the copy exists.
    """
    return _implementation.setup(mode, home)


def check(mode: str, home: str) -> dict:
    """Report what `setup` would do, and change nothing. Never needs elevation.

    Args:
        mode: the mode whose account this is, as `[exec.<mode>]` names it (`read`).
        home: the Gongga home whose `[exec]` table states the account and its file.
    """
    return _implementation.check(mode, home)


def remove(mode: str, home: str) -> dict:
    """Remove the user, password file, rights and stamp `setup` made.

    Args:
        mode: the mode whose account this is, as `[exec.<mode>]` names it (`read`).
        home: the Gongga home whose `[exec]` table states the account and its file.

    The operator's SSH key is never touched.
    """
    return _implementation.remove(mode, home)
