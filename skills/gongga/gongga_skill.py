"""Run a skill's entry: the function its package publishes.

A skill may be a Python package -- a directory with `__init__.py` -- instead of a
script with a declared entry. Its public API is its *functions*: whatever the
module defines in global scope under a name that does not start with `_`. `__all__`
is not consulted -- `SKILL.md` is what says what the functions are for, and a name
this file hid would be a second answer to that.

    import gongga_skill
    gongga_skill.run("/path/to/skill", "fetch", {"url": "https://example.com"})

The process form is that call, and its request travels as one JSON object on stdin
-- no argv at all, so nothing a caller wrote is ever read back as words:

    {"skill": "<skill directory>", "function": "fetch", "args": {"url": "..."}}

`args` becomes the function's keyword arguments, as the values arrived: an object
stays an object, a list a list, `true` a `bool`, `null` `None`. Nothing is split
into words and no annotation converts anything, so a parameter annotated `dict` is
handed the dict itself.

The second request asks what the package publishes instead of calling it:

    {"skill": "<skill directory>", "manifest": true}
    -> {"functions": {"fetch": [{"name": "url", "required": true, "type": "string"}], ...}}

That answer is how a harness publishes these functions as commands of its own: the
names, which of them a call must carry and the type each one is are read off
`inspect.signature` and its annotations, so a command and the function behind it
cannot disagree about their arguments. A type is JSON Schema's spelling (`string`,
`integer`, `number`, `boolean`, `array`, `object`); an annotation this file cannot
read publishes `null`, which says only that the value is whatever the caller wrote.
The `async` member names every function that is a coroutine function, because a caller
that must not block on one has to know which they are without importing the package.

Two mistakes are refused here, and each answer names what the function does take: a
`function` the package does not publish, and an `args` key that is no parameter of
it. A required argument left out is Python's own `TypeError`, raised by binding the
call before making it. A stdin that is not that object is refused as well. Each is
one line rather than a traceback: they are the caller's mistake, not this file's.

What the function answers is what a caller gets:

    None            ran, nothing to print
    a string        ran, and this is what to print
    an int          the exit code
    anything else   printed as JSON, so a skill may answer a structure

A coroutine function is driven to completion before that: its awaited answer is the
answer, never the coroutine object.

This file is the contract, not a copy of one. A Python caller imports it for the
in-process form; the harness reads the same bytes at `<home>/ship/skills/gongga/gongga_skill.py`
and runs that with one JSON request on stdin. Neither looks for skills: a caller
that has a *name* resolves it first, because "which file does this name open" is
one answer and it is not Python's.
"""

import asyncio
import collections.abc
import enum
import keyword
import numbers
import importlib.util
import inspect
import json
import os
import shutil
import sys
import types
import traceback
import typing

#: The file that makes a skill directory a package.
PACKAGE = "__init__.py"

#: The member that carries each function's own sentence: its docstring's first paragraph.
DESCRIPTIONS = "descriptions"

#: The member that carries what a function answers with, when its return annotation names it.
RETURNS = "returns"

#: The named types the return shapes mention, each emitted once as a `$defs` entry.
RETURN_DEFS = "return_defs"

#: The keyword carrying SPEC's own spelling of a type, beside JSON Schema's `type`.
SPEC_TYPE = "x-type"

#: The keys a request carries, and no others: a misspelling of `args` would otherwise
#: arrive as "no arguments", which reads as a function that takes none.
REQUEST = ("skill", "function", "args", "manifest")

#: Where the harness keeps this file and `gongga.py`, when it says so. The skill
#: being run is a package like any other, so its own `import gongga` has to resolve:
#: the caller that starts a package sets this, and the two lines make the pair
#: importable from the package as well as from this driver.
_skill_lib = os.environ.get("GONGGA_SKILL_LIB")
if _skill_lib and _skill_lib not in sys.path:
    sys.path.insert(0, _skill_lib)


class Refused(TypeError):
    """The request does not fit the skill: a function or a parameter it does not have.

    # Invariant

    It is a `TypeError`, so a Python caller's `except TypeError` still catches it, and
    it has a name of its own so this process can print it as one line: what it says is
    Python's own sentence when Python is what found the mistake.
    """


