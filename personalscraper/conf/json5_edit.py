"""Write changed values into a JSON5 text, leaving every other character as it was.

:func:`edit_json5` compares what a text holds with what it should hold, and writes the
difference where it lies:

- a changed value is replaced, a list or an object being walked entry by entry;
- a missing key is added at the end of its object, a new item at the end of its list;
- an object that loses a key, or a list whose items move or go, is replaced whole: its entries
  can no longer be matched with the comments between them. Those comments go with it and the
  result names the value;
- except a key the caller names as ``removed``, which loses its own lines and nothing else: that is
  how a value put back to its default leaves the file as it was before it was set.

What cannot be placed so is refused. The result is parsed again and compared with the intended
values before it is answered.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import json5

_TRIVIA: Final = re.compile(r"(?:[\s﻿]|//[^\n\r  ]*|/\*.*?\*/)*", re.DOTALL)
_STRING: Final = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""", re.DOTALL)
#: A number, a literal or a bare key: everything up to what ends it.
_WORD: Final = re.compile(r"[^\s﻿,:\[\]{}/]+")
_BARE_KEY: Final = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
#: A string, or the opening of a comment (the captured group).
_STRING_OR_COMMENT: Final = re.compile(rf"{_STRING.pattern}|(//|/\*)", re.DOTALL)

_STEP: Final = "  "


class Json5EditRefused(Exception):
    """The values cannot be written into the text. The message never quotes a value."""


@dataclass(frozen=True)
class Json5Edit:
    """An edited text.

    Attributes:
        text: The text holding the intended values.
        dropped: The dotted keys replaced whole whose old text held a comment.
    """

    text: str
    dropped: tuple[str, ...]


@dataclass(frozen=True)
class _Entry:
    """One member of an object, or one item of a list.

    Attributes:
        name: The member's key; the item's index.
        start: Where its key, or the item itself, begins.
        node: Its value.
        quoted: The key is written between quotes.
    """

    name: str | int
    start: int
    node: _Node
    quoted: bool


@dataclass(frozen=True)
class _Node:
    """Where one value lies in the text.

    Attributes:
        start: Its first character.
        end: The character after its last.
        opener: ``{``, ``[``, or empty for a scalar.
        entries: What an object or a list holds, in the text's order.
        trailing_comma: The last entry is followed by a comma.
    """

    start: int
    end: int
    opener: str = ""
    entries: tuple[_Entry, ...] = ()
    trailing_comma: bool = False


def _skip(text: str, at: int) -> int:
    """Pass over whitespace and comments.

    Args:
        text: The text.
        at: Where to start.

    Returns:
        Where the next token begins.
    """
    found = _TRIVIA.match(text, at)
    return at if found is None else found.end()


def _scan(text: str, at: int) -> _Node:
    """Find the spans of the value at a position, in a text already known to parse.

    Args:
        text: The text.
        at: Where the value, or the trivia before it, begins.

    Returns:
        The value's node.

    Raises:
        Json5EditRefused: The text does not read as expected.
    """
    start = _skip(text, at)
    opener = text[start]
    if opener not in "{[":
        token = _STRING.match(text, start) or _WORD.match(text, start)
        if token is None:
            raise Json5EditRefused("unread")
        return _Node(start, token.end())
    closer = "}" if opener == "{" else "]"
    entries: list[_Entry] = []
    comma = False
    at = _skip(text, start + 1)
    while text[at] != closer:
        begins = at
        name: str | int = len(entries)
        quoted = False
        if opener == "{":
            token = _STRING.match(text, at) or _WORD.match(text, at)
            if token is None:
                raise Json5EditRefused("unread")
            written = token.group()
            quoted = written[0] in "\"'"
            name = next(iter(json5.loads(f"{{{written}:0}}"))) if quoted or "\\" in written else written
            colon = _skip(text, token.end())
            if text[colon] != ":":
                raise Json5EditRefused("unread")
            at = colon + 1
        node = _scan(text, at)
        entries.append(_Entry(name, begins, node, quoted))
        at = _skip(text, node.end)
        comma = text[at] == ","
        if comma:
            at = _skip(text, at + 1)
    return _Node(start, at + 1, opener, tuple(entries), comma)


