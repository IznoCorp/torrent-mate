"""What v1 refuses on its own, whatever the interface hides: every operation, walked.

The operations are the union of the contract's and the mounted routes', so a new one is walked
without being named here. Only :data:`PUBLIC_OPERATIONS` answers without a live session.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections.abc import Callable
from importlib.metadata import version
from typing import Any

import pytest
from _repo_paths import CONTRACT
from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from personalscraper.app.accounts import credentials as credentials_module
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.passwords import hash_password
from personalscraper.app.accounts.ratelimit import MAX_FAILED_ATTEMPTS
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import AnyOf, Right, SignedIn
from personalscraper.app.services import AppServices
from personalscraper.conf.models.config import Config
from personalscraper.http_v1.routes import system as system_routes
from personalscraper.http_v1.session_cookie import SESSION_COOKIE

ClientFactory = Callable[..., TestClient]

#: Every operation that answers without a session. Adding one is a decision, written here.
PUBLIC_OPERATIONS = frozenset({"readHealth", "signIn", "startPlexSignIn", "signInWithPlex"})

#: A password the policy accepts.
_PASSWORD = "Correct-horse-battery-9"

#: What a crash is raised with, which no answer may repeat.
_SECRET = "/Volumes/somewhere/secret account-1@example.org"


def _services(client: TestClient) -> AppServices:
    """The services behind a client.

    Args:
        client: The client.

    Returns:
        Its application's services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _operations(client: TestClient) -> dict[str, tuple[str, str]]:
    """Every operation of the contract and of the mounted routes.

    Args:
        client: A client of the application walked.

    Returns:
        ``operationId`` → ``(method, path)``.
    """
    operations: dict[str, tuple[str, str]] = {}
    for path, item in json.loads(CONTRACT.read_text(encoding="utf-8"))["paths"].items():
        for method, operation in item.items():
            if isinstance(operation, dict) and "operationId" in operation:
                operations[operation["operationId"]] = (method.upper(), path)
    for route in iter_route_contexts(client.app.router.routes):  # type: ignore[attr-defined]
        if isinstance(route.original_route, APIRoute):
            (method,) = route.methods or ()
            operations[route.original_route.operation_id or route.path] = (method, route.path)
    return operations


def _call(client: TestClient, method: str, path: str, **kwargs: Any) -> Any:
    """Call an operation, every path parameter ``1``.

    Args:
        client: The client.
        method: The method.
        path: The path, with its parameters.
        **kwargs: The request's body or headers.

    Returns:
        The response.
    """
    return client.request(method, re.sub(r"\{[^}]+\}", "1", path), **kwargs)


def _bodies(method: str) -> list[dict[str, Any]]:
    """The bodies an operation is tried with: none, an empty one, a broken one and one that is no text.

    Args:
        method: The method.

    Returns:
        The request arguments, one set per try.
    """
    if method == "GET":
        return [{}]
    sent = {"content-type": "application/json"}
    return [{}, {"json": {}}, {"content": b"{", "headers": sent}, {"content": b'"\xff"', "headers": sent}]


def _refusals(client: TestClient, only: set[str] | None = None) -> dict[str, set[tuple[int, str]]]:
    """How non-public operations answer a client, whatever the body.

    Args:
        client: The client.
        only: The operations tried; every non-public one when ``None``.

    Returns:
        ``operationId`` → the ``(status, code)`` answered.
    """
    answers: dict[str, set[tuple[int, str]]] = {}
    for operation_id, (method, path) in _operations(client).items():
        if operation_id in PUBLIC_OPERATIONS or (only is not None and operation_id not in only):
            continue
        for body in _bodies(method):
            response = _call(client, method, path, **body)
            answers.setdefault(operation_id, set()).add((response.status_code, response.json().get("code")))
    return answers


def _other_than(answers: dict[str, set[tuple[int, str]]], expected: tuple[int, str]) -> dict[str, set[tuple[int, str]]]:
    """The operations that answered anything else than one refusal.

    Args:
        answers: :func:`_refusals`'s.
        expected: The refusal.

    Returns:
        The offenders.
    """
    return {operation_id: seen for operation_id, seen in answers.items() if seen != {expected}}


