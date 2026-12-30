"""A torrent client built before it answers is taken up once it does, and signs in no more than the lockout allows."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import qbittorrentapi
from qbittorrentapi.request import Request

from personalscraper.api.torrent import TorrentAuthError, TorrentUnreachableError
from personalscraper.api.torrent import qbittorrent as qbit
from personalscraper.api.torrent import transmission as trans
from personalscraper.conf.models.api_config import TorrentClientEntry

_ENV = {
    "QBIT_USERNAME": "someone",
    "QBIT_PASSWORD": "invented",
    "TRANSMISSION_USERNAME": "someone",
    "TRANSMISSION_PASSWORD": "invented",
}


class _Server:
    """qBittorrent's Web API, below the library's own sign-in.

    Attributes:
        up: Whether it answers.
        accepts: Whether it accepts the password.
        logins: How many sign-ins it received.
        asked: How many requests it received, the sign-ins included.
    """

    def __init__(self) -> None:
        """Down, refusing."""
        self.up = False
        self.accepts = False
        self.logins = 0
        self.asked = 0
        self._open = False

    def answer(self, api_namespace: str, api_method: str) -> object:
        """Answer one request.

        Args:
            api_namespace: The API's part.
            api_method: Its method.

        Returns:
            The answer.

        Raises:
            APIConnectionError: It is down.
            Forbidden403Error: No session is open.
        """
        self.asked += 1
        if not self.up:
            raise qbittorrentapi.APIConnectionError("connection refused")
        if api_method == "login":
            self.logins += 1
            self._open = self.accepts
            return SimpleNamespace(text="Ok." if self.accepts else "Fails.")
        if not self._open:
            raise qbittorrentapi.Forbidden403Error("Forbidden")
        return []


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> _Server:
    """The server every client of the test speaks to, and a lockout file of the test's own.

    Args:
        monkeypatch: The test's monkeypatch.
        tmp_path: The test's directory.

    Returns:
        The server.
    """
    fake = _Server()

    def _request_manager(_self: Request, *, api_namespace: str, api_method: str, **_: object) -> object:
        return fake.answer(api_namespace, api_method)

    monkeypatch.setattr(Request, "_request_manager", _request_manager)
    monkeypatch.setattr(qbit, "lockout_path", lambda: tmp_path / "lockout")  # type: ignore[operator]
    return fake


def _late() -> qbit.QBitClient:
    """Build the client without reaching it.

    Returns:
        The client.
    """
    return qbit.build_client("qbittorrent", TorrentClientEntry(host="localhost", port=1), _ENV, connect=False)


def test_a_client_built_while_it_is_down_works_once_it_answers(server: _Server) -> None:
    """Built down, its calls say so; up, the first call signs in by itself."""
    client = _late()
    with pytest.raises(TorrentUnreachableError):
        client.get_all_hashes()

    server.up = server.accepts = True

    assert client.get_all_hashes() == set()
    assert client.get_all_hashes() == set()
    assert server.logins == 1


def test_a_refused_password_is_sent_once_however_often_the_client_is_asked(server: _Server) -> None:
    """Five looks, two clients: one sign-in reaches qBittorrent, which bans an address after a few."""
    server.up = True
    for client in (_late(), _late()):
        for _ in range(5):
            with pytest.raises(TorrentAuthError):
                client.get_all_hashes()

    assert server.logins == 1
    assert server.asked == 2, "the look that met the refusal, and its sign-in: nothing is sent to be refused"


def test_an_open_session_goes_on_while_another_process_is_locked_out(server: _Server) -> None:
    """The lockout forbids sign-ins, not the calls of a session qBittorrent accepts."""
    server.up = server.accepts = True
    client = _late()
    assert client.get_all_hashes() == set()

    qbit._set_lockout("login_failed")

    assert client.get_all_hashes() == set()


def test_the_client_is_taken_up_when_the_lockout_ends(server: _Server) -> None:
    """The password put right, the client is signed in at the first look after the lockout."""
    server.up = True
    client = _late()
    with pytest.raises(TorrentAuthError):
        client.get_all_hashes()
    server.accepts = True
    qbit.lockout_path().unlink()

    assert client.get_all_hashes() == set()


def test_transmission_is_taken_up_late_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """The library reaches Transmission as it is built: built at the first call, and again after a failure."""
    built: list[object] = []

    def _library(**_: object) -> object:
        built.append(None)
        if len(built) == 1:
            raise trans.transmission_rpc.TransmissionConnectError("refused")
        return SimpleNamespace(get_torrents=lambda **_: [])

    monkeypatch.setattr(trans.transmission_rpc, "Client", _library)
    client = trans.build_client("transmission", TorrentClientEntry(host="localhost", port=1), _ENV, connect=False)
    assert built == []
    with pytest.raises(TorrentUnreachableError):
        client.get_all_hashes()

    assert client.get_all_hashes() == set()
    assert client.get_all_hashes() == set()
    assert len(built) == 2
