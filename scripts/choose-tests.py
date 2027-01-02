#!/usr/bin/env python3
"""Choose the Python tests a CI run must execute, and split them into shards.

`.github/workflows/ci.yml` calls this in its `test-plan` job. On a pull request it runs only
the tests in relation with the change; on a push to develop, on a pull request into `prod` or
`main`, on a pull request carrying the `full-suite` label, or whenever it cannot tell, it runs
the whole suite, split into shards balanced on measured times
(the nightly run's mean seconds, kept by the `times` command; `scripts/test-durations.json`
for a file no night has measured). Its plan is one line in the log, saying which folders ran and why, or
« whole suite: <the path that forced it> ».

The map, from a touched path to test files:

- `personalscraper/<pkg>/…` ⇒ `tests/<pkg>/`, `tests/unit/<pkg>/`, every test file that imports
  `personalscraper.<pkg>` (`app` and `api` are namespaces: the key is `app.<sub>`, `api.<sub>`),
  and the entry-point tests (`tests/cli`, `tests/commands`, `tests/app_e2e`, and every file that
  imports `personalscraper.cli`, `cli_app`, `commands` or the composition root): they reach the
  code through a CliRunner or a subprocess, which no import shows.
- `tests/…/test_x.py` ⇒ the folder holding it; any other file under `tests/<dir>/` ⇒ `tests/<dir>/`.
- `docs/**` and `*.md`, `webui/**`, `contract/**` ⇒ the test files whose string constants name
  that top directory or the file's name.
- Anything else ⇒ the whole suite (`FAIL_CLOSED`, the destroying modules of `DESTROYING`, and
  any path the map does not know).

A test file's imports are its own `personalscraper` imports (and every string constant shaped
`personalscraper.<name>`, which catches `monkeypatch`/`patch` targets), those of every
`conftest.py` between it and `tests/` (the root one excluded: it is every test's scaffolding),
and those of the `tests.*` helper modules it imports, followed inside `tests/` only.

ITS LIMIT, accepted (the auditor, 2026-12-23): the rule reads DIRECT imports. A test that
reaches a package only THROUGH another package is not selected, nor one that imports a
module by a name computed at run time, nor one that reads a data file by a path built from
pieces naming neither its directory nor its file. Such a red shows on develop's whole run
after the merge, where it is fixed at once, and `scripts/promote.sh` refuses to deploy a
commit whose whole run is not green. A transitive closure is no answer: through `cli`,
`commands` and the composition root every package reaches 37 of the 51 others.

The chooser is FAIL-CLOSED ON ITSELF: a crash, an unreadable diff, an empty diff, or a diff
that selects no test file while touching something other than docs, all run the whole suite.
Only a diff of docs alone may run nothing.

The CLI:

    choose-tests.py plan --out <dir> [--event E] [--base-ref R] [--labels a,b] [--base SHA --head SHA]
    choose-tests.py near [--base origin/develop] [--run]
    choose-tests.py durations --out scripts/test-durations.json <junit.xml>...

A label event plans like any other: one of the labels that change what the CI must do replaces
the head's run (ci.yml's concurrency cancels it), and any other label's run stands down before
this chooser is called, on the proof `scripts/ci-label-proof.py` reads.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import runpy
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DURATIONS = Path(__file__).with_name("test-durations.json")
# The whole suite in eight parallel shards: the slowest of four took 13 minutes (2026-12-31).
WHOLE_SHARDS = 8
# `near`: a changed module imported by more test files than this keeps only its namesakes.
NEAR_CAP = 6
# A related run longer than this many measured seconds is split too, up to WHOLE_SHARDS.
SHARD_SECONDS = 240.0
# How many nights a file's seconds are averaged over: a runner may be twice as slow as another.
NIGHTS = 5
# A test slower than this is named; slower than the second, it needs a reason in `SLOW_TESTS`.
SLOW_SECONDS = 30.0
TOO_SLOW_SECONDS = 60.0
# A file is named when it takes more than twice its mean, by at least this much.
DOUBLED_BY_SECONDS = 5.0
SLOW_TESTS = Path(__file__).with_name("slow-tests.json")
FULL_SUITE_LABEL = "full-suite"
# The repository variable that puts the whole suite back on every run, without a pull request.
WHOLE_SUITE_VARIABLE = "CI_WHOLE_SUITE"
# A pull request into these bases runs the whole suite: a hotfix into production is
# deployed by its own merge, so its own run is the whole run the deployment reads.
WHOLE_BASES = ("prod", "main")

# Touched ⇒ whole suite. A prefix ending in « / » covers a directory; any other entry is one path.
FAIL_CLOSED = (
    "pyproject.toml",
    "uv.lock",
    "Makefile",
    ".github/",
    "scripts/",
    "hooks/",
    "config.example/",
    "personalscraper/core/",
    "personalscraper/conf/",
    "personalscraper/app/__init__.py",
    "personalscraper/api/__init__.py",
    # Imported by the root conftest for every test: no import of a test file shows them.
    "personalscraper/i18n/",
    "personalscraper/app/torrent_session.py",
    "personalscraper/app/acquisition/search_cache.py",
    "tests/__init__.py",
    "tests/_doubles/",
    "tests/fixtures/",
)

# The modules that delete, move over or replace media, a download's data, the library or the
# user's config: touched ⇒ whole suite, whether or not the author added the `full-suite` label.
# `tests/scripts/test_choose_tests.py` greps `personalscraper/` for every destroying call, and
# fails on a file that is neither covered here (or by FAIL_CLOSED) nor in LEFT_OUT.
DESTROYING = (
    "personalscraper/app/jobs/old_traces.py",
    # The pipeline that moves the library, by package (the auditor, 2026-12-23: the list errs wide).
    "personalscraper/dispatch/",
    "personalscraper/ingest/",
    "personalscraper/sorter/",
    "personalscraper/process/",
    "personalscraper/enforce/",
    "personalscraper/scraper/",
    "personalscraper/verify/",
    "personalscraper/maintenance/",
    "personalscraper/trailers/",
    "personalscraper/app/maintenance/",
    # The acts asked by hand that waited their turn: deletions, quarantines, abandons.
    "personalscraper/app/acts/",
    "personalscraper/app/tunnels/",
    "personalscraper/app/trackers/",
    "personalscraper/commands/library/",
    # The deletion of a medium, and what decides it.
    "personalscraper/app/library/deletion.py",
    # Makes and marks the category folders, on which Plex lets go of what left them.
    "personalscraper/app/library/category_folders.py",
    "personalscraper/app/library/deleting.py",
    "personalscraper/app/library/copies.py",
    "personalscraper/app/library/episode_copies.py",
    "personalscraper/app/library/rescrape.py",
    # A media folder moved to another category of its disk, with its seeding records and its index rows.
    "personalscraper/app/library/refiling.py",
    # An episode file renamed with its companions.
    "personalscraper/app/library/episode_moves.py",
    "personalscraper/app/library/episode_correction.py",
    "personalscraper/app/library/new_show.py",
    "personalscraper/app/handover/carry.py",
    "personalscraper/indexer/deletion.py",
    "personalscraper/indexer/outbox/_apply.py",
    "personalscraper/app/supervisor/hold.py",
    "personalscraper/http_v1/routes/library.py",
    "personalscraper/http_v1/routes/media.py",
    "personalscraper/http_v1/routes/staging.py",
    "personalscraper/http_v1/routes/maintenance.py",
    # A torrent deleted with its data, and what decides it.
    "personalscraper/api/torrent/qbittorrent.py",
    "personalscraper/api/torrent/_contracts.py",
    "personalscraper/acquire/delete_authority.py",
    "personalscraper/acquire/obligations.py",
    "personalscraper/acquire/client_comparison.py",
    "personalscraper/acquire/restored_store.py",
    "personalscraper/acquire/entry_tracker.py",
    "personalscraper/acquire/entry_settlement.py",
    "personalscraper/acquire/file_footprint.py",
    "personalscraper/acquire/preprod_purge.py",
    "personalscraper/acquire/_reswitch.py",
    "personalscraper/acquire/_cross_seed_injection.py",
    "personalscraper/acquire/publication.py",
    "personalscraper/app/jobs/seed_purge.py",
    "personalscraper/commands/seed.py",
    "personalscraper/http_v1/routes/downloads.py",
    "personalscraper/http_v1/routes/cross_seed.py",
    # The undo of the reprise: it replaces or removes the stores that hold the seed obligations.
    "personalscraper/app/reprise/aside.py",
    # The user's config, and the Plex library.
    "personalscraper/commands/init_config.py",
    "personalscraper/app/configuration/save.py",
    "personalscraper/api/plex.py",
)

# Files holding a destroying call that touches no media, download data, library or config.
LEFT_OUT = {
    "personalscraper/api/metadata/_omdb_quota.py": "state file: sets its own corrupt quota file aside",
    "personalscraper/app/history/passages.py": "marker files of the passage history",
    "personalscraper/app/idempotency/service.py": "its own draft file",
    "personalscraper/app/notifications/push_memory.py": "state file of the push memory",
    "personalscraper/app/supervisor/supervisor.py": "the watch trigger sentinel",
    "personalscraper/app/supervisor/sweeps.py": "atomic write and prune of its own sweep records",
    "personalscraper/app/supervisor/worker.py": "the kill marker",
    "personalscraper/http_v1/models/downloads.py": "a request model naming the delete-with-data flag",
}

# Reach the code through a CliRunner or a subprocess: they join every `personalscraper/` change.
ENTRY_FOLDERS = ("tests/cli/", "tests/commands/", "tests/app_e2e/")

# The tests a browser plays: their own CI job runs them, and every one is deselected in a shard.
BROWSER_TESTS = "tests/app_e2e/"
ENTRY_KEYS = frozenset({"cli", "cli_app", "commands", "app.composition", "app.services", "__main__"})

# The cheap cross-cutting pins, on every run that runs anything: the architecture rules, the
# enforce rules, and the tests pinning counts (reason codes, catalogues, events, the contract).
PINS = (
    "tests/architecture/",
    "tests/enforce/",
    "tests/reports/",
    "tests/unit/i18n/",
    "tests/event_bus/test_pipeline_events.py",
    "tests/http_v1/test_contract_conformance.py",
    "tests/http_v1/test_rights_table.py",
    "tests/http_v1/test_event_rights.py",
)

NAMESPACES = ("app", "api")
# Top directories read as data by tests, mapped by the string constants that name them.
DATA_DIRS = ("docs", "webui", "contract")
PACKAGE = "personalscraper"


@dataclass(frozen=True)
class Change:
    """One line of the diff.

    Attributes:
        status: Git's status letter (`A`, `M`, `D`, `T`…); a rename arrives as `D` + `A`.
        path: The repository-relative path.
    """

    status: str
    path: str


@dataclass(frozen=True)
class Reach:
    """What one test file reaches.

    Attributes:
        keys: The package keys it imports (`indexer`, `app.store`, `cli`…).
        strings: Its string constants, docstrings excluded.
        helpers: The helper files under `tests/` it imports, directly or through another helper
            or a conftest (repository-relative).
    """

    keys: frozenset[str]
    strings: frozenset[str]
    helpers: frozenset[str] = frozenset()


@dataclass
class Plan:
    """What a run executes.

    Attributes:
        mode: `whole`, `related` or `none`.
        reason: Why: the path that forced the whole suite, or the paths the selection follows.
        files: The selected test files (`related`), sorted.
    """

    mode: str
    reason: str
    files: list[str] = field(default_factory=list)

    def line(self) -> str:
        """The plan in one line of the log.

        Returns:
            « whole suite: … », « related: <folders> — because … », or « no Python test … ».
        """
        if self.mode == "whole":
            return f"whole suite: {self.reason}"
        if self.mode == "none":
            return f"no Python test in relation with this change: {self.reason}"
        return f"related: {', '.join(folders(self.files))} — because {self.reason}"


def folders(files: Iterable[str]) -> list[str]:
    """The folders of a selection, each with its file count.

    Args:
        files: Test file paths.

    Returns:
        One `<folder> (<n>)` per directory, sorted.
    """
    counts: dict[str, int] = {}
    for path in files:
        parent = str(PurePosixPath(path).parent)
        counts[parent] = counts.get(parent, 0) + 1
    return [f"{folder} ({n})" for folder, n in sorted(counts.items())]


def _covered(path: str, prefixes: Sequence[str]) -> str | None:
    """The entry of `prefixes` covering `path`, if one does.

    Args:
        path: A repository-relative path.
        prefixes: Directory prefixes (ending in « / ») or exact paths.

    Returns:
        The covering entry, or None.
    """
    for entry in prefixes:
        if (entry.endswith("/") and path.startswith(entry)) or path == entry:
            return entry
    return None


def _is_doc(path: str) -> bool:
    """Whether a path is documentation: under `docs/` or a Markdown file.

    Args:
        path: A repository-relative path.

    Returns:
        True for docs.
    """
    return path.startswith("docs/") or path.endswith(".md")


def _package_key(path: str) -> str | None:
    """The package key a `personalscraper/` path belongs to.

    Args:
        path: A path under `personalscraper/`.

    Returns:
        `<pkg>`, or `app.<sub>` / `api.<sub>` in the namespaces; None for a top-level module.
    """
    parts = PurePosixPath(path).parts[1:]
    if len(parts) < 2:
        return None
    if parts[0] in NAMESPACES:
        return f"{parts[0]}.{PurePosixPath(parts[1]).stem}"
    return parts[0]


def _under(index: dict[str, Reach], prefix: str) -> set[str]:
    """The indexed test files under a directory prefix, or the file itself.

    Args:
        index: The test files.
        prefix: A directory ending in « / », or a file path.

    Returns:
        The matching test files.
    """
    return {path for path in index if path == prefix or (prefix.endswith("/") and path.startswith(prefix))}


def _reaches(test: Reach, key: str) -> bool:
    """Whether a test file imports the package key, or the bare namespace holding it.

    Args:
        test: The test file.
        key: A package key.

    Returns:
        True when it does.
    """
    return key in test.keys or (key.split(".")[0] in NAMESPACES and key.split(".")[0] in test.keys)


def _readers(index: dict[str, Reach], path: str) -> set[str]:
    """The test files whose string constants name a data path's file name or a directory holding it.

    Args:
        index: The test files.
        path: The touched data path.

    Returns:
        The readers.
    """
    name = PurePosixPath(path).name

    def names(text: str) -> bool:
        # The file's own name, or a directory holding it (`docs`, `docs/reference`, `webui/design/`).
        directory = text.strip("/")
        if directory and path.startswith(f"{directory}/"):
            return True
        return name in text

    return {test for test, info in index.items() if any(names(text) for text in info.strings)}


def choose(
    changes: Sequence[Change],
    index: dict[str, Reach],
    *,
    event: str = "pull_request",
    base_ref: str = "develop",
    labels: Sequence[str] = (),
    switch: str = "",
) -> Plan:
    """The tests in relation with a change: a pure function of the diff and the test index.

    Args:
        changes: The diff, one Change per path (a rename as its deletion and its addition).
        index: Every test file, repository-relative path to what it reaches.
        event: The CI event (`push` runs the whole suite).
        base_ref: The pull request's base branch.
        labels: The pull request's labels.
        switch: The repository variable `CI_WHOLE_SUITE`: `true` runs the whole suite everywhere.

    Returns:
        The plan.
    """
    if switch.strip().lower() == "true":
        return Plan("whole", f"the repository variable {WHOLE_SUITE_VARIABLE} is true")
    if event != "pull_request":
        return Plan("whole", f"a {event} event runs the whole suite")
    if base_ref in WHOLE_BASES:
        return Plan("whole", f"a pull request into {base_ref}")
    if FULL_SUITE_LABEL in labels:
        return Plan("whole", f"the {FULL_SUITE_LABEL} label")
    if not changes:
        return Plan("whole", "an empty diff says nothing about what changed")
    selected: set[str] = set()
    touched_code = False
    for change in changes:
        path = change.path
        # The lists first: a Markdown file under a fail-closed folder (a fixture's PLAN.md) is data.
        forced = _covered(path, FAIL_CLOSED)
        if forced:
            return Plan("whole", f"{path} (fail-closed: {forced})")
        destroying = _covered(path, DESTROYING)
        if destroying:
            return Plan("whole", f"{path} (destroys files: {destroying})")
        if _is_doc(path):
            selected |= _readers(index, path)
            continue
        if change.status.startswith("D"):
            return Plan("whole", f"{path} (deleted or renamed)")
        top = PurePosixPath(path).parts[0]
        if top in DATA_DIRS:
            selected |= _readers(index, path)
        elif top == PACKAGE:
            key = _package_key(path)
            if key is None:
                return Plan("whole", f"{path} (a top-level module of {PACKAGE})")
            touched_code = True
            folder = key.replace(".", "/")
            selected |= _under(index, f"tests/{folder}/") | _under(index, f"tests/unit/{folder}/")
            selected |= {test for test, info in index.items() if _reaches(info, key)}
        elif top == "tests":
            name = PurePosixPath(path).name
            parts = PurePosixPath(path).parts
            if name == "conftest.py":
                return Plan("whole", f"{path} (a conftest)")
            if len(parts) == 2:
                if not (name.startswith("test_") and name.endswith(".py")):
                    return Plan("whole", f"{path} (a helper of the whole suite)")
                selected |= _under(index, path)
            elif name.startswith("test_") and name.endswith(".py"):
                selected |= _under(index, f"{PurePosixPath(path).parent}/")
            else:
                # A helper: its own top folder, and every test file importing it, wherever it lives.
                selected |= _under(index, f"{parts[0]}/{parts[1]}/")
                selected |= {test for test, info in index.items() if path in info.helpers}
        else:
            return Plan("whole", f"{path} (a path the map does not know)")
    if touched_code:
        selected |= {test for prefix in ENTRY_FOLDERS for test in _under(index, prefix)}
        selected |= {test for test, info in index.items() if info.keys & ENTRY_KEYS}
    if not selected:
        if all(_is_doc(change.path) for change in changes):
            return Plan("none", "documentation only, read by no test")
        return Plan("whole", f"the diff selected no test file ({changes[0].path} first)")
    selected |= {test for prefix in PINS for test in _under(index, prefix)}
    shown = [change.path for change in changes[:3]]
    more = f" (+{len(changes) - 3} more)" if len(changes) > 3 else ""
    return Plan("related", ", ".join(shown) + more, sorted(selected))


# ── Near: the few tests of a diff, for a machine that runs no more ────────────


def imports_of(tree: ast.Module) -> set[str]:
    """The `personalscraper` dotted names a module imports or patches.

    Args:
        tree: The parsed module.

    Returns:
        Each imported module and `module.name`, and each string shaped like one.
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and " " not in node.value:
            found.add(node.value)
    return {name for name in found if name.startswith(f"{PACKAGE}.")}


