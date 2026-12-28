#!/usr/bin/env python3
"""Forbid French in the code, and forbid interface text from living in the code.

The operator's rule (2026-08-16): **the code contains no French** — identifiers,
class names (code AND CSS), file names, tool messages — **and no interface string
lives in the code**: the French a reader of the interface sees lives in the i18n
resources. This script is the half of the rule that is enforced rather than
remembered; it runs in `make check` and in CI.

Thirteen arms, each with its own scope, because "French" means a different thing
in a component than it does in a rule script that ASSERTS the French the app
renders:

1. **Strings** — over the shell's own sources (`design/src`, minus `src/i18n`), the
   two servers and the harness's `.mjs` tools: a string literal carrying an
   accent, or two French function words, is interface text left in the code. Over
   the harness's RULE SCRIPTS, only the hold LABELS are read (`check("…")`,
   `Journal("…")`) — those are the tool's own messages. The French a hold COMPARES
   is the app's rendered output and must stay French; no arm may ask it to change.
2. **Identifiers** — declared names (Python read through `ast`, TypeScript through
   its declaration keywords) over the same sources, the harness, `scripts/`,
   `personalscraper/` and `tests/` — the whole repository, in other words. A name
   that NAMES a frozen thing (`MAQUETTE`) inherits that thing's reason, and two
   tokens are read differently depending on where they sit (`TOKENS_BY_SCOPE`).
3. **File names** — every path SEGMENT, tracked or merely present, under
   `scripts/`, `personalscraper/` and `tests/`. This is the arm that
   keeps the rule alive for files created later, anywhere. `docs/` is NOT read:
   dated records keep the names they were written with, and rewriting a record
   would falsify it.
4. **Class names** — `class X` declarations, and the CSS classes the maquette
   DECLARES (`design/src/styles/*.css`). A class name is one name shared by four
   worlds, which is why it gets an arm of its own.
5. **Unread JavaScript** — a `.js` under the shell that every other arm's globs
   walk past. None is allowed there since the legacy engine was deleted; one
   turning up would be a scope silently emptying.
6. **`data-*` names** — an attribute name is a name someone chose, so it obeys
   the rule. The VALUES of the NAMING attributes (`data-part`, `data-region`,
   `data-tone`, `data-action`, `data-side`) do too: such a value is a
   structural name someone chose, so its words are asked of the dictionary
   (`french_only`) — body in `nofrench_values.py`. The ADDRESS attributes' values
   (`data-go`, `data-key`, `data-panel`, `data-page`, `data-mediasheet`,
   `data-resolve`, `data-follow`, `data-toast`, and anything whose value is a
   route, a title, a folder or a store datum) stay unread, because a page id
   is an address, not a name.
7. **Shell scripts** — every line a `.sh` prints is the tool speaking, and no
   arm read one at all until three all-French scripts turned up. Body in
   `nofrench_shell.py`, whose corpus no other arm reads.
8. **Dictionary** — a declared name built from a word French knows and English
   does not. Fail-soft when `aspell` is absent, and it SAYS so: absence must
   never read as cleanliness. Body in `nofrench_dictionary.py` — it is the one
   arm whose oracle comes from outside this repository.
9. **Custom-property names** — a `--token` name is a name someone chose, and
   arm 4 stopped at CSS *class* names, so seven French tokens sat under a green
   gate in both trees. Values are not read: those are data.
10. **Named-state ids** — `window.__go("acq-now-idle")` designates a scenario,
   so a state id is a NAME and not a value. Nothing read the state table until
   L10-bis: the French count went 51 → 2 during L01 and then stopped moving,
   with `system-panne` and `acq-follows-groupe` left behind under a green gate
   (B-036). Its corpus is CROSS-CHECKED against the recorded oracle, because
   ten of the eighty-seven ids are written in shapes a scan for a quoted
   literal never sees — one single-line entry and a family of nine built from
   a template — and an id the oracle drove that this arm cannot parse is
   refused rather than printed.
11. **Backend French** — the French literals under `personalscraper/`, docstrings
   included, counted and held to the `backend` baseline. A COUNTING
   ratchet: the code is English and the texts a user reads live in the translation
   layer (`personalscraper.i18n`), but hundreds were written in place before it
   existed, so the figure may go down and is refused going up. A
   `# french-ok: <reason>` pragma licenses its line; a bare one licenses nothing.
   Body in `nofrench_backend.py`.
12. **Backend text sinks** — the places `personalscraper/` shows literal text to a
   user (CLI output, `help=`/`prompt=` keywords, a command's docstring help) that
   are not fed by `t(...)` / `t_code(...)`, counted and held to the
   `backend_sinks` baseline. English inline text is invisible to arm 11, so this
   is the arm that makes « every user text goes through the layer » measurable.
   Body in `nofrench_backend.py`.
13. **Backend structured texts** — the data a command shows LATER, which arm 12
   cannot see because the text is built far from the `echo`: a `message=`,
   `detail=`, `description=`, `reason=` or `title=` keyword, or the argument of a
   `details.append(...)` / `warnings.append(...)`, holding a text literal of two
   words or more that is not carried by `t(...)` / `t_code(...)`, counted and held
   to the `backend_structured` baseline. Not counted: `i18n/`, `http_v1/`, the
   `app/**/refusals.py` modules, log calls, an exception's `raise` and a model's
   `Field(...)` — developer or never-shown text. Body in `nofrench_backend.py`.

Each arm also reports how much it READ, and an arm that read nothing is itself a
violation: a scope that silently empties — a renamed directory, a glob that stops
matching — otherwise announces « no violation » with perfect confidence while
measuring nothing.

Every exception CITES its reason. The CSS-class exceptions are read from
`webui/regions.json`'s `$vocabulary` — the maquette's own record, so
there is no second copy of those reasons to drift — and this script refuses to run
if an entry there carries no reason. The other exceptions are the dictionaries
below, each entry a token mapped to why it stays.

A line may also carry an inline pragma for the string arm:

    print("recherches: 3")  # french-ok: the prototype's own data key

The reason after the colon is mandatory: a pragma with nothing after it is itself
a violation, because a permission nobody justified is indistinguishable from an
oversight.
"""

