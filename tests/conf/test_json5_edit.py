"""An edit of a JSON5 text writes the changed values alone: the rest stays byte for byte."""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import json5
import pytest

from personalscraper.conf.json5_edit import Json5EditRefused, edit_json5

#: The example configuration the repository ships.
_EXAMPLE_DIR = Path(__file__).resolve().parents[2] / "config.example"

#: A string, or a comment (the captured group). Read apart from the editor's own scanner.
_STRING_OR_COMMENT = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(//[^\n]*|/\*.*?\*/)""", re.DOTALL)


def _comments(text: str) -> list[str]:
    """List the comments of a JSON5 text.

    Args:
        text: The text.

    Returns:
        Each comment, in order.
    """
    return [found for found in _STRING_OR_COMMENT.findall(text) if found]


def _scalars(value: Any, path: tuple[str | int, ...] = ()) -> Iterator[tuple[str | int, ...]]:
    """Walk to every scalar of a parsed file.

    Args:
        value: The value walked.
        path: The keys and indexes that led to it.

    Yields:
        The path of each scalar.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _scalars(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _scalars(item, (*path, index))
    else:
        yield path


def _another(value: Any) -> Any:
    """Give a value that differs from the one held.

    Args:
        value: A scalar.

    Returns:
        Another scalar.
    """
    if isinstance(value, bool):
        return not value
    if isinstance(value, int | float):
        return value + 1
    return "changed // not a comment" if value is None else f"{value} // not a comment"


@pytest.mark.parametrize("path", sorted(_EXAMPLE_DIR.glob("*.json5")), ids=lambda path: path.name)
def test_each_scalar_of_an_example_file_changes_alone(path: Path) -> None:
    """The parsed result is the intended one, one line differs and every comment stands."""
    text = path.read_text(encoding="utf-8")
    held = json5.loads(text)
    paths = list(_scalars(held))
    assert paths

    for keys in paths:
        wanted = copy.deepcopy(held)
        node = wanted
        for key in keys[:-1]:
            node = node[key]
        # A value some other item of the same list holds would read as a move.
        node[keys[-1]] = _another(node[keys[-1]])
        if isinstance(node, list) and node.count(node[keys[-1]]) > 1:
            node[keys[-1]] = _another(_another(node[keys[-1]]))

        edited = edit_json5(text, wanted)

        assert json5.loads(edited.text) == wanted, keys
        assert _comments(edited.text) == _comments(text), keys
        assert edited.dropped == (), keys
        before, after = text.split("\n"), edited.text.split("\n")
        assert len(before) == len(after), keys
        assert sum(old != new for old, new in zip(before, after, strict=True)) == 1, keys


def test_nothing_to_change_gives_the_very_text() -> None:
    """The values already there leave the text as it was, a number written otherwise included."""
    text = "{ a: 2.0, b: 0x10, c: 'x', d: [1,], }"

    assert edit_json5(text, {"a": 2, "b": 16, "c": "x", "d": [1]}).text == text


def test_a_list_is_edited_item_by_item() -> None:
    """A changed field of one entry keeps the comments between the entries."""
    text = '{\n  l: [\n    // first\n    { f: "a", w: 1 },\n    // second\n    { f: "b", w: 2 },\n  ],\n}\n'

    edited = edit_json5(text, {"l": [{"f": "a", "w": 1}, {"f": "b", "w": 7}]})

    assert edited.text == text.replace("w: 2", "w: 7")


def test_a_list_gains_an_item_at_its_end() -> None:
    """The items held stand; the new one follows them, in the list's own shape."""
    inline = 'a: ["x", "y"] /* why */,'
    block = 'b: [\n    "x", // why x\n  ],'

    edited = edit_json5(f"{{\n  {inline}\n  {block}\n}}\n", {"a": ["x", "y", "z"], "b": ["x", "z"]})

    assert edited.text == '{\n  a: ["x", "y", "z"] /* why */,\n  b: [\n    "x", // why x\n    "z",\n  ],\n}\n'


@pytest.mark.parametrize("wanted", [["y", "x"], ["x"], ["y", "z"]], ids=["reordered", "shortened", "moved"])
def test_a_list_whose_items_move_is_written_whole(wanted: list[str]) -> None:
    """Item by item would leave a comment above another entry: the list alone is rewritten."""
    text = '{\n  // kept\n  l: ["x", "y"], // kept too\n}\n'

    edited = edit_json5(text, {"l": wanted})

    assert edited.text == text.replace('["x", "y"]', json5.dumps(wanted))
    assert edited.dropped == ()


def test_a_value_written_whole_names_the_comments_it_took() -> None:
    """An object that loses a key is rewritten alone, and says its comments went."""
    text = "{\n  // kept\n  o: {\n    a: {\n      // gone\n      x: 1,\n      y: 2,\n    },\n  },\n}\n"

    edited = edit_json5(text, {"o": {"a": {"y": 2}}})

    assert edited.text == "{\n  // kept\n  o: {\n    a: {\n      y: 2,\n    },\n  },\n}\n"
    assert edited.dropped == ("o.a",)


@pytest.mark.parametrize(
    ("text", "wanted", "result"),
    [
        pytest.param(
            "{\n  o: {\n    a: 1,\n    // b: 2,\n  },\n}\n",
            {"o": {"a": 1, "b": 3}},
            "{\n  o: {\n    a: 1,\n    // b: 2,\n    b: 3,\n  },\n}\n",
            id="trailing comma",
        ),
        pytest.param(
            "{\n  a: 1 // one\n}\n",
            {"a": 1, "b": True},
            "{\n  a: 1, // one\n  b: true\n}\n",
            id="no trailing comma",
        ),
        pytest.param("{ a: 1 }", {"a": 1, "b": None}, "{ a: 1, b: null }", id="inline"),
        pytest.param("{ a: 1, }", {"a": 1, "b": 2}, "{ a: 1, b: 2, }", id="inline trailing comma"),
        pytest.param("{ o: {} }", {"o": {"a": 1}}, "{ o: { a: 1 } }", id="empty inline"),
        pytest.param(
            "{\n  o: {\n    // none yet\n  },\n}\n",
            {"o": {"a": ["x"]}},
            '{\n  o: {\n    // none yet\n    a: [\n      "x",\n    ],\n  },\n}\n',
            id="empty with a comment",
        ),
        pytest.param(
            '{\n  "o": {\n    "99": "x",\n  },\n}\n',
            {"o": {"99": "x", "12": "y"}},
            '{\n  "o": {\n    "99": "x",\n    "12": "y",\n  },\n}\n',
            id="quoted keys",
        ),
        pytest.param("{ a: 1 }", {"a": 1, "my.key": 2}, '{ a: 1, "my.key": 2 }', id="a key that needs quotes"),
        pytest.param(
            "{\r\n  a: 1,\r\n}\r\n", {"a": 1, "b": 2}, "{\r\n  a: 1,\r\n  b: 2,\r\n}\r\n", id="windows line ends"
        ),
    ],
)
def test_a_missing_key_is_added_at_the_end_of_its_object(text: str, wanted: dict[str, Any], result: str) -> None:
    """Whatever the object's shape, what was there stays and the key follows it."""
    assert edit_json5(text, wanted).text == result


@pytest.mark.parametrize(
    ("text", "wanted", "result"),
    [
        pytest.param(
            '{ url: "redis://host/0", /* // */ n: 1 }',
            {"url": "http://other//x", "n": 1},
            '{ url: "http://other//x", /* // */ n: 1 }',
            id="slashes in a string",
        ),
        pytest.param(
            """{ 'a b': 'it\\'s } ] ,', "n": +1 }""",
            {"a b": "it's } ] ,", "n": 2},
            """{ 'a b': 'it\\'s } ] ,', "n": 2 }""",
            id="brackets and escapes in a string",
        ),
        pytest.param("{ a: 1, a: 2 }", {"a": 3}, "{ a: 1, a: 3 }", id="a key held twice"),
        pytest.param("{ a: 1 }", {"a": {"b": 1}}, "{ a: {b: 1} }", id="a scalar made an object"),
    ],
)
def test_a_value_is_found_whatever_surrounds_it(text: str, wanted: dict[str, Any], result: str) -> None:
    """Only the value's own characters are replaced."""
    assert edit_json5(text, wanted).text == result


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        pytest.param("{ a: 1, b: 2 }", {"b": 2}, id="a key of the file removed"),
        pytest.param("{ a: 1", {"a": 2}, id="not json5"),
        pytest.param("[1]", {"a": 2}, id="not an object"),
        pytest.param("{\r  a: 1 // c\r}", {"a": 1, "b": 2}, id="the added key would fall in a comment"),
    ],
)
def test_what_cannot_be_placed_is_refused(text: str, wanted: dict[str, Any]) -> None:
    """The caller is told, and writes the file its own way."""
    with pytest.raises(Json5EditRefused):
        edit_json5(text, wanted)


