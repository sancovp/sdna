"""
How a schema's or a procedure's text enters a generated module: as a value, inside a docstring, in a comment, or as a
name Python can use. In each it stays text, whatever is in it.
"""

import ast
import keyword


def repr_str(value) -> str:
    """The value written as Python code: several lines of text in triple quotes, where that reads back the same."""
    if isinstance(value, str) and '\n' in value:
        block = f'"""{value}"""'
        try:
            if ast.literal_eval(block) == value:
                return block
        except (SyntaxError, ValueError):
            pass
    return repr(value)


def value_repr(value) -> str:
    """A plain value written as Python code; an error for one whose writing does not read back as that value."""
    try:
        if ast.literal_eval(repr(value)) == value:
            return repr(value)
    except (SyntaxError, ValueError):
        pass
    raise ValueError(f"This value cannot be written as code: {value!r}")


def doc_str(value) -> str:
    """The value as text inside a docstring, which it cannot end."""
    return "" if value is None else str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\0", "\\0")


def comment(value) -> str:
    """The value as text of a comment, which ends with its line: on one line."""
    return " ".join(str(value).replace("\0", " ").split())


def check_name(name, of: str) -> str:
    """The name, when Python can use it as one; it becomes a name in the generated module."""
    if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name):
        raise ValueError(f"{of} is not a name Python can use: {name!r}")
    return name
