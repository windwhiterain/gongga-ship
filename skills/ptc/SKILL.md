---
name: ptc
description: Persistent interactive Python for programmatic tool calling — run a cell with top-level await, keep one namespace across cells, import skill packages and call harness commands through gongga.
---

# Programmatic tool calling

Use the `ptc` tool for Python cells. Its namespace persists until the channel is deleted.
A cell may use top-level `await`. Standard output, standard error, the trailing expression's
repr, and a structured error are returned together; an error does not end the kernel.

Skill packages are imported by their Python package name. Package skills with a
`pyproject.toml` are editable-installed into the home's PTC environment; bare packages are
available from the skills directory. The result's `unavailable` object names every skill
that could not be imported and says why.

`gongga` is installed in the same environment. Connect with `gongga.connect()` and call a
command as this session, for example `gongga.connect().ls_skill(path="/")`.

The channel's wait is only how long a call listens. If it ends before the cell does, the
cell keeps running and its answer arrives through the channel's normal notice/read path.