@pytest.mark.parametrize(
    ("text", "wanted", "removed", "result"),
    [
        pytest.param(
            "{\n  // kept\n  o: {\n    a: 1, // gone\n    b: 2,\n  },\n}\n",
            {"o": {"b": 2}},
            [("o", "a")],
            "{\n  // kept\n  o: {\n    b: 2,\n  },\n}\n",
            id="own lines",
        ),
        pytest.param("{ o: { a: 1, b: 2 } }", {"o": {"a": 1}}, [("o", "b")], "{ o: { a: 1, } }", id="inline last"),
        pytest.param(
            "{\r\n  // kept\r\n  a: 1,\r\n  o: {\r\n    b: 2,\r\n  },\r\n}\r\n",
            {"a": 1},
            [("o",)],
            "{\r\n  // kept\r\n  a: 1,\r\n}\r\n",
            id="a table of the root, crlf",
        ),
    ],
)
def test_a_key_named_removed_leaves_its_own_lines_alone(
    text: str, wanted: dict[str, Any], removed: list[tuple[str, ...]], result: str
) -> None:
    """The comments around the key stay: its object is not rewritten."""
    assert edit_json5(text, wanted, removed=removed).text == result


def test_a_key_lost_and_not_named_removed_is_still_written_whole() -> None:
    """Without the name, the object is replaced whole as before."""
    edited = edit_json5("{\n  o: {\n    // gone\n    a: 1,\n    b: 2,\n  },\n}\n", {"o": {"b": 2}})

    assert edited.dropped == ("o",)
