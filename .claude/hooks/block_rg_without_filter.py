#!/usr/bin/env python3
"""Block ripgrep (``rg``) commands without an explicit type/glob filter.

``rg`` mmap's every file it scans. The repo contains ``tests/e2e/perf/.fixture/``
(~14 GB of binary media). Without a type or glob filter, ``rg`` loads it all into
RAM and either:

- consumes 40+ GB of RAM (incident 2026-05-28, operator had to kill manually);
- gets OOM-killed silently;
- crashes the machine (PID 39685 prior incident).

This hook enforces that every ``rg`` invocation carries at least one of:

- ``-t TYPE`` / ``--type TYPE``       (e.g. ``-t py``)
- ``-T TYPE`` / ``--type-not TYPE``
- ``-g PATTERN`` / ``--glob PATTERN``
- ``--iglob PATTERN``
- ``--files-from FILE``

Meta-only invocations (``--help``, ``--version``, ``--type-list``) are exempt, and so
is an ``rg`` that walks no directory: one that reads a pipe (``git diff | rg foo``),
and one whose every path is a source file (``rg foo a.py b.md``). The fixture's media
are reached by walking, and neither walks. A command this hook cannot read stays
refused.

``.rgignore`` at repo root is defense-in-depth; the type/glob filter is the
authoritative safeguard because new fixtures appear and ``.rgignore`` lag.
"""

from __future__ import annotations

import json
import re
import shlex
import sys

# Match a top-level ``rg`` invocation: either at the start of the command, after
# a shell separator (``|``, ``;``, ``&``), or after whitespace. Accept absolute
# bin paths (e.g. ``/opt/homebrew/bin/rg``). Followed by a space (i.e., has args)
# OR end of string (bare ``rg``).
_RG_CMD = re.compile(r"(?:^|[|;&\s])(?:/[^\s]+/)?rg(?:\s|$)")

# Meta flags that don't scan files at all — exempt from the filter requirement.
_META_FLAGS = re.compile(
    r"(?:^|\s)(?:--help|-h|--version|-V|--type-list|--type-add\s+\S+\s*$|--pcre2-version)\b"
)

# Scope-limiting flags that satisfy the filter requirement. Each must have an
# argument (``\S+``) to be a real filter (bare ``-t`` would be a typo).
# Combined as a single alternation to keep regex compilation cheap.
_FILTER_FLAGS = re.compile(
    r"(?:^|\s)(?:"
    r"-t\s+\S+"
    r"|--type[= ]\S+"
    r"|-T\s+\S+"
    r"|--type-not[= ]\S+"
    r"|-g\s+\S+"
    r"|--glob[= ]\S+"
    r"|--iglob[= ]\S+"
    r"|--files-from[= ]\S+"
    r")"
)


def _strip_quoted(command: str) -> str:
    """Strip single- and double-quoted substrings so a ``rg`` reference inside
    a quoted argument (e.g. ``echo "use rg foo"``) doesn't trip the detector.

    Imperfect (does not handle escapes) but sufficient for typical CLI usage.
    """
    return re.sub(r"'[^']*'|\"[^\"]*\"", "", command)


# The files a path may name without being a walk: text a repository holds, never media.
_SOURCE_FILE = re.compile(
    r"(?:\.(?:py|pyi|ts|tsx|js|jsx|mjs|cjs|css|html|json|json5|jsonl|md|toml|yml|yaml|ini|cfg|sh|sql|txt|svg)"
    r"|(?:^|/)Makefile)$"
)
# Characters that end a word in the shell; a newline ends a command as ``;`` does.
_OPERATOR_CHARS = "();<>|&\n"
# What may stand before the program of a simple command.
_PREFIX_WORD = re.compile(r"(?:\w+=.*|!|\{|time|command|if|elif|while|until|then|do|else)$", re.DOTALL)
# The options whose value is the next word, and those among them that give the pattern.
_VALUE_LETTERS = "ABCMEjmref"
_VALUE_OPTIONS = {
    "--after-context",
    "--before-context",
    "--context",
    "--max-columns",
    "--max-count",
    "--max-depth",
    "--threads",
    "--replace",
    "--regexp",
    "--file",
    "--color",
    "--sort",
}
_PATTERN_OPTIONS = {"--regexp", "--file"}


