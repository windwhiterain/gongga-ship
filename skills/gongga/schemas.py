"""Write what each package skill's functions take, as one JSON Schema document.

The artifact is generated here, by the publisher, and every reader trusts it: the
harness completes a skill call's arguments from it and hands its bytes to a model
beside the skill's own prose, and a reader outside this harness reads the same file.
Asking a package again at request time would be a second opinion about one API, so
`inspect.signature` is read here and nowhere else. The same is true of which
functions are `async def`: the document marks them, so a reader that must not block
on one never has to import the package to find out.

    uv run --no-project python schemas.py <skills root>            # write or refresh each package's file
    uv run --no-project python schemas.py --check <skills root>    # say which are stale; exit 1 if any

`schema.json` sits beside `__init__.py`, so the file and the package it describes are
one thing the checkout carries, and a signature that moved without its file
regenerated is caught by `--check` before it is published.
"""

import inspect
import json
import os
import sys

# The contract beside this file is the one reading of a signature.
import gongga_skill

#: The document, in the skill's own directory.
SCHEMA = "schema.json"

#: The one member every document has: a function name to its arguments' schema.
FUNCTIONS = "functions"

#: The fields the package declares for `SessionConfig`, and the object definitions
#: those fields name. A package that declares none has neither member.
SESSION_CONFIG = "session_config"
DEFS = "$defs"

#: The standing watches a package declares: a name to a template the server arms when
#: the enabling config field is set. A package that declares none has no such member.
SUBSCRIPTIONS = "subscriptions"

#: The member that marks a function a caller must not block on: `async def`, stated
#: once per function so a schema reader knows without importing the package.
ASYNC = "async"

#: The member that marks a function's harness-control requirement.
HARNESS_CONTROL = "harness_control"

#: The member that names one result field to append below a function's JSON.
UNESCAPE = "unescape"

#: The result path a generated function gets when its package names no narrower field.
DEFAULT_UNESCAPE = "/output"

#: The member that carries the function's own sentence: the docstring's first paragraph,
#: which is the description a caller reads in place of the source.
DESCRIPTION = "description"

#: The keyword beside JSON Schema's `type` that carries SPEC's own spelling of it:
#: `Session`, `path`, `list[Cmd]`, `"all" | "read" | "chat"`.
SPEC_TYPE = "x-type"

#: JSON Schema's closed set: the values a literal type names, which is its type.
ENUM = "enum"

#: The keyword that carries the value placeholder an `Annotated` annotation states.
HINT = "x-hint"


def describe(entry):
    """The docstring's first paragraph, whitespace folded: what the function does.

    # Invariant

    One reading, the same one `gongga_skill.argument_docs` uses for the `Args:` block:
    the paragraph before the first blank line. A function with no docstring has none,
    and the member is left out rather than written empty.
    """
    body = inspect.getdoc(entry) or ""
    return " ".join(body.split("\n\n", 1)[0].split())


