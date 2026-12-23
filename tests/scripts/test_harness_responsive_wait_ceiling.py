"""A page that never comes to rest is a named fall, not a lost sweep (row 608).

WHAT IT PAID FOR. `responsive.py` read each state after two waits with no ceiling of their own:
`window.__owedActs` back to 0 and the view transition over. Playwright's 30 s default for them
RAISES, so one page that stalled (CI run 51101848287, shard 3/4) took the whole sweep down, nine
passes of readings with it, and the log named neither the state nor the engine.

WHAT MAKES IT NON-VACUOUS. The sweep is run through `main()` on a page double whose wait raises
Playwright's own timeout error for one state: the run must end RED with a fall that names the
state, the pass and the engine and says what was still pending, and the states after it must
still be read. The ceiling the wait is given is held to 30 s, not shorter (the auditor's ruling:
no new reds from a shorter wait).

No browser is needed: the double stands where Playwright does, so this runs in CI's `test` job.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types

import pytest
from _harness_tmpdir import tmpdir_kept
from _repo_paths import HARNESS

sys.path.insert(0, str(HARNESS))

STUCK = "stuck-state"
SOUND = ("state-before", STUCK, "state-after")


class StubTimeoutError(Exception):
    """Stands for `playwright.async_api.TimeoutError`."""


class FakePage:
    """A page that answers every ask, except that one condition never holds for one state."""

    def __init__(self, stalls: dict[str, str], log: dict) -> None:
        """Arms the double.

        Args:
            stalls: State id → the predicate that never holds there.
            log: Where the double records what it was asked.
        """
        self.stalls = stalls
        self.log = log
        self.state = None

    def on(self, *_args) -> None:
        """Accepts the `pageerror` subscription."""

    async def goto(self, *_args, **_kwargs) -> None:
        """Accepts the navigation."""

    async def wait_for_timeout(self, _ms) -> None:
        """Accepts the fixed wait."""

    async def evaluate(self, expression, argument=None):
        """Answers what the sweep asks of the page.

        Args:
            expression: The script or function source.
            argument: Its argument, when it takes one.

        Returns:
            The state list, or an empty reading for a measurement.
        """
        if "__states" in expression:
            return list(SOUND)
        if "__go(id)" in expression:
            self.state = argument
            return None
        if expression == self.log["measure"]:
            self.log["measured"].append(self.state)
            return []
        return None

    async def wait_for_function(self, expression, timeout=30_000):
        """Holds, except the stalled condition of the stalled state.

        Args:
            expression: The predicate the page must satisfy.
            timeout: The ceiling given, in milliseconds.

        Raises:
            StubTimeoutError: When this state's page never satisfies the predicate.
        """
        self.log["timeouts"].append(timeout)
        if self.stalls.get(self.state) == expression:
            raise StubTimeoutError(f"Page.wait_for_function: Timeout {timeout}ms exceeded.")


class FakeContext:
    """A browser context holding one page."""

    def __init__(self, page: FakePage) -> None:
        """Holds the page double.

        Args:
            page: The page every context opens.
        """
        self.page = page

    async def add_init_script(self, _script) -> None:
        """Accepts the script."""

    async def new_page(self) -> FakePage:
        """Returns the page."""
        return self.page

    async def close(self) -> None:
        """Accepts the close."""


class FakeBrowser:
    """A browser opening contexts on one page double."""

    def __init__(self, page: FakePage) -> None:
        """Holds the page double.

        Args:
            page: The page every context opens.
        """
        self.page = page

    async def new_context(self, **_options) -> FakeContext:
        """Returns a context on the page."""
        return FakeContext(self.page)

    async def close(self) -> None:
        """Accepts the close."""


@pytest.fixture
def responsive(monkeypatch):
    """Loads `responsive.py` with the page double standing where Playwright does.

    Returns:
        The module, its `async_playwright` and its page double wired for the test to arm.
    """
    api = types.ModuleType("playwright.async_api")
    api.TimeoutError = StubTimeoutError
    api.async_playwright = lambda: None
    package = types.ModuleType("playwright")
    package.async_api = api
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.async_api", api)
    spec = importlib.util.spec_from_file_location("responsive_under_test", HARNESS / "responsive.py")
    module = importlib.util.module_from_spec(spec)
    with tmpdir_kept():
        spec.loader.exec_module(module)
    monkeypatch.setattr(module.served_copy, "assert_unchanged", lambda *_args, **_kwargs: None)
    monkeypatch.setenv("TM_RESPONSIVE_WIDTHS", "390")
    monkeypatch.setenv("TM_RESPONSIVE_ENGINES", "chromium")
    monkeypatch.delenv("TM_RESPONSIVE_STATES", raising=False)
    monkeypatch.delenv("TM_RESPONSIVE_REPORT", raising=False)
    return module


def sweep(module, monkeypatch, stalls: dict[str, str]) -> dict:
    """Runs `main()` on a page double that stalls as told.

    Args:
        module: The loaded `responsive` module.
        monkeypatch: The test's monkeypatch.
        stalls: State id → the predicate that never holds there.

    Returns:
        What the double saw (`measured`, `timeouts`) and the run's exit (`exit`, None when clean).
    """
    log = {"measure": module.MEASURE, "measured": [], "timeouts": [], "exit": None}
    page = FakePage(stalls, log)
    browser = FakeBrowser(page)

    class Playwright:
        """The object `async_playwright()` yields."""

        chromium = types.SimpleNamespace(launch=lambda **_options: _done(browser))

    async def _done(value):
        return value

    class Manager:
        """The async context manager `async_playwright()` returns."""

        async def __aenter__(self):
            return Playwright()

        async def __aexit__(self, *_exc) -> None:
            return None

    monkeypatch.setattr(module, "async_playwright", Manager)
    monkeypatch.setattr(module, "settle", lambda _page: _done(0))
    try:
        asyncio.run(module.main())
    except SystemExit as error:
        log["exit"] = error.code
    return log


@pytest.mark.parametrize(
    ("predicate", "what"),
    [
        ("()=>(window.__owedActs ?? 0) === 0", "owed acts still pending"),
        ("()=>!document.documentElement.matches(':active-view-transition')", "transition still active"),
    ],
)
def test_a_stalled_wait_is_a_named_fall_and_the_sweep_goes_on(responsive, monkeypatch, capsys, predicate, what) -> None:
    """The stalled state falls with its name, pass and engine; the others are still read; the run is red."""
    log = sweep(responsive, monkeypatch, {STUCK: predicate})

    out = capsys.readouterr().out
    assert log["exit"] == 1
    assert f"{STUCK} @ 390px (chromium): {what}" in out
    assert log["measured"] == ["state-before", "state-after"]
    assert set(log["timeouts"]) == {30_000}


def test_a_sweep_that_stalls_nowhere_stays_green(responsive, monkeypatch) -> None:
    """With no stall every state is read and the run ends clean."""
    log = sweep(responsive, monkeypatch, {})

    assert log["exit"] is None
    assert log["measured"] == list(SOUND)