from __future__ import annotations

import ast
import io
import json
import re
import subprocess
import sys
import token as token_kinds
import tokenize
import unicodedata
from pathlib import Path
from _repo_paths import DESIGN_SRC

# The lexicon and the helpers that read it live beside this file: the arms are
# the questions, and those are the words the questions are asked in.
#
# ONLY the two files whose French IS their subject. This set does not mean « part
# of the guard » — it means « unreadable by the guard », and a file in it is not
# examined by arms 1 or 2 ever again. Adding a file
# here is emptying a scope by hand, and it needs a better reason than convenience.
SELF = {Path(__file__).name, "nofrench_lexicon.py"}

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nofrench_lexicon import *  # noqa: E402, F403
from nofrench_scan import (  # noqa: E402
    TS_DECLARATION,
    code_only,
    inside_quotes,
    pragma_on,
    python_declarations,
    python_string_literals,
    script_string_literals,
)

# The backend's three counting ratchets.
from nofrench_backend import (  # noqa: E402
    check_backend_french,
    check_backend_sinks,
    check_backend_structured,
)

# The custom-property arm and the stylesheet machinery arm 4 borrows — see that module's header.
from nofrench_css import (  # noqa: E402
    CSS_SELECTOR,
    allowed_class,
    check_custom_properties,
    css_allowlist,
    declared_css_classes,
)

# The VALUE half of arm 6 — see that module's header for the seam, the five
# spellings a value takes and why the attribute list is shared with the markup
# guard rather than copied.
from nofrench_values import (  # noqa: E402
    check_data_attributes,
    check_named_values,
)

# The named-state table, which no arm read until L10-bis. One arm, one
# file, the seam every other arm here was split on. See its header for why the
# corpus is cross-checked against the recorded oracle rather than parsed once.
from nofrench_states import check_state_identifiers  # noqa: E402

# The one oracle from outside this repository. See its header.
from nofrench_dictionary import check_dictionary  # noqa: E402

# The only arm whose corpus is the shell. See its header.
from nofrench_shell import check_shell_scripts  # noqa: E402
from nofrench_lexicon import (  # noqa: E402
    walk,
    FRENCH_TOKENS,
    FROZEN_IDENTIFIERS,
    FROZEN_PATH_SEGMENTS,
    HARNESS,
    MAQUETTE,
    REGIONS,
    ROOT,
    SCRIPTS,
    SHELL,
    deaccent,
    french_tokens_in,
    french_tokens_in_flat,
    has_accent,
    read,
    relative,
    scope_of,
    split_identifier,
    tracked_paths,
)

# ── arm 1: strings ───────────────────────────────────────────────────────────
#
# A string is read as a STRING, never as a span between two quote characters: an
# apostrophe inside a comment (« the panel's own vocabulary ») closes nothing,
# and a scanner that thinks it does reports the comment's prose as a literal.
# Python is read through `tokenize`, which is exact; TypeScript through the small
# scanner below, which tracks comments, strings and templates.