def near(changes: Sequence[Change], imports: dict[str, set[str]]) -> tuple[list[str], dict[str, int]]:
    """The tests truly related to a diff: those it changes, and the direct importers of its modules.

    Narrower than `choose`, and no gate: what it leaves out is the CI's to run.

    Args:
        changes: The diff.
        imports: Test file to the dotted names it imports.

    Returns:
        The test files, sorted, and per module imported too widely the number of importers left out.
    """
    found: set[str] = set()
    left: dict[str, int] = {}
    for change in changes:
        path = PurePosixPath(change.path)
        if change.path in imports:
            found.add(change.path)
        if path.parts[0] == "scripts":
            # A tool is loaded by its path, which no import shows: its test is its namesake.
            namesake = f"test_{path.stem.replace('-', '_')}.py"
            found |= {test for test in imports if PurePosixPath(test).name == namesake}
        if path.parts[0] != PACKAGE or path.suffix != ".py":
            continue
        package = path.name == "__init__.py"
        module = ".".join(path.parent.parts if package else path.with_suffix("").parts)
        importers = {
            test
            for test, names in imports.items()
            if module in names or (not package and any(name.startswith(f"{module}.") for name in names))
        }
        if len(importers) > NEAR_CAP:
            namesakes = {test for test in importers if path.stem.strip("_") in PurePosixPath(test).stem}
            left[module] = len(importers - namesakes)
            importers = namesakes
        found |= importers
    return sorted(found), left


