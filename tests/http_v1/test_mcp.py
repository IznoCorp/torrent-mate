"""The MCP server and the accesses an account gives its assistants (docs/reference/mcp-server.md).

Driven through the standalone application: the real ``/mcp`` route, the real v1 perimeter behind it.
"""

from __future__ import annotations

import itertools
import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from _repo_paths import CONTRACT
from fastapi.testclient import TestClient

from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.assistant_access import KEY_PREFIX
from personalscraper.app.accounts.model import AccessReach, Account, Role
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import Right
from personalscraper.app.services import AppServices
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.mcp import McpConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.assistant_scope import CLOSED_OPERATIONS
from personalscraper.http_v1.mcp.confirm import NAMERS
from personalscraper.http_v1.mcp.endpoint import MAX_BODY_BYTES, PAGE_SIZE
from personalscraper.http_v1.mcp.tools import CONFIRMED, DESTRUCTIVE, contract_tools
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app

_BASE = "https://testserver"
_numbers = itertools.count(1)


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts on a production instance: no ceiling from the environment.

    Args:
        monkeypatch: pytest's.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


def _build(config: Config) -> Any:
    """The standalone application over a configuration.

    Args:
        config: The configuration.

    Returns:
        The application.
    """
    return build_standalone_v1_app(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]


@pytest.fixture
def client(test_config: Config) -> Iterator[TestClient]:
    """A client of the standalone application.

    Args:
        test_config: The synthetic configuration.

    Yields:
        The client.
    """
    with TestClient(_build(test_config), base_url=_BASE) as made:
        yield made


def _services(client: TestClient) -> AppServices:
    """The services behind the application.

    Args:
        client: The client.

    Returns:
        The services.
    """
    mount = next(route for route in client.app.routes if getattr(route, "path", "") == "/api/v1")  # type: ignore[attr-defined]
    services: AppServices = mount.app.state.services
    return services


def _account(client: TestClient, role: str = "admin", rights: frozenset[Right] | None = None) -> str:
    """Create an account.

    Args:
        client: The client.
        role: A seeded role's id.
        rights: The rights of a new role to give it instead.

    Returns:
        Its key.
    """
    store = _services(client).app_store
    number = next(_numbers)
    if rights is not None:
        role = f"role-{number}"
        store.roles.insert_role(Role(id=role, name=role, kind=RoleKind.ORDINARY, rights=rights), now=1.0)
    account_id = f"account-{number}"
    store.accounts.insert_account(
        Account(
            id=account_id,
            name=f"Account {number}",
            email=f"{account_id}@example.org",
            avatar="",
            role_id=role,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
        )
    )
    return account_id


def _sign_in(client: TestClient, account_id: str) -> None:
    """Give the client a session of an account.

    Args:
        client: The client.
        account_id: The account.
    """
    client.cookies.set(SESSION_COOKIE, _services(client).sessions.open(account_id, user_agent="pytest"))


def _key(client: TestClient, account_id: str, reach: str = "full", days: int = 90) -> str:
    """Create an access of an account.

    Args:
        client: The client.
        account_id: The account.
        reach: ``read`` or ``full``.
        days: Its lifetime.

    Returns:
        The key.
    """
    services = _services(client)
    actor = services.sessions.current_actor(account_id)
    assert actor is not None
    key, _ = services.assistant_accesses.create(actor, name="Test", reach=AccessReach(reach), days=days)
    return key


def _rpc(
    client: TestClient,
    key: str | None,
    method: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    """Send one message of the handshake revisions.

    Args:
        client: The client.
        key: The access key, if any.
        method: The method.
        params: Its parameters.
        headers: Further headers.

    Returns:
        The HTTP answer.
    """
    sent = {"Accept": "application/json, text/event-stream", **(headers or {})}
    if key is not None:
        sent["Authorization"] = f"Bearer {key}"
    client.cookies.clear()
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers=sent)


def _call(client: TestClient, key: str, tool: str, **arguments: Any) -> dict[str, Any]:
    """Call a tool.

    Args:
        client: The client.
        key: The access key.
        tool: The tool.
        **arguments: Its arguments.

    Returns:
        The tool's result.
    """
    answer = _rpc(client, key, "tools/call", {"name": tool, "arguments": arguments})
    assert answer.status_code == 200, answer.text
    result: dict[str, Any] = answer.json()["result"]
    return result


