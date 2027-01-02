"""Shared pytest fixtures for PersonalScraper tests.

Installs structlog via :func:`personalscraper.logger.configure_logging` before any test runs,
so that stdlib-bridged `caplog` assertions see the expected records irrespective of which
subset of tests is collected (e.g. ``pytest tests/sorter/`` in isolation).
"""

# ── The session tests THIS checkout, on its own environment, or does not start ──
#
# A workspace whose `.venv` lacks the dev extra runs `pytest` on a global interpreter, with other
# dependency versions and another checkout's editable `personalscraper`: it printed « N passed » about
# code it never imported (row 724). First, before any import of the package.
import importlib.util as _importlib_util
import sys as _sys
from pathlib import Path as _Path

import pytest as _pytest

from tests._interpreter_guard import refusal as _refusal

_spec = _importlib_util.find_spec("personalscraper")
_refused = _refusal(_Path(__file__).resolve().parents[1], _spec.origin if _spec else None, _Path(_sys.prefix))
if _refused is not None:
    _pytest.exit(f"refused: {_refused}", returncode=4)

# ── The terminal must not decide whether the suite passes ────────────────────
#
# Rich honours `FORCE_COLOR` and `CLICOLOR_FORCE`, and it honours them even when
# it writes into a CAPTURED BUFFER rather than a terminal. A developer whose
# shell exports `FORCE_COLOR=3` — ordinary in modern terminal tooling — therefore
# gets `Disks \x1b[1m(\x1b[0m\x1b[1m3\x1b[0m configured…` where CI gets a plain
# `Disks (3 configured)`, and 105 CLI assertions fail on a machine where nothing
# is wrong with the code.
#
# CI never saw it because CI's environment happens to be plain. That is the
# defect worth naming: a gate that is green by accident of the environment is
# not a gate, and the suite must render the same for everyone who runs it.
#
# This runs at IMPORT time, before anything builds a Rich console —
# `personalscraper/cli_state.py` creates one at module scope, and Rich reads the
# environment once, at construction.
import os as _os

for _forced in ("FORCE_COLOR", "CLICOLOR_FORCE"):
    _os.environ.pop(_forced, None)
_os.environ["NO_COLOR"] = "1"

# The translation layer: strict (a missing key fails the test that reaches it) and pinned to English,
# because CI's locale is not the machine's and every assertion must read the same everywhere. A test
# that asserts French uses `use_language(Language.FR)`.
_os.environ.setdefault("PERSONALSCRAPER_I18N_STRICT", "1")
_os.environ.setdefault("PERSONALSCRAPER_LANG", "en")

# The environment: production, whatever the shell exports or the checkout's `.env` says. A dev
# checkout carries `PERSONALSCRAPER_ENV=dev`, and the suite's config is hermetic and unmarked, which
# the isolation guard refuses to anything but prod. Pinned here, at import time, because fixtures
# that build a Config can run before `_no_environment_setting`, and set explicitly (an unset variable
# is refused) so that `load_dotenv` (override=False) — below, and in every child process that
# imports the package — cannot put `dev` back.
_os.environ["PERSONALSCRAPER_ENV"] = "prod"

# E402 for the whole file, declared once with its reason rather than eleven
# times: the block above MUST precede every import, because Rich reads the
# environment when a Console is constructed and `personalscraper.cli_state`
# constructs one at module scope. Moving these imports up would put the
# console back at the mercy of the developer's terminal.
# ruff: noqa: E402

import inspect
import logging
import os
import shutil
import socket
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import fakeredis
import pytest
from dotenv import load_dotenv
from typer.testing import CliRunner as _RawCliRunner

import personalscraper.logger as _logger_mod
from personalscraper.config import Settings
from personalscraper.logger import configure_logging
from tests._fake_lengths import fake_ffprobe
from tests._stay_home import stay_home_guard

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


stay_home_guard.install()


def _patch_tenacity_sleep() -> None:
    """Replace tenacity sleep with a no-op so retries are instant in tests.

    Tenacity's Retrying class captures its sleep function as a default
    parameter at class-definition time (``from .nap import sleep``), so
    patching ``tenacity.nap.sleep`` after the module is loaded has no
    effect on already-created decorator instances.  Overriding the sleep
    argument in ``__init__`` ensures every Retrying object created after
    this patch uses a no-op without touching ``time.sleep`` globally.

    Must run at module level (import time), before any test module
    imports ``personalscraper.scraper.*`` which triggers ``@retry``
    decoration on ``TMDBClient._get`` and similar.
    """
    import tenacity as _tenacity

    def _noop_sleep(seconds: float) -> None:
        pass

    _original_init = _tenacity.Retrying.__init__

    def _patched_init(
        self: _tenacity.Retrying,
        *args: object,
        **kwargs: object,
    ) -> None:
        kwargs["sleep"] = _noop_sleep
        _original_init(self, *args, **kwargs)

    _tenacity.Retrying.__init__ = _patched_init


_patch_tenacity_sleep()


