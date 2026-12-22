"""Persistent Python environment for programmatic tool calling."""

import json

import gongga


def run_code(code: str, id: str = None, wait: int = None):
    """Run one JSON-framed cell in the session's persistent PTC channel."""
    arguments = {
        "bin": "gongga-ptc.cmd",
        "input": json.dumps({"code": code}, ensure_ascii=False),
    }
    if id is not None:
        arguments["id"] = id
    if wait is not None:
        arguments["wait"] = wait
    return gongga.connect().call("exec", **arguments).raise_for_status().message
