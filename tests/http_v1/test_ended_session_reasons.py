"""Why a session ended, told on the wire to the browser that held it, and to nobody else.

An Admin deletes an account or changes its password: the next request under a cookie value that WAS one of its
sessions is refused with that reason. A value the base never held, and a sign-in that only names an e-mail, read
the ordinary refusals, so nobody learns whether an account exists.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.sessions import SESSION_RENEWAL_INTERVAL_S
from personalscraper.conf.models.config import Config
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests.http_v1.test_accounts_routes import _PASSWORD, _add_account, _services

_GUEST = "account-guest"


def _browser(client: TestClient, token: str | None = None) -> TestClient:
    """A second browser, signed in as the guest unless a cookie value is given.

    Args:
        client: The Admin's client.
        token: The cookie value it presents.

    Returns:
        Its client.
    """
    browser = TestClient(client.app, raise_server_exceptions=False)
    browser.cookies.set(SESSION_COOKIE, token or _services(client).sessions.open(_GUEST, user_agent="pytest"))
    return browser


def _delete(client: TestClient) -> None:
    """Delete the guest's account.

    Args:
        client: The Admin's client.
    """
    assert client.delete(f"/accounts/{_GUEST}").status_code < 300


def _reset(client: TestClient) -> None:
    """Give the guest's account another password.

    Args:
        client: The Admin's client.
    """
    assert client.post(f"/accounts/{_GUEST}/password", json={"password": _PASSWORD}).status_code < 300


@pytest.mark.parametrize(("act", "code"), [(_delete, "auth.account_deleted"), (_reset, "auth.password_reset")])
def test_the_browser_that_was_signed_in_is_told_why(
    v1_client: Callable[..., TestClient], act: Callable[[TestClient], None], code: str
) -> None:
    """401 with the reason, for the session that ended and for no other value."""
    client = v1_client(role="admin")
    _add_account(client, _GUEST, "local-guest")
    guest = _browser(client)
    assert guest.get("/auth/me").status_code == 200

    act(client)

    told = guest.get("/auth/me")
    assert (told.status_code, told.json()["code"]) == (401, code)
    assert _browser(client, "a-value-nobody-holds").get("/auth/me").json()["code"] == "auth.required"
    assert client.get("/auth/me").status_code == 200


def test_a_sign_in_that_names_the_deleted_account_learns_nothing(v1_client: Callable[..., TestClient]) -> None:
    """The e-mail of a deleted account and one nobody ever had are refused by the same answer."""
    client = v1_client(role="admin")
    _add_account(client, _GUEST, "local-guest")
    _delete(client)
    stranger = TestClient(client.app, raise_server_exceptions=False)

    answers = [
        stranger.post("/auth/login", json={"email": email, "password": _PASSWORD})
        for email in (f"{_GUEST}@example.org", "nobody@example.org")
    ]

    assert {(answer.status_code, answer.json()["code"]) for answer in answers} == {(401, "auth.refused")}


def test_a_session_already_over_is_not_ended_by_a_password_change(v1_client: Callable[..., TestClient]) -> None:
    """A device signed out before the change was not signed out by it."""
    client = v1_client(role="admin")
    _add_account(client, _GUEST, "local-guest")
    guest = _browser(client)
    _services(client).sessions.close(guest.cookies[SESSION_COOKIE])

    _reset(client)

    assert guest.get("/auth/me").json()["code"] == "auth.required"


def test_nothing_of_the_account_is_kept_with_the_reason(
    v1_client: Callable[..., TestClient], test_config: Config
) -> None:
    """The record is the session's key, the hash, the reason and the time, never the account."""
    client = v1_client(role="admin")
    _add_account(client, _GUEST, "local-guest")
    guest = _browser(client)
    _delete(client)

    base = next(Path(test_config.paths.data_dir).glob("app*.db"))
    conn = sqlite3.connect(base)
    try:
        rows = conn.execute("SELECT * FROM ended_session").fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    kept = " ".join(str(value) for value in rows[0])
    assert _GUEST not in kept
    assert guest.cookies[SESSION_COOKIE] not in kept


def test_a_reason_is_kept_thirty_days(v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    """Past the bound the holder reads an ordinary expiry."""
    client = v1_client(role="admin")
    _add_account(client, _GUEST, "local-guest")
    sessions = _services(client).sessions
    guest = _browser(client)
    _delete(client)
    now = sessions._clock()

    monkeypatch.setattr(sessions, "_clock", lambda: now + 29 * 86_400)
    assert guest.get("/auth/me").json()["code"] == "auth.account_deleted"
    monkeypatch.setattr(sessions, "_clock", lambda: now + 31 * 86_400)
    assert guest.get("/auth/me").json()["code"] == "auth.required"


def test_the_old_value_of_a_deleted_session_never_names_the_next_one(
    v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A renewed session's former cookie value names it by key: a key given again would sign somebody else in."""
    client = v1_client(role="admin")
    _add_account(client, _GUEST, "local-guest")
    _add_account(client, "account-other", "local-guest")
    sessions = _services(client).sessions
    guest = _browser(client)
    first = guest.cookies[SESSION_COOKIE]
    now = sessions._clock()
    monkeypatch.setattr(sessions, "_clock", lambda: now + SESSION_RENEWAL_INTERVAL_S + 1)
    assert guest.get("/auth/me").status_code == 200
    _delete(client)

    sessions.open("account-other", user_agent="pytest")

    old = _browser(client, first).get("/auth/me")
    assert (old.status_code, old.json()["code"]) == (401, "auth.account_deleted")