def package(directory):
    """The module a skill directory is, or None when it is not a package."""
    init = os.path.join(directory, PACKAGE)
    if not os.path.isfile(init):
        return None
    name = os.path.basename(os.path.normpath(directory)) or "skill"
    spec = importlib.util.spec_from_file_location(
        name, init, submodule_search_locations=[directory]
    )
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def functions(module):
    """The public API of a package: name to callable, in declaration order.

    Everything global that is callable and not `_`-prefixed -- which means an
    imported function is published too. A package that wants a helper out of its
    API imports the module (`import json`, then `json.dumps`) or names the helper
    with a leading `_`; `__all__` is not a third spelling this file reads.
    """
    return {
        name: value
        for name, value in vars(module).items()
        if not name.startswith("_")
        and (inspect.isfunction(value) or inspect.isbuiltin(value))
        and not inspect.ismodule(value)
        and not inspect.isclass(value)
    }


# The JSON Schema type each Python type names. `by_class` reads a type by what it is, so
# this table is the vocabulary rather than the whole map.
SCHEMA_TYPES = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    tuple: "array",
    set: "array",
    frozenset: "array",
    dict: "object",
    bytes: "string",
}

# The same, by the name Python wrote, for an annotation that stayed text.
BY_NAME = {kind.__name__: schema for kind, schema in SCHEMA_TYPES.items()}


def hints_of(entry):
    """The annotations `entry` states, resolved: a file may spell them as strings."""
    try:
        return typing.get_type_hints(entry, include_extras=True)
    except Exception:
        return {}


def by_class(annotation):
    """The JSON Schema type one class names, read from what it subclasses.

    # Invariant

    A type is an ordinary object, so this reads every one of them: a subclass of `str`,
    `bytes` or a path is a string, of `int` an integer (bool first, since it is one), of a
    mapping an object, of a sequence or a set an array. Anything else is an object, which
    is what an instance of it becomes once it crosses into JSON.
    """
    if not isinstance(annotation, type):
        return None
    if issubclass(annotation, bool):
        return "boolean"
    if issubclass(annotation, (str, bytes, os.PathLike)):
        return "string"
    if issubclass(annotation, enum.Enum):
        members = [member.value for member in annotation]
        return by_class(type(members[0])) if members else "string"
    if issubclass(annotation, int):
        return "integer"
    if issubclass(annotation, (float, numbers.Number)):
        return "number"
    if issubclass(annotation, collections.abc.Mapping):
        return "object"
    if issubclass(annotation, (collections.abc.Sequence, collections.abc.Set)):
        return "array"
    return "object"


def type_of(annotation):
    """The JSON Schema type an annotation names, or None when it constrains nothing.

    # Invariant

    Read for every annotation there is -- a type, a generic, a union, a literal, an alias,
    or the name Python wrote when it could not resolve one -- so nothing falls through.
    `None` is only what constrains nothing: `Any`, and a parameter with no annotation,
    which is a function saying nothing about it. `Optional[X]` is `X`'s type, because
    either way the value may be null, and a union of two or more is each of their types
    joined with ` | ` -- the spelling SPEC's own `dict | list[dict]` uses.
    """
    if annotation is inspect.Parameter.empty:
        return None
    if annotation is None or annotation is type(None):
        return "null"
    if annotation is typing.Any:
        return None
    origin = typing.get_origin(annotation)
    if origin is not None:
        arguments = typing.get_args(annotation)
        if origin is typing.Union or origin is types.UnionType:
            named = [one for one in arguments if one is not type(None)]
            if len(named) == 1:
                return type_of(named[0])
            typed = [type_of(one) for one in named]
            return None if None in typed else " | ".join(dict.fromkeys(typed))
        if origin is typing.Annotated:
            return type_of(arguments[0]) if arguments else None
        if origin is typing.Literal:
            return type_of(type(arguments[0])) if arguments else None
        return by_class(origin)
    if isinstance(annotation, str):
        return BY_NAME.get(annotation.strip(), "object")
    return by_class(annotation)


def items_of(annotation):
    """The type an array's elements are, when the annotation names one.

    # Invariant

    `Optional[X]` is `X`'s element type, because a value that may be null is still
    that list, and an `Annotated` is its type's, because the metadata names no shape.
    The element type is read off the list itself, never off the union's first member.
    """
    if annotation is inspect.Parameter.empty or annotation is None:
        return None
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        arguments = typing.get_args(annotation)
        return items_of(arguments[0]) if arguments else None
    if origin is typing.Union or origin is types.UnionType:
        named = [one for one in typing.get_args(annotation) if one is not type(None)]
        return items_of(named[0]) if len(named) == 1 else None
    if type_of(annotation) != "array":
        return None
    arguments = typing.get_args(annotation)
    return type_of(arguments[0]) if arguments else None


