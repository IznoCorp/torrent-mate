"""The pytest plugin of the test impact record: `-p scripts.impact_plugin --impact-record <file>`.

It starts the recorder before any `conftest.py` is read, gives each test file its bucket (its
collection, its tests, their fixtures), keeps the session's fixtures and hooks in the bucket every
file shares, and writes at the end, per test file, whether it passed and what it used. Under
pytest-xdist each worker writes what it saw and the controller merges it all.

The record is written only of a run that ran its files whole: a selection by `-k`, `-m`,
`--lf`, `--deselect` or a `::` name, or an interrupted session, proves nothing.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scripts import impact, impact_recorder

#: The variable naming, to the workers, the folder they write their sightings in.
WORKSPACE = "TM_IMPACT_WORKSPACE"
_PARTIAL = ("-k", "-m", "--lf", "--last-failed", "--deselect", "--collect-only", "--co")


def pytest_addoption(parser: pytest.Parser) -> None:
    """Offer the option.

    Args:
        parser: pytest's parser.
    """
    parser.addoption("--impact-record", metavar="FILE", help="record what each test file executes and reads")


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> Iterator[None]:
    """Start recording before the first `conftest.py` is imported.

    Args:
        early_config: The configuration being built.

    Yields:
        To the loading itself.
    """
    target = early_config.known_args_namespace.impact_record
    if target:
        record = _Record(early_config, Path(target))
        early_config.pluginmanager.register(record, "test-impact-record")
    return (yield)


class _Record:
    """One process's part of a record."""

    def __init__(self, config: pytest.Config, target: Path) -> None:
        """Hook the process.

        Args:
            config: The configuration.
            target: The record's file.
        """
        self.config = config
        self.target = target.resolve()
        self.root = Path(config.rootpath).resolve()
        self.worker = os.environ.get("PYTEST_XDIST_WORKER")
        if self.worker:
            self.workspace = Path(os.environ[WORKSPACE])
        else:
            self.workspace = Path(tempfile.mkdtemp(prefix="test-impact-"))
            os.environ[WORKSPACE] = str(self.workspace)
        guard = str(self.root / "tests" / "_stay_home")
        os.environ["PYTHONPATH"] = os.pathsep.join(p for p in (guard, os.environ.get("PYTHONPATH")) if p)
        # Read before any conftest: the session then loads `.env` and pins variables, which the next
        # plan's process does not have.
        self.global_hash = "" if self.worker else impact.Tree(self.root).global_hash()
        self.logs: dict[str, str] = {}
        self.expected: dict[str, set[str]] = {}
        self.done: dict[str, set[str]] = {}
        self.red: set[str] = set()
        # An xdist worker is a Python process the controller started, so it began recording itself as a
        # child into the controller's log, which every file shares: everything would be every file's.
        inherited = getattr(sys, "_tm_impact_child", None)
        if self.worker and inherited is not None:
            inherited.stop()
        self.recorder = impact_recorder.Recorder(self.root)
        self._child_log("c")
        self.recorder.start()

    def _child_log(self, bucket: str) -> None:
        """Name to the processes started from now the log of a bucket.

        Args:
            bucket: The bucket.
        """
        if bucket not in self.logs:
            self.logs[bucket] = str(self.workspace / f"{self.worker or 'main'}-{len(self.logs)}.log")
        os.environ[impact_recorder.CHILD] = self.logs[bucket]

    def _turn(self, path: Path | None) -> None:
        """Record into a test file's bucket, or the shared one.

        Args:
            path: The file, None for what runs for every file.
        """
        bucket = "c"
        if path is not None:
            relative = self.recorder.relative(path)
            if relative is not None:
                bucket = f"f:{relative}"
        self._child_log(bucket)
        self.recorder.switch(bucket)

    # ── Buckets ───────────────────────────────────────────────────────────────

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_make_collect_report(self, collector: pytest.Collector) -> Iterator[None]:
        """A module's import and parametrization belong to its file.

        Args:
            collector: What is collected.

        Yields:
            To the collection.
        """
        if not isinstance(collector, pytest.Module):
            return (yield)
        before = self.recorder.current
        self._turn(collector.path)
        _forget_memos(self.root)
        try:
            return (yield)
        finally:
            self.recorder.switch(before)
            self._child_log(before)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item: pytest.Item) -> Iterator[None]:
        """A test's setup, call and teardown belong to its file.

        Args:
            item: The test.

        Yields:
            To the test.
        """
        self._turn(item.path)
        try:
            return (yield)
        finally:
            self._turn(None)

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(self, fixturedef: Any) -> Iterator[None]:
        """What a session or package fixture does serves every file after it.

        Args:
            fixturedef: The fixture.

        Yields:
            To the setup.
        """
        if fixturedef.scope not in ("session", "package"):
            return (yield)
        before = self.recorder.current
        self._child_log("c")
        self.recorder.switch("c")
        try:
            return (yield)
        finally:
            self._child_log(before)
            self.recorder.switch(before)

    def pytest_runtest_setup(self) -> None:
        """Empty the memos, so a value a former file computed is computed and seen again."""
        if self.recorder.current != getattr(self, "_emptied", None):
            self._emptied = self.recorder.current
            _forget_memos(self.root)

    # ── Outcomes ──────────────────────────────────────────────────────────────

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        """Note the tests each file holds.

        Args:
            session: The session.
        """
        for item in session.items:
            self.expected.setdefault(item.nodeid.partition("::")[0], set()).add(item.nodeid)

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node: Any, ids: list[str]) -> None:
        """Note the tests each file holds, as a worker collected them.

        Args:
            node: The worker.
            ids: Its tests.
        """
        for nodeid in ids:
            self.expected.setdefault(nodeid.partition("::")[0], set()).add(nodeid)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Note a test's outcome.

        Args:
            report: The report of one phase.
        """
        path = report.nodeid.partition("::")[0]
        if report.failed:
            self.red.add(path)
        if report.when == "teardown":
            self.done.setdefault(path, set()).add(report.nodeid)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """A file that could not be collected did not pass.

        Args:
            report: The collection's report.
        """
        if report.failed:
            self.red.add(report.nodeid.partition("::")[0])

    # ── The end ───────────────────────────────────────────────────────────────

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        """Write this process's sightings; the controller, or a lone process, writes the record.

        Args:
            session: The session.
            exitstatus: How it ended.
        """
        self._turn(None)
        self.recorder.stop()
        (self.workspace / f"{self.worker or 'main'}.json").write_text(json.dumps(self.recorder.dump()))
        (self.workspace / f"{self.worker or 'main'}.names").write_text(json.dumps(self.logs))
        if not self.worker:
            try:
                self._write(int(exitstatus))
            finally:
                shutil.rmtree(self.workspace, ignore_errors=True)

    def _sightings(self) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        """Every process's buckets and the children's logs, together.

        Returns:
            The buckets, and the shared one apart.
        """
        buckets: dict[str, dict[str, set[Any]]] = {}

        def keep(bucket: str, kind: str, value: Any) -> None:
            found = buckets.setdefault(bucket, {each: set() for each in impact_recorder.KINDS})
            found[kind].add(tuple(value) if kind == "funcs" else value)

        for dump in self.workspace.glob("*.json"):
            for bucket, found in json.loads(dump.read_text()).items():
                for kind, values in found.items():
                    for value in values:
                        keep(bucket, kind, value)
        # Each log's bucket is named by the process that handed it out.
        for names in self.workspace.glob("*.names"):
            for bucket, log in json.loads(names.read_text()).items():
                if Path(log).is_file():
                    for line in Path(log).read_text(errors="replace").splitlines():
                        kind, value = json.loads(line)
                        keep(bucket, kind, value)
        return buckets, buckets.pop("c", {})

    def _write(self, exitstatus: int) -> None:
        """Turn the sightings into the record.

        Args:
            exitstatus: How the session ended.
        """
        arguments = [str(argument) for argument in self.config.invocation_params.args]
        partial = any(a in _PARTIAL or "::" in a or a.startswith(("-k=", "--deselect=")) for a in arguments)
        whole = exitstatus in (0, 1) and not partial
        buckets, common = self._sightings()
        tree = impact.Tree(self.root)
        files: dict[str, Any] = {}
        for test, tests in sorted(self.expected.items()):
            inputs, opaque = impact.inputs_of(tree, test, buckets, common)
            green = whole and test not in self.red and tests <= self.done.get(test, set())
            if green or test in self.red:
                files[test] = {"green": green, "opaque": opaque, "inputs": inputs if green else {}}
        self.target.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(self.target, "wt", encoding="utf-8") as handle:
            record = {"global": self.global_hash, "passed": exitstatus == 0, "files": files}
            json.dump(record, handle, separators=(",", ":"))
        opaque_count = sum(1 for entry in files.values() if entry["opaque"])
        print(f"\ntest impact: {len(files)} files recorded, {opaque_count} opaque -> {self.target.name}")


def _forget_memos(root: Path) -> None:
    """Empty every `functools` memo of the repository's modules.

    A memo computed for one file and answered to the next hides the functions and files it was
    computed from. A memo of another kind that runs repository code or reads a repository file
    must empty itself here too (`docs/reference/testing.md`).

    Args:
        root: The repository.
    """
    prefix = str(root) + os.sep
    for module in list(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if not file or not file.startswith(prefix) or ".venv" in file:
            continue
        values = list(vars(module).values())
        for value in values:
            if isinstance(value, type) and value.__module__ == module.__name__:
                values.extend(getattr(member, "__func__", member) for member in list(vars(value).values()))
        for value in values:
            clear = getattr(value, "cache_clear", None) if callable(value) else None
            if clear is not None and not isinstance(value, type):
                clear()