def _code(result: dict[str, Any]) -> str:
    """The refusal code a failed tool result carries.

    Args:
        result: The result.

    Returns:
        The code.
    """
    assert result["isError"], result
    return str(json.loads(result["content"][0]["text"])["code"])


def _listed(client: TestClient, key: str) -> list[dict[str, Any]]:
    """Every tool the access is shown, page after page.

    Args:
        client: The client.
        key: The access key.

    Returns:
        The tools.
    """
    tools: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        result = _rpc(client, key, "tools/list", {} if cursor is None else {"cursor": cursor}).json()["result"]
        assert len(result["tools"]) <= PAGE_SIZE
        tools += result["tools"]
        cursor = result.get("nextCursor")
        if cursor is None:
            return tools


def _contract_operations() -> dict[str, tuple[str, str]]:
    """Every operation of the contract.

    Returns:
        ``operationId`` → method and path.
    """
    document = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return {
        operation["operationId"]: (method, path)
        for path, item in document["paths"].items()
        for method, operation in item.items()
    }


class TestTheContractIsTheTools:
    """Every operation is a tool or is named as closed."""

    def test_every_operation_is_a_tool_or_is_closed_with_a_reason(self) -> None:
        """Neither both nor neither."""
        operations = set(_contract_operations())
        tools = set(contract_tools())
        assert tools | set(CLOSED_OPERATIONS) == operations
        assert not tools & set(CLOSED_OPERATIONS)
        assert all(reason.strip() for reason in CLOSED_OPERATIONS.values())
        assert set(OPERATION_RIGHTS) == operations

    def test_every_tool_is_routed_to_its_operation(self, client: TestClient) -> None:
        """A tool's method and path are a route v1 serves under its name."""
        mount = next(route for route in client.app.routes if getattr(route, "path", "") == "/api/v1")  # type: ignore[attr-defined]
        served = {
            (operation["operationId"], method.upper(), path)
            for path, item in mount.app.openapi()["paths"].items()
            for method, operation in item.items()
        }
        missing = [t.name for t in contract_tools().values() if (t.name, t.method, t.path) not in served]
        assert missing == []

    def test_every_removal_asks_to_confirm_or_says_why_not(self) -> None:
        """A DELETE operation names what it destroys, or undoes something and destroys nothing."""
        undo_only = {
            "cancelQueuedAct",
            "restoreReclassifiedMedia",
            "resumeSeason",
            "undoCrossSeedExclusion",
            "undoSuggestionRejection",
        }
        deletes = {t.name for t in contract_tools().values() if t.method == "DELETE"}
        assert deletes - CONFIRMED == undo_only
        assert set(NAMERS) == CONFIRMED <= DESTRUCTIVE

    def test_the_schemas_are_self_contained(self) -> None:
        """No reference leaves a tool's own input schema."""
        for tool in contract_tools().values():
            schema = tool.definition["inputSchema"]
            text = json.dumps(schema)
            assert "#/components" not in text, tool.name
            for name in schema.get("$defs", {}):
                assert schema["$defs"][name] is not None, (tool.name, name)