def _says_nothing(response: Any, client: TestClient, config: Config) -> None:
    """Assert an error body is a ``Problem`` naming no account, path, version or stack.

    Args:
        response: The answer.
        client: A client of the application.
        config: The served configuration.
    """
    body = response.json()
    assert set(body) <= {"status", "title", "detail", "code", "params"}, body
    forbidden = [
        str(config.paths.data_dir),
        str(config.paths.staging_dir),
        "@example.org",
        "Account 1",
        version("personalscraper"),
        "Traceback",
        "site-packages",
        _SECRET,
    ]
    assert [one for one in forbidden if one in response.text] == [], response.text


# ── signed out ──────────────────────────────────────────────────────────────


def test_the_walk_sees_the_contract_and_the_routes(v1_client: ClientFactory) -> None:
    """The public operations exist, every operation has its right, and the stream is the only socket."""
    client = v1_client(role=None)
    operations = _operations(client)

    assert PUBLIC_OPERATIONS <= set(operations) == set(OPERATION_RIGHTS)
    sockets = [
        route.path
        for route in iter_route_contexts(client.app.router.routes)  # type: ignore[attr-defined]
        if isinstance(route.original_route, APIWebSocketRoute)
    ]
    assert sockets == ["/events"]


@pytest.mark.parametrize("cookie", [None, "a-value-nobody-holds"])
def test_without_a_session_every_other_operation_is_refused(v1_client: ClientFactory, cookie: str | None) -> None:
    """401 ``auth.required``, before the request is read: no body, an empty one or a broken one."""
    client = v1_client(role=None)
    if cookie is not None:
        client.cookies.set(SESSION_COOKIE, cookie)

    assert _other_than(_refusals(client), (401, "auth.required")) == {}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/nothing"),
        ("GET", "/openapi.json"),
        ("GET", "/docs"),
        ("PATCH", "/auth/me"),
        ("DELETE", "/health"),
        ("OPTIONS", "/accounts"),
    ],
)
def test_an_unknown_route_says_nothing(v1_client: ClientFactory, test_config: Config, method: str, path: str) -> None:
    """404 or 405 ``route.unknown``."""
    client = v1_client(role=None)

    response = client.request(method, path)

    assert (response.status_code in (404, 405), response.json()["code"]) == (True, "route.unknown")
    _says_nothing(response, client, test_config)


@pytest.mark.parametrize("operation_id", sorted(PUBLIC_OPERATIONS - {"readHealth"}))
@pytest.mark.parametrize(
    "body",
    [
        {"content": b"{", "headers": {"content-type": "application/json"}},
        {"content": b'"\xff"', "headers": {"content-type": "application/json"}},
        {"json": {"pinId": "x", "email": [1], "password": {}}},
        {"json": {"pinId": 1, "email": "account-1@example.org", "password": "wrong"}},
    ],
    ids=["broken", "not-text", "wrong-types", "plausible"],
)
def test_a_public_door_refusing_a_body_says_nothing(
    v1_client: ClientFactory, test_config: Config, operation_id: str, body: dict[str, Any]
) -> None:
    """Whatever the body, the refusal names no account, path, version or stack."""
    client = v1_client(role=None)
    method, path = _operations(client)[operation_id]

    response = _call(client, method, path, **body)

    if response.status_code >= 400:
        _says_nothing(response, client, test_config)


