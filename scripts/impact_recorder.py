"""See what this process executes, reads, lists and starts inside the repository.

Used by `scripts/impact_plugin.py` in a test process, and by `tests/_stay_home/sitecustomize.py`
in every Python process a test starts. What is seen goes into named buckets (`f:<test file>`,
`i:<module being imported>`, `c` for what runs for every file); `scripts/impact.py` turns them
into the inputs of each test file.

Functions are seen through `sys.monitoring` (Python 3.12): each code object of a repository
module gets its own `PY_START` event when the module is executed, disabled at its first hit and
enabled again at each change of bucket, so a function costs one callback per bucket and every
thread is seen. Third-party code is never instrumented. Files, folders and programs are seen
through `sys.addaudithook`, existence checks through `os.stat`.

The standard library alone: it starts before anything else is imported.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import sys
import threading
from collections.abc import Hashable, Iterator
from pathlib import Path
from types import CodeType
from typing import Any
from urllib.parse import unquote

#: The variable that names, to a child process, the file it writes what it sees in.
CHILD = "TM_IMPACT_CHILD"
KINDS = ("funcs", "modules", "opened", "probed", "listed", "opaque")
#: Callers whose reads are the test runner's own, not the test's.
_RUNNERS = ("/_pytest/", "/pluggy/", "/coverage/", "/xdist/", "<frozen importlib")
#: Callers that only pass a path on: the one above them is who asked.
_PASSERS = (
    "/pathlib.py",
    "genericpath",
    "posixpath",
    "/glob.py",
    "<frozen os",
    "<frozen posixpath",
    "<frozen genericpath",
)
#: Programs that read what their arguments name and nothing around them.
_ARGUMENT_TOOLS = frozenset(
    """ffmpeg ffprobe file mediainfo unar lsar unrar 7z rsync cp mv rm mkdir ln chmod touch true false sleep kill
    diskutil mount umount df du ps pgrep pkill lsof sysctl vm_stat uname which id hostname xattr""".split()
)


#: The threads of this process that are inside `unrecorded()`.
_PAUSED = threading.local()
#: The recorder of this process, once it records.
_ACTIVE: Recorder | None = None


@contextlib.contextmanager
def unrecorded() -> Iterator[None]:
    """Keep what this thread reads now out of the record: a check of the run itself, no test's input.

    Yields:
        None, with nothing seen.
    """
    before = getattr(_PAUSED, "on", False)
    _PAUSED.on = True
    try:
        yield
    finally:
        _PAUSED.on = before


@contextlib.contextmanager
def computing(memo: str, key: Hashable) -> Iterator[None]:
    """Record the computation of a value a memo keeps, apart from the file that happens to ask first.

    A memo that runs repository code or reads a repository file says both: `computing` around the
    computation, and `used` at each answer, computed now or kept.

    Args:
        memo: The memo's name.
        key: What the value is kept under.

    Yields:
        None, with what runs kept under the value.
    """
    recorder = _ACTIVE
    if recorder is None or not recorder.on:
        yield
        return
    token = f"memo:{memo}:{recorder.number((memo, key))}"
    recorder.enter(token)
    try:
        yield
    finally:
        recorder.leave(token)


def used(memo: str, key: Hashable) -> None:
    """Say the current test file got a kept value: what computing it used is its input too.

    Args:
        memo: The memo's name.
        key: What the value is kept under.
    """
    recorder = _ACTIVE
    if recorder is not None and recorder.on:
        recorder.add("modules", f"memo:{memo}:{recorder.number((memo, key))}")


class Recorder:
    """The buckets of one process and the hooks that fill them."""

    def __init__(self, root: Path, *, log: str | None = None) -> None:
        """Prepare to record a repository.

        Args:
            root: The repository.
            log: A file to write each sighting in as it happens: a child process or a fork, whose
                memory nobody reads at its end. None keeps the buckets in memory.
        """
        self.root = os.path.realpath(root)
        self.prefix = self.root + os.sep
        self.log = log
        self.buckets: dict[str, dict[str, set[Any]]] = {}
        self.current = "c"
        self.imports: list[str] = []
        self.on = False
        self.tool: int | None = None
        self._relative: dict[str, str | None] = {}
        self._codes: dict[CodeType, str] = {}
        self._local = threading.local()
        self._memos: dict[Hashable, str] = {}

    def number(self, key: Hashable) -> str:
        """A name of a memo's value that no other process gives to another value.

        Args:
            key: The memo and its key.

        Returns:
            The process and a count.
        """
        return self._memos.setdefault(key, f"{os.getpid()}.{len(self._memos)}")

    def enter(self, name: str) -> None:
        """Record from now into the bucket of a module or a memo's value.

        Args:
            name: Its name.
        """
        self.add("modules", name)
        self.imports.append(name)
        sys.monitoring.restart_events()

    def leave(self, name: str) -> None:
        """Leave that bucket.

        Args:
            name: The name given to `enter`.
        """
        if name in self.imports:
            del self.imports[len(self.imports) - 1 - self.imports[::-1].index(name)]
            sys.monitoring.restart_events()

    # ── Buckets ───────────────────────────────────────────────────────────────

    def bucket(self) -> str:
        """Where a sighting belongs now.

        Returns:
            The module being imported, else the current test file, else `c`.
        """
        return f"i:{self.imports[-1]}" if self.imports else self.current

    def add(self, kind: str, value: Any, bucket: str | None = None) -> None:
        """Keep one sighting.

        Args:
            kind: One of `KINDS`.
            value: A path, a `(path, line)` or a reason.
            bucket: Where, `bucket()` by default.
        """
        found = self.buckets.get(name := bucket or self.bucket())
        if found is None:
            found = self.buckets[name] = {each: set() for each in KINDS}
        if value in found[kind]:
            return
        found[kind].add(value)
        if self.log:
            descriptor = os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(descriptor, f"{json.dumps([kind, value])}\n".encode())
            finally:
                os.close(descriptor)

    def relative(self, path: Any) -> str | None:
        """A path as the repository names it.

        Args:
            path: A string, bytes or path-like, absolute or from the current folder.

        Returns:
            The repository-relative path (`.` for the root), or None outside it or for what is no
            input (caches, environments, run outputs).
        """
        try:
            text = os.fsdecode(os.fspath(path))
        except TypeError:
            return None
        # A script handed to a shell, or any text asked about as a path, is no file of the repository.
        if len(text) > 1000 or "\n" in text:
            return None
        if text.startswith("file:"):
            text = unquote(text[5:].partition("?")[0])
        if not text.startswith(os.sep):
            text = os.path.join(os.getcwd(), text)
        if text not in self._relative:
            resolved = os.path.normpath(text)
            found = None
            if resolved == self.root:
                found = "."
            elif resolved.startswith(self.prefix):
                found = resolved[len(self.prefix) :].replace(os.sep, "/")
                if _skipped(found):
                    found = None
            self._relative[text] = found
        return self._relative[text]

    # ── Start ─────────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Hook this process.

        Raises:
            RuntimeError: Every `sys.monitoring` identifier is taken.
        """
        global _ACTIVE
        _ACTIVE = self
        self.on = True
        monitoring = sys.monitoring
        for tool in (3, 4):
            if monitoring.get_tool(tool) is None:
                self.tool = tool
                break
        if self.tool is None:
            raise RuntimeError("no free sys.monitoring tool identifier")
        monitoring.use_tool_id(self.tool, "test-impact")
        events = monitoring.events
        monitoring.register_callback(self.tool, events.PY_START, self._started)
        monitoring.register_callback(self.tool, events.PY_RETURN, self._returned)
        monitoring.register_callback(self.tool, events.PY_UNWIND, self._unwound)
        monitoring.set_events(self.tool, events.PY_UNWIND)
        sys.addaudithook(self._audited)
        self._wrap()
        os.register_at_fork(after_in_child=self._forked)

    def stop(self) -> None:
        """Stop recording; the audit hook and the wrappers stay, idle."""
        self.on = False
        if self.tool is not None:
            sys.monitoring.set_events(self.tool, 0)
            sys.monitoring.free_tool_id(self.tool)
            self.tool = None

    def switch(self, bucket: str) -> None:
        """Turn to another test file's bucket.

        Args:
            bucket: `f:<test file>` or `c`.
        """
        if bucket != self.current:
            self.current = bucket
            sys.monitoring.restart_events()

    def _forked(self) -> None:
        """A forked child writes as it goes, in the log of the bucket it was forked in."""
        log = os.environ.get(CHILD)
        if self.on and log:
            self.log = log
            self.current, self.imports, self.buckets = "c", [], {}

    # ── Functions ─────────────────────────────────────────────────────────────

    def instrument(self, code: CodeType, path: str) -> None:
        """Ask for the events of a module's code objects.

        Args:
            code: The module's code.
            path: Its repository path.
        """
        events = sys.monitoring.events
        assert self.tool is not None
        sys.monitoring.set_local_events(self.tool, code, events.PY_RETURN)
        self._codes[code] = path
        stack = [constant for constant in code.co_consts if isinstance(constant, CodeType)]
        while stack:
            inner = stack.pop()
            self._codes[inner] = path
            sys.monitoring.set_local_events(self.tool, inner, events.PY_START)
            stack.extend(constant for constant in inner.co_consts if isinstance(constant, CodeType))

    def _started(self, code: CodeType, offset: int) -> Any:
        """A repository function ran.

        Args:
            code: Its code.
            offset: Unused.

        Returns:
            `DISABLE`: once per bucket is enough.
        """
        path = self._codes.get(code)
        if path is not None:
            self.add("funcs", (path, code.co_firstlineno))
        return sys.monitoring.DISABLE

    def _returned(self, code: CodeType, offset: int, value: object) -> Any:
        """A module's import ended.

        Args:
            code: The module's code.
            offset: Unused.
            value: Unused.
        """
        self._end_of_import(code)

    def _unwound(self, code: CodeType, offset: int, error: BaseException) -> Any:
        """A frame raised through: an import that failed ends too.

        Args:
            code: The frame's code.
            offset: Unused.
            error: Unused.
        """
        if code.co_name == "<module>":
            self._end_of_import(code)

    def _end_of_import(self, code: CodeType) -> None:
        """Leave a module's bucket.

        Args:
            code: The module's code.
        """
        path = self._codes.get(code)
        if path is not None:
            self.leave(path)

    def _executing(self, code: CodeType) -> None:
        """A module of the repository is about to run: it gets its own bucket.

        Args:
            code: What `exec` was given.
        """
        if code.co_name != "<module>" or code.co_filename.startswith("<"):
            return
        path = self.relative(code.co_filename)
        if path is None or not path.endswith(".py"):
            return
        self.instrument(code, path)
        self.enter(path)

    # ── Files, folders, programs ──────────────────────────────────────────────

    def _asker(self) -> bool:
        """Whether the read now happening is the test's own, not the test runner's.

        Returns:
            False for pytest, coverage, xdist and the import system.
        """
        frame = sys._getframe(2)
        while frame is not None:
            name = frame.f_code.co_filename
            if name != __file__ and not any(part in name for part in _PASSERS):
                return not any(part in name for part in _RUNNERS)
            frame = frame.f_back
        return True

    def _seen(self, kind: str, path: Any) -> None:
        """Keep a path the test read, listed or asked about.

        Args:
            kind: `opened`, `listed` or `probed`.
            path: The path.
        """
        if getattr(_PAUSED, "on", False):
            return
        found = self.relative(path)
        if found is not None and self._asker():
            self.add(kind, found)

    def _audited(self, event: str, arguments: tuple[Any, ...]) -> None:
        """The audit hook.

        Args:
            event: The event's name.
            arguments: Its arguments.
        """
        if not self.on or getattr(self._local, "busy", False):
            return
        if event == "exec":
            if isinstance(arguments[0], CodeType):
                self._guarded(self._executing, arguments[0])
        elif event == "open":
            path, mode, flags = arguments
            written = isinstance(mode, str) and mode[:1] in ("w", "x") and "+" not in mode
            if not (written or (mode is None and flags & os.O_WRONLY)) and not isinstance(path, int):
                self._guarded(self._seen, "opened", path)
        elif event in ("os.listdir", "os.scandir"):
            path = arguments[0] if arguments[0] is not None else "."
            if not isinstance(path, int):
                self._guarded(self._seen, "listed", path)
        elif event == "sqlite3.connect":
            self._guarded(self._seen, "opened", arguments[0])
        elif event == "cpython.run_file":
            self._guarded(self._seen, "opened", arguments[0])
        elif event == "subprocess.Popen":
            self._guarded(self._program, *arguments)
        elif event == "os.system":
            self._guarded(self.add, "opaque", "os.system")
        elif event in ("os.exec", "os.spawn", "os.posix_spawn"):
            caller = sys._getframe(1).f_code.co_filename
            if not caller.endswith("subprocess.py"):
                self._guarded(self.add, "opaque", event)

    def _guarded(self, function: Any, *arguments: Any) -> None:
        """Run a hook's own work without seeing it.

        Args:
            function: What to run.
            *arguments: Its arguments.
        """
        if getattr(self._local, "busy", False):
            return
        self._local.busy = True
        try:
            function(*arguments)
        finally:
            self._local.busy = False

    def _program(self, executable: Any, args: Any, cwd: Any, env: Any) -> None:
        """Decide whether a started program can be followed; keep the reason when it cannot.

        A Python process of this interpreter that inherits the recorder's variables records
        itself. A program whose own reads are unknown makes the file opaque when it is run in the
        repository or given a path of it.

        Args:
            executable: The program.
            args: Its arguments.
            cwd: Its folder, None for this process's.
            env: Its environment, None for this process's.
        """
        words = [args] if isinstance(args, (str, bytes)) else [os.fsdecode(os.fspath(word)) for word in args]
        program = os.fsdecode(os.fspath(executable))
        name = os.path.basename(program)
        environment = os.environ if env is None else {os.fsdecode(k): os.fsdecode(v) for k, v in env.items()}
        python = name.startswith("python") or program == sys.executable
        if not python and self._shebang_python(program):
            python, words = True, [program, *words]
            program = sys.executable
        if python:
            flags = []
            for word in words[1:]:
                if not word.startswith("-") or word in ("-c", "-m", "-"):
                    break
                flags.append(word)
            isolated = any(not flag.startswith("--") and set(flag[1:]) & {"I", "S", "E"} for flag in flags)
            resolved = os.path.realpath(program if os.sep in program else _which(program, environment))
            same = resolved == os.path.realpath(sys.executable)
            followed = CHILD in environment and "_stay_home" in environment.get("PYTHONPATH", "")
            if same and followed and not isolated:
                return
            self.add("opaque", f"a Python process the recorder cannot follow ({' '.join(words[1:3])[:80]})")
            return
        # `git -C <folder>` works there, whatever this process's folder is.
        if name == "git" and len(words) > 2 and words[1] == "-C":
            cwd, words = words[2], [words[0], *words[3:]]
        # A bare name is looked up in PATH, not in this folder.
        found = program if os.sep in program else _which(program, environment)
        inside = os.sep in found and self.relative(found) is not None
        if cwd is not None and self.relative(cwd) is not None:
            inside = True
        folder = os.fsdecode(os.fspath(cwd)) if cwd is not None else os.getcwd()
        for word in words[1:]:
            if self.root in word or (not word.startswith("-") and self._names_a_repository_path(folder, word)):
                inside = True
        if not inside and cwd is None and name not in _ARGUMENT_TOOLS and self.relative(os.getcwd()) is not None:
            inside = True
        if inside:
            self.add("opaque", f"starts {name} {' '.join(words[1:3])[:60]}".strip())

    def _names_a_repository_path(self, folder: str, word: str) -> bool:
        """Whether an argument names something of the repository.

        Args:
            folder: The program's folder.
            word: The argument.

        Returns:
            True when it does.
        """
        if not word or len(word) > 1000:
            return False
        path = os.path.join(folder, word)
        return self.relative(path) is not None and os.path.lexists(path)

    def _shebang_python(self, program: str) -> bool:
        """Whether a program is a script of this interpreter.

        Args:
            program: Its path.

        Returns:
            True when its first line names Python.
        """
        try:
            with open(program, "rb") as handle:
                first = handle.readline(200)
        except (OSError, ValueError):
            return False
        return first.startswith(b"#!") and b"python" in first

    # ── What the audit events do not say ──────────────────────────────────────

    def _wrap(self) -> None:
        """Watch existence checks and imports made by name, which raise no audit event."""
        for name in ("stat", "lstat", "access"):
            original = getattr(os, name)

            def probe(path: Any, *args: Any, _original: Any = original, **kwargs: Any) -> Any:
                if self.on and not isinstance(path, int) and not getattr(self._local, "busy", False):
                    if not kwargs.get("dir_fd"):
                        self._guarded(self._seen, "probed", path)
                return _original(path, *args, **kwargs)

            for supported in (os.supports_dir_fd, os.supports_follow_symlinks, os.supports_fd):
                if original in supported:
                    supported.add(probe)  # type: ignore[attr-defined]
            setattr(os, name, probe)
        original_import = importlib.import_module

        def import_module(name: str, package: str | None = None) -> Any:
            module = original_import(name, package)
            found = getattr(module, "__file__", None)
            if self.on and found:
                path = self.relative(found)
                if path is not None:
                    self.add("modules", path)
            return module

        importlib.import_module = import_module

    def dump(self) -> dict[str, dict[str, list[Any]]]:
        """The buckets, ready for JSON.

        Returns:
            Bucket to kind to sorted values.
        """
        return {name: {kind: sorted(found[kind]) for kind in KINDS} for name, found in self.buckets.items()}


def _skipped(relative: str) -> bool:
    """`impact.skipped`, loaded on first use: this module starts before `sys.path` is whole.

    Args:
        relative: A repository path.

    Returns:
        Whether it is no input.
    """
    global _rule
    if _rule is None:
        import runpy

        _rule = runpy.run_path(str(Path(__file__).with_name("impact.py")))["skipped"]
    return bool(_rule(relative))


_rule: Any = None


def _which(program: str, environment: Any) -> str:
    """The file a bare program name runs.

    Args:
        program: The name.
        environment: The child's environment.

    Returns:
        Its path, or the name.
    """
    for folder in environment.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(folder, program)
        if folder and os.access(candidate, os.X_OK):
            return candidate
    return program


def start_child() -> None:
    """Record this child process into the log its parent named, if it named one."""
    log = os.environ.get(CHILD)
    if not log or sys.version_info < (3, 12):
        return
    root = Path(__file__).resolve().parents[1]
    recorder = Recorder(root, log=log)
    _skipped("")
    recorder.start()
    # Where the pytest plugin finds it: an xdist worker records itself and stops this one.
    sys._tm_impact_child = recorder  # type: ignore[attr-defined]
