"""Check `SessionConfig` extension values against Python's own type annotations.

The server never re-implements a Python type system over JSON Schema: a package
declares `SESSION_CONFIG = {field: SomeType}`, and this module checks a stated
value against `SomeType` itself (`TypedDict`, `Union`, `Literal`, `list`, `dict`,
`Enum` and primitives). A refusal raises `ValueError`, which `gongga_skill.main`
reports as one line and exit 2.
"""

import collections.abc
import enum
import inspect
import types
import typing

SESSION_CONFIG = "SESSION_CONFIG"


def session_config_declarations(module):
    """The fields a package adds to `SessionConfig`, as field name to type name.

    # Invariant

    The declaration is the package's own global `SESSION_CONFIG`. The generated
    `schema.json` lists only the field names and their type's display name so a
    reader knows which fields exist and who owns them; a value is checked against
    the Python annotation itself by `check_session_config`.
    """
    declared = getattr(module, SESSION_CONFIG, None)
    if not declared:
        return None
    if not isinstance(declared, dict):
        raise ValueError(
            f"{SESSION_CONFIG} is a mapping of field name to type, not "
            f"{type(declared).__name__}"
        )
    names = {}
    for field, annotation in declared.items():
        if not isinstance(field, str) or not field.strip():
            raise ValueError(f"{SESSION_CONFIG} names one field per key, not {field!r}")
        names[field] = getattr(annotation, "__name__", None) or str(annotation)
    return names


def check_session_config(directory, stated, package):
    """Check stated values for `directory`'s `SESSION_CONFIG` fields.

    # Invariant

    `package` is the loader the caller already uses for packages, so the module
    and its imports are loaded one way. Every key in `stated` must be declared in
    the module's `SESSION_CONFIG`, and its value must fit that Python annotation.
    A `SessionConfig` TypedDict also admits the package's declared fields, so a
    nested session config may state `subagent_config` for a child of its own.
    """
    if not isinstance(stated, dict):
        raise ValueError("session_config is an object of field name to value")
    module = package(directory)
    declared = getattr(module, SESSION_CONFIG, None) if module is not None else None
    if not isinstance(declared, dict):
        raise ValueError(f"{directory} declares no {SESSION_CONFIG}")
    for field, value in stated.items():
        if field not in declared:
            raise ValueError(
                f"{field} is not a field this package's SESSION_CONFIG declares"
            )
        _check_type(value, declared[field], field, declared)
    return True


def _literal_matches(value, literal):
    return isinstance(value, bool) == isinstance(literal, bool) and value == literal


def _check_type(value, annotation, at, declared):
    if annotation is inspect.Parameter.empty or annotation is typing.Any:
        return
    origin = typing.get_origin(annotation)
    arguments = typing.get_args(annotation)
    if origin is typing.Annotated or origin in (typing.Required, typing.NotRequired):
        _check_type(value, arguments[0], at, declared)
        return
    if annotation is None or annotation is type(None):
        if value is not None:
            raise ValueError(f"{at} must be null, got {value!r}")
        return
    if origin is typing.Union or origin is types.UnionType:
        for branch in arguments:
            try:
                _check_type(value, branch, at, declared)
                return
            except ValueError:
                continue
        raise ValueError(f"{at} fits none of {annotation}, got {value!r}")
    if origin is typing.Literal:
        if not any(_literal_matches(value, one) for one in arguments):
            raise ValueError(f"{at} must be one of {list(arguments)}, got {value!r}")
        return
    if isinstance(annotation, type) and typing.is_typeddict(annotation):
        if not isinstance(value, dict):
            raise ValueError(f"{at} must be an object, got {type(value).__name__}")
        hints = typing.get_type_hints(annotation, include_extras=True)
        if annotation.__name__ == "SessionConfig":
            hints = {**hints, **declared}
        required = getattr(annotation, "__required_keys__", ())
        unknown = sorted(key for key in value if key not in hints)
        if unknown:
            raise ValueError(
                f"{at} has unknown field(s): {', '.join(unknown)}; "
                f"expected one of {', '.join(sorted(hints))}"
            )
        missing = sorted(key for key in required if key not in value)
        if missing:
            raise ValueError(f"{at} is missing required field(s): {', '.join(missing)}")
        for key, item in value.items():
            _check_type(item, hints[key], f"{at}.{key}", declared)
        return
    if origin in (dict, collections.abc.Mapping) or annotation is dict:
        if not isinstance(value, dict):
            raise ValueError(f"{at} must be an object, got {type(value).__name__}")
        if len(arguments) == 2:
            key_type, item_type = arguments
            for key, item in value.items():
                _check_type(key, key_type, f"{at}.<key>", declared)
                _check_type(item, item_type, f"{at}.{key}", declared)
        return
    if origin in (
        list,
        tuple,
        set,
        frozenset,
        collections.abc.Sequence,
        collections.abc.Set,
    ) or annotation in (list, tuple, set, frozenset):
        if not isinstance(value, list):
            raise ValueError(f"{at} must be a list, got {type(value).__name__}")
        if origin is tuple and len(arguments) > 1 and arguments[-1] is not Ellipsis:
            if len(value) != len(arguments):
                raise ValueError(f"{at} must have {len(arguments)} items, got {len(value)}")
            for index, item in enumerate(value):
                _check_type(item, arguments[index], f"{at}[{index}]", declared)
        elif arguments:
            for index, item in enumerate(value):
                _check_type(item, arguments[0], f"{at}[{index}]", declared)
        return
    if annotation is bool:
        if not isinstance(value, bool):
            raise ValueError(f"{at} must be a bool, got {value!r}")
        return
    if annotation is int:
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"{at} must be an int, got {value!r}")
        return
    if annotation is float:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"{at} must be a number, got {value!r}")
        return
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        choices = [member.value for member in annotation]
        if not any(_literal_matches(value, choice) for choice in choices):
            raise ValueError(f"{at} must be one of {choices}, got {value!r}")
        return
    if isinstance(annotation, type) and not isinstance(value, annotation):
        raise ValueError(f"{at} must be a {annotation.__name__}, got {type(value).__name__}")
