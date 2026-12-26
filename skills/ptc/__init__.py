import json
import os
import typing

import gongga
import gongga_types

#: `run_code` returns exec's Result; the cell's JSON frame is that result's output.
RESULT_UNESCAPE = {"run_code": "/message/output"}


def run_code(
    code: str,
    id: typing.Optional[str] = None,
    wait: typing.Optional[int] = None,
    cwd: typing.Optional[gongga_types.Path] = None,
):
    """Run one Python cell in the session's persistent PTC kernel -- programmatic tool calling: loop, fan out, and post-process tool results in Python instead of one model call per step. The namespace survives between cells and top-level await works; skill packages and gongga are importable, and gongga.connect() calls harness commands as this session. A cell error leaves the kernel serving.

    Args:
        code: The Python source for one cell. Its trailing expression is returned as a repr alongside captured stdout, stderr and any structured error.
        id: The persistent channel name in this session. Omitted uses the session's default PTC kernel.
        wait: How long to listen for this cell, in milliseconds. A wait that ends early leaves the cell running: read its progress with `exec(id=<this ptc channel>, wait=...)`.
        cwd: Where the kernel starts, and which machine it runs on: a `remote://<machine>/<absolute path>` runs it there, a bare one here -- or on the session's own machine when it has a remote, in the session's directory. Omitted is the session's own directory and machine. A kernel keeps the machine it was started on; this decides it once.
    """
    arguments = {
        "bin": "gongga-ptc.cmd",
        "input": json.dumps({"code": code}, ensure_ascii=False),
        "persistent": True,
    }
    session = os.environ.get("GONGGA_SESSION")
    if session:
        arguments["session"] = session
    if id is not None:
        arguments["id"] = id
    if wait is not None:
        arguments["wait"] = wait
    if cwd is not None:
        arguments["cwd"] = str(cwd)
    return gongga.connect().call("exec", **arguments).raise_for_status().message