class TestTheDoor:
    """Who gets in."""

    def test_no_key_is_401(self, client: TestClient) -> None:
        """With a Bearer challenge; a session cookie opens nothing here."""
        _sign_in(client, _account(client))
        answer = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert answer.status_code == 401
        assert answer.headers["www-authenticate"] == "Bearer"

    def test_a_wrong_key_is_401(self, client: TestClient) -> None:
        """An unknown key."""
        assert _rpc(client, KEY_PREFIX + "nothing", "ping").status_code == 401

    def test_an_expired_key_is_401(self, client: TestClient) -> None:
        """Past its expiry."""
        services = _services(client)
        key = _key(client, _account(client), days=7)
        assert _rpc(client, key, "ping").status_code == 200
        start = services.assistant_accesses._clock
        services.assistant_accesses._clock = lambda: start() + 8 * 86_400
        assert _rpc(client, key, "ping").status_code == 401

    def test_a_revoked_key_stops_the_next_call(self, client: TestClient) -> None:
        """Revoked through the account page's own operation."""
        account_id = _account(client, "household")
        key = _key(client, account_id)
        assert _rpc(client, key, "ping").status_code == 200
        _sign_in(client, account_id)
        access = client.get("/api/v1/auth/assistant-accesses").json()["accesses"][0]
        assert client.delete(f"/api/v1/auth/assistant-accesses/{access['id']}").status_code == 200
        assert _rpc(client, key, "ping").status_code == 401

    def test_a_cut_account_stops_the_next_call_and_stays_stopped(self, client: TestClient) -> None:
        """Cut, then given back: the access does not come back."""
        admin, member = _account(client), _account(client, "household")
        key = _key(client, member)
        services = _services(client)
        actor = services.sessions.current_actor(admin)
        assert actor is not None
        services.accounts.set_account_access(actor, member, allowed=False)
        assert _rpc(client, key, "ping").status_code == 401
        services.accounts.set_account_access(actor, member, allowed=True)
        assert _rpc(client, key, "ping").status_code == 401

    def test_a_deleted_account_stops_the_next_call(self, client: TestClient) -> None:
        """Its accesses go with it."""
        admin, member = _account(client), _account(client, "household")
        key = _key(client, member)
        services = _services(client)
        actor = services.sessions.current_actor(admin)
        assert actor is not None
        services.accounts.delete_account(actor, member)
        assert _rpc(client, key, "ping").status_code == 401

    def test_a_password_reset_ends_the_accesses(self, client: TestClient) -> None:
        """What ends the sessions together ends the accesses."""
        admin, member = _account(client), _account(client, "household")
        key = _key(client, member)
        services = _services(client)
        actor = services.sessions.current_actor(admin)
        assert actor is not None
        services.accounts.reset_account_password(actor, member, password="A1!a new password")
        assert _rpc(client, key, "ping").status_code == 401

    def test_a_right_removed_between_two_calls_is_gone_at_the_second(self, client: TestClient) -> None:
        """Rights are read at each call."""
        account_id = _account(client, rights=frozenset({Right.SYSTEM_VIEW}))
        key = _key(client, account_id)
        assert _call(client, key, "readDisks")["isError"] is False
        services = _services(client)
        role_id = services.app_store.accounts.account(account_id).role_id  # type: ignore[union-attr]
        with services.app_store.immediate():
            services.app_store.roles._conn.execute("DELETE FROM role_right WHERE role_id = ?", (role_id,))
        assert _code(_call(client, key, "readDisks")) == "right.missing"

    def test_another_origin_is_403(self, client: TestClient) -> None:
        """A page elsewhere reaching the server through a browser."""
        key = _key(client, _account(client))
        answer = _rpc(client, key, "ping", headers={"Origin": "https://elsewhere.example.org"})
        assert answer.status_code == 403
        assert _rpc(client, key, "ping", headers={"Origin": _BASE}).status_code == 200

    def test_a_body_too_large_is_413(self, client: TestClient) -> None:
        """Refused before it is read as JSON."""
        key = _key(client, _account(client))
        answer = client.post("/mcp", content=b"x" * (MAX_BODY_BYTES + 1), headers={"Authorization": f"Bearer {key}"})
        assert answer.status_code == 413

    def test_refused_keys_are_rate_limited_like_sign_ins(self, client: TestClient) -> None:
        """After five failures the client waits, a right key too."""
        key = _key(client, _account(client))
        for _ in range(5):
            assert _rpc(client, KEY_PREFIX + "wrong", "ping").status_code == 401
        assert _rpc(client, KEY_PREFIX + "wrong", "ping").status_code == 429
        assert _rpc(client, key, "ping").status_code == 429

    def test_only_post_is_served(self, client: TestClient) -> None:
        """No stream and no session to end."""
        key = _key(client, _account(client))
        client.cookies.clear()
        headers = {"Authorization": f"Bearer {key}"}
        assert client.get("/mcp", headers=headers).status_code == 405
        assert client.delete("/mcp", headers=headers).status_code == 405
        assert client.get("/mcp").status_code == 401

    def test_switched_off_it_is_404(self, test_config: Config) -> None:
        """``mcp.enabled`` false."""
        off = test_config.model_copy(update={"mcp": McpConfig(enabled=False)})
        with TestClient(_build(off), base_url=_BASE) as client:
            key = _key(client, _account(client))
            assert _rpc(client, key, "ping").status_code == 404

    def test_the_key_opens_no_v1_route(self, client: TestClient) -> None:
        """The Bearer is accepted at ``/mcp`` only."""
        key = _key(client, _account(client))
        client.cookies.clear()
        answer = client.get("/api/v1/version", headers={"Authorization": f"Bearer {key}"})
        assert answer.status_code == 401


