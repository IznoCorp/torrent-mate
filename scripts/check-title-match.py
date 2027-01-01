#!/usr/bin/env python3
"""Refuse a medium told apart by its title anywhere in the interface but in one module.

The operator, 2027-01-01: a film or a series is matched by its identifiers, failing that by title, year and kind,
never by its title alone. That rule is written once, in ``webui/design/src/lib/same-medium.ts``; this guard reads
every other source of the interface for a comparison or a lookup by a title.

An arm reads one line:

* an equality (``===``, ``!==``, ``==``, ``!=``) with a title on either side, against anything but a literal;
* a membership or a lookup asked with a title (``.includes``, ``.indexOf``, ``.has``, ``.get``, ``.endsWith``,
  ``.startsWith``, ``localeCompare``).

A title is any name ending in ``title`` or ``Title``, called or not. A line that compares one for another reason —
a screen's own address, a folder's path, a sort — says so with ``// title-ok: <reason>``; a pragma with no reason,
or on a line that compares nothing, is a violation.

What it does not read: a title handed to a function under another name, and a key built from one. Those stay the
reviewer's.

Exit codes: 0 when clean, 1 when a violation is found.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "webui" / "design" / "src"
THE_RULE = "lib/same-medium.ts"
PRAGMA = "// title-ok:"

# A title as an operand: a name or a property ending in it, possibly called, normalised or lowered.
_TITLE = (
    r"(?:[\w$]+[?!]?\.)*[\w$]*[tT]itle(?:s\[[^\]]*\])?"
    r"(?:\((?:[^()]|\([^()]*\))*\))?"
    r"(?:[?!]?\.(?:normalize|trim|toLowerCase|toLocaleLowerCase)\([^()]*\))*"
)
_LITERAL = r"(?:\"[^\"]*\"|'[^']*'|null\b|undefined\b|\d+\b)"
_EQUALS = r"(?:===|!==|(?<![=!<>])[!=]=(?!=))"
_COMPARISONS = (
    re.compile(rf"(?<![\w$.]){_TITLE}\s*{_EQUALS}(?!\s*{_LITERAL})"),
    re.compile(rf"(?<!typeof ){_EQUALS}\s*{_TITLE}(?![\w$\[(.])"),
    re.compile(rf"\.(?:includes|indexOf|has|get|endsWith|startsWith|localeCompare)\(\s*{_TITLE}\s*[),]"),
)
# The same words read as a literal on the left: `"" === title` compares no two media.
_LITERAL_LEFT = re.compile(rf"(?:{_LITERAL}|typeof\s+[\w$.?]+)\s*{_EQUALS}\s*{_TITLE}")
_COMMENT = re.compile(r"^\s*(?://|/\*|\*)")


def compares_a_title(line: str) -> bool:
    """Whether a line of source compares or looks up by a title.

    Args:
        line: One line of TypeScript.

    Returns:
        True when it does.
    """
    if _COMMENT.match(line):
        return False
    code = _LITERAL_LEFT.sub("", line.split(" // ")[0])
    return any(arm.search(code) for arm in _COMPARISONS)


def read_source(text: str) -> Iterator[tuple[int, str]]:
    """The violations of one source.

    Args:
        text: The source.

    Yields:
        The line number and what is wrong with it.
    """
    for number, line in enumerate(text.splitlines(), start=1):
        found = compares_a_title(line)
        _, pragma, reason = line.partition(PRAGMA)
        if pragma and not reason.strip():
            yield number, "a « title-ok » pragma says why"
        elif pragma and not found:
            yield number, "a « title-ok » pragma on a line that compares no title"
        elif found and not pragma:
            yield number, f"a title compared outside {THE_RULE}: {line.strip()}"


def main() -> int:
    """Read every source of the interface but the tests and the rule itself.

    Returns:
        The exit code.
    """
    violations = []
    for path in sorted(SOURCES.rglob("*.ts*")):
        relative = path.relative_to(SOURCES).as_posix()
        if relative == THE_RULE or ".test." in relative or relative.startswith(("contract/", "mocks/")):
            continue
        for number, said in read_source(path.read_text(encoding="utf-8")):
            violations.append(f"webui/design/src/{relative}:{number}: {said}")
    for violation in violations:
        print(violation)
    if violations:
        print(f"\n{len(violations)} violation(s). A medium is matched by {THE_RULE}; else the line says why.")
        return 1
    print("check-title-match: no title matched outside the rule.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
