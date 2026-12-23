---
name: harness-python
description: Internal Python runtime shared by harness skills — the package contract, server client, command-line client, path space, protocol types, and schema publisher. It publishes no model-callable functions.
---

# Harness Python runtime

This skill owns the Python modules every package skill shares. It has no public
functions: `gongga_skill.py` loads the target skill by path and calls the
function named by the request. The agent-facing manual for these modules and
the server commands they reach is `@skill(gongga)`.

A skill with its own `pyproject.toml` runs in that skill's uv environment. The
runner points `GONGGA_SKILL_LIB` here, so imports such as `gongga`,
`gongga_space`, and `gongga_types` resolve against this directory. A skill
without a project uses this skill's environment.
