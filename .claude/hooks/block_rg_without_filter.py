#!/usr/bin/env python3
"""Block the ripgrep (``rg``) commands that can read the 14 GB video fixture.

``tests/e2e/perf/.fixture/`` holds about 14 GB of binary media. An ``rg`` that read
it took more than 40 GB of RAM (incident 2026-05-28, killed by hand). Git and
``.rgignore`` both exclude it since, so a plain ``rg`` never enters it: measured on
2026-12-28, an unfiltered search of the whole repository takes 0.12 s and 8 MB.

Two kinds of command can still reach it, and only those are refused:

- one that turns the exclusions off: ``-u`` / ``-uu`` / ``--unrestricted`` and the
  ``--no-ignore`` family;
- one that names the fixture's directory.

Either passes with a filter that limits what is read (``-t TYPE``, ``-g PATTERN``,
``--iglob PATTERN``), and so does one that reads no file's content (``--files``,
``--help``, ``--version``, ``--type-list``).
"""

from __future__ import annotations

import json
import re
import sys

# ``rg`` as a command word of one segment of the line, bare or by its path. What
# follows it is its arguments.
_RG_CMD = re.compile(r"(?:^|\s)(?:/\S+/)?rg(?=\s|$)(?P<args>.*)", re.DOTALL)

# What ends a command: its flags are never read with another's (``rg x | sort -u``).
_SEPARATORS = re.compile(r"[|;&\n]")

# The invocations that read no file's content.
_META_FLAGS = re.compile(r"(?:^|\s)(?:--files|--help|-h|--version|-V|--type-list|--pcre2-version)(?=\s|$)")

# The flags that turn the exclusions off. In a cluster (``-nuu``), only flags that take
# no value may come before the ``u``: ``-tlua`` is a type.
_NO_EXCLUSIONS = re.compile(r"(?:^|\s)(?:--no-ignore\S*|--unrestricted|-[acFHiIlLnNoPqsSUvwxz0.]*u\w*)(?=\s|$)")

_FIXTURE = re.compile(r"e2e/perf/\.fixture")

# The filters that limit what is read. ``--type-not`` does not: the videos stay in.
_FILTER_FLAGS = re.compile(r"(?:^|\s)(?:-t\s*\S+|--type[= ]\S+|-g\s*\S+|--glob[= ]\S+|--iglob[= ]\S+)")


def _blank_quoted(command: str) -> str:
    """Put one word in place of each quoted substring.

    A ``rg`` or a separator inside quotes is data, and a quoted value (``-g '*.py'``)
    still counts as one. Escaped quotes are not handled.
    """
    return re.sub(r"'[^']*'|\"[^\"]*\"", "QUOTED", command)


def reads_the_fixture(command: str) -> bool:
    """Whether one ``rg`` of the command line can read the fixture's videos."""
    for segment in _SEPARATORS.split(_blank_quoted(command)):
        call = _RG_CMD.search(segment)
        if call is None:
            continue
        args = call.group("args")
        if _META_FLAGS.search(args) or _FILTER_FLAGS.search(args):
            continue
        if _NO_EXCLUSIONS.search(args) or _FIXTURE.search(args):
            return True
    return False


def main() -> None:
    """Block the ``rg`` calls that can read the video fixture."""
    try:
        input_data = json.load(sys.stdin)
    except Exception:
        print(json.dumps({"continue": True}))
        return

    if input_data.get("tool_name") != "Bash":
        print(json.dumps({"continue": True}))
        return

    command: str = input_data.get("tool_input", {}).get("command", "")

    if not reads_the_fixture(command):
        print(json.dumps({"continue": True}))
        return

    print(
        json.dumps(
            {
                "decision": "block",
                "reason": (
                    "BLOCKED: this rg can read tests/e2e/perf/.fixture/ (~14 GB of "
                    "binary media; 40 GB+ of RAM, incident 2026-05-28). Drop "
                    "-u/--no-ignore, or limit what is read:\n"
                    "  -t py                       (Python files only)\n"
                    "  -g '*.py' -g '*.md'         (multi-extension glob)"
                ),
            }
        )
    )


if __name__ == "__main__":
    main()
