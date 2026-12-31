#!/usr/bin/env python3
"""Fingerprint what a test file executed or read, and keep the proofs of the green ones.

A test file is run again only when something it really executed or read changed since it last
passed. `scripts/impact_plugin.py` records, per test file, what it used; this module turns that
into named inputs with a hash each, keeps the green ones in a store, and says which test files a
tree still proves. `scripts/choose-tests.py plan --store` reads it (`docs/reference/testing.md`,
« Proofs: what need not run again »).

An input is `<kind>:<path>` (a function adds `::<name>`):

- `m:` the top level of a module of `personalscraper/` or `scripts/`: everything but the bodies
  of its functions (names, signatures, decorators, docstrings, class bodies, constants);
- `f:` one of its outermost functions or methods, whole;
- `s:` a file's whole content (the tests and their helpers, every data file read);
- `e:` whether a path is a file, a folder or nothing;
- `d:` the names a folder holds.

A proof stands when the run-wide inputs (lock file, Python, the CI's own files, this recorder)
and every input of the file hash as they did when it passed. Any doubt runs the test.

The standard library alone: the CI's plan job runs it before any install.
"""

from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

FORMAT = 1
ROOT = Path(__file__).resolve().parents[1]
#: Where a bare `import x` of repository code is looked up, as `pythonpath` of pytest and the
#: child processes of the tests have it.
IMPORT_ROOTS = ("", "scripts/", "tests/_stay_home/")
#: Trees whose modules are hashed function by function; every other file is hashed whole.
FUNCTION_TREES = ("personalscraper/", "scripts/")
#: Folder names that are no input: caches, environments and what a run itself writes.
SKIPPED_PARTS = frozenset(
    {".git", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".impact"}
)
#: The files a run writes at the repository's root.
SKIPPED_ROOT = ("test-plan", "junit", "coverage.dat", ".coverage", "impact-", ".impact")
#: Files whose change reruns everything: they decide what a test runs on.
GLOBAL_FILES = (
    "uv.lock",
    "pyproject.toml",
    ".github/workflows/ci.yml",
    ".github/workflows/nightly.yml",
    "scripts/impact.py",
    "scripts/impact_plugin.py",
    "scripts/impact_recorder.py",
    "tests/_stay_home/sitecustomize.py",
)
GLOBAL_TREES = (".github/actions/",)
#: The shell's variables that reach a local run; on the CI, the workflow files say them all.
LOCAL_ENVIRONMENT = ("PERSONALSCRAPER_", "TZ", "LANG", "LC_")


def skipped(relative: str) -> bool:
    """Whether a repository path is no input of any test.

    Args:
        relative: A repository-relative path, `/` separated.

    Returns:
        True for caches, environments, secrets-free run outputs and nested worktrees.
    """
    parts = relative.split("/")
    if any(part in SKIPPED_PARTS or part.endswith(".egg-info") for part in parts) or relative.startswith(
        ".claude/worktrees"
    ):
        return True
    if parts[0].startswith((*SKIPPED_ROOT, "__editable__")):
        return True
    return relative.endswith((".pyc", ".DS_Store"))


def secret(relative: str) -> bool:
    """Whether a path holds the machine's secrets: its existence is an input, never its content.

    Args:
        relative: A repository-relative path.

    Returns:
        True for `.env` files other than the tracked examples.
    """
    name = relative.rsplit("/", 1)[-1]
    return name == ".env" or (name.startswith(".env.") and not name.endswith(".example"))


def digest(data: bytes) -> str:
    """A short content hash.

    Args:
        data: The bytes.

    Returns:
        Sixteen hexadecimal characters.
    """
    return hashlib.sha256(data).hexdigest()[:16]


_UNREAD = object()


