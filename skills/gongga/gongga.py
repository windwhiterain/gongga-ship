"""A client for the harness, with one function per command.

The harness is a server that answers commands by name; this module puts those
names on an object, so a Python program says what it means instead of building a
command line and reading JSON off stdout:

    import gongga

    server = gongga.connect()                       # from GONGGA_HTTP / the home
    server.set_session(id="main", cwd="/tmp")       # a command, its arguments by name
    server.send_message(session="main", message="go")  # refuse -> GonggaError, with the reason
    server.call("get_trajectory", session="main", range="-5:")   # a Reply, not an exception

Which names exist is the server's answer, not this file's: the HTTP greeting
carries the catalog, and a name it does not publish raises `AttributeError` here
rather than travelling to the server to be refused. That is the same rule the
command line follows -- this module knows no command.

Arguments are the command's own: a string is a string, a list arrives as JSON for
an argument the schema types as a list, and an argument the server requires must
be present, or the server says so. The one convenience is `session`: a command
that acts on a session takes it by name like any other argument.

The commands SPEC's `## Python Cmd` names are commands like the rest, so a
package skill calls them the same way:

    server.ls_skill(path="harness", session="main")        # -> its name, bucket, SKILL.md
    server.get_trajectory(session="main", range="-20:-1")    # a range of the trajectory
    server.clone_session(id="main", new_id="main-copy")    # a copy that runs its own turns

A skill's function is a call with `skill` set -- SPEC's `Cmd := {name, args, skill}`:

    server.call("show", skill="multimodal", paths=["shot.png"])  # one function of a package
    server.read(path="SPEC.md")                             # the row carries its skill
"""

import http.client
import json
import os
import platform
import urllib.parse

# SPEC's declared shapes, beside the commands that take them. A skill sends
# `gongga.SessionConfig`'s shape instead of retyping SPEC's field list, which is what
# `workspace.remote` was until protocol 16 removed it.
from gongga_types import (  # noqa: F401  (re-exported: one import for a skill's own Python)
    Channel,
    LiveCompact,
    Model,
    ModelConfig,
    Range,
    Session,
    SessionConfig,
    Skill,
    Thinking,
    Workspace,
    config_of_session,
    spelled,
)


class GonggaError(Exception):
    """The server answered, and the answer was no."""

    def __init__(self, message, reply=None):
        super().__init__(message)
        self.reply = reply


class Unreachable(GonggaError):
    """The server did not answer at all: nothing to refuse, nothing to retry."""


class Reply:
    """What one command answered: `ok`, and the command's own return value.

    # Invariant

    A command's answer is one value and a verdict: `result` is what that command
    returns and never a field this client fixed for all of them. Read as text it is
    a string as it stands, and anything else as its JSON.
    """

    def __init__(self, ok, result=None):
        self.ok = ok
        self.result = result

    def __bool__(self):
        return self.ok

    def __str__(self):
        return self.result if isinstance(self.result, str) else json.dumps(
            self.result, ensure_ascii=False
        )

    def __repr__(self):
        return f"Reply(ok={self.ok}, result={self.result!r})"

    def raise_for_status(self):
        """A refusal is this call's exception, carrying the server's own words."""
        if not self.ok:
            raise GonggaError(str(self), self)
        return self


