"""The guard of ``tests/_stay_home``: a test reaches what the tests serve alone, and a caught refusal fails it."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

import tests.conftest as suite
from tests._stay_home import stay_home_guard

_ASKS = """
import socket
try:
    socket.create_connection(({host!r}, {port}), 1)
except OSError as refused:
    print(type(refused).__name__)
"""


@pytest.fixture(autouse=True)
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test a ledger of its own: what it has refused on purpose is no failure of its own.

    Args:
        tmp_path: The test's folder.
        monkeypatch: pytest's.
    """
    monkeypatch.setenv(stay_home_guard.LEDGER, str(tmp_path))


def _ends() -> None:
    """End a test as the suite does.

    Raises:
        pytest.fail.Exception: The test is failed by the guard.
    """
    ending = suite.pytest_runtest_teardown()
    next(ending)
    with pytest.raises(StopIteration):
        ending.send(None)


@pytest.fixture
def _nothing_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read the ledger from its start.

    Args:
        monkeypatch: pytest's.
    """
    monkeypatch.setattr(suite, "_refusals_read", 0)


@pytest.mark.parametrize(
    ("host", "port", "said"),
    [
        ("api.example.org", 443, "api.example.org:443"),
        ("192.0.2.7", 443, "192.0.2.7:443"),
        ("::ffff:192.0.2.7", 80, "::ffff:192.0.2.7:80"),
        ("127.0.0.1", 8080, "127.0.0.1:8080"),
    ],
)
def test_an_address_the_test_does_not_serve_is_refused_by_its_name(host: str, port: int, said: str) -> None:
    """A provider, a machine of the network, and a service of this one that the test did not start."""
    with pytest.raises(stay_home_guard.OutsideConnection, match=said.replace(".", r"\.")):
        socket.create_connection((host, port), 1)


@pytest.mark.usefixtures("_nothing_read")
def test_a_refusal_the_application_catches_fails_the_test_at_its_end() -> None:
    """It names the address and who asked, once, and the next test is not blamed for it."""
    try:
        urllib.request.urlopen("https://api.example.org/a", timeout=1)
    except OSError:
        pass
    with pytest.raises(pytest.fail.Exception, match=r"api\.example\.org:443 — asked by .*test_stay_home\.py"):
        _ends()
    _ends()


@pytest.mark.usefixtures("_nothing_read")
def test_what_the_test_serves_is_reached() -> None:
    """A server of the test, on the port it was given, by name or by address."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        for host in ("127.0.0.1", "localhost"):
            socket.create_connection((host, port), 1).close()
    _ends()


@pytest.mark.usefixtures("_nothing_read")
def test_a_process_the_test_starts_is_kept_home_too() -> None:
    """A command of the application run apart is refused the same, and its test fails; it reaches the test's server."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        served = _ASKS.format(host="127.0.0.1", port=server.getsockname()[1])
        assert subprocess.run([sys.executable, "-c", served], capture_output=True, text=True, check=True).stdout == ""
    _ends()
    asks = _ASKS.format(host="127.0.0.1", port=8080)
    said = subprocess.run([sys.executable, "-c", asks], capture_output=True, text=True, check=True).stdout
    assert said == "OutsideConnection\n"
    with pytest.raises(pytest.fail.Exception, match=r"127\.0\.0\.1:8080"):
        _ends()


class _Marked:
    """An item of the suite, as the hook reads it."""

    def __init__(self, mark: str) -> None:
        """Give it its mark.

        Args:
            mark: It.
        """
        self._mark = mark

    def get_closest_marker(self, name: str) -> str | None:
        """Read a mark.

        Args:
            name: Its name.

        Returns:
            It, or ``None``.
        """
        return name if name == self._mark else None


@pytest.mark.parametrize(
    ("mark", "leaves"), [("network", True), ("e2e", True), ("slow", False), ("integration", False)]
)
def test_only_a_test_of_a_real_service_leaves(mark: str, leaves: bool) -> None:
    """The marks run by hand, and for the time of the test alone."""
    running = suite.pytest_runtest_protocol(_Marked(mark))  # type: ignore[arg-type]
    next(running)
    assert (stay_home_guard.OUTSIDE in os.environ) is leaves
    with pytest.raises(StopIteration):
        running.send(None)
    assert stay_home_guard.OUTSIDE not in os.environ


def test_the_ledger_is_read_while_the_environment_is_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test, or a thread it left, that empties ``os.environ`` for an instant does not fail the next teardown."""
    monkeypatch.delenv(stay_home_guard.LEDGER)
    assert stay_home_guard.refused_since(10**9)[0] == []