@pytest.mark.parametrize("operation_id", sorted(PUBLIC_OPERATIONS))
def test_a_public_door_that_crashes_says_nothing(
    v1_client: ClientFactory, test_config: Config, monkeypatch: pytest.MonkeyPatch, operation_id: str
) -> None:
    """500 ``internal`` with a fixed line."""
    client = v1_client(role=None)

    def _crash(*_args: object, **_kwargs: object) -> None:
        """Fail as nothing expects.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError(_SECRET)

    monkeypatch.setattr(_services(client).credentials, "sign_in_with_password", _crash)
    monkeypatch.setattr(_services(client).plex_sign_in, "start", _crash)
    monkeypatch.setattr(_services(client).plex_sign_in, "finish", _crash)
    monkeypatch.setattr(system_routes, "Health", _crash)
    method, path = _operations(client)[operation_id]

    bodies = {"signIn": {"email": "a@example.org", "password": "x"}, "signInWithPlex": {"pinId": 1}}

    response = _call(client, method, path, json=bodies.get(operation_id))

    assert (response.status_code, response.json()["code"]) == (500, "internal")
    _says_nothing(response, client, test_config)


def test_the_health_read_names_no_version(v1_client: ClientFactory) -> None:
    """The one read with no session answers that it runs, and the commit the deploy checks."""
    body = v1_client(role=None).get("/health").json()

    assert set(body) == {"status", "buildCommit"}


# ── sign-in attempts are slowed ─────────────────────────────────────────────


def _burst(monkeypatch: pytest.MonkeyPatch, attempts: int, attempt: Callable[[], int]) -> tuple[int, list[int]]:
    """Make several attempts at once, each password check held until all have arrived or been refused.

    Args:
        monkeypatch: pytest's.
        attempts: How many.
        attempt: One attempt, answering its status.

    Returns:
        How many passwords were checked, and every status answered.
    """
    release = threading.Event()
    checking: list[str] = []
    statuses: list[int] = []

    def _held(password: str, _stored: str) -> bool:
        """Wait, then refuse.

        Args:
            password: The password tried.
            _stored: The stored hash (unused).

        Returns:
            False.
        """
        checking.append(password)
        release.wait(timeout=20)
        return False

    monkeypatch.setattr(credentials_module, "verify_password", _held)
    threads = [threading.Thread(target=lambda: statuses.append(attempt())) for _ in range(attempts)]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 15
    while len(checking) + len(statuses) < attempts and time.monotonic() < deadline:
        time.sleep(0.01)
    release.set()
    for thread in threads:
        thread.join(timeout=30)
    return len(checking), statuses


def test_sign_ins_sent_at_once_are_slowed_too(v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """The budget is spent when an attempt starts, not once its password has been checked."""
    client = v1_client(role=None)

    def _attempt() -> int:
        """Try one password.

        Returns:
            The status.
        """
        body = {"email": "nobody@example.org", "password": "wrong"}
        return int(client.post("/auth/login", json=body).status_code)

    checked, statuses = _burst(monkeypatch, 3 * MAX_FAILED_ATTEMPTS, _attempt)

    assert checked == MAX_FAILED_ATTEMPTS
    assert sorted(statuses) == [401] * MAX_FAILED_ATTEMPTS + [429] * (2 * MAX_FAILED_ATTEMPTS)


def test_current_passwords_sent_at_once_are_slowed_too(
    v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session in the wrong hands guesses the account's password no faster than the door lets it."""
    client = v1_client()
    account_id = client.get("/auth/me").json()["id"]
    _services(client).app_store.accounts.set_password_hash(account_id, hash_password(_PASSWORD), now=2.0)

    def _attempt() -> int:
        """Try one current password.

        Returns:
            The status.
        """
        body = {"currentPassword": "wrong", "newPassword": _PASSWORD}
        return int(client.put("/auth/password", json=body).status_code)

    checked, statuses = _burst(monkeypatch, 3 * MAX_FAILED_ATTEMPTS, _attempt)

    assert checked == MAX_FAILED_ATTEMPTS
    assert sorted(statuses) == [400] * MAX_FAILED_ATTEMPTS + [429] * (2 * MAX_FAILED_ATTEMPTS)


def test_a_right_password_spends_no_budget(v1_client: ClientFactory) -> None:
    """More good sign-ins than the failure budget all pass."""
    client = v1_client()
    account_id = client.get("/auth/me").json()["id"]
    _services(client).app_store.accounts.set_password_hash(account_id, hash_password(_PASSWORD), now=2.0)
    body = {"email": "account-1@example.org", "password": _PASSWORD}

    statuses = [client.post("/auth/login", json=body).status_code for _ in range(MAX_FAILED_ATTEMPTS + 2)]

    assert set(statuses) == {200}


# ── a session that is over ──────────────────────────────────────────────────


def _signed_out(member: TestClient, _admin: TestClient, _monkeypatch: pytest.MonkeyPatch) -> None:
    """The holder signs out; the value is kept and sent again.

    Args:
        member: The member's client.
        _admin: Unused.
        _monkeypatch: Unused.
    """
    token = member.cookies[SESSION_COOKIE]
    assert member.post("/auth/logout").status_code == 200
    member.cookies.set(SESSION_COOKIE, token)


def _revoked(member: TestClient, _admin: TestClient, _monkeypatch: pytest.MonkeyPatch) -> None:
    """The account ends this session from another one of its own.

    Args:
        member: The member's client.
        _admin: Unused.
        _monkeypatch: Unused.
    """
    account_id = member.get("/auth/me").json()["id"]
    (session,) = [one["id"] for one in member.get("/auth/sessions").json()["sessions"] if one["current"]]
    other = TestClient(member.app, raise_server_exceptions=False)
    other.cookies.set(SESSION_COOKIE, _services(member).sessions.open(account_id, user_agent="pytest"))
    assert other.delete(f"/auth/sessions/{session}").status_code == 200