HOLD_LABEL = re.compile(
    r"""(?:\bcheck|\bJournal|\bjournal\.check)\(\s*[frbuFRBU]{0,2}"""
    r"""(?P<q>'''|\"\"\"|'|")"""
    r"""(?P<body>(?:\\.|(?!(?P=q))[^\\])*)(?P=q)""",
    re.S,
)

# The text between two tags. Interface copy in JSX carries no quotes at all, so
# a scanner that only reads string literals walks straight past the very thing
# arm 1 exists to find: `<p>Réglages du système</p>` is not a literal.
JSX_TEXT = re.compile(r">([^<>{}]+)<")


def remedy(path: Path) -> str:
    """Returns where this file's French is supposed to go instead.

    Args:
        path: The file the violation was found in.

    Returns:
        The sentence the violation ends with. A `scripts/` tool has no i18n
        bundle to be sent to, and telling its author to put a message in the
        front-end's resource file would be advice nobody can follow.
    """
    if scope_of(path) in {"repository tools", "harness tools", "harness"}:
        return "a developer tool speaks English"
    return "interface text belongs in design/src/i18n/fr.json"


def check_strings(violations: list[str]) -> None:
    """Runs the string arm over the shell, the servers and the hold labels."""
    # `design/src/harness/` joins the harness's scope for THIS arm: it is the
    # instrument's own chrome, in the operator's language, shipping nowhere, and
    # the French a harness ASSERTS is the app's output. Its identifiers stay held
    # by arm 2. The line dies with the directory.
    strict: list[Path] = [
        p
        for p in walk(SHELL, "*")
        if p.is_file()
        and p.suffix in {".ts", ".tsx"}
        and "i18n" not in p.parts
        and p.relative_to(SHELL).parts[0] != "harness"
        # A test asserts the French the application renders.
        and ".test." not in p.name
    ]
    strict += maquette_servers()
    strict += sorted(walk(HARNESS, "*.mjs", recursive=False))
    # The repository's own tools speak to a DEVELOPER, so they speak English.
    # (The `personalscraper` CLI is a different case entirely: it speaks to the
    # OPERATOR, in French, and it is interface — no arm reads it.)
    # This file is the one exception the arm makes for itself: its French IS its
    # subject — the lexicon is a list of French words, and pragmas on a word list
    # would say nothing a reader does not already see.
    # `rglob`, not `glob`: a scope is checked the same way a name is. A glob one
    # level deep once read none of the nine tools that sat in `scripts/ops/`
    # (deleted 2026-08-20 — a dated one-shot from May), and reported no
    # violation about a directory it had never opened.
    # This file and its lexicon are the two the arm excepts for itself: their
    # French IS their subject — a list of French words cannot be written in
    # English, and pragmas on a word list would say nothing a reader does not
    # already see.
    strict += [p for p in sorted(walk(SCRIPTS, "*.py")) if p.name not in SELF]
    for path in sorted(strict):
        source = read(path)
        lines = source.splitlines()
        literals = python_string_literals(source) if path.suffix == ".py" else script_string_literals(source)
        examined[f"string literals / {scope_of(path)}"] += len(literals)
        for line_no, body in literals:
            reason = offending_string(body)
            if not reason:
                continue
            cited = pragma_on(lines, line_no)
            if cited:
                continue
            if cited == "":
                violations.append(f"{relative(path)}:{line_no}: a french-ok pragma citing no reason permits nothing")
                continue
            violations.append(
                f"{relative(path)}:{line_no}: French string literal ({reason}) — {remedy(path)}: {body[:60]!r}"
            )

        # The text BETWEEN two tags. Interface copy in JSX carries no quotes,
        # so the literal scan above walks straight past the commonest shape of
        # the very thing this arm exists to find.
        if path.suffix == ".tsx":
            for match in JSX_TEXT.finditer(source):
                text = match.group(1)
                if not text.strip():
                    continue
                examined["rendered text / shell"] += 1
                reason = offending_string(text)
                if not reason:
                    continue
                line_no = source.count("\n", 0, match.start()) + 1
                if pragma_on(lines, line_no):
                    continue
                violations.append(
                    f"{relative(path)}:{line_no}: French text rendered from the "
                    f"code ({reason}) — {remedy(path)}: {text.strip()[:60]!r}"
                )

    for path in sorted(walk(HARNESS, "*.py", recursive=False)):
        source = read(path)
        lines = source.splitlines()
        for match in HOLD_LABEL.finditer(source):
            examined["hold labels / harness"] += 1
            line_no = source.count("\n", 0, match.start()) + 1
            reason = offending_string(match.group("body"), quoting_allowed=True)
            if not reason:
                continue
            if pragma_on(lines, line_no):
                continue
            violations.append(
                f"{relative(path)}:{line_no}: French hold label ({reason}) — a "
                f"hold's label is the tool's own message: "
                f"{match.group('body')[:60]!r}"
            )


