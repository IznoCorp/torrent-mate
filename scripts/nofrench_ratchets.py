#!/usr/bin/env python3
"""The two arms that COUNT French rather than refuse it.

SPLIT OUT OF `check-no-french.py`, which arm 13 pushed past the 1 000-line
block. The seam is not arbitrary. The other arms REFUSE French; these two do
something categorically different — they measure what no arm refuses, so it is
never mistaken for coverage. The French a test asserts is the app's own
rendered output and is legitimate, but it may not GROW: its baseline lives in
`scripts/french-exemption-baseline.json`. The shell markup's text is read by no
arm, and is named every run.

An exemption nobody counts is indistinguishable from an oversight — which is
exactly how 842 French strings once sat under a green gate.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from _repo_paths import DESIGN

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nofrench_lexicon import (
    walk,
    ROOT,
    examined,
    exempted,
    offending_string,
    read,
    relative,
)
from nofrench_scan import (
    python_string_literals,
)


# The shell's markup: text nodes and the labels a reader hears, once the
# comments, scripts and styles are taken out.
SHELL_MARKUP = DESIGN / "index.html"
MARKUP_NOISE = re.compile(r"<!--.*?-->|<(script|style)\b.*?</\1>", re.S | re.I)
MARKUP_TEXT = re.compile(r">([^<>]*[^\s<>][^<>]*)<")
MARKUP_LABEL = re.compile(r'\s(?:aria-label|alt|title|placeholder)="([^"]+)"')


def shell_markup_strings(source: str) -> list[str]:
    """Returns what the shell's markup shows or says to a reader.

    Args:
        source: The text of `design/index.html`.

    Returns:
        Each text node and each spoken label, whitespace-trimmed.
    """
    body = MARKUP_NOISE.sub("", source)
    return [text.strip() for text in MARKUP_TEXT.findall(body) + MARKUP_LABEL.findall(body)]


def check_shell_markup_text(violations: list[str]) -> None:
    """Names, every run, the shell markup's text that no arm reads (B-390).

    THE MARKUP STAYS IN `index.html` BY DECISION (`app/entry.ts`): the splash
    must paint before the bundle runs, and `serve.py` extracts the sign-in gate
    as the design host's own page. Its copy is therefore outside `fr.json` and
    outside every arm — the Strings arm is rooted on `design/src`, the `data-*`
    arm reads attributes. A green run once stood as evidence that the file's
    French was allowed when no arm had read it; the count says which it is.

    Args:
        violations: The accumulator every arm appends to. Nothing is added:
            this arm measures, and the measurement is its whole output.
    """
    exempted["strings read by no arm / design/index.html (markup, app/entry.ts)"] = len(
        shell_markup_strings(read(SHELL_MARKUP))
    )


def check_test_prose(violations: list[str]) -> None:
    """Reads the French in `tests/`, counts it, and refuses it growing.

    UNREAD AND UNCOUNTED, which is the worst of the two states. CLAUDE.md is
    unambiguous that docstrings are English and that a tool's messages are
    English — and no arm opened `tests/` for strings at all, so 413 French
    literals sat there while the gate reported no violation and no counter
    named the scope. `personalscraper/`'s French has a documented carve-out
    (the CLI speaks to the operator, in French); `tests/` has none.

    Translating them is a separate piece of work — 159 docstrings and 110
    assertion messages, each of which has to be read to be moved. What must not
    wait is the invisibility: an unread scope reports « no violation » about a
    place it never opened, and that is how every hole this file has had began.

    So the scope is read, published, and RATCHETED: it may shrink, never grow.
    A new French docstring in a test is refused today; the existing ones are a
    declared debt with a number attached.

    Args:
        violations: The accumulator every arm appends to.
    """
    french = 0
    for path in sorted(walk((ROOT / "tests"), "*.py")):
        source = read(path)
        literals = python_string_literals(source)
        examined["string literals / tests"] += len(literals)
        french += sum(1 for _, body in literals if offending_string(body))
    exempted["french strings / tests"] = french

    baseline_path = ROOT / "scripts" / "french-exemption-baseline.json"
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))["tests"]
    except (OSError, ValueError, KeyError):
        violations.append(
            f"{relative(baseline_path)} has no `tests` baseline — the scope "
            "would be read and counted, and still free to grow"
        )
        return
    if french > baseline:
        violations.append(
            f"the French in `tests/` GREW: {french} strings against a baseline "
            f"of {baseline}. Docstrings and tool messages are English "
            f"(CLAUDE.md §Language) — write the new one in English, or lower "
            f"the baseline in {relative(baseline_path)} deliberately."
        )