#: The SPEC name each primitive type is spelled with, where it differs from its `__name__`.
SPEC_NAMES = {float: "number", list: "list", dict: "dict", tuple: "tuple", set: "set"}


def literal_values(annotation):
    """The closed set a literal type names, or None when the annotation is no literal.

    # Invariant

    One reader for both spellings Python has: `typing.Literal["a", "b"]` and an
    `enum.Enum` class. `Optional[X]` is `X`'s set, because a value that may be null
    still takes only those; a `list[X]` is its elements' set, since a list is
    written element by element. A union of two literals is none, and states no set.
    """
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        arguments = typing.get_args(annotation)
        return literal_values(arguments[0]) if arguments else None
    if origin is typing.Union or origin is types.UnionType:
        named = [one for one in typing.get_args(annotation) if one is not type(None)]
        return literal_values(named[0]) if len(named) == 1 else None
    if origin is typing.Literal:
        return [str(value) for value in typing.get_args(annotation)] or None
    if origin in (list, collections.abc.Sequence):
        arguments = typing.get_args(annotation)
        return literal_values(arguments[0]) if arguments else None
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return [str(member.value) for member in annotation] or None
    return None


def spec_type(annotation):
    """SPEC's spelling of the type an annotation names, or None when it names none.

    # Invariant

    One table, and it is the annotation's own: a class this file does not know is its
    own `__name__`, unless the class states a `SPEC` name (`gongga_types.Path` is
    `path`). A literal type is its values, as SPEC writes a literal union
    (`"cut" | "mask"`), and a union of more than one type is SPEC's `any`.
    """
    if annotation is inspect.Parameter.empty or annotation is typing.Any:
        return None
    if annotation is None or annotation is type(None):
        return None
    origin = typing.get_origin(annotation)
    arguments = typing.get_args(annotation)
    if origin is typing.Annotated:
        return spec_type(arguments[0]) if arguments else None
    if origin is typing.Union or origin is types.UnionType:
        named = [one for one in arguments if one is not type(None)]
        return spec_type(named[0]) if len(named) == 1 else "any"
    if origin in (list, collections.abc.Sequence):
        item = spec_type(arguments[0]) if arguments else None
        return f"list[{item}]" if item else None
    values = literal_values(annotation)
    if values is not None:
        return " | ".join(f'"{value}"' for value in values)
    if origin in (dict, collections.abc.Mapping):
        return "dict"
    if isinstance(annotation, str):
        return annotation.strip() or None
    if isinstance(annotation, type):
        if typing.is_typeddict(annotation):
            return annotation.__name__
        return SPEC_NAMES.get(annotation) or getattr(
            annotation, "SPEC", annotation.__name__
        )
    return None


def hint_of(annotation):
    """The value placeholder an annotation names, when it states one.

    # Invariant

    It is the `Annotated` metadata that is a word: `Annotated[str, "provider/model"]`
    states the placeholder a form shows, and the type it annotates is the argument's own.
    """
    origin = typing.get_origin(annotation)
    arguments = typing.get_args(annotation)
    if origin is typing.Annotated:
        for metadata in arguments[1:]:
            if isinstance(metadata, str) and metadata.strip():
                return metadata
        return hint_of(arguments[0]) if arguments else None
    if origin is typing.Union or origin is types.UnionType:
        named = [one for one in arguments if one is not type(None)]
        return hint_of(named[0]) if len(named) == 1 else None
    return None


#: The module-level name a package declares the fields it adds to `SessionConfig` under:
#: one field name to the type that types it.
SESSION_CONFIG = "SESSION_CONFIG"

#: The module-level name a package declares its standing watches under: a name to a
#: template naming the event, the function, and the config field that enables it.
SUBSCRIPTIONS = "SUBSCRIPTIONS"

#: The module-level name a package declares per-function harness-control requirements
#: under: `HARNESS_CONTROL = {"read": False}`. Omitted functions require control.
HARNESS_CONTROL = "HARNESS_CONTROL"

#: The module-level name a package declares one provider-result JSON Pointer under:
#: a public function name to the string field that should be appended below its JSON.
RESULT_UNESCAPE = "RESULT_UNESCAPE"