def document(directory):
    """What one package's functions take, keyed by function name.

    # Invariant

    The names, which arguments a call must carry, and each one's type are the
    contract's answer, read off the signature: this file restates none of them. A
    parameter whose annotation names no type accepts whatever the caller writes, so
    its schema states no `type` rather than guessing one.
    """
    answer = gongga_skill.manifest(directory)
    module = gongga_skill.package(directory)
    published = gongga_skill.functions(module)
    paths = gongga_skill.result_unescape_schema(module)
    asynchronous = answer.get(ASYNC) or {}
    control = answer.get(HARNESS_CONTROL) or {}
    functions = {}
    for name, arguments in answer[FUNCTIONS].items():
        properties = {}
        required = []
        for argument in arguments:
            typed = argument.get("type")
            # A union is JSON Schema's own list of types: `dict | list[dict]` is
            # `["object", "array"]`, so the document says what the annotation says.
            # A union states no type: constrained decoding compiles none, and a document
            # that named both would be the one place a reader saw a shape no call can send.
            kinds = [kind.strip() for kind in (typed or "").split("|") if kind.strip()]
            property = {"type": kinds[0]} if len(kinds) == 1 else {}
            if argument.get("items"):
                property["items"] = {"type": argument["items"]}
            if argument.get("enum"):
                # A list's values are its elements': JSON Schema puts the set on `items`.
                if kinds[:1] == ["array"]:
                    property.setdefault("items", {})[ENUM] = list(argument["enum"])
                else:
                    property[ENUM] = list(argument["enum"])
            if argument.get("hint"):
                property[HINT] = argument["hint"]
            if argument.get("spec"):
                property[SPEC_TYPE] = argument["spec"]
            if argument.get("description"):
                property["description"] = argument["description"]
            properties[argument["name"]] = property
            if argument["required"]:
                required.append(argument["name"])
        function = {"type": "object", "properties": properties}
        summary = describe(published[name])
        if summary:
            function[DESCRIPTION] = summary
        if required:
            function["required"] = required
        if asynchronous.get(name):
            function[ASYNC] = True
        function[HARNESS_CONTROL] = control.get(name, True)
        function[UNESCAPE] = paths.get(name, DEFAULT_UNESCAPE)
        functions[name] = function
    document = {FUNCTIONS: functions}
    # What the package adds to a session's own config: the server reads this member
    # and spells no skill's field itself.
    section, defs = gongga_skill.session_config_schema(module)
    if section is not None:
        document[SESSION_CONFIG] = section
        document[DEFS] = defs
    # The watches the package declares: the server arms these generically when a session
    # opts in, and spells no skill's behavior itself.
    watches = gongga_skill.subscriptions_schema(module)
    if watches is not None:
        document[SUBSCRIPTIONS] = watches
    return document


def rendered(document):
    """The bytes written to disk: indented, in declaration order, so one API has one file.

    # Invariant

    The order is the package's own -- functions as they are defined, a parameter as its
    signature spells it, a field as its type declares it -- because a reader completes in
    the order the document lists, and a sorted one would offer the fields in an order the
    package never wrote.
    """
    return json.dumps(document, indent=2) + "\n"


def directories(root):
    """Every directory under `root` that holds a `SKILL.md`, in the order a table draws them.

    Depth is the tree's own: a skill may keep a sub-skill in its own directory, and the
    generator reads both.
    """
    for current, names, files in os.walk(root):
        names.sort()
        if current != root and "SKILL.md" in files:
            yield current


def stale(root):
    """The files a package's signature disagrees with, as `path: what moved`."""
    problems = []
    for directory in directories(root):
        path = os.path.join(directory, SCHEMA)
        if not os.path.isfile(os.path.join(directory, gongga_skill.PACKAGE)):
            if os.path.isfile(path):
                problems.append(
                    f"{path}: no __init__.py beside it, so the package it describes is gone"
                )
            continue
        want = rendered(document(directory))
        try:
            with open(path, encoding="utf-8") as kept:
                have = kept.read()
        except OSError:
            have = None
        if have != want:
            problems.append(f"{path}: not what the package's signatures say")
    return problems


def write(root):
    """Regenerates every package's file, and takes away a schema whose package left."""
    for directory in directories(root):
        path = os.path.join(directory, SCHEMA)
        if not os.path.isfile(os.path.join(directory, gongga_skill.PACKAGE)):
            if os.path.isfile(path):
                os.remove(path)
                print(f"schemas: removed {path}, which describes no package")
            continue
        want = rendered(document(directory))
        try:
            with open(path, encoding="utf-8") as kept:
                if kept.read() == want:
                    continue
        except OSError:
            pass
        with open(path, "w", encoding="utf-8", newline="\n") as out:
            out.write(want)
        print(f"schemas: wrote {path}")


def main(argv):
    checking = argv[:1] == ["--check"]
    if checking:
        argv = argv[1:]
    if len(argv) != 1:
        print("schemas: one skills root, and `--check` before it", file=sys.stderr)
        return 2
    root = argv[0]
    if checking:
        problems = stale(root)
        for problem in problems:
            print(f"schemas: {problem}", file=sys.stderr)
        return 1 if problems else 0
    write(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
