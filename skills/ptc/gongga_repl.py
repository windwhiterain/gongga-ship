"""Persistent, sentinel-framed Python cells for programmatic tool calling."""

import ast
import asyncio
from contextlib import redirect_stderr, redirect_stdout
import importlib
import importlib.util
import inspect
import io
import json
import linecache
import os
from pathlib import Path
import sys
import traceback

_RESULT = "__gongga_repl_result__"


def safe_repr(value):
    try:
        return repr(value)
    except BaseException as error:
        return f"<repr failed: {type(error).__name__}: {error}>"


def skill_roots():
    home = Path(os.environ.get("GONGGA_HOME", ".")).resolve()
    harness = Path(os.environ.get("GONGGA_PTC_SKILLS", str(home / "ship/skills")))
    roots = [harness]
    private = os.environ.get("GONGGA_AGENTS_HOME")
    machine = Path(private) / "skills" if private else Path.home() / ".agents/skills"
    if machine not in roots:
        roots.append(machine)
    return roots


def _import_package(directory, name):
    """Load one skill package under `name`, its directory standing on sys.path.

    # Contract

    A skill's `__init__` may reach its siblings by absolute name -- the package
    runner's convention (`gongga_skill.py::package`, and gongga's own
    docstring) -- so the directory joins `sys.path` before the package executes
    and stays there for imports a function makes later.
    """
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location(
        name, directory / "__init__.py", submodule_search_locations=[str(directory)]
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"no loader for {directory / '__init__.py'}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise


def skill_imports():
    """Import every skill package and return failures by skill name.

    # Contract

    A directory with `__init__.py` is one package, imported under its own name
    with hyphens replaced by underscores (`web-search` -> `web_search`): a module
    name must be an identifier while a skill name need not be. A directory
    without one contributes its `src/` packages and top-level modules, its
    directory on `sys.path` so absolute sibling imports resolve. A directory
    with no Python at all is prose: nothing to import, nothing to report. The
    first package of a name wins; a later one is left alone.
    """
    roots = skill_roots()
    for root in roots:
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
    unavailable = {}
    for skills in roots:
        if not skills.is_dir():
            continue
        for directory in sorted(skills.iterdir()):
            if not directory.is_dir():
                continue
            if (directory / "__init__.py").is_file():
                name = directory.name.replace("-", "_")
                if name in sys.modules:
                    continue
                try:
                    _import_package(directory, name)
                except BaseException as error:
                    unavailable[directory.name] = f"{name}: {type(error).__name__}: {error}"
                continue
            names = []
            source = directory / "src"
            if source.is_dir():
                names.extend(
                    path.name
                    for path in sorted(source.iterdir())
                    if path.is_dir() and (path / "__init__.py").is_file()
                )
            names.extend(
                path.stem
                for path in sorted(directory.glob("*.py"))
                if path.stem.isidentifier() and not path.stem.startswith(("_", "test_"))
            )
            if not names:
                continue
            if str(directory) not in sys.path:
                sys.path.insert(0, str(directory))
            errors = []
            for name in dict.fromkeys(names):
                try:
                    importlib.import_module(name)
                except BaseException as error:
                    errors.append(f"{name}: {type(error).__name__}: {error}")
            if errors:
                unavailable[directory.name] = "; ".join(errors)
    selection = Path(os.environ.get("UV_PROJECT_ENVIRONMENT", "")) / "gongga-ptc-unavailable.json"
    if selection.is_file():
        try:
            unavailable.update(json.loads(selection.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            unavailable["ptc-environment"] = f"could not read installation failures: {error}"
    return unavailable


def execute(code, namespace, loop):
    """Run one cell on the persistent loop and capture its complete result."""
    cell = len(linecache.cache)
    filename = f"<ptc-cell-{cell}>"
    linecache.cache[filename] = (len(code), None, code.splitlines(True), filename)
    stdout = io.StringIO()
    stderr = io.StringIO()
    result = None
    has_result = False
    error = None
    with redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            tree = ast.parse(code, filename=filename, mode="exec")
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                expression = tree.body[-1]
                tree.body[-1] = ast.Assign(targets=[ast.Name(id=_RESULT, ctx=ast.Store())], value=expression.value)
                has_result = True
            ast.fix_missing_locations(tree)
            module = compile(tree, filename, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT, dont_inherit=True)
            executed = eval(module, namespace)
            if inspect.isawaitable(executed):
                loop.run_until_complete(executed)
            if has_result:
                result = namespace.pop(_RESULT)
                namespace["_"] = result
        except BaseException as caught:
            error = {
                "name": type(caught).__name__,
                "value": str(caught),
                "traceback": "".join(traceback.format_exception(type(caught), caught, caught.__traceback__)),
            }
    return {
        "stdout": stdout.getvalue(),
        "stderr": stderr.getvalue(),
        "result": safe_repr(result) if has_result else None,
        "error": error,
    }


def main():
    unavailable = skill_imports()
    namespace = {"__name__": "__main__", "__builtins__": __builtins__}
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    protocol = sys.stdout
    print("PTC_READY", file=protocol, flush=True)
    while True:
        request_line = sys.stdin.readline()
        if not request_line:
            return 0
        marker = sys.stdin.readline()
        if not marker:
            return 0
        marker = marker.rstrip("\r\n")
        try:
            request = json.loads(request_line)
            code = request["code"]
            if not isinstance(code, str):
                raise TypeError("code must be a string")
        except BaseException as error:
            answer = {
                "stdout": "",
                "stderr": "",
                "result": None,
                "error": {"name": type(error).__name__, "value": str(error), "traceback": "".join(traceback.format_exception(type(error), error, error.__traceback__))},
            }
        else:
            answer = execute(code, namespace, loop)
        answer["unavailable"] = unavailable
        print(json.dumps(answer, ensure_ascii=False), file=protocol, flush=True)
        print(f"{marker}{1 if answer['error'] else 0}", file=protocol, flush=True)


if __name__ == "__main__":
    sys.exit(main())