def named(schema, annotation):
    """One schema with SPEC's spelling of its annotation beside JSON Schema's own."""
    spec = spec_type(annotation)
    if spec:
        schema[SPEC_TYPE] = spec
    return schema


def value_schema(annotation, defs, declared):
    """The JSON Schema one annotation names, named object types left as `$ref`.

    # Invariant

    A named object type is emitted once, into `defs` under its own name, and every
    mention of it is `{"$ref": "#/$defs/<name>"}`: two shapes of one type would be two
    answers, and a type that names itself -- `SessionConfig` carries a skill's field,
    the field carries a `SessionConfig` -- would otherwise not terminate. The name is
    registered before its own fields are read, so that self-reference is the `$ref`.
    """
    if annotation is inspect.Parameter.empty or annotation is typing.Any:
        return {}
    if annotation is None or annotation is type(None):
        return {"type": "null"}
    origin = typing.get_origin(annotation)
    arguments = typing.get_args(annotation)
    if origin is typing.Annotated:
        return value_schema(arguments[0], defs, declared) if arguments else {}
    if origin is typing.Union or origin is types.UnionType:
        return {"anyOf": [value_schema(one, defs, declared) for one in arguments]}
    if origin is typing.Literal:
        return {"enum": list(arguments)}
    if origin in (dict, collections.abc.Mapping):
        if len(arguments) != 2:
            return {"type": "object"}
        return named(
            {
                "type": "object",
                "additionalProperties": value_schema(arguments[1], defs, declared),
            },
            annotation,
        )
    if origin in (
        list,
        tuple,
        set,
        frozenset,
        collections.abc.Sequence,
        collections.abc.Set,
    ):
        return named(
            {
                "type": "array",
                "items": value_schema(arguments[0], defs, declared) if arguments else {},
            },
            annotation,
        )
    if isinstance(annotation, type):
        if typing.is_typeddict(annotation):
            return object_schema(annotation, defs, declared)
        if issubclass(annotation, enum.Enum):
            return {"enum": [member.value for member in annotation]}
    spelled = type_of(annotation)
    if not spelled:
        return {}
    schema = {"type": spelled}
    spec = spec_type(annotation)
    if spec:
        schema[SPEC_TYPE] = spec
    return schema


def object_schema(annotation, defs, declared):
    """One named object type, as the `$ref` that names it and its own definition."""
    name = annotation.__name__
    reference = {"$ref": f"#/$defs/{name}"}
    if name in defs:
        return reference
    defs[name] = {}
    fields = hints_of(annotation)
    # `SessionConfig` is the session's own settings, so the fields this package
    # declares for it are part of that config: which is what lets a declared type name
    # `SessionConfig` and still be one finite document.
    if name == "SessionConfig" and declared:
        fields = {**fields, **declared}
    properties = {key: value_schema(hint, defs, declared) for key, hint in fields.items()}
    schema = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    required = sorted(getattr(annotation, "__required_keys__", ()))
    if required:
        schema["required"] = required
    defs[name] = schema
    return reference


def session_config_schema(module):
    """The fields a package declares for `SessionConfig`, and the definitions they name.

    # Invariant

    The declaration is the package's own global `SESSION_CONFIG`: a field name to the
    type that types it. Nothing here states a field name of its own, so a skill that
    declares none adds none -- no skill's field is spelled by the server.
    """
    declared = getattr(module, SESSION_CONFIG, None)
    if not declared:
        return None, {}
    if not isinstance(declared, dict):
        raise Refused(
            f"{SESSION_CONFIG} is a mapping of field name to type, not "
            f"{type(declared).__name__}"
        )
    defs = {}
    properties = {}
    for field, annotation in declared.items():
        if not isinstance(field, str) or not field.strip():
            raise Refused(f"{SESSION_CONFIG} names one field per key, not {field!r}")
        properties[field] = value_schema(annotation, defs, declared)
    return {"properties": properties, "additionalProperties": False}, defs


