"""Declaration views for supported source files.

The extractors never execute or compile source. A symbol's signature and
documentation are source slices, and its line span is zero-based and half-open.
"""

import ast
import io
import os
import tokenize


_RUST_KINDS = {
    "function_item": "function",
    "struct_item": "struct",
    "enum_item": "enum",
    "union_item": "union",
    "trait_item": "trait",
    "impl_item": "impl",
    "mod_item": "module",
    "type_item": "type",
    "const_item": "constant",
    "static_item": "static",
    "macro_definition": "macro",
}


def symbols(path, text):
    """Return `(language, parser, symbols)` for one supported source file."""
    suffix = os.path.splitext(path)[1].lower()
    if suffix == ".rs":
        return "rust", "tree-sitter-rust", _rust_symbols(text)
    if suffix == ".py":
        return "python", "python-ast", _python_symbols(text)
    if suffix == ".toml":
        return "toml", "tomllib", _toml_symbols(text)
    if suffix in {".md", ".markdown"}:
        return "markdown", "lines", _markdown_symbols(text)
    raise ValueError(f"unsupported source extension: {suffix or '(none)'}")


def _markdown_symbols(text):
    """One symbol per heading, with the lines its section spans.

    A fenced code block is never a heading: the lines inside one are the code's.
    """
    lines = text.splitlines()
    headings = []
    fenced = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            fence = stripped[:3]
            fenced = None if fenced == fence else (fenced or fence)
            continue
        if fenced is not None or not stripped.startswith("#"):
            continue
        hashes = len(stripped) - len(stripped.lstrip("#"))
        if hashes <= 6 and (len(stripped) == hashes or stripped[hashes] in " \t"):
            headings.append((index, hashes, stripped))
    found = []
    for position, (index, level, raw) in enumerate(headings):
        end = len(lines)
        for later, later_level, _ in headings[position + 1:]:
            if later_level <= level:
                end = later
                break
        found.append({
            "name": raw.lstrip("#").strip().rstrip("#").strip(),
            "kind": "heading",
            "signature": raw,
            "docstring": "",
            "line_span": [index, end],
            "level": level,
        })
    return found


def _toml_symbols(text):
    """One symbol per table, with the keys it declares, and no value.

    A value is a page of its own: the line span is what a caller reads to see it, so
    a document of any size answers here in the size of its shape.
    """
    import tomllib

    document = tomllib.loads(text)
    lines = text.splitlines()
    tables = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and not stripped.startswith("#"):
            tables.append((_toml_header(stripped), index))
    found = []
    head = tables[0][1] if tables else len(lines)
    root = list(document)
    if head > 0 and root:
        found.append(_toml_entry("", "table", "", [0, head], list(document)))
    for position, (name, start) in enumerate(tables):
        end = tables[position + 1][1] if position + 1 < len(tables) else len(lines)
        value = _toml_at(document, name)
        if isinstance(value, list):
            value = value[0] if value and isinstance(value[0], dict) else None
        keys = list(value) if isinstance(value, dict) else []
        found.append(_toml_entry(name, "table", lines[start].strip(), [start, end], keys))
    return found


def _toml_entry(name, kind, signature, span, keys):
    return {
        "name": name,
        "kind": kind,
        "signature": signature,
        "docstring": "",
        "line_span": span,
        "keys": keys,
    }


def _toml_header(stripped):
    inner = stripped[2:] if stripped.startswith("[[") else stripped[1:]
    return inner.split("]", 1)[0].strip()


def _toml_at(document, name):
    value = document
    for part in _toml_parts(name):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _toml_parts(name):
    parts, current, quote = [], "", None
    for char in name:
        if quote is not None:
            if char == quote:
                quote = None
            else:
                current += char
        elif char in "\"'":
            quote = char
        elif char == ".":
            parts.append(current.strip())
            current = ""
        else:
            current += char
    parts.append(current.strip())
    return [part for part in parts if part]


def _rust_symbols(text):
    import tree_sitter_rust
    from tree_sitter import Language, Parser

    source = text.encode("utf-8")
    parser = Parser(Language(tree_sitter_rust.language()))
    tree = parser.parse(source)
    if tree.root_node.has_error:
        raise ValueError("Rust syntax error")
    found = []
    _rust_walk(tree.root_node, source, found)
    return found


def _rust_walk(node, source, found):
    if node.type in _RUST_KINDS:
        found.append(_rust_symbol(node, source))
    for child in node.named_children:
        _rust_walk(child, source, found)


def _rust_symbol(node, source):
    documentation, first_row = _rust_documentation(node, source)
    body = node.child_by_field_name("body")
    name = node.child_by_field_name("name")
    if node.type == "impl_item":
        name = node.child_by_field_name("type")
    signature = _rust_signature(node, body, source)
    return {
        "name": _rust_text(name, source) if name is not None else "",
        "kind": _RUST_KINDS[node.type],
        "signature": signature,
        "docstring": documentation,
        "line_span": [first_row, node.end_point.row + 1],
    }