# ── arm 2: identifiers ───────────────────────────────────────────────────────


def check_identifiers(violations: list[str]) -> None:
    """Runs the identifier arm over the shell, the servers, the harness, the tools."""
    python = (
        maquette_servers()
        + sorted(walk(HARNESS, "*.py", recursive=False))
        + [p for p in sorted(walk(SCRIPTS, "*.py")) if p.name not in SELF]
        + sorted(walk((ROOT / "personalscraper"), "*.py"))
        + sorted(walk((ROOT / "tests"), "*.py"))
    )
    for path in python:
        source = read(path)
        declarations = python_declarations(source)
        examined[f"declared identifiers / {scope_of(path)}"] += len(declarations)
        for name, line_no in declarations:
            if name in FROZEN_IDENTIFIERS:
                continue
            hits = french_tokens_in(name, relative(path))
            if hits or has_accent(name):
                violations.append(
                    f"{relative(path)}:{line_no}: French identifier {name!r} ({', '.join(hits) or 'accented'})"
                )

    web = [p for p in walk(SHELL, "*") if p.is_file() and p.suffix in {".ts", ".tsx"}]
    web += sorted(walk(HARNESS, "*.mjs", recursive=False))
    for path in sorted(web):
        if "i18n" in path.parts:
            continue
        source = read(path)
        for match in TS_DECLARATION.finditer(source):
            examined[f"declared identifiers / {scope_of(path)}"] += 1
            name = match.group("name")
            if name in FROZEN_IDENTIFIERS:
                continue
            hits = french_tokens_in(name, relative(path))
            if hits or has_accent(name):
                line_no = source.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{relative(path)}:{line_no}: French identifier {name!r} ({', '.join(hits) or 'accented'})"
                )


# ── arm 3: file names ────────────────────────────────────────────────────────


def check_file_names(violations: list[str]) -> None:
    """Runs the file-name arm over every tracked path segment."""
    seen: set[tuple[str, str]] = set()
    for path in tracked_paths():
        for segment in path.split("/"):
            examined["path segments / repository"] += 1
            stem = segment.rsplit(".", 1)[0] if "." in segment else segment
            # Frozen TOKENS, not frozen segments: `maquette` stays wherever it
            # appears — the directory, `extract-maquette-css.py`, the extracted
            # stylesheets — and each of those would otherwise need its own
            # entry, which is how an allowlist grows without anyone deciding.
            hits = [h for h in french_tokens_in(stem, path) if h not in FROZEN_PATH_SEGMENTS]
            if not (hits or has_accent(segment)):
                continue
            key = (segment, ", ".join(hits))
            if key in seen:
                continue
            seen.add(key)
            violations.append(f"{path}: French path segment {segment!r} ({', '.join(hits) or 'accented'})")


# ── arm 4: class names ───────────────────────────────────────────────────────