def subscriptions_schema(module):
    """The standing watches a package declares, as a name to its template.

    # Invariant

    The declaration is the package's own global `SUBSCRIPTIONS`: a name to a template
    that names `event`, `function` and `enabled_by`, with optional `args` and `when`.
    Nothing here states a watch of its own, so a skill that declares none adds none --
    the server arms what the skill wrote and spells no skill's behavior itself. A
    template missing one of the three named fields is refused, not armed half-formed.
    """
    declared = getattr(module, SUBSCRIPTIONS, None)
    if not declared:
        return None
    if not isinstance(declared, dict):
        raise Refused(
            f"{SUBSCRIPTIONS} is a mapping of name to template, not "
            f"{type(declared).__name__}"
        )
    watches = {}
    for name, template in declared.items():
        if not isinstance(name, str) or not name.strip():
            raise Refused(f"{SUBSCRIPTIONS} names one watch per key, not {name!r}")
        if not isinstance(template, dict):
            raise Refused(f"subscription {name!r} is a template object")
        for field in ("event", "function", "enabled_by"):
            value = template.get(field)
            if not isinstance(value, str) or not value.strip():
                raise Refused(f"subscription {name!r} needs a string {field}")
        watches[name] = template
    return watches


def result_unescape_schema(module):
    """The result paths a package declares, keyed by its public function name.

    # Invariant

    The declaration is the package's own global `RESULT_UNESCAPE`: one absolute JSON
    Pointer per public function. A path for a function the package does not publish is
    refused, so a typo cannot leave a generated schema silently incomplete.
    """
    declared = getattr(module, RESULT_UNESCAPE, None)
    if not declared:
        return {}
    if not isinstance(declared, dict):
        raise Refused(
            f"{RESULT_UNESCAPE} is a mapping of function name to JSON Pointer, not "
            f"{type(declared).__name__}"
        )
    public = functions(module)
    paths = {}
    for name, path in declared.items():
        if not isinstance(name, str) or not name.strip():
            raise Refused(f"{RESULT_UNESCAPE} names one path per function, not {name!r}")
        if name not in public:
            raise Refused(f"{RESULT_UNESCAPE} names no public function {name!r}")
        if not isinstance(path, str) or not path.startswith("/"):
            raise Refused(
                f"{RESULT_UNESCAPE}[{name!r}] is an absolute JSON Pointer, not {path!r}"
            )
        paths[name] = path
    return paths


def public_name(parameter):
    """The spelled name a caller uses: a trailing `_` frees a Python keyword."""
    name = parameter.name
    if name.endswith("_") and keyword.iskeyword(name[:-1]):
        return name[:-1]
    return name


def argument_docs(entry):
    """What the docstring's `Args:` block says about each argument, by name.

    # Invariant

    One reader of the block: an argument the block does not name has no description
    rather than an empty one, and the block ends where the docstring's prose starts
    again.
    """
    body = inspect.getdoc(entry) or ""
    docs, current, inside = {}, None, False
    for line in body.splitlines():
        stripped = line.strip()
        if not inside:
            inside = stripped in {"Args:", "Arguments:", "Parameters:"}
            continue
        if not stripped:
            current = None
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            break
        if indent <= 4 and ":" in stripped:
            name, _, text = stripped.partition(":")
            current = name.strip()
            docs[current] = text.strip()
        elif current is not None:
            docs[current] = f"{docs[current]} {stripped}".strip()
    return docs


def parameters(entry):
    """What one function takes: the arguments a caller may spell, and which it must.

    The kinds `bound` accepts by name, which is why a positional-only parameter is not
    here: a call this file makes cannot name one, so publishing it as an argument would
    offer a name nothing can pass. A parameter with no default is required, and that is
    the whole rule -- Python's, read rather than restated.
    """
    rows = []
    hints = hints_of(entry)
    docs = argument_docs(entry)
    for parameter in inspect.signature(entry).parameters.values():
        if parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        annotation = hints.get(parameter.name, parameter.annotation)
        spelled = public_name(parameter)
        row = {
            "name": spelled,
            "required": parameter.default is inspect.Parameter.empty,
            "type": type_of(annotation),
        }
        spec = spec_type(annotation)
        if spec:
            row["spec"] = spec
        values = literal_values(annotation)
        if values:
            row["enum"] = values
        hint = hint_of(annotation)
        if hint:
            row["hint"] = hint
        elements = items_of(annotation)
        if elements:
            row["items"] = elements
        # The docstring names the argument a caller spells, not the freed keyword.
        if docs.get(spelled):
            row["description"] = docs[spelled]
        rows.append(row)
    return rows


def describe(entry):
    """The docstring's first paragraph, whitespace folded: what the function does.

    # Invariant

    One reading for every reader: the paragraph before the first blank line, the same
    boundary `argument_docs` reads the `Args:` block after. A function with no docstring
    has none, and the member is left out rather than written empty.
    """
    body = inspect.getdoc(entry) or ""
    return " ".join(body.split("\n\n", 1)[0].split())


