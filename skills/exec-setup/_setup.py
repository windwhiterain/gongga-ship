"""Read a home's `[exec]` tables and dispatch to the native setup backend.

The public surface is `__init__.py`; this module is the implementation it and
`__main__.py` share. The native half is `setup.ps1` beside this file, which is the
only part that needs elevation.

    python __main__.py --mode read --home <home> [--check | --remove]

`setup` refuses when `[exec.setup] create` is not true: the config is the
operator's permission, and the server runs this entry only when it says so.
`check` never changes anything and runs unelevated. The Windows-only backend
reports `supported: false` from `check` on other platforms, and `setup`/`remove`
refuse with `unsupported`.
"""

import argparse
import json
import os
import subprocess
import sys
import tomllib

#: Where each mode's account is stated. `all` is the server user and has no table.
TABLES = {
    "no-del-home": "[exec]",
    "read": "[exec.read]",
}

#: The native script beside this file.
BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "setup.ps1")


def _refuse(message):
    raise RuntimeError(message)


def _windows():
    return os.name == "nt"


def _unsupported():
    return "unsupported: the exec account backend is Windows-only (this is %s)" % (
        sys.platform,
    )


def config_path(home):
    """The content's config in `home`, which is where `[exec]` lives."""
    return os.path.join(home, "ship", "config", "config.toml")


def load_config(home):
    """The home's config, or a refusal naming the file."""
    path = config_path(home)
    try:
        with open(path, "rb") as stream:
            return tomllib.load(stream)
    except FileNotFoundError:
        _refuse("the home has no config at %s: start the server once to install content" % path)
    except OSError as error:
        _refuse("could not read %s: %s" % (path, error))
    except tomllib.TOMLDecodeError as error:
        _refuse("%s does not parse: %s" % (path, error))


def account(config, mode, home, need_create=False):
    """The account `mode` names, as the arguments the backend takes.

    # Invariant

    `[exec.setup] create = true` is the permission to make an account; a call
    without it refuses rather than creating a user the home did not allow.
    """
    if mode == "all":
        _refuse(
            "mode all runs as the server's own user, so it has no account to set up"
        )
    table = TABLES.get(mode)
    if table is None:
        _refuse(
            "unknown mode %r: say one of %s" % (mode, ", ".join(sorted(TABLES)))
        )
    exec_table = config.get("exec") or {}
    stated = exec_table if mode == "no-del-home" else (exec_table.get("read") or {})
    user = str(stated.get("user") or "").strip()
    if not user:
        _refuse("%s names no user: a channel in %s has no account" % (table, mode))
    password_file = stated.get("password_file")
    if not password_file:
        _refuse("%s names user = %r and no password_file" % (table, user))
    setup = exec_table.get("setup") or {}
    create = bool(setup.get("create", False))
    if need_create and not create:
        _refuse(
            "%s is not pending: set [exec.setup] create = true to let a channel make it"
            % table
        )
    ssh = str(setup.get("ssh") or "copy").strip().lower()
    if ssh not in ("none", "copy"):
        _refuse('[exec.setup] ssh = %r: say "none" or "copy"' % ssh)
    return {
        "mode": mode,
        "table": table,
        "user": user,
        "password_file": str(password_file),
        "home": home,
        "ssh": ssh,
        "create": create,
    }


def command(stated, check=False, remove=False):
    """The backend's argv, spelled the one way this module starts it."""
    argv = [
        os.environ.get("GONGGA_POWERSHELL") or "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        BACKEND,
        "-Mode",
        stated["mode"],
        "-User",
        stated["user"],
        "-PasswordFile",
        stated["password_file"],
        "-GonggaHome",
        stated["home"],
        "-Ssh",
        stated["ssh"],
    ]
    if check:
        argv.append("-Check")
    if remove:
        argv.append("-Remove")
    return argv


def _run(argv):
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        # The server is a windowless process; without this the first PowerShell
        # opens a console of its own and the operator sees a blue window per try.
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


def _said(finished):
    """The backend's own words, or its exit status when it left none."""
    for text in (finished.stderr, finished.stdout):
        words = (text or "").strip()
        if words:
            return words
    return "the setup process ended with exit %s" % finished.returncode


def _failure(stated, finished):
    """What went wrong, including the elevated child's own record when it left one.

    An elevated process gets a console of its own, so its stderr never reaches the
    caller; `setup.ps1` writes the same sentence beside the stamp for exactly that.
    """
    words = _said(finished)
    record = os.path.join(
        stated["home"], "exec", "setup-%s.json.error" % stated["mode"]
    )
    try:
        with open(record, encoding="utf-8") as stream:
            detail = stream.read().strip()
    except OSError:
        detail = ""
    if detail and detail not in words:
        words = "%s (%s)" % (detail, words)
    return words


def setup(mode, home):
    """Make the user, password file, rights and stamp `mode` names."""
    if not _windows():
        _refuse(_unsupported())
    stated = account(load_config(home), mode, home, need_create=True)
    finished = _run(command(stated))
    if finished.returncode != 0:
        _refuse("the elevated setup was declined or failed: %s" % _failure(stated, finished))
    return {"ok": True, "mode": mode, "user": stated["user"], "home": home}


def remove(mode, home):
    """Take the user, password file, rights and stamp back out."""
    if not _windows():
        _refuse(_unsupported())
    stated = account(load_config(home), mode, home)
    finished = _run(command(stated, remove=True))
    if finished.returncode != 0:
        _refuse(
            "the elevated removal was declined or failed: %s" % _failure(stated, finished)
        )
    return {"ok": True, "mode": mode, "user": stated["user"], "home": home}


def check(mode, home):
    """What `setup` or `remove` would do, without changing anything."""
    if not _windows():
        return {
            "supported": False,
            "mode": mode,
            "reason": _unsupported(),
        }
    stated = account(load_config(home), mode, home)
    finished = _run(command(stated, check=True))
    words = (finished.stdout or "").strip()
    try:
        answer = json.loads(words)
    except ValueError:
        _refuse(
            "setup.ps1 -Check did not answer JSON (exit %s): %s"
            % (finished.returncode, _said(finished))
        )
    answer["supported"] = True
    return answer


def main(argv):
    """`__main__.py`: one action, one JSON answer, and a nonzero exit on refusal."""
    parser = argparse.ArgumentParser(
        prog="exec-setup",
        description="Set up the local account a Gongga mode's channels run as.",
    )
    parser.add_argument("--mode", required=True, help="no-del-home or read")
    parser.add_argument("--home", required=True, help="the Gongga home")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="report without changing")
    action.add_argument("--remove", action="store_true", help="remove what setup made")
    options = parser.parse_args(argv)
    try:
        if options.check:
            answer = check(options.mode, options.home)
        elif options.remove:
            answer = remove(options.mode, options.home)
        else:
            answer = setup(options.mode, options.home)
    except (RuntimeError, OSError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=True))
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(answer, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