class Tree:
    """One checkout, read once: its syntax trees and the hash of each input."""

    def __init__(self, root: Path = ROOT) -> None:
        """Read a checkout.

        Args:
            root: The repository.
        """
        self.root = Path(root)
        self._modules: dict[str, ast.Module | None] = {}
        self._units: dict[str, dict[str, list[ast.AST]]] = {}
        self._hashes: dict[str, str] = {}
        self._imports: dict[str, frozenset[str]] = {}
        self._visible: Any = _UNREAD
        self._files: dict[str, list[str]] = {}
        self._at: dict[tuple[str, int], str | None] = {}
        self._unit_imports: dict[tuple[str, str], frozenset[str]] = {}
        self._named: dict[str, frozenset[str]] = {}
        self._kinds: dict[str, str] = {}
        self.digests: dict[tuple[int, str], Any] = {}

    # ── Syntax ────────────────────────────────────────────────────────────────

    def parse(self, relative: str) -> ast.Module | None:
        """The syntax tree of a repository file.

        Args:
            relative: Its path.

        Returns:
            The tree, or None when it is missing or does not parse.
        """
        if relative not in self._modules:
            try:
                self._modules[relative] = ast.parse((self.root / relative).read_bytes())
            except (OSError, SyntaxError, ValueError):
                self._modules[relative] = None
        return self._modules[relative]

    def units(self, relative: str) -> dict[str, list[ast.AST]]:
        """The outermost functions and methods of a module, by dotted name.

        A function nested in another belongs to it: what is recorded is the outer one, so a
        closure made at import and run by a test is covered.

        Args:
            relative: The module.

        Returns:
            Name to every definition of that name (a property's setter, an `if` of two defs).
        """
        if relative not in self._units:
            found: dict[str, list[ast.AST]] = {}

            def visit(node: ast.AST, prefix: str) -> None:
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        found.setdefault(prefix + child.name, []).append(child)
                    elif isinstance(child, ast.ClassDef):
                        visit(child, f"{prefix}{child.name}.")
                    else:
                        visit(child, prefix)

            tree = self.parse(relative)
            if tree is not None:
                visit(tree, "")
            self._units[relative] = found
        return self._units[relative]

    def unit_at(self, relative: str, line: int) -> str | None:
        """The outermost function holding a line, its decorators included.

        Args:
            relative: The module.
            line: A code object's first line.

        Returns:
            Its name, or None when the line belongs to the module's top level.
        """
        if (relative, line) not in self._at:
            self._at[relative, line] = self._holding(relative, line)
        return self._at[relative, line]

    def _holding(self, relative: str, line: int) -> str | None:
        """`unit_at`, unkept.

        Args:
            relative: The module.
            line: The line.

        Returns:
            The name, or None.
        """
        for name, nodes in self.units(relative).items():
            for node in nodes:
                first = min([node.lineno, *(mark.lineno for mark in getattr(node, "decorator_list", []))])
                if first <= line <= (node.end_lineno or node.lineno):
                    return name
        return None

    def _top(self, relative: str) -> str:
        """A module dumped with every outermost function's body left out.

        Args:
            relative: The module.

        Returns:
            The dump: docstrings stay, since a command's help is one.
        """
        tree = self.parse(relative)
        if tree is None:
            return self._whole(relative)
        blanked: list[tuple[Any, list[ast.stmt]]] = []
        for nodes in self.units(relative).values():
            for node in nodes:
                definition: Any = node
                # A memo answers without running: its body is part of what importing the module gives.
                if any("cache" in ast.dump(mark) for mark in definition.decorator_list):
                    continue
                body = definition.body
                first = body[0]
                said = isinstance(first, ast.Expr) and isinstance(getattr(first.value, "value", None), str)
                blanked.append((definition, body))
                definition.body = [first] if said else []
        try:
            return ast.dump(tree, include_attributes=False)
        finally:
            for definition, body in blanked:
                definition.body = body

    # ── Imports ───────────────────────────────────────────────────────────────

    def module_files(self, name: str) -> list[str]:
        """The repository files a dotted name imports: the module and each package above it.

        Args:
            name: A dotted module name.

        Returns:
            Their paths; empty when the name is not repository code.
        """
        if name not in self._files:
            self._files[name] = self._find(name)
        return self._files[name]

    def _find(self, name: str) -> list[str]:
        """`module_files`, unkept.

        Args:
            name: A dotted module name.

        Returns:
            The paths.
        """
        parts = name.split(".")
        for root in IMPORT_ROOTS:
            found: list[str] = []
            prefix = root
            for number, part in enumerate(parts):
                prefix = f"{prefix}{part}"
                if (self.root / f"{prefix}.py").is_file() and number == len(parts) - 1:
                    found.append(f"{prefix}.py")
                elif (self.root / prefix).is_dir():
                    if (self.root / prefix / "__init__.py").is_file():
                        found.append(f"{prefix}/__init__.py")
                    prefix += "/"
                else:
                    break
            else:
                if found:
                    return found
        return []

    def imports_in(self, relative: str, nodes: Iterable[ast.AST] | None = None) -> frozenset[str]:
        """The repository files a module's top level imports, or the given functions'.

        Args:
            relative: The module.
            nodes: Definitions to read instead of the top level.

        Returns:
            Their paths. `if TYPE_CHECKING:` blocks and, at top level, function bodies are not read.
        """
        if nodes is None and relative in self._imports:
            return self._imports[relative]
        tree = self.parse(relative)
        package = relative.rsplit("/", 1)[0].split("/") if "/" in relative else []
        names: set[str] = set()
        stack: list[ast.AST] = list(nodes) if nodes is not None else ([tree] if tree else [])
        while stack:
            node = stack.pop()
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test):
                stack.extend(node.orelse)
                continue
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    above = package[: len(package) - node.level + 1]
                    base = ".".join([*above, *([node.module] if node.module else [])])
                if base:
                    names |= {base} | {f"{base}.{alias.name}" for alias in node.names}
            elif nodes is None and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            else:
                stack.extend(ast.iter_child_nodes(node))
        found = frozenset(path for name in names for path in self.module_files(name))
        if nodes is None:
            self._imports[relative] = found
        return found

    def named_modules(self, relative: str) -> frozenset[str]:
        """The modules a test file or helper names in strings outside its functions' bodies.

        `patch("a.b.c")` imports what it names. A string in a body imports only where the function
        runs (`unit_named`); one at module level or in a decorator is read when the file is imported.

        Args:
            relative: A test file or helper.

        Returns:
            The repository files.
        """
        if relative not in self._named:
            tree = self.parse(relative)
            stack: list[ast.AST] = [tree] if tree else []
            strings: list[ast.AST] = []
            while stack:
                node = stack.pop()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    stack.extend([*node.decorator_list, node.args])
                    continue
                strings.append(node)
                stack.extend(ast.iter_child_nodes(node))
            self._named[relative] = self._named_in(strings)
        return self._named[relative]

    def unit_named(self, relative: str, name: str) -> frozenset[str]:
        """The modules a function of a test file or helper names in its strings.

        Args:
            relative: The module.
            name: The function's name.

        Returns:
            Their paths.
        """
        return self._named_in(node for unit in self.units(relative).get(name, []) for node in ast.walk(unit))

    def _named_in(self, nodes: Iterable[ast.AST]) -> frozenset[str]:
        """The modules the string constants among the nodes name.

        Args:
            nodes: Syntax nodes.

        Returns:
            The repository files.
        """
        found: set[str] = set()
        for node in nodes:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                parts = node.value.split(".")
                if 1 < len(parts) < 12 and all(part.isidentifier() for part in parts):
                    for end in range(len(parts), 1, -1):
                        files = self.module_files(".".join(parts[:end]))
                        if files:
                            found.update(files)
                            break
        return frozenset(found)

    def unit_imports(self, relative: str, name: str) -> frozenset[str]:
        """The repository files a function's body imports.

        Args:
            relative: The module.
            name: The function's name.

        Returns:
            Their paths.
        """
        if (relative, name) not in self._unit_imports:
            self._unit_imports[relative, name] = self.imports_in(relative, self.units(relative).get(name, []))
        return self._unit_imports[relative, name]

    # ── Hashes ────────────────────────────────────────────────────────────────

    def visible(self) -> tuple[frozenset[str], frozenset[str]] | None:
        """The files git does not ignore, and the folders holding them.

        What git ignores is built, cached or private: the plan job's checkout has none of it, so it
        can be no input a proof carries from one job to another.

        Returns:
            (files, folders), or None outside a git checkout, where the disk is read as it is.
        """
        if self._visible is _UNREAD:
            done = subprocess.run(
                ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                cwd=self.root,
                capture_output=True,
                timeout=120,
                check=False,
            )
            top = self.root / ".git"
            if done.returncode != 0 or not top.exists():
                self._visible = None
            else:
                files = frozenset(done.stdout.decode("utf-8", "surrogateescape").split("\0")) - {""}
                folders = {"."}
                for path in files:
                    while "/" in path:
                        path = path.rsplit("/", 1)[0]
                        folders.add(path)
                self._visible = (files, frozenset(folders))
        return self._visible

    def _whole(self, relative: str) -> str:
        """A file's content hash.

        Args:
            relative: Its path.

        Returns:
            The hash, `-` when it is not there, ignored or cannot be read.
        """
        if self.kind(relative) != "file":
            return "-"
        try:
            hasher = hashlib.sha256()
            with (self.root / relative).open("rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    hasher.update(block)
            return hasher.hexdigest()[:16]
        except OSError:
            return "-"

    def kind(self, relative: str) -> str:
        """What a path is.

        Args:
            relative: The path.

        Returns:
            `file`, `dir` or `-`.
        """
        if relative not in self._kinds:
            path = os.path.join(self.root, relative)
            visible = self.visible()
            found = "-"
            if os.path.isdir(path):
                found = "dir" if visible is None or relative in visible[1] else "-"
            elif os.path.exists(path):
                found = "file" if visible is None or relative in visible[0] else "-"
            self._kinds[relative] = found
        return self._kinds[relative]

    def listing(self, relative: str) -> str:
        """The hash of the names a folder holds, ignored files, run outputs and caches left out.

        Args:
            relative: The folder, `.` for the root.

        Returns:
            The hash, `-` when it is no folder.
        """
        prefix = "" if relative == "." else f"{relative}/"
        if self.kind(relative) != "dir":
            return "-"
        try:
            names = os.listdir(os.path.join(self.root, relative))
        except OSError:
            return "-"
        kept = sorted(name for name in names if not skipped(prefix + name) and self.kind(prefix + name) != "-")
        return digest("\n".join(kept).encode("utf-8", "surrogateescape"))

    def hash(self, key: str) -> str:
        """The hash of one input in this checkout.

        Args:
            key: `<kind>:<path>` or `f:<path>::<name>`.

        Returns:
            The hash, `-` for what is not there.
        """
        if key not in self._hashes:
            kind, _, path = key.partition(":")
            if kind == "s":
                value = self._whole(path)
            elif kind == "e":
                value = self.kind(path)
            elif kind == "d":
                value = self.listing(path)
            elif kind == "m":
                value = digest(self._top(path).encode()) if self.parse(path) else self._whole(path)
            else:
                module, _, name = path.partition("::")
                nodes = self.units(module).get(name)
                value = digest("".join(ast.dump(node) for node in nodes).encode()) if nodes else "-"
            self._hashes[key] = value
        return self._hashes[key]

    def global_hash(self, environ: dict[str, str] | None = None) -> str:
        """The hash of what every test runs on.

        Args:
            environ: The environment, `os.environ` by default.

        Returns:
            One hash of the lock, the configuration, the CI's files, this recorder, the Python
            version, the platform and, off the CI, the shell's variables that reach a test.
        """
        environ = dict(os.environ) if environ is None else environ
        files = list(GLOBAL_FILES)
        for tree in GLOBAL_TREES:
            files += sorted(p.relative_to(self.root).as_posix() for p in (self.root / tree).rglob("*") if p.is_file())
        parts = [f"{FORMAT}", sys.platform, ".".join(map(str, sys.version_info[:3]))]
        parts += [f"{path}={self._whole(path)}" for path in files]
        if environ.get("GITHUB_ACTIONS") != "true":
            # The recorder's own variables and the ones the test session pins are not the shell's.
            pinned = {"PERSONALSCRAPER_ENV", "PERSONALSCRAPER_LANG", "PERSONALSCRAPER_I18N_STRICT"}
            parts += [
                f"{name}={value}"
                for name, value in sorted(environ.items())
                if name.startswith(LOCAL_ENVIRONMENT) and name not in pinned
            ]
        return digest("\n".join(parts).encode("utf-8", "surrogateescape"))


# ── The browser lane ─────────────────────────────────────────────────────────

#: The folders of `tests/` the browser lane reads, beside its own.
_LANE_TESTS = ("tests/app_e2e/", "tests/_doubles/", "tests/_stay_home/", "tests/fixtures/")


def lane_hash(tree: Tree) -> str:
    """The fingerprint of the browser lane (`tests/app_e2e`), proved whole or not at all.

    The browser reads the client built from `webui/` and the server answers it, neither of which
    a recorder in Python sees file by file. So the lane hashes every file git holds, save what it
    cannot be built from or run: the documentation and the other tests.

    Args:
        tree: The checkout.

    Returns:
        One hash of the run-wide inputs and of every such file.

    Raises:
        ValueError: The folder is no git checkout, so what it holds is unknown.
    """
    visible = tree.visible()
    if visible is None:
        raise ValueError("not a git checkout")
    parts = [tree.global_hash()]
    for path in sorted(visible[0]):
        if path.startswith("docs/") or ("/" not in path and path.endswith(".md")) or skipped(path):
            continue
        if path.startswith("tests/") and not path.startswith(_LANE_TESTS):
            name = path.rsplit("/", 1)[-1]
            if name.startswith("test_") or name.endswith("_test.py"):
                continue
        parts.append(f"{path}={tree.hash(f's:{path}')}")
    return digest("\n".join(parts).encode("utf-8", "surrogateescape"))


def lane_command(args: argparse.Namespace) -> int:
    """Print the browser lane's fingerprint.

    Args:
        args: The parsed command line.

    Returns:
        0.
    """
    print(lane_hash(Tree()))
    return 0


# ── Measured seconds ─────────────────────────────────────────────────────────

#: How many nights a file's seconds are averaged over: a runner may be twice as slow as another.
NIGHTS = 5
#: A test slower than this is named; slower than the second, it needs a reason in `SLOW_TESTS`.
SLOW_SECONDS = 30.0
TOO_SLOW_SECONDS = 60.0
#: A file is named when it takes more than twice its mean, by at least this much.
DOUBLED_BY_SECONDS = 5.0
#: The tests allowed past `TOO_SLOW_SECONDS`, each with its reason: `{"<file>::<name>": "why"}`.
SLOW_TESTS = "scripts/slow-tests.json"


def read_junit(reports: Iterable[Path], root: Path = ROOT) -> dict[str, float]:
    """Each test's seconds, as one run's junit reports say them.

    Args:
        reports: The shards' reports.
        root: The repository, where a class name's file is found.

    Returns:
        `<file>::<name>` to seconds; an unreadable report is left out.
    """
    seconds: dict[str, float] = {}
    for report in reports:
        try:
            cases = ElementTree.parse(report).getroot().iter("testcase")
        except (OSError, ElementTree.ParseError):
            continue
        for case in cases:
            parts = case.get("classname", "").split(".")
            for end in range(len(parts), 0, -1):
                path = "/".join(parts[:end]) + ".py"
                if (root / path).is_file():
                    name = "::".join([*parts[end:], case.get("name", "")])
                    seconds[f"{path}::{name}"] = seconds.get(f"{path}::{name}", 0.0) + float(case.get("time") or 0)
                    break
    return seconds


def file_means(store: dict[str, Any] | None) -> dict[str, float]:
    """Each test file's mean seconds over the kept nights.

    Args:
        store: The store, None when there is none.

    Returns:
        File to seconds.
    """
    return {test: sum(nights) / len(nights) for test, nights in (store or {}).get("history", {}).items() if nights}


def slowness(tests: dict[str, float], before: dict[str, float], allowed: dict[str, str]) -> tuple[list[str], list[str]]:
    """What a run's times say.

    Args:
        tests: `<file>::<name>` to seconds, this run.
        before: Each file's mean of the former nights.
        allowed: The tests allowed past `TOO_SLOW_SECONDS`, with their reasons.

    Returns:
        The lines to say (slow tests, files that doubled), and the tests too slow and not allowed.
    """
    files: dict[str, float] = {}
    for name, seconds in tests.items():
        path = name.partition("::")[0]
        files[path] = files.get(path, 0.0) + seconds
    said = []
    too_slow = []
    for name, seconds in sorted(tests.items(), key=lambda item: -item[1]):
        if seconds <= SLOW_SECONDS:
            break
        reason = f" (allowed: {allowed[name]})" if name in allowed else ""
        said.append(f"slow test: {name} took {seconds:.0f} s{reason}")
        if seconds > TOO_SLOW_SECONDS and name not in allowed:
            too_slow.append(name)
    for path, seconds in sorted(files.items()):
        mean = before.get(path)
        if mean is not None and seconds > 2 * mean and seconds - mean >= DOUBLED_BY_SECONDS:
            said.append(f"slower file: {path} took {seconds:.0f} s, its mean was {mean:.0f} s")
    return said, too_slow


def times_command(args: argparse.Namespace) -> int:
    """Name what is slow in a run, and keep a night's seconds in the store.

    Args:
        args: The parsed command line.

    Returns:
        1 when a test not listed took over `TOO_SLOW_SECONDS` and `--warn` was not given, else 0.
    """
    tree = Tree()
    store = load_store(args.store) or empty_store(tree.global_hash())
    tests = read_junit(Path(report) for report in args.reports)
    try:
        allowed = json.loads((tree.root / SLOW_TESTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        allowed = {}
    said, too_slow = slowness(tests, file_means(store), allowed)
    said += [f"TOO SLOW: {name}: over {TOO_SLOW_SECONDS:.0f} s and not in {SLOW_TESTS}" for name in too_slow]
    for line in said:
        print(f"::warning::{line}")
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write("## Test times\n\n" + "".join(f"- {line}\n" for line in said or ["Nothing became slow."]))
    if args.warn:
        return 0
    files: dict[str, float] = {}
    for name, seconds in tests.items():
        files[name.partition("::")[0]] = files.get(name.partition("::")[0], 0.0) + seconds
    history = {path: nights for path, nights in store["history"].items() if (tree.root / path).is_file()}
    for path, seconds in files.items():
        history[path] = [*history.get(path, []), round(seconds, 2)][-NIGHTS:]
    store["history"] = history
    save_store(args.store, store)
    return 1 if too_slow else 0


def carry_command(args: argparse.Namespace) -> int:
    """Keep the nights' seconds of one store in another, whose proofs stay as they are.

    A push that stands down takes the relied run's store whole, and that run may have been
    planned before the last night.

    Args:
        args: The parsed command line.

    Returns:
        0, also when either store cannot be read: seconds only balance the shards.
    """
    newer = load_store(args.from_store)
    store = load_store(args.into)
    if newer is not None and store is not None:
        store["history"] = {**store["history"], **newer["history"]}
        save_store(args.into, store)
    return 0


# ── What a recording means ────────────────────────────────────────────────────


def test_ancestors(path: str) -> list[str]:
    """The conftest paths pytest would read for a test file, present or not.

    Args:
        path: The test file.

    Returns:
        One `conftest.py` path per folder from the root to the file's.
    """
    parts = path.split("/")[:-1]
    return ["/".join([*parts[:end], "conftest.py"]) for end in range(len(parts) + 1)]


@dataclass(frozen=True)
class _Seen:
    """What one bucket adds to a file that uses it.

    Attributes:
        keys: Inputs.
        modules: Repository files and memo values to close over.
        units: (module, function) executed.
        opaque: Reasons the file cannot be proved.
    """

    keys: frozenset[str]
    modules: frozenset[str]
    units: frozenset[tuple[str, str]]
    opaque: frozenset[str]


def _digest_bucket(tree: Tree, seen: dict[str, Any]) -> _Seen:
    """Read one bucket, once for all the files that use it.

    Args:
        tree: The checkout.
        seen: The bucket (`funcs`, `modules`, `opened`, `probed`, `listed`, `opaque`).

    Returns:
        What it adds.
    """
    keys: set[str] = set()
    modules: set[str] = set(seen.get("modules", ()))
    units: set[tuple[str, str]] = set()
    for path in seen.get("opened", ()):
        keys.add(f"e:{path}" if secret(path) else f"s:{path}")
    for path in seen.get("probed", ()):
        code = path.endswith(".py") and path.startswith(FUNCTION_TREES)
        content = not code and not secret(path) and tree.kind(path) == "file"
        keys.add(f"s:{path}" if content else f"e:{path}")
    keys.update(f"d:{path}" for path in seen.get("listed", ()))
    for path, line in seen.get("funcs", ()):
        modules.add(path)
        name = tree.unit_at(path, line)
        if name is not None:
            units.add((path, name))
            modules.update(tree.unit_imports(path, name))
            if path.startswith("tests/"):
                modules.update(tree.unit_named(path, name))
    return _Seen(frozenset(keys), frozenset(modules), frozenset(units), frozenset(seen.get("opaque", ())))


def inputs_of(
    tree: Tree, test: str, buckets: dict[str, dict[str, Any]], common: dict[str, Any]
) -> tuple[dict[str, str], list[str]]:
    """The inputs of one test file, from what the recorder saw, closed over the imports.

    A module imported once by a worker is not imported again for the next file, so what its
    import executed or read is kept in the module's own bucket and joins every file that imports
    it, directly or through another module.

    Args:
        tree: The checkout the run tested.
        test: The test file.
        buckets: `f:<test>` and `i:<module>` to what was seen there.
        common: What ran for every file: the session's fixtures and hooks.

    Returns:
        Input to hash, and the reasons the file cannot be proved (empty when it can).
    """
    keys: set[str] = set()
    opaque: set[str] = set()
    modules: set[str] = set()
    units: set[tuple[str, str]] = set()
    pending: set[str] = {test}

    def take(name: str, seen: dict[str, Any]) -> None:
        cached = tree.digests.get((id(seen), name))
        if cached is None:
            cached = tree.digests[id(seen), name] = _digest_bucket(tree, seen)
        keys.update(cached.keys)
        units.update(cached.units)
        opaque.update(cached.opaque)
        pending.update(cached.modules - modules)

    for conftest in test_ancestors(test):
        if (tree.root / conftest).is_file():
            pending.add(conftest)
        else:
            keys.add(f"e:{conftest}")
    take("c", common)
    if f"f:{test}" in buckets:
        take(f"f:{test}", buckets[f"f:{test}"])
    while pending:
        module = pending.pop()
        if module in modules or skipped(module):
            continue
        modules.add(module)
        if f"i:{module}" in buckets:
            take(f"i:{module}", buckets[f"i:{module}"])
        if module.startswith("memo:"):
            continue
        pending.update(tree.imports_in(module) - modules)
        if module.startswith("tests/"):
            pending.update(tree.named_modules(module) - modules)
    for module in (found for found in modules if not found.startswith("memo:")):
        keys.add(f"m:{module}" if module.startswith(FUNCTION_TREES) else f"s:{module}")
    keys.update(f"f:{path}::{name}" for path, name in units if path.startswith(FUNCTION_TREES))
    return {key: tree.hash(key) for key in sorted(keys)}, sorted(opaque)


# ── The store ─────────────────────────────────────────────────────────────────


def empty_store(global_hash: str) -> dict[str, Any]:
    """A store that proves nothing.

    Args:
        global_hash: The run-wide hash its proofs will stand on.

    Returns:
        The store.
    """
    return {"format": FORMAT, "global": global_hash, "files": {}, "history": {}}


def load_store(path: Path | str) -> dict[str, Any] | None:
    """Read a store.

    Args:
        path: The file.

    Returns:
        The store with its inputs spelled out, or None when it is missing, unreadable or of
        another format: nothing is proved then.
    """
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            raw = json.load(handle)
        if raw["format"] != FORMAT:
            return None
        keys = raw["keys"]
        files = {}
        for test, entry in raw["files"].items():
            if "opaque" in entry:
                files[test] = {"opaque": entry["opaque"]}
            else:
                files[test] = {"inputs": {keys[i][0]: keys[i][1] for i in entry["inputs"]}}
        history = {test: [float(one) for one in nights] for test, nights in raw.get("history", {}).items()}
        return {"format": FORMAT, "global": str(raw["global"]), "files": files, "history": history}
    except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def save_store(path: Path | str, store: dict[str, Any]) -> None:
    """Write a store, each input listed once.

    Args:
        path: The file.
        store: The store.
    """
    numbers: dict[tuple[str, str], int] = {}
    files: dict[str, Any] = {}
    for test, entry in sorted(store["files"].items()):
        if "opaque" in entry:
            files[test] = {"opaque": entry["opaque"]}
        else:
            files[test] = {
                "inputs": [numbers.setdefault(pair, len(numbers)) for pair in sorted(entry["inputs"].items())]
            }
    raw = {"format": FORMAT, "global": store["global"], "keys": [list(pair) for pair in numbers], "files": files}
    raw["history"] = store.get("history", {})
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.name}.partial")
    with gzip.open(partial, "wt", encoding="utf-8") as handle:
        json.dump(raw, handle, separators=(",", ":"))
    partial.replace(target)


def state(tree: Tree, store: dict[str, Any] | None, test: str, global_hash: str) -> str:
    """What the store says of one test file in this checkout.

    Args:
        tree: The checkout.
        store: The store, None when there is none.
        test: The test file.
        global_hash: This checkout's run-wide hash.

    Returns:
        `proved`, `changed`, `opaque` or `new`.
    """
    entry = (store or {}).get("files", {}).get(test)
    if entry is None:
        return "new"
    if "opaque" in entry:
        return "opaque"
    assert store is not None
    if store["global"] != global_hash or not entry["inputs"]:
        return "changed"
    return "proved" if all(tree.hash(key) == value for key, value in entry["inputs"].items()) else "changed"


def changed_inputs(tree: Tree, entry: dict[str, Any]) -> list[str]:
    """The inputs of a proof that no longer hash as they did.

    Args:
        tree: The checkout.
        entry: A store's entry with `inputs`.

    Returns:
        The inputs.
    """
    return [key for key, value in entry.get("inputs", {}).items() if tree.hash(key) != value]


def merge(
    tree: Tree, old: dict[str, Any] | None, fragments: Sequence[dict[str, Any]], global_hash: str
) -> tuple[dict[str, Any], list[str]]:
    """The store after a run: its green files proved, its red ones proved no longer.

    Args:
        tree: The checkout the run tested.
        old: The store the run started from, if it could be read.
        fragments: What each job recorded (`{"global", "passed", "files": {test: {green, opaque,
            inputs}}}`). A job that did not pass proves nothing; its red files lose their proofs.
        global_hash: This checkout's run-wide hash.

    Returns:
        The new store, and the files that failed while `old` proved them: what the recorder
        missed. A proof of a file that is gone is dropped.
    """
    store = empty_store(global_hash)
    # The measured seconds outlive the proofs: a new lock file proves nothing and slows nothing.
    store["history"] = dict((old or {}).get("history", {}))
    if old is not None and old["global"] == global_hash:
        store["files"] = {test: entry for test, entry in old["files"].items() if (tree.root / test).is_file()}
    missed: list[str] = []
    for fragment in fragments:
        if fragment.get("global") != global_hash:
            continue
        for test, seen in fragment["files"].items():
            if seen["green"] and not fragment.get("passed"):
                continue
            if not seen["green"]:
                if state(tree, old, test, global_hash) == "proved":
                    missed.append(test)
                store["files"].pop(test, None)
            elif seen["opaque"]:
                store["files"][test] = {"opaque": seen["opaque"]}
            else:
                store["files"][test] = {"inputs": seen["inputs"]}
    return store, sorted(set(missed))


def read_fragments(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """The recordings of a run's jobs, an unreadable one left out: it proves nothing.

    Args:
        paths: The recording files.

    Returns:
        The fragments.
    """
    found = []
    for path in paths:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                found.append(json.load(handle))
        except (OSError, EOFError, ValueError):
            print(f"{path}: unreadable, it proves nothing")
    return found


def merge_command(args: argparse.Namespace) -> int:
    """Fold a run's recordings into the store.

    Args:
        args: The parsed command line.

    Returns:
        1 when `--fail-on-miss` and a file failed while its proof stood, 0 otherwise.
    """
    tree = Tree()
    old = load_store(args.store)
    fragments = read_fragments(Path(path) for path in args.fragments)
    store, missed = merge(tree, old, fragments, tree.global_hash())
    save_store(args.out, store)
    proved = sum("inputs" in entry for entry in store["files"].values())
    print(f"proofs: {proved} files proved, {len(store['files']) - proved} opaque, from {len(fragments)} recordings")
    for test in missed:
        print(f"::error file={test}::the recorder missed a dependency: {test} failed while its proof stood")
    return 1 if missed and args.fail_on_miss else 0


def local_command(args: argparse.Namespace) -> int:
    """Run, on this machine, the test files the local store does not prove.

    The candidates are the files in relation with the diff since `--base`, or every file with
    `--all`. A run goes through `scripts/heavy.sh`, on two workers, and its green files are proved.

    Args:
        args: The parsed command line.

    Returns:
        The run's exit code, 0 when everything is proved.
    """
    import runpy

    chooser = runpy.run_path(str(ROOT / "scripts" / "choose-tests.py"))
    index = chooser["build_index"](ROOT, strict=False)
    if args.all:
        candidates = sorted(index)
    else:

        def git(*command: str) -> bytes:
            return subprocess.run(["git", *command], cwd=ROOT, check=True, capture_output=True, timeout=120).stdout

        fork = git("merge-base", args.base, "HEAD").decode().strip()
        changes = chooser["parse_name_status"](git("diff", "--name-status", "-z", "--no-renames", fork))
        untracked = git("ls-files", "-z", "--others", "--exclude-standard").decode()
        changes += [chooser["Change"]("A", path) for path in untracked.split("\0") if path]
        plan = chooser["choose"](changes, index)
        if plan.mode == "whole":
            imports = {p: chooser["imports_of"](tree) for p in index if (tree := Tree().parse(p))}
            candidates = chooser["near"](changes, imports)[0]
            print(f"# {plan.line()}: only the near files here, the rest is the CI's (--all runs every file)")
        else:
            candidates = plan.files
    # The browser lane needs the built client: it is the CI's, or heavy.sh's by hand.
    candidates = [path for path in candidates if not path.startswith(("tests/app_e2e/", "tests/e2e/"))]
    tree = Tree()
    store_path = Path(args.store)
    global_hash = tree.global_hash()
    store = load_store(store_path)
    states = {path: state(tree, store, path, global_hash) for path in candidates}
    run = [path for path, said in states.items() if said != "proved"]
    print(f"# {summary(states.values())}")
    if not run or args.list:
        print("\n".join(run))
        return 0
    fragment = store_path.parent / "fragment.json.gz"
    fragment.unlink(missing_ok=True)
    command = ["sh", "scripts/heavy.sh", "--class", "test", "impact", sys.executable, "-m", "pytest", "-q"]
    command += ["-p", "scripts.impact_plugin", "--impact-record", str(fragment), "-n", "2", *run]
    code = subprocess.run(command, cwd=ROOT, check=False).returncode
    if fragment.is_file():
        merged, _ = merge(Tree(), store, read_fragments([fragment]), global_hash)
        save_store(store_path, merged)
        fragment.unlink()
    return code


def summary(states: Iterable[str]) -> str:
    """The plan's counts in words.

    Args:
        states: What `state` said of each file.

    Returns:
        « <n> proved, <n> to run (<n> changed, <n> opaque, <n> new) ».
    """
    said = list(states)
    counts = {name: said.count(name) for name in ("proved", "changed", "opaque", "new")}
    to_run = len(said) - counts["proved"]
    return (
        f"{counts['proved']} proved, {to_run} to run "
        f"({counts['changed']} changed, {counts['opaque']} opaque, {counts['new']} new)"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the command line and run the command.

    Args:
        argv: The arguments, `sys.argv[1:]` by default.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    folding = commands.add_parser("merge", help="fold recordings into the store")
    folding.add_argument("--store", required=True, help="the store the run started from, may be missing")
    folding.add_argument("--out", required=True)
    folding.add_argument("--fail-on-miss", action="store_true")
    folding.add_argument("fragments", nargs="*")
    folding.set_defaults(handler=merge_command)
    times = commands.add_parser("times", help="name what is slow and keep a night's seconds")
    times.add_argument("--store", required=True)
    times.add_argument("--warn", action="store_true", help="say it, keep nothing, stay green")
    times.add_argument("reports", nargs="*")
    times.set_defaults(handler=times_command)
    carry = commands.add_parser("carry", help="keep the nights' seconds of one store in another")
    carry.add_argument("--from", dest="from_store", required=True)
    carry.add_argument("--into", required=True)
    carry.set_defaults(handler=carry_command)
    lane = commands.add_parser("lane", help="the fingerprint of the browser tests")
    lane.set_defaults(handler=lane_command)
    local = commands.add_parser("local", help="run what the local store does not prove")
    local.add_argument("--base", default="origin/develop")
    local.add_argument("--store", default=str(ROOT / ".impact" / "store.json.gz"))
    local.add_argument("--all", action="store_true")
    local.add_argument("--list", action="store_true")
    local.set_defaults(handler=local_command)
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    sys.exit(main())