def returns(entry, defs):
    """What one function answers with, when its return annotation names a shape.

    # Invariant

    The shape is the annotation's own, spelled by [`value_schema`]: a nested named
    object type is a `$ref` and its definition lands in `defs`, once per name, so a
    type that names itself terminates. A function whose return annotation is a
    `TypedDict` and nothing else publishes a shape; one that annotates nothing does not.
    """
    annotation = hints_of(entry).get("return", inspect.signature(entry).return_annotation)
    if not typing.is_typeddict(annotation):
        return None
    return value_schema(annotation, defs, {})


def manifest(directory):
    """Every function the package publishes, and what each one takes.

    The answer a harness reads to publish these functions as commands: what a call may
    carry is Python's signature, so there is no second list of arguments to drift. The
    `async` member names the coroutine functions, so a caller that cannot wait for one
    knows which they are without importing the package. `descriptions` carries each
    function's docstring first paragraph, so the sentence a tool and a catalog show is
    the docstring's own and not a copy somebody maintains beside it.
    """
    module = package(directory)
    if module is None:
        raise Refused(f"{directory} is not a Python package: no {PACKAGE}")
    published = functions(module)
    declared = getattr(module, HARNESS_CONTROL, {})
    if declared is None:
        declared = {}
    if not isinstance(declared, dict):
        raise Refused(
            f"{HARNESS_CONTROL} is a mapping of function name to bool, not "
            f"{type(declared).__name__}"
        )
    for name, required in declared.items():
        if name not in published:
            raise Refused(f"{HARNESS_CONTROL} names unknown function {name!r}")
        if not isinstance(required, bool):
            raise Refused(f"{HARNESS_CONTROL}.{name} must be bool, not {type(required).__name__}")
    descriptions = {}
    answers = {}
    answer_defs = {}
    for name, entry in published.items():
        said = describe(entry)
        if said:
            descriptions[name] = said
        shape = returns(entry, answer_defs)
        if shape is not None:
            answers[name] = shape
    return {
        "functions": {
            name: parameters(entry) for name, entry in published.items()
        },
        "descriptions": descriptions,
        "returns": answers,
        RETURN_DEFS: answer_defs,
        "async": {
            name: True
            for name, entry in published.items()
            if inspect.iscoroutinefunction(entry)
        },
        "harness_control": {
            name: declared.get(name, True) for name in published
        },
    }


def target(directory, function):
    """The function `function` names in the package at `directory`.

    # Invariant

    A caller that named nothing is asking which names exist, so that answer is the list
    of what is published rather than an empty call.
    """
    module = package(directory)
    if module is None:
        raise Refused(f"{directory} is not a Python package: no {PACKAGE}")
    public = functions(module)
    skill = os.path.basename(os.path.normpath(directory))
    if not function:
        raise Refused(f"{skill} publishes: " + (", ".join(public) or "no functions"))
    entry = public.get(function)
    if entry is None:
        raise Refused(
            f"{skill} has no function {function!r}; it publishes: "
            + (", ".join(public) or "nothing")
        )
    return entry


def bound(entry, args):
    """The call `args` makes of `entry`, or the reason it is not one."""
    signature = inspect.signature(entry)
    parameters = list(signature.parameters.values())
    by_name = {
        public_name(parameter): parameter.name
        for parameter in parameters
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    named = set(by_name)
    # A `**named` parameter takes any name, so nothing is unknown to such a function.
    if not any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters):
        unknown = sorted(name for name in args if name not in named)
        if unknown:
            raise Refused(
                f"{entry.__name__}{signature} has no "
                + ", ".join(repr(name) for name in unknown)
                + "; it takes "
                + (", ".join(sorted(named)) or "nothing")
            )
    bound_args = {by_name.get(name, name): value for name, value in args.items()}
    try:
        return signature.bind(**bound_args)
    except TypeError as mistake:
        # A missing, doubled or positional-only argument: Python's sentence names the
        # parameter, and a second wording here would be a second answer to the same
        # mistake.
        raise Refused(str(mistake)) from None