def near_command(args: argparse.Namespace) -> int:
    """List the tests near the diff of this checkout since a base, and run them when asked.

    Args:
        args: The parsed command line.

    Returns:
        0, or the run's exit code.
    """

    def git(*command: str) -> bytes:
        return subprocess.run(["git", *command], cwd=ROOT, check=True, capture_output=True, timeout=120).stdout

    fork = git("merge-base", args.base, "HEAD").decode().strip()
    changes = parse_name_status(git("diff", "--name-status", "-z", "--no-renames", fork))
    untracked = git("ls-files", "-z", "--others", "--exclude-standard").decode()
    changes += [Change("A", path) for path in untracked.split("\0") if path]
    imports: dict[str, set[str]] = {}
    for path in _walk(ROOT / "tests"):
        if _is_test_file(path):
            tree = _parse(path)
            imports[path.relative_to(ROOT).as_posix()] = imports_of(tree) if tree else set()
    found, left = near(changes, imports)
    durations = load_durations()
    # The browser lane needs the built client: it is the CI's, or heavy.sh's by hand.
    runnable = [path for path in found if not path.startswith(BROWSER_TESTS)]
    seconds = sum(_weights(runnable, durations).values())
    for path in found:
        print(path)
    for module, count in left.items():
        print(f"# {module}: {count} more test files import it, left to the CI")
    web = [change.path for change in changes if change.path.startswith("webui/") and ".test." in change.path]
    for path in web:
        print(path)
    print(f"# {len(found)} Python test files (about {seconds:.0f} s of measured time), {len(web)} interface")
    if not (args.run and runnable):
        return 0
    command = [sys.executable, "-m", "pytest", "-q", *runnable]
    # One short named file may run beside the queue; anything else waits its turn.
    if len(runnable) > 1 or seconds >= 30:
        command = ["sh", "scripts/heavy.sh", "--class", "test", "near", *command, "-n", "2"]
    return subprocess.run(command, cwd=ROOT, check=False).returncode