def _patch_json5_loads() -> None:
    """Parse one JSON5 text once per worker.

    ``json5`` is a pure-Python parser: the example configuration costs a tenth of a second, and nearly every
    test that builds the server reads it, several times over (35 of the 40 seconds of three save tests). The
    parser is a pure function of its text, so a text met again is answered from the first parse. Each caller
    gets a copy of its own: the values are mutable.
    """
    import pickle

    import json5

    _original_loads = json5.loads
    parsed: dict[str, bytes] = {}

    def _memoised_loads(s: str, *args: Any, **kwargs: Any) -> Any:
        if args or kwargs.keys() - {"encoding"} or not isinstance(s, str):
            return _original_loads(s, *args, **kwargs)
        if s not in parsed:
            parsed[s] = pickle.dumps(_original_loads(s))
        return pickle.loads(parsed[s])

    def _memoised_load(fp: Any, *args: Any, **kwargs: Any) -> Any:
        return _memoised_loads(fp.read(), *args, **kwargs)

    json5.loads = _memoised_loads
    json5.load = _memoised_load


_patch_json5_loads()


def _patch_fastapi_routes() -> None:
    """Read what one route takes and answers once per worker.

    FastAPI reads them again for every application that includes the route, and nearly every test of
    ``tests/http_v1`` builds one: ninety routes, nine answers each, two thirds of the time of a test file. An answer's
    field made of a name, a type and a mode alone is a pure function of the three, and a route's parameters are one
    of its path, its endpoint and its dependencies: nothing writes to either once built, and an application's
    ``dependency_overrides`` are read at each request. Anything more is built as before.
    """
    import fastapi.routing

    _original_create = fastapi.routing.create_model_field
    built: dict[tuple[str, Any, str], Any] = {}

    def _memoised_create(*args: Any, **kwargs: Any) -> Any:
        if args or kwargs.keys() != {"name", "type_", "mode"}:
            return _original_create(*args, **kwargs)
        key = (kwargs["name"], kwargs["type_"], kwargs["mode"])
        try:
            known = built.get(key)
        except TypeError:  # a type that cannot be a key
            return _original_create(**kwargs)
        if known is None:
            known = built[key] = _original_create(**kwargs)
        return known

    _original_dependant = fastapi.routing._build_dependant_with_parameterless_dependencies
    read: dict[tuple[Any, ...], Any] = {}

    def _memoised_dependant(*, path: str, call: Any, dependencies: Any) -> Any:
        key = (path, call, *dependencies)
        try:
            known = read.get(key)
        except TypeError:  # a dependency that cannot be a key
            return _original_dependant(path=path, call=call, dependencies=dependencies)
        if known is None:
            known = read[key] = _original_dependant(path=path, call=call, dependencies=dependencies)
        return known

    fastapi.routing.create_model_field = _memoised_create
    fastapi.routing._build_dependant_with_parameterless_dependencies = _memoised_dependant


_patch_fastapi_routes()


def _patch_fakeredis_database() -> None:
    """Give every fake server its database before any thread can connect to it.

    fakeredis creates a server's database when a connection first asks for it, through an
    unguarded ``defaultdict``, and redis-py opens a connection outside its pool's lock. Two
    threads connecting at once (a publisher's worker and the test polling its stream) each get
    a database of their own: the writes succeed, and the reader sees an empty stream.
    """
    _original_init = fakeredis.FakeServer.__init__

    def _patched_init(self: fakeredis.FakeServer, *args: Any, **kwargs: Any) -> None:
        _original_init(self, *args, **kwargs)
        self.dbs[0]  # the first read creates it; every client here uses database 0

    fakeredis.FakeServer.__init__ = _patched_init


_patch_fakeredis_database()


def make_cli_runner() -> _RawCliRunner:
    """Return a CliRunner that separates stdout from stderr across click versions.

    Click 8.2 removed the ``mix_stderr`` keyword (separated streams became the
    default).  Older click required ``mix_stderr=False`` to get the same behaviour.
    Typer subclasses click's CliRunner, so the keyword propagates through.  This
    helper inspects the constructor signature and passes the keyword only when
    it is still accepted.
    """
    if "mix_stderr" in inspect.signature(_RawCliRunner.__init__).parameters:
        # Older Click signatures still accept mix_stderr; the runtime check
        # above guards against newer versions where it has been removed.
        return _RawCliRunner(mix_stderr=False)  # type: ignore[call-arg]
    return _RawCliRunner()


# Expose shared fixtures from the fixtures package
pytest_plugins = ["tests.fixtures.config", "tests.fixtures.settings_stub"]

# Disable Rich/Typer color output so help-text assertions (e.g. "--disk" in output)
# match the rendered text without ANSI escape codes splitting option names.
os.environ.setdefault("NO_COLOR", "1")
os.environ.setdefault("TERM", "dumb")

# Patch targets for the eager config load in the CLI callback.
_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_RESOLVE_PATH = "personalscraper.conf.loader.resolve_config_path"


