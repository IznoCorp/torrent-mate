"""A torrent client built before it answers is taken up once it does, and signs in no more than the lockout allows."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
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
        bans: Whether it has banned the engine's address.
        login_takes: The seconds it takes to answer a sign-in.
    """

    def __init__(self) -> None:
        """Down, refusing."""
        self.up = False
        self.accepts = False
        self.logins = 0
        self.asked = 0
        self.bans = False
        self.login_takes = 0.0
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
            Forbidden403Error: No session is open, or the address is banned.
        """
        self.asked += 1
        if not self.up:
            raise qbittorrentapi.APIConnectionError("connection refused")
        if self.bans:
            raise qbittorrentapi.Forbidden403Error("Your IP address has been banned")
        if api_method == "login":
            self.logins += 1
            time.sleep(self.login_takes)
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


def test_a_refused_password_is_sent_once_by_clients_that_ask_at_once(server: _Server) -> None:
    """Four clients ask while the first sign-in is under way: the others wait for its refusal, and send nothing."""
    server.up = True
    server.login_takes = 0.1

    def _look(client: qbit.QBitClient) -> None:
        with pytest.raises(TorrentAuthError):
            client.get_all_hashes()

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(_look, [_late() for _ in range(4)]))

    assert server.logins == 1


def test_a_sign_in_that_hangs_elsewhere_is_waited_for_a_while_only(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process signs in to a client that accepts and never answers: this one says « does not answer ».

    It sends nothing, and goes through once the other has let go.
    """
    server.up = server.accepts = True
    monkeypatch.setattr(qbit, "_SIGN_IN_WAIT_SECONDS", 0.3)
    client = _late()
    with qbit._one_sign_in_at_a_time(), ThreadPoolExecutor(1) as elsewhere:
        look = elsewhere.submit(client.get_all_hashes)
        with pytest.raises(TorrentUnreachableError):
            look.result(timeout=5)
    assert server.logins == 0

    assert client.get_all_hashes() == set()


def test_two_threads_of_one_process_sign_in_one_after_the_other(server: _Server) -> None:
    """The process holding the lock is no pass for its other thread: only the thread that holds it goes on."""
    server.up = True
    with ThreadPoolExecutor(1) as other, qbit._one_sign_in_at_a_time():
        look = other.submit(_late().get_all_hashes)
        time.sleep(0.4)
        assert (look.done(), server.logins) == (False, 0)
        # The refusal the holder would write, before it lets go.
        qbit._set_lockout("login_failed")
    with pytest.raises(TorrentAuthError):
        look.result(timeout=5)
    assert server.logins == 0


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


def test_a_banned_address_is_said_as_one_and_taken_up_when_the_ban_ends(server: _Server) -> None:
    """The ban tests no password: it is told by its 403, locks nothing out, and its end is seen at the next look."""
    server.up = server.accepts = server.bans = True
    client = _late()
    with pytest.raises(TorrentAuthError) as banned:
        client.get_all_hashes()
    assert banned.value.http_status == 403

    server.bans = False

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