# ── The test index ────────────────────────────────────────────────────────────


def _parse(path: Path) -> ast.Module | None:
    """The module's syntax tree, or None when it does not parse.

    Args:
        path: A Python file.

    Returns:
        The tree, or None.
    """
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None


def _keys_of(module: str) -> set[str]:
    """The package keys a dotted name reaches.

    Args:
        module: A dotted name (`personalscraper.app.store.x`).

    Returns:
        `{"app.store"}` in a namespace (`{"app"}` for the bare namespace), `{"<pkg>"}` otherwise,
        empty outside the package.
    """
    parts = module.split(".")
    if parts[0] != PACKAGE or len(parts) < 2 or not parts[1]:
        return set()
    if parts[1] in NAMESPACES and len(parts) > 2:
        return {f"{parts[1]}.{parts[2]}"}
    return {parts[1]}


def _relative(package: str, level: int, module: str | None) -> str | None:
    """The absolute dotted name a relative import names.

    Args:
        package: The importing file's package (`tests.app.store`).
        level: The number of leading dots.
        module: What follows the dots, if anything.

    Returns:
        The dotted name, or None when the dots climb above the top package.
    """
    parts = package.split(".") if package else []
    if level - 1 > len(parts) - 1:
        return None
    base = parts[: len(parts) - (level - 1)]
    return ".".join(base + ([module] if module else []))