def _same(held: Any, wanted: Any) -> bool:
    """Whether two values are one: a boolean is no number, ``2.0`` is ``2``.

    Args:
        held: A value.
        wanted: Another.

    Returns:
        True when the text may keep what it holds.
    """
    if isinstance(held, Mapping) or isinstance(wanted, Mapping):
        return (
            isinstance(held, Mapping)
            and isinstance(wanted, Mapping)
            and held.keys() == wanted.keys()
            and all(_same(item, wanted[key]) for key, item in held.items())
        )
    if isinstance(held, list) or isinstance(wanted, list):
        return (
            isinstance(held, list)
            and isinstance(wanted, list)
            and len(held) == len(wanted)
            and all(map(_same, held, wanted))
        )
    if isinstance(held, bool) or isinstance(wanted, bool):
        return held is wanted
    # The second test is for ``NaN``, which equals nothing.
    return bool(held == wanted or (held != held and wanted != wanted))


def _moved(held: list[Any], wanted: list[Any]) -> bool:
    """Whether a changed item of the new list is one the old list held elsewhere.

    Args:
        held: The list the text holds.
        wanted: The intended one, at least as long.

    Returns:
        True when writing item by item would put an item under another's comment.
    """
    return any(
        not _same(old, new) and any(_same(other, new) for other in held) for old, new in zip(held, wanted, strict=False)
    )


@dataclass
class _Writer:
    """The replacements an edit makes in one text.

    Attributes:
        text: The text as it was.
        splices: Each ``(start, end, replacement)``; an insertion has ``start == end``.
        dropped: The dotted keys replaced whole whose old text held a comment.
        removed: The keys, as paths from the root, that may be taken out of their object alone.
    """

    text: str
    splices: list[tuple[int, int, str]] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    removed: frozenset[tuple[str, ...]] = frozenset()

    def place(self, node: _Node, held: Any, wanted: Any, path: tuple[str, ...]) -> None:
        """Write what differs between a value of the text and the intended one.

        Args:
            node: Where the value lies.
            held: What it holds.
            wanted: What it should hold.
            path: Its keys from the root.

        Raises:
            Json5EditRefused: The whole file would have to be replaced.
        """
        if _same(held, wanted):
            return
        if (
            node.opener == "{"
            and isinstance(wanted, Mapping)
            and wanted.keys() < held.keys()
            and all((*path, str(name)) in self.removed for name in held.keys() - wanted.keys())
        ):
            for name, entry in {entry.name: entry for entry in node.entries}.items():
                if name in wanted:
                    self.place(entry.node, held[name], wanted[name], (*path, str(name)))
            for entry in node.entries:
                if entry.name not in wanted:
                    self.remove(entry, (*path, str(entry.name)))
        elif node.opener == "{" and isinstance(wanted, Mapping) and held.keys() <= wanted.keys():
            # A key written twice holds its last value.
            for name, entry in {entry.name: entry for entry in node.entries}.items():
                self.place(entry.node, held[name], wanted[name], (*path, str(name)))
            self.append(node, [(str(name), item) for name, item in wanted.items() if name not in held])
        elif node.opener == "[" and isinstance(wanted, list) and len(wanted) >= len(held) and not _moved(held, wanted):
            for entry, old, new in zip(node.entries, held, wanted, strict=False):
                self.place(entry.node, old, new, (*path, str(entry.name)))
            self.append(node, [(None, item) for item in wanted[len(held) :]])
        elif not path:
            raise Json5EditRefused("root")
        else:
            was = self.text[node.start : node.end]
            indent = self.indent_of(node.start) if "\n" in was else None
            self.splices.append((node.start, node.end, self.dump(wanted, indent)))
            if any(_STRING_OR_COMMENT.findall(was)):
                self.dropped.append(".".join(path))

    def remove(self, entry: _Entry, path: tuple[str, ...]) -> None:
        """Take one member out of its object: its own lines, its comma and its trailing comment.

        Args:
            entry: The member.
            path: Its keys from the root.
        """
        text = self.text
        start, end = entry.start, entry.node.end
        after = end
        while after < len(text) and text[after] in " \t":
            after += 1
        if after < len(text) and text[after] == ",":
            after += 1
            while after < len(text) and text[after] in " \t":
                after += 1
        if text.startswith("//", after):
            after = text.find("\n", after) if "\n" in text[after:] else len(text)
            after = after if after == len(text) or text[after - 1] != "\r" else after - 1
        own_lines = after >= len(text) or text[after] in "\r\n"
        line_start = text.rfind("\n", 0, start) + 1
        if own_lines and not text[line_start:start].strip(" \t"):
            start = line_start
            if text.startswith("\r\n", after):
                after += 2
            elif text.startswith("\n", after):
                after += 1
        self.splices.append((start, after, ""))
        if any(_STRING_OR_COMMENT.findall(text[start:after])):
            self.dropped.append(".".join(path))

    def append(self, node: _Node, added: list[tuple[str | None, Any]]) -> None:
        """Add entries at the end of an object or a list, in the shape it already has.

        Args:
            node: The object or the list.
            added: Each new key, ``None`` in a list, and its value.
        """
        if not added:
            return
        close = node.end - 1
        line_start = self.text.rfind("\n", 0, close) + 1
        own_line = not self.text[line_start:close].strip(" \t")
        last = node.entries[-1] if node.entries else None
        indent = None
        if own_line:
            indent = self.text[line_start:close] + _STEP
            if last is not None and not self.text[self.text.rfind("\n", 0, last.start) + 1 : last.start].strip():
                indent = self.indent_of(last.start)
        written = []
        for name, value in added:
            item = self.dump(value, indent)
            if name is not None:
                bare = _BARE_KEY.fullmatch(name) and not (last is not None and last.quoted)
                item = f"{name if bare else json5.dumps(name)}: {item}"
            written.append(item)

        if last is not None and not node.trailing_comma:
            self.splices.append((last.node.end, last.node.end, ","))
        tail = "," if node.trailing_comma else ""
        if indent is not None:
            # An empty object or list takes the trailing comma these files carry.
            tail = "," if last is None else tail
            block = f",{self.newline}".join(indent + item for item in written)
            self.splices.append((line_start, line_start, f"{block}{tail}{self.newline}"))
            return
        joined = ", ".join(written)
        at = len(self.text[:close].rstrip())
        if at == node.start + 1:
            pad = " " if node.opener == "{" else ""
            self.splices.append((at, close, f"{pad}{joined}{pad}"))
        else:
            self.splices.append((at, at, f" {joined}{tail}"))

    @property
    def newline(self) -> str:
        r"""The text's line end: ``\r\n`` where it uses it."""
        return "\r\n" if "\r\n" in self.text else "\n"

    def indent_of(self, at: int) -> str:
        """Read the indentation of a position's line.

        Args:
            at: A position.

        Returns:
            The spaces and tabs the line starts with.
        """
        line = self.text[self.text.rfind("\n", 0, at) + 1 : at]
        return line[: len(line) - len(line.lstrip(" \t"))]

    def dump(self, value: Any, indent: str | None) -> str:
        """Write a value as JSON5.

        Args:
            value: The value.
            indent: The indentation its further lines follow; ``None`` to write it on one line.

        Returns:
            The text of the value.
        """
        if indent is None:
            return str(json5.dumps(value, ensure_ascii=False))
        return str(json5.dumps(value, ensure_ascii=False, indent=2)).replace("\n", self.newline + indent)

    def result(self) -> str:
        """Apply the replacements.

        Returns:
            The edited text.
        """
        parts: list[str] = []
        done = 0
        # Stable: two insertions at one place keep the order they were asked in.
        for start, end, replacement in sorted(self.splices, key=lambda splice: splice[:2]):
            parts += [self.text[done:start], replacement]
            done = end
        return "".join([*parts, self.text[done:]])