def _rust_signature(node, body, source):
    end = body.start_byte if body is not None else node.end_byte
    if node.type in {"const_item", "static_item"}:
        value = node.child_by_field_name("value")
        if value is not None:
            end = value.start_byte
    elif node.type == "macro_definition":
        opening = next(
            (child for child in node.children if child.type == "{"),
            None,
        )
        if opening is not None:
            end = opening.start_byte
    signature = source[node.start_byte:end].decode("utf-8").rstrip()
    if node.type in {"const_item", "static_item"}:
        signature = signature.rstrip("=").rstrip()
    return signature


def _rust_documentation(node, source):
    comments = []
    first_row = node.start_point.row
    previous = node.prev_named_sibling
    while previous is not None:
        if previous.type == "attribute_item":
            first_row = min(first_row, previous.start_point.row)
        elif previous.type in {"line_comment", "block_comment"}:
            comment = _rust_text(previous, source).rstrip("\r\n")
            if not _rust_doc_comment(comment) or _rust_inner_doc_comment(comment):
                break
            comments.insert(0, comment)
            first_row = min(first_row, previous.start_point.row)
        else:
            break
        previous = previous.prev_named_sibling
    if node.type == "mod_item" and _body_is_module(node):
        inner = []
        for child in node.child_by_field_name("body").named_children:
            if child.type not in {"line_comment", "block_comment"}:
                break
            comment = _rust_text(child, source).rstrip("\r\n")
            if not _rust_doc_comment(comment) or not _rust_inner_doc_comment(comment):
                break
            inner.append(comment)
        comments = inner + comments
    return "\n".join(comments), first_row


def _body_is_module(node):
    body = node.child_by_field_name("body")
    return body is not None and body.type == "declaration_list"


def _rust_inner_doc_comment(comment):
    return comment.startswith("//!") or comment.startswith("/*!")


def _rust_doc_comment(comment):
    if comment.startswith("///") or comment.startswith("//!") or comment.startswith("/*!"):
        return True
    return comment.startswith("/**") and not comment.startswith("/***") and comment != "/**/"


def _rust_text(node, source):
    return source[node.start_byte:node.end_byte].decode("utf-8")


def _python_symbols(text):
    tree = ast.parse(text)
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    offsets = _python_offsets(text)
    found = []
    _python_walk(tree, text, tokens, offsets, found)
    return found


def _python_walk(node, text, tokens, offsets, found):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        found.append(_python_symbol(node, text, tokens, offsets))
    for child in ast.iter_child_nodes(node):
        _python_walk(child, text, tokens, offsets, found)


def _python_symbol(node, text, tokens, offsets):
    first_line = node.lineno
    decorators = getattr(node, "decorator_list", [])
    if decorators:
        first_line = min(first_line, *(item.lineno for item in decorators))
    return {
        "name": node.name,
        "kind": "class" if isinstance(node, ast.ClassDef) else "function",
        "signature": _python_signature(node, text, tokens, offsets),
        "docstring": _python_docstring(node, text),
        "line_span": [first_line - 1, node.end_lineno],
    }


def _python_signature(node, text, tokens, offsets):
    keyword = "class" if isinstance(node, ast.ClassDef) else "def"
    start = next(
        index
        for index, token in enumerate(tokens)
        if token.start[0] == node.lineno and token.string == keyword
    )
    if keyword == "def" and start > 0:
        previous = tokens[start - 1]
        if previous.string == "async" and previous.end[0] == node.lineno:
            start -= 1
    depth = 0
    for token in tokens[start:]:
        if token.type == tokenize.OP:
            if token.string in {"(", "[", "{"}:
                depth += 1
            elif token.string in {")", "]", "}"}:
                depth -= 1
            elif token.string == ":" and depth == 0:
                first = offsets[tokens[start].start[0] - 1] + tokens[start].start[1]
                last = offsets[token.end[0] - 1] + token.end[1]
                return text[first:last].strip()
    raise ValueError(f"no signature terminator for {node.name}")


def _python_docstring(node, text):
    if not node.body:
        return ""
    first = node.body[0]
    if not isinstance(first, ast.Expr) or not isinstance(first.value, ast.Constant):
        return ""
    if not isinstance(first.value.value, str):
        return ""
    return ast.get_source_segment(text, first) or ""


def _python_offsets(text):
    offsets = []
    total = 0
    for line in text.splitlines(keepends=True):
        offsets.append(total)
        total += len(line)
    if not offsets or text.endswith(("\n", "\r")):
        offsets.append(total)
    return offsets