def _read(tree: ast.Module, package: str = "") -> tuple[set[str], set[str], set[str]]:
    """The package keys, the `tests.*` helpers and the string constants of a module.

    Args:
        tree: The parsed module.
        package: The module's own package, which its relative imports start from.

    Returns:
        (keys, helper modules, strings) — docstrings are not strings here.
    """
    keys: set[str] = set()
    helpers: set[str] = set()
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    strings: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level > 0:
            # `from .helpers import x` / `from . import helpers`: a sibling module, followed like `tests.*`.
            module = _relative(package, node.level, node.module)
            if module:
                names = [f"{module}.{alias.name}" for alias in node.names]
                if node.module:
                    names.append(module)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [f"{node.module}.{alias.name}" for alias in node.names]
            # `from personalscraper.app import store` reaches app.store, not the whole namespace.
            if node.module not in {f"{PACKAGE}.{space}" for space in NAMESPACES}:
                names.append(node.module)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            strings.add(node.value)
            if node.value.startswith(f"{PACKAGE}.") and " " not in node.value:
                keys |= _keys_of(node.value)
        for name in names:
            keys |= _keys_of(name)
            if name.startswith("tests."):
                helpers.add(name)
    return keys, helpers, strings


def _is_test_file(path: Path) -> bool:
    """Whether pytest collects the file by its default `python_files`.

    Args:
        path: A file.

    Returns:
        True for `test_*.py` and `*_test.py`.
    """
    return path.suffix == ".py" and (path.name.startswith("test_") or path.stem.endswith("_test"))


def _walk(directory: Path) -> Iterable[Path]:
    """The files under a directory, skipping the directories pytest does not recurse into.

    Args:
        directory: Where to start.

    Yields:
        Each file.
    """
    for entry in sorted(directory.iterdir()):
        if entry.is_dir():
            if entry.name.startswith(".") or entry.name in ("__pycache__", "node_modules", "build", "dist"):
                continue
            yield from _walk(entry)
        else:
            yield entry


def build_index(root: Path = ROOT, *, strict: bool = True) -> dict[str, Reach]:
    """Index every test file under `tests/` with what it reaches.

    Args:
        root: The repository.
        strict: Refuse a file that does not parse (a selection resting on it would be blind);
            the whole-suite split, which only needs the paths, passes False.

    Returns:
        Repository-relative path to Reach.

    Raises:
        ValueError: A test file, conftest or helper does not parse or cannot be read (strict).
    """
    tests = root / "tests"
    read: dict[Path, tuple[set[str], set[str], set[str]]] = {}

    def reading(path: Path) -> tuple[set[str], set[str], set[str]]:
        if path not in read:
            tree = _parse(path)
            if tree is None and strict:
                raise ValueError(f"{path.relative_to(root).as_posix()} does not parse or cannot be read")
            package = ".".join(path.parent.relative_to(root).parts)
            read[path] = _read(tree, package) if tree else (set(), set(), set())
        return read[path]

    def helper_keys(names: set[str], seen: set[str], files: set[str]) -> set[str]:
        keys: set[str] = set()
        for name in names - seen:
            seen.add(name)
            base = root.joinpath(*name.split("."))
            for candidate in (base.with_suffix(".py"), base / "__init__.py", base.parent.with_suffix(".py")):
                if candidate.is_file() and tests in candidate.parents:
                    files.add(candidate.relative_to(root).as_posix())
                    found, nested, _ = reading(candidate)
                    keys |= found | helper_keys(nested, seen, files)
                    break
        return keys

    index: dict[str, Reach] = {}
    for path in _walk(tests):
        if not _is_test_file(path):
            continue
        keys, helpers, strings = (set(part) for part in reading(path))
        directory = path.parent
        while directory != tests:
            conftest = directory / "conftest.py"
            if conftest.is_file():
                found, nested, _ = reading(conftest)
                keys |= found
                helpers |= nested
            directory = directory.parent
        files: set[str] = set()
        keys |= helper_keys(helpers, set(), files)
        index[path.relative_to(root).as_posix()] = Reach(frozenset(keys), frozenset(strings), frozenset(files))
    return index