def holds(text: str, values: Mapping[str, Any]) -> bool:
    """Whether a text, parsed again, holds some values.

    Args:
        text: A JSON5 text.
        values: What it should hold.

    Returns:
        True when it holds them.

    Raises:
        ValueError: The text is not JSON5.
    """
    return _same(json5.loads(text), values)


def edit_json5(text: str, values: Mapping[str, Any], *, removed: Collection[tuple[str, ...]] = ()) -> Json5Edit:
    """Make a JSON5 object's text hold some values, changing no more than they ask.

    Args:
        text: The file's text.
        values: What the whole file should hold.
        removed: The keys, as paths from the root, that ``values`` no longer holds and that go out
            of their object alone; a key lost and not named here replaces its object whole.

    Returns:
        The edited text.

    Raises:
        Json5EditRefused: The text is not a JSON5 object, a key of the root would go, or the
            result would not hold the intended values.
    """
    try:
        held = json5.loads(text)
        if not isinstance(held, dict):
            raise Json5EditRefused("not_an_object")
        writer = _Writer(text, removed=frozenset(removed))
        writer.place(_scan(text, 0), held, values, ())
        result = writer.result()
        if not holds(result, values):
            raise Json5EditRefused("mismatch")
    # ``from None``: a parser's message quotes the text.
    except (ValueError, IndexError, RecursionError):
        raise Json5EditRefused("unreadable") from None
    return Json5Edit(text=result, dropped=tuple(writer.dropped))