def check_class_names(violations: list[str]) -> None:
    """Runs the class-name arm over code classes and declared CSS classes."""
    allowed = css_allowlist()

    for path in maquette_servers() + sorted(walk(HARNESS, "*.py", recursive=False)):
        tree = ast.parse(read(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                examined["class names / python"] += 1
                hits = french_tokens_in(node.name, relative(path))
                if hits or has_accent(node.name):
                    violations.append(
                        f"{relative(path)}:{node.lineno}: French class name "
                        f"{node.name!r} ({', '.join(hits) or 'accented'})"
                    )

    code_class = re.compile(r"\bclass\s+(?P<name>[A-Za-z_$][\w$À-ɏ]*)")
    typescript = [p for p in walk(SHELL, "*") if p.is_file() and p.suffix in {".ts", ".tsx"}]
    for path in sorted(typescript):
        source = read(path)
        for match in code_class.finditer(source):
            examined["class names / typescript"] += 1
            name = match.group("name")
            hits = french_tokens_in(name, relative(path))
            if hits or has_accent(name):
                line_no = source.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{relative(path)}:{line_no}: French class name {name!r} ({', '.join(hits) or 'accented'})"
                )

    # THE MAQUETTE'S STYLESHEETS, ALL OF THEM. This read `refonte.html` alone,
    # which was the whole of the prototype's CSS until L07 converted it — the
    # fragment is gone, and the classes that remain declared live in
    # the base layer and in the harness sheet. The arm went vacuous on the day the
    # last rule left, and refused itself: « its scope is empty, so its `no
    # violation` means nothing » is this guard working, not failing.
    maquette_styles = sorted(walk((DESIGN_SRC / "styles"), "*.css", recursive=False))
    for path in maquette_styles:
        if not path.is_file():
            continue
        source = read(path)
        declared = declared_css_classes(source)
        # REGISTERED UNCONDITIONALLY. Guarding this with `if declared:` is what
        # a scope needs in order to disappear quietly, and a scope that
        # disappears is exactly what the vacuity check exists to catch: move
        # `src/styles/` one directory down and the glob stops matching, the
        # counter stays at zero, and the arm reports « no violation » over a
        # tree it never opened.
        examined["declared CSS classes / maquette"] += len(declared)
        for name, line_no in declared.items():
            if allowed_class(name, allowed):
                continue
            hits = french_tokens_in_flat(name)
            if hits or has_accent(name):
                violations.append(
                    f"{relative(path)}:{line_no}: French CSS class {name!r} "
                    f"({', '.join(hits) or 'accented'}) — a class name is one "
                    "name shared by four worlds"
                )


def check_unread_javascript(violations: list[str]) -> None:
    """Refuses a `.js` under the shell that no arm reads.

    Every arm above globs `.ts`/`.tsx`, so a JavaScript file under
    `design/src/` is examined by none of them. One file was allowed there —
    the legacy engine, moved byte for byte, whose French identifiers predated
    the rule — and it is deleted, so the allowance went with it. A NEW `.js`
    would be new code, in the one scope where nobody is looking.

    WHAT IT EXAMINES IS EVERY FILE UNDER THE SHELL, each asked whether it is
    JavaScript: counting only the `.js` files found would count zero on the
    tree this arm wants, and read as a scope never opened.

    Args:
        violations: The accumulator every arm appends to.
    """
    walked = [path for path in walk(SHELL, "*") if path.is_file()]
    for path in sorted(path for path in walked if path.suffix == ".js"):
        violations.append(
            f"{relative(path)} is JavaScript under the shell, which no arm reads — write it in TypeScript"
        )
    examined["unread javascript / shell"] += len(walked)


# The arms, in the order the module's docstring names them.
ARMS: tuple[tuple[object, str], ...] = (
    (check_strings, "Strings"),
    (check_identifiers, "Identifiers"),
    (check_file_names, "File names"),
    (check_class_names, "Class names"),
    (check_unread_javascript, "Unread JavaScript"),
    (check_data_attributes, "`data-*` names"),
    (check_shell_scripts, "Shell scripts"),
    (check_dictionary, "Dictionary"),
    (check_custom_properties, "Custom-property names"),
    (check_state_identifiers, "Named-state ids"),
    (check_backend_french, "Backend French"),
    (check_backend_sinks, "Backend text sinks"),
    (check_backend_structured, "Backend structured texts"),
)


def main(argv: list[str] | None = None) -> int:
    """Runs every arm in `ARMS` and reports every violation.

    Args:
        argv: The command line, defaulting to `sys.argv[1:]`. With `--counts`
            the examined ledger is printed one line per counter instead of the
            success line — ACC-12 greps that output for the naming-value
            count, because a gate proves what it READS, not what it exits.

    Returns:
        1 when anything was found, 0 otherwise.
    """
    counts_only = "--counts" in (sys.argv[1:] if argv is None else argv)
    violations: list[str] = []
    for arm, _ in ARMS:
        arm(violations)
    for what, count in examined.items():
        if count == 0:
            violations.append(
                f"the arm reading {what} examined NOTHING — its scope is empty, so its « no violation » means nothing"
            )
    if violations:
        print("no-French guardrail violations:", file=sys.stderr)
        for violation in violations:
            print(f"  {violation}", file=sys.stderr)
        print(
            f"\n{len(violations)} violation(s). The rule: the code is English "
            "(identifiers, class names, file names, tool messages); the French "
            "a reader of the interface sees lives in the i18n resources.",
            file=sys.stderr,
        )
        return 1
    if counts_only:
        for what, count in examined.items():
            print(f"{count} {what}")
        # The ratchets' figures are not « read » counts: they are the held
        # numbers, and a baseline is compared against these lines.
        for what, count in exempted.items():
            print(f"{count} {what} (counted, held to its baseline)")
        return 0
    print(
        f"no-French guardrail: {len(ARMS)} arms ("
        + ", ".join(label for _, label in ARMS)
        + "), no violation — read "
        + ", ".join(f"{count} {what}" for what, count in examined.items())
    )
    # Named out loud, every run. The operator ACCEPTED this French; what must
    # never happen again is it being invisible.
    for what, count in exempted.items():
        print(f"  exempt, counted, not refused: {count} {what}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