# ── Shards ────────────────────────────────────────────────────────────────────


def _weights(files: Iterable[str], durations: dict[str, float]) -> dict[str, float]:
    """Each file's measured seconds, an unmeasured one weighing the median.

    Args:
        files: Test file paths.
        durations: Measured seconds per file.

    Returns:
        Path to weight.
    """
    known = sorted(durations.values())
    median = known[len(known) // 2] if known else 1.0
    return {path: durations.get(path, median) for path in files}


def whole_units(weights: dict[str, float], shards: int) -> dict[str, float]:
    """The whole suite as paths pytest discovers by itself, each heavy one opened a level down.

    The top entries of `tests/` (a folder, or a root test file) are the units; a folder
    heavier than half a shard is replaced by its own entries, so the split can balance it.
    Pytest recurses into each folder as `pytest tests/` would.

    Args:
        weights: Seconds per test file, every test file of the suite.
        shards: How many shards.

    Returns:
        Unit path (a folder ending in « / », or a file) to its weight.
    """
    limit = sum(weights.values()) / (2 * shards)
    units: dict[str, float] = {}

    def add(prefix: str) -> None:
        inside = {path: weight for path, weight in weights.items() if path.startswith(prefix)}
        depth = prefix.count("/")
        children: dict[str, float] = {}
        for path, weight in inside.items():
            parts = path.split("/")
            child = "/".join(parts[: depth + 1]) + ("/" if len(parts) > depth + 1 else "")
            children[child] = children.get(child, 0.0) + weight
        for child, weight in children.items():
            if child.endswith("/") and weight > limit:
                add(child)
            else:
                units[child] = weight

    add("tests/")
    return units


def split(weights: dict[str, float], shards: int) -> list[list[str]]:
    """Longest first into the lightest shard: balanced shards, each sorted.

    Args:
        weights: Unit to seconds.
        shards: How many shards.

    Returns:
        The shards, none empty when there are enough units.
    """
    bins: list[tuple[float, int, list[str]]] = [(0.0, number, []) for number in range(shards)]
    for unit, weight in sorted(weights.items(), key=lambda item: (-item[1], item[0])):
        total, number, units = min(bins)
        units.append(unit)
        bins[number] = (total + weight, number, units)
    return [sorted(units) for _, _, units in sorted(bins, key=lambda item: item[1]) if units]


def shards_for(plan: Plan, index: dict[str, Reach], durations: dict[str, float]) -> list[list[str]]:
    """The argument lists of the plan's shards.

    Args:
        plan: The plan.
        index: The test files.
        durations: Measured seconds per test file.

    Returns:
        One list of pytest paths per shard; empty when the plan runs nothing there. The browser tests are in none:
        a shard that held them alone would run no test, which pytest ends in error.
    """
    if plan.mode == "none":
        return []
    if plan.mode == "whole":
        weights = _weights((path for path in index if not path.startswith(BROWSER_TESTS)), durations)
        return split(whole_units(weights, WHOLE_SHARDS), WHOLE_SHARDS)
    weights = _weights((path for path in plan.files if not path.startswith(BROWSER_TESTS)), durations)
    if not weights:
        return []
    count = max(1, min(WHOLE_SHARDS, math.ceil(sum(weights.values()) / SHARD_SECONDS)))
    return split(weights, count)


def index_paths(root: Path = ROOT) -> dict[str, Reach]:
    """The test files, unread: enough to split a whole suite, which reads no import.

    Args:
        root: The repository.

    Returns:
        Each test file with an empty reach.
    """
    empty = Reach(frozenset(), frozenset())
    return {path.relative_to(root).as_posix(): empty for path in _walk(root / "tests") if _is_test_file(path)}


# ── The diff ──────────────────────────────────────────────────────────────────


def parse_name_status(raw: bytes) -> list[Change]:
    """Read `git diff --name-status -z --no-renames`.

    Args:
        raw: The NUL-separated output: status, path, status, path…

    Returns:
        The changes.

    Raises:
        ValueError: The output does not pair up.
    """
    fields = raw.decode("utf-8").split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        raise ValueError("git diff --name-status -z returned an odd number of fields")
    return [Change(fields[i], fields[i + 1]) for i in range(0, len(fields), 2)]


def read_diff(base: str, head: str, root: Path = ROOT) -> list[Change]:
    """The pull request's diff, from the merge base of its base and head.

    Args:
        base: The base commit.
        head: The head commit.
        root: The repository.

    Returns:
        The changes.
    """
    raw = subprocess.run(
        ["git", "diff", "--name-status", "-z", "--no-renames", f"{base}...{head}"],
        cwd=root,
        check=True,
        capture_output=True,
        timeout=120,
    ).stdout
    return parse_name_status(raw)


def load_durations(path: Path = DURATIONS) -> dict[str, float]:
    """The measured seconds per test file, or nothing when the table is unreadable.

    Args:
        path: The table.

    Returns:
        Path to seconds.
    """
    try:
        table = json.loads(path.read_text(encoding="utf-8"))
        return {str(key): float(value) for key, value in table["files"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def load_history(path: str) -> dict[str, list[float]]:
    """Each test file's seconds over the last nights.

    Args:
        path: The history the nightly run keeps, empty for none.

    Returns:
        File to seconds, one per night; nothing when it is missing or unreadable.
    """
    if not path:
        return {}
    try:
        table = json.loads(Path(path).read_text(encoding="utf-8"))["files"]
        return {str(key): [float(one) for one in nights] for key, nights in table.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def measured_durations(history: str) -> dict[str, float]:
    """The committed table, each file a night has measured taken at its mean.

    Args:
        history: The nights' history, empty for none.

    Returns:
        File to seconds.
    """
    means = {path: sum(nights) / len(nights) for path, nights in load_history(history).items() if nights}
    return {**load_durations(), **means}


def write_plan(out: Path, plan: Plan, shards: list[list[str]]) -> dict[str, str]:
    """Write each shard's argument file and the plan, and return the step outputs.

    Args:
        out: The plan directory (uploaded as the `test-plan` artefact).
        plan: The plan.
        shards: The shards' pytest paths.

    Returns:
        The outputs: `mode`, `line`, and `shards` (the matrix as a JSON list).
    """
    out.mkdir(parents=True, exist_ok=True)
    for number, paths in enumerate(shards, start=1):
        (out / f"shard-{number}.txt").write_text("".join(f"{path}\n" for path in paths), encoding="utf-8")
    numbers = [str(number) for number in range(1, len(shards) + 1)] or ["none"]
    record = {"mode": plan.mode, "line": plan.line(), "shards": shards}
    (out / "plan.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return {"mode": plan.mode, "line": plan.line(), "shards": json.dumps(numbers)}


def plan_command(args: argparse.Namespace) -> int:
    """Choose, write the plan and the step outputs; any failure plans the whole suite.

    Args:
        args: The parsed command line.

    Returns:
        0: a plan is always written.
    """
    out = Path(args.out)
    index: dict[str, Reach] = {}
    try:
        labels = [label for label in args.labels.split(",") if label]
        switch = os.environ.get(WHOLE_SUITE_VARIABLE, "")
        narrowed = (
            args.event == "pull_request"
            and args.base_ref not in WHOLE_BASES
            and FULL_SUITE_LABEL not in labels
            and switch.strip().lower() != "true"
        )
        # Only a narrowed plan reads what the test files import: a whole one needs their names alone.
        index = build_index(ROOT) if narrowed else index_paths(ROOT)
        changes = read_diff(args.base, args.head) if narrowed else []
        plan = choose(changes, index, event=args.event, base_ref=args.base_ref, labels=labels, switch=switch)
        shards = shards_for(plan, index, measured_durations(args.times))
    except Exception as error:  # noqa: BLE001 — fail-closed on itself: any failure runs everything
        plan = Plan("whole", f"the chooser failed ({type(error).__name__}: {error})")
        try:
            shards = shards_for(plan, index or index_paths(ROOT), measured_durations(args.times))
        except Exception:  # noqa: BLE001 — even the split failed: one shard, the whole tree
            shards = [["tests/"]]
    outputs = write_plan(out, plan, shards)
    print(outputs["line"])
    measured = measured_durations(args.times)
    unmeasured = len(set(index) - set(measured))
    if unmeasured * 10 > len(index):
        print(
            f"::warning::{unmeasured} of {len(index)} test files have no measured time, so the shards are "
            f"unbalanced: rewrite {DURATIONS.name} from a whole run's junit reports (choose-tests.py durations)."
        )
    for number, paths in enumerate(shards, start=1):
        print(f"shard {number}: {len(paths)} paths")
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            for key, value in outputs.items():
                handle.write(f"{key}={value}\n")
    return 0


def _test_file(classname: str, root: Path, found: dict[str, str | None]) -> str | None:
    """The test file a junit class name points into.

    Args:
        classname: Dotted, the module and any test class.
        root: The repository.
        found: What former calls resolved.

    Returns:
        The file's path, or None.
    """
    if classname not in found:
        parts = classname.split(".")
        found[classname] = None
        for end in range(len(parts), 0, -1):
            candidate = "/".join(parts[:end]) + ".py"
            if (root / candidate).is_file():
                found[classname] = candidate
                break
    return found[classname]


def junit_durations(reports: Iterable[Path], root: Path = ROOT) -> dict[str, float]:
    """Seconds per test file, from pytest's junit reports: its tests summed, averaged over the runs given.

    A file runs in one shard of a run, so the reports that hold it are its runs. Several runs are worth
    giving: a runner may be twice as slow as another, and one run's table then unbalances the next.

    Args:
        reports: The junit XML files of the shards, of one run or several.
        root: The repository (a test's file is found from its dotted class name).

    Returns:
        Path to seconds, rounded to the centisecond.
    """
    totals: dict[str, float] = {}
    runs: dict[str, int] = {}
    found: dict[str, str | None] = {}
    for report in reports:
        held: set[str] = set()
        for case in ET.parse(report).getroot().iter("testcase"):
            path = _test_file(case.get("classname", ""), root, found)
            if path:
                totals[path] = totals.get(path, 0.0) + float(case.get("time") or 0.0)
                held.add(path)
        for path in held:
            runs[path] = runs.get(path, 0) + 1
    return {path: round(seconds / runs[path], 2) for path, seconds in sorted(totals.items())}


def durations_command(args: argparse.Namespace) -> int:
    """Write the durations table from junit reports.

    Args:
        args: The parsed command line.

    Returns:
        0.
    """
    files = junit_durations(Path(report) for report in args.reports)
    table = {"source": args.source, "files": files}
    Path(args.out).write_text(json.dumps(table, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(files)} files, {sum(files.values()):.0f} s")
    return 0


def seconds_per_test(reports: Iterable[Path], root: Path = ROOT) -> dict[str, float]:
    """Each test's seconds in one run's junit reports.

    Args:
        reports: The shards' reports.
        root: The repository.

    Returns:
        `<file>::<name>` to seconds; a missing or cut report is left out.
    """
    seconds: dict[str, float] = {}
    found: dict[str, str | None] = {}
    for report in reports:
        try:
            cases = list(ET.parse(report).getroot().iter("testcase"))
        except (OSError, ET.ParseError):
            continue
        for case in cases:
            classname = case.get("classname", "")
            path = _test_file(classname, root, found)
            if path:
                inside = classname.split(".")[len(path.split("/")) :]
                name = "::".join([path, *inside, case.get("name", "")])
                seconds[name] = seconds.get(name, 0.0) + float(case.get("time") or 0.0)
    return seconds


def slowness(
    tests: dict[str, float], history: dict[str, list[float]], allowed: dict[str, str]
) -> tuple[list[str], list[str]]:
    """What a run's times say.

    Args:
        tests: `<file>::<name>` to seconds, this run.
        history: The former nights of each file.
        allowed: The tests allowed past `TOO_SLOW_SECONDS`, with their reasons.

    Returns:
        The lines to say (slow tests, files that doubled), and the tests too slow and not allowed.
    """
    said: list[str] = []
    too_slow: list[str] = []
    files: dict[str, float] = {}
    for name, seconds in sorted(tests.items(), key=lambda item: (-item[1], item[0])):
        path = name.partition("::")[0]
        files[path] = files.get(path, 0.0) + seconds
        if seconds > SLOW_SECONDS:
            reason = f" (allowed: {allowed[name]})" if name in allowed else ""
            said.append(f"slow test: {name} took {seconds:.0f} s{reason}")
            if seconds > TOO_SLOW_SECONDS and name not in allowed:
                too_slow.append(name)
    for path, seconds in sorted(files.items()):
        nights = history.get(path)
        if not nights:
            continue
        mean = sum(nights) / len(nights)
        if seconds > 2 * mean and seconds - mean >= DOUBLED_BY_SECONDS:
            said.append(f"slower file: {path} took {seconds:.0f} s, its mean was {mean:.0f} s")
    return said, too_slow


def times_command(args: argparse.Namespace) -> int:
    """Name what is slow in a run and, save under `--warn`, keep this night's seconds.

    Args:
        args: The parsed command line.

    Returns:
        1 when a test not listed took over `TOO_SLOW_SECONDS`, save under `--warn`; else 0.
    """
    history = load_history(args.history)
    tests = seconds_per_test(Path(report) for report in args.reports)
    try:
        allowed = json.loads(SLOW_TESTS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        allowed = {}
    said, too_slow = slowness(tests, history, allowed)
    said += [f"TOO SLOW: {name}: over {TOO_SLOW_SECONDS:.0f} s, not in {SLOW_TESTS.name}" for name in too_slow]
    for line in said:
        print(f"::warning::{line}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and (said or not args.warn):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## Test times\n\n" + "".join(f"- {line}\n" for line in said or ["Nothing became slow."]))
    if args.warn:
        return 0
    files: dict[str, float] = {}
    for name, seconds in tests.items():
        path = name.partition("::")[0]
        files[path] = files.get(path, 0.0) + seconds
    kept = {path: nights for path, nights in history.items() if (ROOT / path).is_file()}
    for path, seconds in files.items():
        kept[path] = [*kept.get(path, []), round(seconds, 2)][-NIGHTS:]
    Path(args.history).write_text(json.dumps({"files": kept}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 1 if too_slow else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the command line and run the command.

    Args:
        argv: The arguments, `sys.argv[1:]` by default.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="choose the tests and write the shards")
    plan.add_argument("--out", required=True)
    plan.add_argument("--event", default="pull_request")
    plan.add_argument("--base-ref", default="develop")
    plan.add_argument("--labels", default="")
    plan.add_argument("--base", default="")
    plan.add_argument("--head", default="")
    plan.add_argument("--times", default="", help="the nights' seconds, when the nightly run has kept some")
    plan.set_defaults(handler=plan_command)
    durations = commands.add_parser("durations", help="write the durations table from junit reports")
    durations.add_argument("--out", required=True)
    durations.add_argument("--source", default="")
    durations.add_argument("reports", nargs="+")
    durations.set_defaults(handler=durations_command)
    times = commands.add_parser("times", help="name what is slow and keep a night's seconds")
    times.add_argument("--history", required=True)
    times.add_argument("--warn", action="store_true", help="say it, keep nothing, stay green")
    times.add_argument("reports", nargs="*")
    times.set_defaults(handler=times_command)
    closest = commands.add_parser("near", help="the few tests of this checkout's diff")
    closest.add_argument("--base", default="origin/develop")
    closest.add_argument("--run", action="store_true")
    closest.set_defaults(handler=near_command)
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    sys.exit(main())