def _simple_commands(command: str) -> list[tuple[list[str], bool]]:
    """Splits a shell line into its simple commands.

    Args:
        command: The line Claude would run.

    Returns:
        Each command's words, redirections dropped, and whether it reads a pipe.

    Raises:
        ValueError: The line's quotes do not close.
    """
    lexer = shlex.shlex(command.replace("\\\n", " "), posix=True, punctuation_chars=_OPERATOR_CHARS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands: list[tuple[list[str], bool]] = []
    words: list[str] = []
    piped = skip_target = False
    for token in lexer:
        if not set(token) <= set(_OPERATOR_CHARS):
            if not skip_target:
                words.append(token)
            skip_target = False
        elif "<" in token or ">" in token:
            # ``2>&1``: the descriptor before the operator and the target after it are no arguments.
            if words and words[-1].isdigit():
                words.pop()
            skip_target = True
        else:
            commands.append((words, piped))
            words, skip_target = [], False
            piped = token.strip("\n") in ("|", "|&")
    commands.append((words, piped))
    return commands


def _paths(arguments: list[str]) -> list[str]:
    """Returns the paths an ``rg`` is given.

    An option this function does not know leaves its value among the paths, where it
    names no source file: the doubt refuses.

    Args:
        arguments: The words after ``rg``.

    Returns:
        The positional arguments, the pattern left out.
    """
    positional: list[str] = []
    pattern_given = False
    words = iter(arguments)
    for word in words:
        if word == "--":
            positional.extend(words)
        elif word.startswith("--"):
            name = word.split("=", 1)[0]
            pattern_given |= name in _PATTERN_OPTIONS
            if name in _VALUE_OPTIONS and "=" not in word:
                next(words, None)
        elif word.startswith("-") and len(word) > 1:
            letter = next((char for char in word[1:] if char in _VALUE_LETTERS), None)
            pattern_given |= letter in ("e", "f")
            if letter is not None and word.endswith(letter):
                next(words, None)
        else:
            positional.append(word)
    return positional if pattern_given else positional[1:]


def _walks_no_directory(command: str) -> bool:
    """Says whether every ``rg`` of a line reads a pipe or named source files only.

    Args:
        command: The line Claude would run.

    Returns:
        True when each one was read and none walks a directory.
    """
    try:
        commands = _simple_commands(command)
    except ValueError:
        return False
    for words, piped in commands:
        while words and _PREFIX_WORD.match(words[0]):
            words = words[1:]
        at = [index for index, word in enumerate(words) if word.rsplit("/", 1)[-1] == "rg"]
        if not at:
            continue
        if at != [0] or "--files" in words:
            return False
        if _FILTER_FLAGS.search(" ".join(words)):
            continue
        paths = _paths(words[1:])
        if not (all(_SOURCE_FILE.search(path) for path in paths) if paths else piped):
            return False
    return True


def main() -> None:
    """Block ``rg`` calls missing a type/glob filter."""
    try:
        input_data = json.load(sys.stdin)
    except Exception:
        print(json.dumps({"continue": True}))
        return

    if input_data.get("tool_name") != "Bash":
        print(json.dumps({"continue": True}))
        return

    command: str = input_data.get("tool_input", {}).get("command", "")
    scrubbed = _strip_quoted(command)

    if not _RG_CMD.search(scrubbed):
        print(json.dumps({"continue": True}))
        return

    if _META_FLAGS.search(scrubbed):
        print(json.dumps({"continue": True}))
        return

    if _FILTER_FLAGS.search(scrubbed):
        print(json.dumps({"continue": True}))
        return

    if _walks_no_directory(command):
        print(json.dumps({"continue": True}))
        return

    print(
        json.dumps(
            {
                "decision": "block",
                "reason": (
                    "BLOCKED: rg call missing a type/glob filter. "
                    "Without --type/--glob, rg scans tests/e2e/perf/.fixture/ "
                    "(~14 GB of binary media) and exhausts RAM (40 GB+ incident "
                    "2026-05-28). Add one of:\n"
                    "  -t py                       (Python files only)\n"
                    "  -g '*.py' -g '*.md'         (multi-extension glob)\n"
                    "  --type-not log              (exclude logs)\n"
                    "or name the source files to read.\n"
                    "See CLAUDE.md §'Search Safety' for the rule."
                ),
            }
        )
    )


if __name__ == "__main__":
    main()