def _expired(member: TestClient, _admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The session goes unused for longer than its lifetime.

    Args:
        member: The member's client.
        _admin: Unused.
        monkeypatch: pytest's.
    """
    later = time.time() + 10_000 * 86_400
    monkeypatch.setattr(_services(member).sessions, "_clock", lambda: later)


def _disabled(member: TestClient, admin: TestClient, _monkeypatch: pytest.MonkeyPatch) -> None:
    """An Admin cuts the account's access.

    Args:
        member: The member's client.
        admin: The Admin's client.
        _monkeypatch: Unused.
    """
    account_id = member.get("/auth/me").json()["id"]
    assert admin.put(f"/accounts/{account_id}/access", json={"signInAllowed": False}).status_code == 200


@pytest.mark.parametrize(
    ("over", "code"),
    [
        (_signed_out, "auth.required"),
        (_revoked, "auth.required"),
        (_expired, "auth.required"),
        (_disabled, "auth.access_disabled"),
    ],
    ids=["ended", "revoked", "expired", "disabled"],
)
def test_a_session_that_is_over_opens_nothing(
    v1_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    over: Callable[[TestClient, TestClient, pytest.MonkeyPatch], None],
    code: str,
) -> None:
    """Every operation is refused, and the event stream closes: a new socket and one already open."""
    admin, member = v1_client(role="admin"), v1_client()
    token = member.cookies[SESSION_COOKIE]
    services = _services(member)
    session_id = services.sessions.live_session_id(token)
    assert session_id is not None
    closed: list[int] = []
    sent: list[dict[str, Any]] = []

    class _Socket:
        """A socket already open under the session."""

        async def send_json(self, message: dict[str, Any]) -> None:
            """Keep what is sent.

            Args:
                message: The message.
            """
            sent.append(message)

        async def close(self, code: int) -> None:
            """Keep the close code.

            Args:
                code: The code.
            """
            closed.append(code)

    socket = _Socket()
    registry = member.app.state.relay_registry  # type: ignore[attr-defined]
    registry.add(socket, sink=socket, session_id=session_id)

    over(member, admin, monkeypatch)

    assert _other_than(_refusals(member), (401, code)) == {}
    member.cookies.set(SESSION_COOKIE, token)
    with pytest.raises(WebSocketDisconnect) as refused, member.websocket_connect("/events") as stream:
        stream.receive_json()
    assert refused.value.code == 4401
    asyncio.run(registry.ping())
    assert (sent, closed) == ([], [4401])


# ── without the right ───────────────────────────────────────────────────────


def _gated() -> list[frozenset[Right]]:
    """The distinct sets of rights operations ask for.

    Returns:
        Them, in a stable order.
    """
    asked = {requirement.rights for requirement in OPERATION_RIGHTS.values() if isinstance(requirement, AnyOf)}
    return sorted(asked, key=sorted)


@pytest.mark.parametrize("asked", _gated(), ids=lambda rights: "+".join(sorted(rights)))
def test_every_right_but_the_asked_one_opens_nothing(v1_client: ClientFactory, asked: frozenset[Right]) -> None:
    """403 ``right.missing`` to an account holding all the other rights, whatever the body."""
    client = v1_client(rights=frozenset(Right) - asked)
    gated = {
        operation_id
        for operation_id, requirement in OPERATION_RIGHTS.items()
        if isinstance(requirement, AnyOf) and requirement.rights == asked
    }
    answers = _refusals(client, gated)

    assert set(answers) == gated
    assert _other_than(answers, (403, "right.missing")) == {}


def test_a_read_only_instance_refuses_the_account_s_own_writes(v1_client: ClientFactory) -> None:
    """The writes no right names are refused there too."""
    client = v1_client(ceiling=InstanceCeiling(forbidden=frozenset(), read_only=True))
    writes = {one for one, asked in OPERATION_RIGHTS.items() if isinstance(asked, SignedIn) and asked.write}
    answers = _refusals(client, writes)

    assert writes and set(answers) == writes
    assert _other_than(answers, (403, "instance.read_only")) == {}