class TestTheKey:
    """Shown once, kept hashed, never written out."""

    def test_the_key_is_answered_once_and_never_stored(self, client: TestClient) -> None:
        """Not in the list, not in ``app.db``, not in a stored answer even with an ``Idempotency-Key``."""
        account_id = _account(client, "household")
        _sign_in(client, account_id)
        created = client.post(
            "/api/v1/auth/assistant-accesses", json={"name": "Mine"}, headers={"Idempotency-Key": "k1"}
        )
        assert created.status_code == 200, created.text
        key = created.json()["key"]
        assert key.startswith(KEY_PREFIX) and len(key) > 40
        assert created.json()["access"]["reach"] == "read"
        listed = client.get("/api/v1/auth/assistant-accesses")
        assert key not in listed.text
        store = _services(client).app_store
        store.assistant_accesses.unrevoked()
        assert key not in "\n".join(store._conn.iterdump())  # type: ignore[union-attr]

    def test_the_key_is_never_logged(self, client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
        """Accepted, refused, or used in a call."""
        caplog.set_level(logging.DEBUG)
        account_id = _account(client)
        key = _key(client, account_id)
        _rpc(client, key, "ping")
        _call(client, key, "readVersion")
        _rpc(client, key + "x", "ping")
        assert key not in caplog.text
        assert "mcp_tool_called" in caplog.text

    def test_an_offered_lifetime_and_a_name_are_asked(self, client: TestClient) -> None:
        """400 otherwise."""
        _sign_in(client, _account(client, "household"))
        for body in ({"name": "  "}, {"name": "x", "days": 1}, {"name": "x", "reach": "all"}):
            assert client.post("/api/v1/auth/assistant-accesses", json=body).status_code == 400, body

    def test_an_admin_sees_and_revokes_every_access_and_a_member_only_its_own(self, client: TestClient) -> None:
        """A member never learns of another's."""
        admin, member, other = _account(client), _account(client, "household"), _account(client, "household")
        _key(client, member)
        _key(client, other)
        _sign_in(client, member)
        own = client.get("/api/v1/auth/assistant-accesses").json()["accesses"]
        assert len(own) == 1 and "account" not in own[0]
        _sign_in(client, admin)
        every = client.get("/api/v1/auth/assistant-accesses").json()["accesses"]
        assert {a["account"]["id"] for a in every} == {member, other}
        theirs = next(a["id"] for a in every if a["account"]["id"] == other)
        _sign_in(client, member)
        refused = client.delete(f"/api/v1/auth/assistant-accesses/{theirs}")
        assert refused.status_code == 404 and refused.json()["code"] == "access.unknown"
        _sign_in(client, admin)
        assert client.delete(f"/api/v1/auth/assistant-accesses/{theirs}").status_code == 200


class TestWhatAnAccessMayDo:
    """Its account's rights, and less when it only reads."""

    def test_the_list_names_only_what_the_account_may_do(self, client: TestClient) -> None:
        """A member sees no account management; a read-only access sees reads only."""
        member = _account(client, rights=frozenset({Right.LIBRARY_READ, Right.ACQUISITION_REQUEST}))
        full = {t["name"] for t in _listed(client, _key(client, member))}
        assert "readLibraryItems" in full and "createFollow" in full
        assert "deleteAccount" not in full and "readDisks" not in full
        only_reads = _listed(client, _key(client, member, reach="read"))
        assert only_reads and all(t["annotations"]["readOnlyHint"] for t in only_reads)

    def test_an_admin_is_shown_every_tool(self, client: TestClient) -> None:
        """All of the contract but what is closed."""
        names = {t["name"] for t in _listed(client, _key(client, _account(client)))}
        assert names == set(contract_tools())

    def test_a_member_asking_an_admins_operation_is_refused_by_the_api(self, client: TestClient) -> None:
        """The API's own code."""
        key = _key(client, _account(client, "household"))
        assert _code(_call(client, key, "deleteAccount", accountId="account-x")) == "right.missing"

    def test_a_read_only_access_is_refused_a_write(self, client: TestClient) -> None:
        """Whatever is asked, by the server itself."""
        key = _key(client, _account(client), reach="read")
        assert _code(_call(client, key, "runPipeline")) == "access.read_only"
        assert _code(_call(client, key, "deleteRole", roleId="role-x", confirm=["role-x"])) == "access.read_only"

    @pytest.mark.parametrize("tool", sorted(CLOSED_OPERATIONS))
    def test_a_closed_operation_is_no_tool(self, client: TestClient, tool: str) -> None:
        """Creating an access, signing in or out, a password: unknown to the server."""
        key = _key(client, _account(client))
        answer = _rpc(client, key, "tools/call", {"name": tool, "arguments": {}})
        assert answer.json()["error"]["code"] == -32602

    def test_a_path_argument_cannot_reach_another_operation(self, client: TestClient) -> None:
        """A separator is refused."""
        admin = _account(client)
        key = _key(client, admin)
        result = _call(client, key, "cancelQueuedAct", uid="../auth/assistant-accesses/1")
        assert _code(result) == "request.invalid"

    def test_the_api_validates_and_refuses_in_its_own_words(self, client: TestClient) -> None:
        """A bad argument comes back as the API's refusal."""
        key = _key(client, _account(client))
        assert _code(_call(client, key, "createRole", name=3)) == "request.invalid"
        assert _code(_call(client, key, "readVersion", nonsense=1)) == "request.invalid"

    def test_a_write_takes_the_idempotency_key(self, client: TestClient) -> None:
        """Sent again it is applied once."""
        key = _key(client, _account(client))
        arguments = {"name": "Twice", "rights": [], "idempotencyKey": "once"}
        first = _call(client, key, "createRole", **arguments)
        second = _call(client, key, "createRole", **arguments)
        assert first["isError"] is False, first
        assert first == second


class TestConfirmation:
    """A destructive tool asks for the names of what goes."""

    def test_without_the_name_nothing_is_done_and_it_is_answered(self, client: TestClient) -> None:
        """Then with it, done."""
        admin, member = _account(client), _account(client, "household")
        key = _key(client, admin)
        name = _services(client).app_store.accounts.account(member).name  # type: ignore[union-attr]
        for confirm in (None, ["another name"]):
            arguments = {} if confirm is None else {"confirm": confirm}
            result = _call(client, key, "deleteAccount", accountId=member, **arguments)
            assert result["isError"] and name in result["content"][0]["text"]
            assert _services(client).app_store.accounts.account(member) is not None
        assert _call(client, key, "deleteAccount", accountId=member, confirm=[name])["isError"] is False
        assert _services(client).app_store.accounts.account(member) is None


class TestTheProtocol:
    """Both the current revision and the handshake ones."""

    def test_the_handshake_revisions(self, client: TestClient) -> None:
        """``initialize``, the notification, ``ping``."""
        key = _key(client, _account(client))
        hello = _rpc(client, key, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
        assert hello["protocolVersion"] == "2025-06-18" and hello["capabilities"] == {"tools": {}}
        note = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"Authorization": f"Bearer {key}"},
        )
        assert note.status_code == 202
        assert _rpc(client, key, "ping").json()["result"] == {}

    def test_the_current_revision(self, client: TestClient) -> None:
        """``server/discover``, then a call with its headers and ``_meta``."""
        key = _key(client, _account(client))
        meta = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"}
        found = _rpc(client, key, "server/discover", {"_meta": meta}, headers).json()["result"]
        assert found["supportedVersions"] == ["2026-07-28"] and found["resultType"] == "complete"
        headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": "readVersion"}
        params = {"name": "readVersion", "arguments": {}, "_meta": meta}
        assert _rpc(client, key, "tools/call", params, headers).json()["result"]["isError"] is False
        wrong = _rpc(client, key, "tools/call", params, {**headers, "Mcp-Name": "readDisks"})
        assert wrong.status_code == 400 and wrong.json()["error"]["code"] == -32020

    def test_unknown_versions_methods_and_bodies(self, client: TestClient) -> None:
        """Each its own error."""
        key = _key(client, _account(client))
        old = _rpc(client, key, "ping", headers={"MCP-Protocol-Version": "1999-01-01"})
        assert old.status_code == 400 and old.json()["error"]["code"] == -32022
        assert _rpc(client, key, "resources/list").json()["error"]["code"] == -32601
        broken = client.post("/mcp", content=b"{", headers={"Authorization": f"Bearer {key}"})
        assert broken.json()["error"]["code"] == -32700
        batch = client.post("/mcp", json=[], headers={"Authorization": f"Bearer {key}"})
        assert batch.json()["error"]["code"] == -32600
