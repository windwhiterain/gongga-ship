"""Persistent Python environment for programmatic tool calling."""

import json
import os
import typing

import gongga

#: `run_code` returns exec's Result; the cell's JSON frame is that result's output.
RESULT_UNESCAPE = {"run_code": "/output/output"}


def run_code(code: str, id: typing.Optional[str] = None, wait: typing.Optional[int] = None):
    """Run one JSON-framed cell in the session's persistent PTC channel."""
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
    return gongga.connect().call("exec", **arguments).raise_for_status().message