@pytest.fixture(autouse=True)
def _tmp_dirs_count_as_mounted(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a ``tmp_path`` folder stand for a mounted disk, unless the test says otherwise.

    The disk-presence predicate refuses a folder whose volume is the root filesystem,
    and a ``tmp_path`` folder is exactly that. Most tests only need a disk that is
    there, so the mount-root seam answers « yes » for any path. A test about the
    predicate itself carries ``@pytest.mark.real_mount_check`` and keeps the real
    reading.

    Args:
        request: The pytest request, read for the ``real_mount_check`` marker.
        monkeypatch: The test's own monkeypatch. The seam is set through it, not through a
            ``patch`` context of this fixture: a test that patches the same seam with
            ``monkeypatch`` is undone by the same stack, in reverse order. With a separate
            ``patch`` context the fixture exits first and the test's undo then puts the
            fixture's « yes » back, which leaks to the next test on the worker.
    """
    if request.node.get_closest_marker("real_mount_check"):
        return
    monkeypatch.setattr("personalscraper.core.sqlite._fs_probe._is_mount_root", lambda path: True)


@pytest.fixture(autouse=True)
def _promises_of_room_stay_in_the_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the room a test's filing promises out of the user's cache, where a real run reads it."""
    from personalscraper.core import disk_space

    promises = tmp_path.parent / f"{tmp_path.name}-disk-promises"
    monkeypatch.setattr(disk_space, "promises_dir", lambda: promises)


@pytest.fixture(autouse=True)
def _videos_say_their_length(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a few bytes stand for a whole video, unless the test says otherwise.

    A file that replaces another is measured first, and one nothing can measure replaces nothing. A test's fake
    video says its length (``tests/_fake_lengths.py``), or is as long as every other. A test about the
    reading itself carries ``@pytest.mark.real_lengths``.

    Args:
        request: The pytest request, read for the ``real_lengths`` marker.
        monkeypatch: The test's own monkeypatch, so that a test patching the same seam is undone in reverse order.
    """
    if not request.node.get_closest_marker("real_lengths"):
        monkeypatch.setattr("personalscraper.core.video_length._ask", fake_ffprobe)
        monkeypatch.setattr("personalscraper.core.video_length._breaks_on_its_way", lambda _video: False)


@pytest.fixture(autouse=True)
def _no_real_redis(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every test off the machine's Redis, unless it says otherwise.

    ``web.enabled`` defaults to True, so code that streams its events would write a test's
    into the live stream. Both ``from_url`` constructors, sync and async, hand out fakes of
    one server per test. A test that reads the stream patches over this one; a test that
    needs a real connection carries ``@pytest.mark.real_redis``.

    Args:
        request: The pytest request, read for the ``real_redis`` marker.
        monkeypatch: The test's own monkeypatch, so that a test patching the same seam is
            undone in reverse order.
    """
    if request.node.get_closest_marker("real_redis"):
        return
    server = fakeredis.FakeServer()

    def fake_client(_url: str, **kwargs: Any) -> fakeredis.FakeRedis:
        return fakeredis.FakeRedis(server=server, decode_responses=kwargs.get("decode_responses", False))

    def fake_async_client(_url: str, **kwargs: Any) -> fakeredis.FakeAsyncRedis:
        return fakeredis.FakeAsyncRedis(server=server, decode_responses=kwargs.get("decode_responses", False))

    monkeypatch.setattr("redis.Redis.from_url", fake_client)
    monkeypatch.setattr("redis.asyncio.Redis.from_url", fake_async_client)


@pytest.fixture(autouse=True)
def _clean_structlog_contextvars() -> Iterator[None]:
    """Start and end every test with no structlog context bound.

    structlog contextvars live per worker, not per test: a ``run_id`` (or any key) bound by
    one test would otherwise ride on every later log record of the same ``-n auto`` worker
    and break tests that assert a record's exact fields.

    Yields:
        None, with the context cleared before and after the test.
    """
    import structlog

    structlog.contextvars.clear_contextvars()
    yield
    structlog.contextvars.clear_contextvars()


@pytest.fixture(autouse=True)
def _nobody_follows_the_renames() -> Iterator[None]:
    """End every test with no process-wide listener of the staged folders' renames.

    Building an application context sets one on that context's stores: a later test of the same worker would move
    records in the stores of another.

    Yields:
        None, with no listener after the test.
    """
    from personalscraper.core.folder_renames import follow_every_rename

    yield
    follow_every_rename(None)


@pytest.fixture(autouse=True)
def _every_service_answers() -> Iterator[None]:
    """Start every test with no outage under way in the process's own record.

    A test that leaves a client down would otherwise keep a later one of the same worker from reading the line that
    says the start of its own.

    Yields:
        None, with no outage before the test.
    """
    from personalscraper.core.outages import OUTAGES

    OUTAGES.forget()
    yield


@pytest.fixture(autouse=True)
def _restore_cli_state() -> Iterator[None]:
    """End every test with the CLI's process-wide ``state`` as it began.

    The root callback of the app (``personalscraper.cli.main``) REPLACES ``state["console"]`` with a
    fresh ``Console(quiet=...)`` and sets ``verbose``, ``quiet`` and ``format``, and nothing puts them
    back. A test that runs the app with ``--quiet`` therefore leaves a muted console to every later
    test of the same worker, and a test that reads what a command prints through ``capsys`` gets
    ``''``: the refusal of a step under a supervisor failed so in CI, in whatever order xdist dealt
    the tests. The dict is restored in place, since modules hold the object itself.

    Yields:
        None, with ``state`` restored after the test.
    """
    from personalscraper.cli_state import state

    saved = dict(state)
    yield
    state.clear()
    state.update(saved)


@pytest.fixture(autouse=True)
def _restore_logging_state() -> Iterator[None]:
    """End every test with the stdlib logging handlers and levels as it began.

    ``configure_logging`` (which the app's root callback calls too) hands the whole tree to
    ``dictConfig``: it closes and drops the handlers of the session, installs a console and a file
    handler of its own, and sets the levels of a dozen loggers. A test that monkeypatches ``LOGS_DIR``
    to its ``tmp_path`` and runs the app therefore leaves a file handler on that folder to every later
    test of the worker, and the first log record written once the folder is gone raises
    ``FileNotFoundError`` in ``logging``. The handlers a test added are removed and closed, the ones
    the session had are put back, and every level returns. pytest's own capture handlers are neither
    snapshotted nor touched: the plugin adds and removes them around each phase itself.

    Yields:
        None, with the logging tree restored after the test.
    """
    import logging

    from _pytest.logging import LogCaptureHandler

    def _own(handlers: list[logging.Handler]) -> list[logging.Handler]:
        return [handler for handler in handlers if not isinstance(handler, LogCaptureHandler)]

    root = logging.getLogger()
    handlers = _own(root.handlers)
    root_level = root.level
    levels = {
        name: (found.level, found.propagate, found.disabled)
        for name, found in list(logging.root.manager.loggerDict.items())
        if isinstance(found, logging.Logger)
    }
    yield
    for added in _own(root.handlers):
        if added not in handlers:
            root.removeHandler(added)
            added.close()
    for kept in handlers:
        if kept not in root.handlers:
            root.addHandler(kept)
    root.setLevel(root_level)
    for name, (level, propagate, disabled) in levels.items():
        restored = logging.getLogger(name)
        restored.setLevel(level)
        restored.propagate = propagate
        restored.disabled = disabled


@pytest.fixture(autouse=True)
def _process_state_given_back() -> Iterator[None]:
    """Fail the test that leaves a signal handler or a correlation id to the next one, and put both back.

    Yields:
        None, inside :func:`tests._process_state.process_state_given_back`.
    """
    from tests._process_state import process_state_given_back

    with process_state_given_back():
        yield


#: The keys the configured processor chain adds to every event, which ``capture_logs`` never shows.
_STRUCTLOG_FRAME = frozenset({"level", "logger", "timestamp"})

#: What :func:`logged_events` hands a test: open it around the code whose events it reads.
LoggedEvents = Callable[[], AbstractContextManager[list[dict[str, Any]]]]


@pytest.fixture
def logged_events(caplog: pytest.LogCaptureFixture) -> LoggedEvents:
    """Read the structlog events logged inside a block, whatever the order the tests ran in.

    ``structlog.testing.capture_logs`` misses them depending on order. It swaps the capture into
    the processor list configured NOW, in place; but ``cache_logger_on_first_use`` pins a
    module-level ``log = get_logger(...)`` to the list that was configured at its first use. A
    CLI run in the same worker calls ``configure_logging``, which configures a NEW list, and from
    then on every logger cached before it writes past the capture — an empty capture. Every event
    still reaches the stdlib logger it is rendered through, so this reads ``caplog``'s records.

    Each event has the ``capture_logs`` shape: the logged keys, ``event`` and ``log_level``,
    without the frame the processor chain adds (``level``, ``logger``, ``timestamp``). The chain
    ran, so a value :func:`personalscraper.logger.redact_secrets` masks is masked here too.

    Args:
        caplog: pytest's log capture.

    Returns:
        A factory of context managers, each yielding the list of the events logged inside it,
        filled when the block exits.
    """
    caplog.set_level(logging.DEBUG)

    @contextmanager
    def capture() -> Iterator[list[dict[str, Any]]]:
        start = len(caplog.records)
        events: list[dict[str, Any]] = []
        try:
            yield events
            # A CLI run whose logging setup swapped caplog's handler out leaves this capture empty.
            assert caplog.handler in logging.getLogger().handlers, "caplog left the root logger: kept_log_capture"
        finally:
            for record in caplog.records[start:]:
                if isinstance(record.msg, dict):
                    event = {key: value for key, value in record.msg.items() if key not in _STRUCTLOG_FRAME}
                    events.append({**event, "log_level": record.levelname.lower()})

    return capture


@pytest.fixture
def kept_log_capture() -> Iterator[None]:
    """Keep pytest's log capture attached through a CLI run.

    The CLI's callback runs ``configure_logging``, whose ``dictConfig`` replaces the root
    logger's handlers, ``caplog``'s among them: every record after it would go unseen, a
    « never logged » assertion would pass on nothing and a « logged » one would fail for the wrong
    reason. A test that runs a CLI command and then reads ``caplog`` or :func:`logged_events` uses
    this fixture. The session's structlog chain, set up above, stays the one in force.

    Yields:
        Nothing; the patch holds while the test runs.
    """
    with patch("personalscraper.cli.configure_logging"):
        yield


#: Sets the project's configured language for one test (``PERSONALSCRAPER_LANG``).
ConfiguredLanguage = Callable[[str], None]


@pytest.fixture
def configured_language(monkeypatch: pytest.MonkeyPatch) -> Iterator[ConfiguredLanguage]:
    """Configure the project's language for one test, as ``PERSONALSCRAPER_LANG`` names it.

    The translation layer resolves the process language once and caches it; the cache is
    cleared when the language is set and again after the test, so no other test inherits it.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Yields:
        A setter taking the variable's value (``fr``, ``en``, or ``""`` for none configured).
    """
    from personalscraper.i18n import LANGUAGE_VARIABLE, _process_language

    def configure(value: str) -> None:
        monkeypatch.setenv(LANGUAGE_VARIABLE, value)
        for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
            monkeypatch.delenv(variable, raising=False)
        _process_language.cache_clear()

    yield configure
    _process_language.cache_clear()


@pytest.fixture(autouse=True)
def _no_environment_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with ``PERSONALSCRAPER_ENV=prod``, i.e. the production store names.

    The real ``.env`` is loaded into ``os.environ`` by this module, and a developer shell
    may export the variable; either would rename every derived store file under the tests.
    The variable is set explicitly rather than deleted: an unset one is refused, and the
    package calls ``load_dotenv()`` (``override=False``) in every process it is imported in,
    so a deleted variable would also let a dev checkout's ``.env`` turn a child process into ``dev`` on the
    hermetic, unmarked test config. A test about the setting sets it itself.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


@pytest.fixture(autouse=True)
def _neutralize_external_notify_creds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force external-notification credentials empty for every test.

    This module calls :func:`load_dotenv` (top of file) so the real ``.env`` —
    including ``HEALTHCHECK_URL`` / ``FCM_SERVICE_ACCOUNT_FILE`` —
    leaks into ``os.environ`` for the whole session. Any test that invokes the
    real ``run`` command (e.g. the E2E dry-run staging tests) would then ping the
    operator's healthcheck or push to his devices — on every local ``pytest``
    run, i.e. every ``git push`` via the pre-push hook.

    Setting these vars to ``""`` makes the corresponding ``Settings`` fields
    empty (an explicit environment variable overrides the on-disk ``.env`` in
    pydantic-settings), so ``HealthcheckClient.is_configured`` returns ``False``
    and no external send is ever attempted. Tests that genuinely exercise a
    notifier construct it directly with explicit arguments and are unaffected;
    tests asserting the "configured" branch patch ``is_configured`` themselves,
    overriding this default.
    """
    for _var in ("HEALTHCHECK_URL", "FCM_SERVICE_ACCOUNT_FILE"):
        monkeypatch.setenv(_var, "")


@pytest.fixture(autouse=True)
def _no_plex_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave every test without a Plex server, a Plex token or a token vault key.

    This module loads the repository's ``.env``: its ``PLEX_TOKEN`` would give the Plex door
    ``build_app_services`` composes — in any suite — a real server and a real plex.tv client,
    and its ``PLEX_TOKEN_KEYS`` a real vault. Emptied, the door refuses
    ``plex.server_unreachable`` before asking plex.tv; a test of the door swaps in one over
    fakes. ``PLEX_URL`` is pinned to the setting's default rather than emptied, so a test of
    that default still reads it.

    Args:
        monkeypatch: pytest's monkeypatch.
    """
    monkeypatch.setenv("PLEX_TOKEN", "")
    monkeypatch.setenv("PLEX_TOKEN_KEYS", "")
    monkeypatch.setenv("PLEX_URL", Settings.model_fields["plex_url"].default)


@pytest.fixture(autouse=True)
def _no_torrent_client(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave every test without the credentials of a torrent client: none is ever contacted.

    The ``.env`` read at the import holds the real ones, and a worktree finds the main checkout's. A test that
    reached the real loader with ``config.example``, whose client is enabled, then opened a session on the
    operator's qBittorrent. Emptied, the factory refuses before any connection; a test of a client gives its own.

    Args:
        request: The test: the manual end-to-end ones need the real client and keep it.
        monkeypatch: pytest's monkeypatch.
    """
    if "e2e" in request.path.relative_to(Path(__file__).parent).parts[:1]:
        return
    for name in ("QBIT_USERNAME", "QBIT_PASSWORD"):
        monkeypatch.setenv(name, "")


@pytest.fixture(scope="session", autouse=True)
def _hermetic_config_dir(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Point config resolution at a throwaway COPY of config.example (config-home #326).

    Live incident (2026-08-01, on the config-home branch itself): an e2e
    ``--sync`` test resolved the LIVE ``./config`` via the CWD fallback and
    rewrote ``config/config.json5`` (injected fixture keys, destroyed the
    header comments) — the exact working-tree contamination class this
    feature eliminates. This session-scoped guard makes the whole suite
    hermetic: any test that resolves a config dir without explicit isolation
    reads a valid example copy (CI parity — the CI test job pins the same
    via job env), and any leaky WRITE lands in the throwaway copy, never in
    the repo or the canonical dir. Tests that need a specific config still
    override per-test (monkeypatch.setenv / --config / --output).
    """
    import shutil

    example_src = Path(__file__).parent.parent / "config.example"
    session_config: Path = tmp_path_factory.mktemp("hermetic-config", numbered=True) / "config"
    shutil.copytree(example_src, session_config)
    mp = pytest.MonkeyPatch()
    mp.setenv("PERSONALSCRAPER_CONFIG", str(session_config))
    # Session-scoped patch: no undo needed (the env must hold for the whole run).


@pytest.fixture(scope="session", autouse=True)
def _configure_logging_for_tests(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Configure structlog once per session for caplog interop.

    Points LOGS_DIR to a temporary directory so tests never write to the
    real ``logs/`` directory at the repository root.  Wraps the call in
    try/except so a misconfiguration surfaces as an explicit pytest failure
    rather than a silent no-op that lets later assertions fail for obscure
    reasons.

    Args:
        tmp_path_factory: Session-scoped factory for temporary directories.
    """
    # Redirect log output to a per-session temp dir so the real logs/ dir is
    # never touched during the test run.
    session_logs_dir: Path = tmp_path_factory.mktemp("logs", numbered=True)

    # Use pytest.MonkeyPatch.context() for session-scoped attribute patching
    # (the function-scoped monkeypatch fixture is not available here).
    mp = pytest.MonkeyPatch()
    mp.setattr(_logger_mod, "LOGS_DIR", session_logs_dir)
    # Session-scoped patch: no undo needed (all tests share the same logs dir).

    try:
        configure_logging(verbose=False, quiet=False)
    except Exception as exc:  # noqa: BLE001 — surface any misconfiguration
        pytest.fail(f"configure_logging() failed: {exc}")

    # Replace the expensive ConsoleRenderer on the console handler with a fast
    # KeyValueRenderer.  ConsoleRenderer can take ~1 s per log call (coloring,
    # rich formatting), which adds up to 4+ s per tenacity-based timeout test.
    _replace_console_renderer_for_tests()


def _replace_console_renderer_for_tests() -> None:
    """Swap ConsoleRenderer → KeyValueRenderer on the console logging handler.

    Called once per session after ``configure_logging()`` so that log output
    remains inspectable (via ``caplog``) but does not pay the ~1 s per-call
    formatting cost of the colored dev renderer.
    """
    import logging

    import structlog.dev
    import structlog.processors

    root = logging.getLogger()
    for handler in root.handlers:
        if handler.get_name() == "console":
            fmt = handler.formatter
            if hasattr(fmt, "processors"):
                # ProcessorFormatter stores processors as a list; swap the
                # ConsoleRenderer for a cheap KeyValueRenderer.
                new_procs = [
                    structlog.processors.KeyValueRenderer(sort_keys=False)
                    if isinstance(p, structlog.dev.ConsoleRenderer)
                    else p
                    for p in fmt.processors
                ]
                fmt.processors = new_procs
            break


@pytest.fixture(scope="session", autouse=True)
def _provider_credentials_for_the_suite() -> None:
    """Gives the provider registry credentials to boot with, if nothing else has.

    THE SUITE MUST NOT DEPEND ON AN UNTRACKED FILE. `ProviderRegistry`'s boot
    validation refuses an empty `TMDB_API_KEY` / `TVDB_API_KEY`, and the app
    factory boots it — so `test_lookup_unknown_id_is_a_404_not_a_nameless_row`
    failed with a 502 in any checkout without a `.env`, even though the test
    monkeypatches the provider clients it uses. Locally `.env` supplied them
    through `load_dotenv()`; CI supplied them in the job. A fresh clone and a
    git worktree had neither, so `make test` was red out of the box and the
    cause looked like a broken test rather than a missing file.

    Real values are never overwritten: a run that HAS credentials keeps them,
    so the network-marked tests still reach the real providers.
    """
    for name in ("TMDB_API_KEY", "TVDB_API_KEY"):
        if not os.environ.get(name):
            os.environ[name] = "dummy-for-tests"


# NOTE: The legacy autouse `_patch_provider_registry_for_cli_tests` fixture was
# removed in feat/registry Phase 15. CLI tests now rely on:
#   - tests/fixtures/settings_stub.make_typed_settings_stub() — typed Settings
#     with dummy credentials that boot ProviderRegistry cleanly (Phase 9.1).
#   - TVDBClient deferred bootstrap (Phase 14) — no HTTP call at __init__.
# Real ProviderRegistry boots silently end-to-end on every CLI test.


@pytest.fixture
def ffmpeg() -> None:
    """Require ``ffmpeg``: a test that asks it never passes unrun in CI, and is skipped on a machine without it."""
    if shutil.which("ffmpeg") is not None:
        return
    if os.environ.get("CI"):
        pytest.fail("ffmpeg is not installed: ci.yml's apt-install step of the shards installs it")
    pytest.skip("ffmpeg is not installed")


@pytest.fixture(autouse=True)
def _mock_cli_config_load(request, test_config):
    """Patch the eager config load in the CLI callback for CLI test files only.

    Intercepts load_config / resolve_config_path so tests do not need a
    real config.json5 on disk. Only active for test files that invoke the
    Typer CLI via CliRunner (test_cli.py, test_logger_cli.py). Other test
    files (e.g. tests/conf/) call the loader directly and are unaffected.

    Args:
        request: Pytest request object for introspection.
        test_config: Synthetic Config fixture from tests/fixtures/config.py.
    """
    # Only intercept in files that drive the CLI via CliRunner.
    # The skill + indexer/scanner test files were added to this set on
    # 2026-05-23 because their cmd-existence smoke tests invoke `--help`
    # via CliRunner / subprocess and sometimes trip the eager config load
    # via cross-worker xdist state leak (pre-existing intermittent failures
    # documented in IMPLEMENTATION.md "Known flaky / env-dependent tests").
    cli_test_files = {
        "test_cli.py",
        "test_logger_cli.py",
        "test_init_canonical.py",
        "test_scrape_resolve.py",
    }
    if request.fspath.basename not in cli_test_files:
        yield
        return

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
    ):
        yield


@pytest.fixture(autouse=True)
def _stub_pipeline_steps(request, monkeypatch):
    """No-op stub for all pipeline step run_* functions, scoped to test_cli.py.

    Eliminates the repetitive per-test ``@patch("personalscraper.<module>.run_*")``
    decorators that stub out step execution in CLI tests.  Only active when
    ``test_cli.py`` is being collected; all other test files are unaffected.

    The fixture patches:

    * ``write_hold`` of the boundary, ``run`` and the catalogue guard → lets the command write
    * ``personalscraper.cli_helpers.run_ingest``       → returns a no-op ``StepReport``
    * ``personalscraper.sorter.run.run_sort``  → returns a no-op ``StepReport``
    * ``personalscraper.scraper.run.run_scrape`` → returns a no-op ``StepReport``
    * ``personalscraper.process.run.run_process`` → returns a 3-tuple of ``StepReport``
    * ``personalscraper.pipeline.Pipeline.run``  → returns a minimal ``PipelineReport``
    * ``personalscraper.api.notify.healthchecks.HealthcheckClient.is_configured`` → returns ``False``
    * ``personalscraper.logger.cleanup_old_logs``               → returns ``0``

    Per-test ``@patch`` decorators override these defaults where a test must
    assert on specific call arguments or return values (wiring tests).

    Args:
        request: Pytest request object used to inspect the active test file.
        monkeypatch: Pytest monkeypatch fixture for attribute replacement.
    """
    if request.fspath.basename != "test_cli.py":
        yield
        return

    from datetime import datetime, timedelta

    from personalscraper.models import PipelineReport, StepReport

    # Build a minimal 7-step PipelineReport for the `run` command default stub.
    _report = PipelineReport(started_at=datetime(2026, 1, 1))
    for _name in ("ingest", "sort", "clean", "scrape", "cleanup", "verify", "dispatch"):
        _report.add_step(_name, StepReport(name=_name))
    _report.finished_at = datetime(2026, 1, 1) + timedelta(seconds=1)

    # The right to write — every CLI command that writes holds the lease (``cli_helpers.write_hold``).
    # The guard is stood down in every module that enters it, so no lease is ever claimed in the real
    # ``app.db`` during test_cli.py.
    import importlib  # noqa: PLC0415 — ``cli_helpers.boundary`` the name is the decorator; the module is imported

    from tests._doubles.write_hold import free_hold  # noqa: PLC0415

    for _module in (
        "personalscraper.cli_helpers.boundary",
        "personalscraper.commands.pipeline",
        "personalscraper.cli_helpers.catalogue_hold",
    ):
        monkeypatch.setattr(importlib.import_module(_module), "write_hold", free_hold())

    # Standalone step commands.
    monkeypatch.setattr(
        "personalscraper.cli_helpers.run_ingest",
        lambda *a, **kw: StepReport(name="ingest"),
    )
    monkeypatch.setattr(
        "personalscraper.sorter.run.run_sort",
        lambda *a, **kw: StepReport(name="sort"),
    )
    monkeypatch.setattr(
        "personalscraper.scraper.run.run_scrape",
        lambda *a, **kw: StepReport(name="scrape"),
    )
    monkeypatch.setattr(
        "personalscraper.process.run.run_process",
        lambda *a, **kw: (
            StepReport(name="clean"),
            StepReport(name="scrape"),
            StepReport(name="cleanup"),
        ),
    )

    # Pipeline orchestrator used by `personalscraper run`.
    import personalscraper.pipeline as _pipeline_mod

    # ``Pipeline.run`` accepts run-scope flags as keyword-only kwargs
    # (``dry_run``, ``interactive``, ``verbose``, ``step_overrides``,
    # ``skip_trailers``, ``continue_on_trailer_error``). The stub must
    # accept and discard any of them.
    monkeypatch.setattr(_pipeline_mod.Pipeline, "run", lambda self, **_kw: _report)

    # Healthcheck helpers called inside the `run` command.
    monkeypatch.setattr(
        "personalscraper.api.notify.healthchecks.HealthcheckClient.is_configured",
        staticmethod(lambda *a, **kw: False),
    )
    monkeypatch.setattr("personalscraper.logger.cleanup_old_logs", lambda *a, **kw: 0)
    yield


@pytest.fixture(scope="session", autouse=True)
def _no_magicmock_files_leaked(tmp_path_factory: pytest.TempPathFactory):
    """Assert that no ``<MagicMock …>`` files are leaked to the working directory.

    Session-scoped sentinel that snapshots the current working directory before
    any test runs and fails at session teardown if any file whose name starts
    with ``<MagicMock`` still exists.  These files are produced when a
    ``MagicMock()`` config is passed to code that calls
    ``state_file.with_suffix(".lock")`` — the mock's ``__str__`` repr is used
    as the file-system path (finding 10.5/C1).

    The fixture is session-scoped and autouse so it always runs, regardless of
    which subset of tests is collected.

    Args:
        tmp_path_factory: Required by session-scoped fixtures; unused directly
            but ensures this fixture runs in the same session as the other
            session-scoped autouse fixtures.
    """
    # Directories no test writes to are not entered: filtered after a whole walk, they cost sixteen seconds a worker
    # on a checkout holding worktrees and their ``node_modules``.
    _SKIP_DIRS = frozenset({"__pycache__", ".git", ".claude", ".venv", ".tox", "node_modules", ".mypy_cache"})
    cwd = Path.cwd()
    yield
    # Teardown: walk cwd recursively, its other subdirectories (.data/, logs/) included.
    leaked: list[Path] = []
    for folder, subfolders, files in os.walk(cwd):
        subfolders[:] = [name for name in subfolders if name not in _SKIP_DIRS]
        leaked += [Path(folder, name) for name in (*subfolders, *files) if name.startswith("<MagicMock")]
    if leaked:
        paths_str = "\n  ".join(str(p) for p in leaked)
        pytest.fail(
            f"MagicMock file(s) leaked to working directory — a test passed a "
            f"bare MagicMock to code that writes to the filesystem:\n  {paths_str}"
        )


@pytest.fixture
def mock_settings(tmp_path, monkeypatch):
    """Provide a Settings instance with temp paths and no real .env.

    V15: disk paths and staging/torrent dirs removed from Settings — they now
    live in Config (conf/models.py). This fixture only sets env vars for
    fields that still exist in Settings.

    Args:
        tmp_path: Pytest temporary directory fixture.
        monkeypatch: Pytest monkeypatch fixture for env vars.

    Returns:
        A Settings instance with neutral test values.
    """
    return Settings(_env_file=None)  # type: ignore[call-arg]


#: The marks of the tests that reach a real service, each run by hand.
_REACHES_OUTSIDE = ("network", "e2e", "e2e_torrent", "e2e_idempotence", "app_e2e")
#: How much of the ledger of refused connections the tests before read.
_refusals_read = 0


@pytest.fixture(scope="session", autouse=True)
def _connections_ledger(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Give this session, and every process its tests start, the ledger of the connections refused.

    Args:
        tmp_path_factory: Session-scoped factory for temporary directories.
    """
    stay_home_guard.open_ledger(tmp_path_factory.mktemp("stay-home"))


@pytest.fixture
def dead_host() -> str:
    """Give the address of a server that is there no more: the test opened its port, then closed it.

    Returns:
        Its base URL, which refuses every connection.
    """
    with socket.create_server(("127.0.0.1", 0)) as server:
        return f"http://127.0.0.1:{server.getsockname()[1]}"


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item) -> Iterator[None]:
    """Let the tests that reach a real service, and them alone, connect to it.

    Args:
        item: The test.

    Yields:
        To the test, its setup and its teardown.
    """
    if not any(item.get_closest_marker(mark) for mark in _REACHES_OUTSIDE):
        return (yield)
    os.environ[stay_home_guard.OUTSIDE] = "1"
    try:
        return (yield)
    finally:
        del os.environ[stay_home_guard.OUTSIDE]


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown() -> Iterator[None]:
    """Fail a test that tried to reach what it does not serve, though the application caught the refusal.

    Read once every fixture is torn down: a server or a thread of the test may ask until then.

    Yields:
        To the teardown itself.
    """
    global _refusals_read
    try:
        result = yield
    finally:
        # Read whatever the teardown came to: left there, they would be said of the next test.
        refused, _refusals_read = stay_home_guard.refused_since(_refusals_read)
    if refused:
        said = "\n  ".join(dict.fromkeys(refused))
        pytest.fail(f"this test tried to reach what it does not serve:\n  {said}", pytrace=False)
    return result


def pytest_configure(config: pytest.Config) -> None:
    """Collect the paths given in the order of the tree, each folder in one go.

    pytest 9.1 matches a ``conftest.py``'s fixtures by the folder's own node, and a file given directly makes its
    folder collected again, every folder beneath with a NEW node. ``tests/commands/a.py tests/b.py
    tests/commands/c.py`` therefore ran ``c.py`` without the fixtures of ``tests/commands/conftest.py``: its commands
    read ``config.example`` and connected to its torrent client. A folder never left is never collected again.

    Args:
        config: The run's configuration, whose ``args`` are the paths to collect.
    """
    config.args.sort(key=lambda given: Path(given.partition("::")[0]).parts)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Skip ``darwin_only`` tests when not running on macOS.

    Applied unconditionally at collection time so the marker works without
    any per-test ``@pytest.mark.skipif`` decorator.

    Args:
        items: Collected test items (mutated in place).
    """
    import sys

    if sys.platform == "darwin":
        return  # All platforms supported; nothing to skip.

    skip_non_darwin = pytest.mark.skip(reason="darwin_only: requires macOS launchctl")
    for item in items:
        if item.get_closest_marker("darwin_only"):
            item.add_marker(skip_non_darwin)


@pytest.fixture(autouse=True)
def _fresh_web_torrent_session() -> None:
    """Drop the web layer's process-wide cached torrent client between tests.

    The shared session cache (``personalscraper.app.torrent_session``) is a
    module global; without this reset a MagicMock client cached by one test
    would be served to every later test in the same process.
    """
    from personalscraper.app import torrent_session

    torrent_session._client = None
    torrent_session._silent_until = None


@pytest.fixture(autouse=True)
def _reset_search_cache() -> "Iterator[None]":
    """Empty the process-wide search cache around every test.

    ``SEARCH_CACHE`` is a module-level singleton, which is exactly right for a
    single-worker web process and exactly wrong for a test session: one test's
    cached lot is served to the next test that happens to use the same query,
    making assertions pass or fail on execution ORDER rather than on behaviour.

    Clearing on both sides keeps each test honest whether or not it knows the
    cache exists.
    """
    from personalscraper.app.acquisition.search_cache import SEARCH_CACHE

    SEARCH_CACHE.clear()
    yield
    SEARCH_CACHE.clear()


@pytest.fixture(autouse=True)
def _pushes_by_day(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every push channel built by a test an instant of the day, whatever hour the machine says.

    A channel holds at night what is not urgent (``app/notifications/quiet_nights.py``): a suite run in the evening
    would otherwise send nothing. A test of the night passes its own clock.

    Args:
        monkeypatch: Replaces the channel's default clock.
    """
    noon = datetime(2027, 1, 4, 12, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
    monkeypatch.setattr("personalscraper.app.notifications.quiet_nights.wall_clock", lambda: noon)