class Client:
    """One HTTP connection: a greeting, then commands by name until `close`."""

    def __init__(self, endpoint, key, timeout=30.0, label=None, session=None):
        address = urllib.parse.urlsplit("//" + endpoint)
        if not address.hostname or address.port is None:
            raise Unreachable(f"GONGGA_HTTP is not a host:port endpoint: {endpoint!r}")
        self.endpoint = endpoint
        self.host = address.hostname
        self.port = address.port
        self.key = key
        self.timeout = timeout
        self.label = label or f"{platform.node()}/{os.getpid()}"
        self.session = os.environ.get("GONGGA_SESSION", "") if session is None else session
        self.catalog = []
        self.server = {}
        self.http = None
        self._connection = None
        self._greeted = False

    def connect(self):
        if self._greeted:
            return self
        status, payload = self._request("GET", "/hello")
        reply = _reply(payload)
        if status != 200 or not reply.ok:
            raise GonggaError(str(reply), reply)
        if not isinstance(payload.get("commands"), list):
            raise GonggaError("the HTTP greeting carries no command catalog")
        self.catalog = payload["commands"]
        self.server = payload.get("server") or {}
        self.http = payload.get("http")
        self._greeted = True
        return self

    def close(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None
        self._greeted = False

    def __enter__(self):
        return self.connect()

    def __exit__(self, *_):
        self.close()

    def call(self, command, /, skill=None, **arguments):
        """Ask for one command and answer with its `Reply`, refused or not.

        The name is positional only, so a command that has an argument called `name`
        -- `set_session` does -- spells it like any other. `skill` is SPEC's `Cmd.skill`:
        the skill whose function `command` is, and `arguments` are that function's own.
        A name the greeting published as a skill's function carries its skill already,
        so `server.read(path=...)` needs none stated. An argument is sent as the value
        it is: a `cmd` object arrives as a table, and `None` as `null`, which is a
        statement of its own and never the word `null`.
        """
        self.connect()
        if skill is None:
            skill = next(
                (row.get("skill") for row in self.catalog if row["name"] == command),
                None,
            )
        request = {"name": command, "args": dict(arguments), "skill": skill}
        _status, payload = self._request("POST", "/cmd", request)
        return _reply(payload)

    def __getattr__(self, name):
        """`server.set_session(...)` for every name the greeting published."""
        if name.startswith("_"):
            raise AttributeError(name)
        if self._greeted and name not in {row["name"] for row in self.catalog}:
            raise AttributeError(
                f"this server publishes no {name!r}; it publishes: "
                + ", ".join(row["name"] for row in self.catalog)
            )

        def command(**arguments):
            return self.call(name, **arguments).raise_for_status()

        command.__name__ = name
        command.__doc__ = next(
            (row.get("description") for row in self.catalog if row["name"] == name), None
        )
        return command

    def _request(self, method, path, body=None):
        if self._connection is None:
            self._connection = http.client.HTTPConnection(
                self.host, self.port, timeout=self.timeout
            )
        headers = {
            "Authorization": f"Bearer {self.key}",
            "X-Gongga-Session": self.session,
            "X-Gongga-Label": self.label,
        }
        encoded = None
        if body is not None:
            encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            self._connection.request(method, path, body=encoded, headers=headers)
            response = self._connection.getresponse()
            raw = response.read()
        except (OSError, http.client.HTTPException) as unreachable:
            self.close()
            raise Unreachable(f"{self.endpoint} did not answer: {unreachable}") from None
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as malformed:
            raise GonggaError(
                f"{self.endpoint}{path} returned malformed JSON: {malformed}"
            ) from None
        if not isinstance(payload, dict):
            raise GonggaError(f"{self.endpoint}{path} returned no JSON object")
        return response.status, payload


def _reply(payload):
    return Reply(payload.get("ok", False), payload.get("result"))


def connect(endpoint=None, key=None, home=None, timeout=30.0, label=None):
    """A connected client: `GONGGA_HTTP`/`GONGGA_KEY`, or the home's key."""
    endpoint = endpoint or os.environ.get("GONGGA_HTTP", "")
    if not endpoint:
        raise Unreachable("GONGGA_HTTP is not set")
    home = home or os.environ.get("GONGGA_HOME") or os.path.join(os.path.expanduser("~"), ".gongga")
    if key is None:
        key = os.environ.get("GONGGA_KEY")
    if key is None:
        with open(os.path.join(home, "server.key"), encoding="utf-8") as handle:
            key = handle.read().strip()
    return Client(endpoint, key, timeout=timeout, label=label).connect()