def run(directory, function, args):
    """Run `function` of the skill at `directory` with `args`, and answer.

    A coroutine function is driven to completion here, so the answer is what it
    answered rather than the coroutine object: every door that can wait for the call
    gets the same answer a sync function would.
    """
    entry = target(directory, function)
    call = bound(entry, args)
    if inspect.iscoroutinefunction(entry):
        return asyncio.run(entry(*call.args, **call.kwargs))
    return entry(*call.args, **call.kwargs)


def render(answer):
    """What a caller sees of an answer: text, an exit code, or a structure.

    # Invariant

    A structure crosses into JSON whole or not at all. An answer holding a Python
    object -- a stateful handle like a Browser or a Tab -- is refused by name with
    the door that takes it: a command call carries JSON, and the object is used in
    PTC (`run_code`), where a function's answer stays the object itself.
    """
    if answer is None:
        return "", None
    if isinstance(answer, str):
        return answer, None
    if isinstance(answer, int) and not isinstance(answer, bool):
        return "", answer
    try:
        return json.dumps(answer, ensure_ascii=False, sort_keys=True), None
    except TypeError as object_not_data:
        raise ValueError(
            f"the answer is a Python object, not JSON ({object_not_data}); a command call "
            "carries JSON -- use this function in PTC (`run_code`) instead"
        ) from None


def parse(line):
    """The request one line of stdin holds, checked: what to run, and with what.

    # Invariant

    This is the whole of the wire: four keys and their values, so a caller never
    spells a call as a command line and this file never reads one. `manifest` is the
    one that asks about a package instead of calling it, and it is alone with `skill`:
    a request that named both would leave which of the two answers undecided.
    """
    if not line.strip():
        raise ValueError(
            "nothing on stdin: one JSON object, "
            '{"skill": "<directory>", "function": "<name>", "args": {}}'
        )
    try:
        request = json.loads(line)
    except ValueError as bad:
        raise ValueError(f"stdin is not one JSON object: {bad}") from None
    if not isinstance(request, dict):
        raise ValueError(
            "the request is one JSON object: "
            '{"skill": "<directory>", "function": "<name>", "args": {}}'
        )
    unknown = sorted(set(request) - set(REQUEST))
    if unknown:
        raise ValueError(
            "the request has no "
            + ", ".join(repr(name) for name in unknown)
            + "; it is "
            + ", ".join(REQUEST)
        )
    directory = request.get("skill")
    if not isinstance(directory, str) or not directory:
        raise ValueError('"skill" is the directory of the skill to run')
    function = request.get("function")
    if function is not None and not isinstance(function, str):
        raise ValueError('"function" is the name of the function to run')
    args = request.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError('"args" is one object of named arguments: {"<parameter>": <value>}')
    manifest = request.get("manifest", False)
    if not isinstance(manifest, bool):
        raise ValueError('"manifest" is true or absent: it asks what a package publishes')
    if manifest and (function is not None or request.get("args") is not None):
        raise ValueError(
            'a manifest request names only a skill: {"skill": "<directory>", "manifest": true}'
        )
    return directory, function, args, manifest


def python_command(*words):
    """Argv for a Python child in the shared harness uv project."""
    uv = os.environ.get("UV") or shutil.which("uv") or "uv"
    project = os.path.dirname(os.path.abspath(__file__))
    return [uv, "run", "--project", project, "python", *(str(word) for word in words)]


def main(argv, stream=None):
    """`uv run --no-project python gongga_skill.py`, one JSON request on stdin: `run` as a process."""
    if argv:
        print(
            "gongga_skill: reads one JSON request on stdin and takes no arguments",
            file=sys.stderr,
        )
        return 2
    try:
        directory, function, args, asked = parse((stream or sys.stdin).readline())
    except ValueError as refused:
        print(f"gongga_skill: {refused}", file=sys.stderr)
        return 2
    try:
        answer = manifest(directory) if asked else run(directory, function, args)
        text, code = render(answer)
    except (Refused, ValueError) as refused:
        # What the caller wrote does not fit the API: said in one line, not as a
        # traceback, which reads as a bug in this file. A skill that refuses in its
        # own words raises `ValueError` (or `Refused`); anything else means it broke.
        print(f"gongga_skill: {refused}", file=sys.stderr)
        return 2
    except Exception:
        # The skill itself failed. Its traceback is the answer, and it is not this
        # file's refusal.
        traceback.print_exc()
        return 1
    if text:
        sys.stdout.write(text)
        sys.stdout.flush()
    return 0 if code is None else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
