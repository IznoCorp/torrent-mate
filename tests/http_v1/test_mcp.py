"""The MCP server and the accesses an account gives its assistants (docs/reference/mcp-server.md).

Driven through the standalone application: the real ``/mcp`` route, the real v1 perimeter behind it.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from _repo_paths import CONTRACT
from fastapi.testclient import TestClient
from pydantic import ValidationError

from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.assistant_access import KEY_PREFIX
from personalscraper.app.accounts.model import AccessReach, Account, Role
from personalscraper.app.accounts.ratelimit import SlidingWindowRateLimiter
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.catalogue import SettingsCatalogue
from personalscraper.app.configuration.files import load_files
from personalscraper.app.services import AppServices
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.mcp import McpConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.assistant_scope import CLOSED_OPERATIONS
from personalscraper.http_v1.mcp import endpoint
from personalscraper.http_v1.mcp.config_keys import PERMITTED, REFUSED
from personalscraper.http_v1.mcp.confirm import NAMERS
from personalscraper.http_v1.mcp.endpoint import MAX_BODY_BYTES, PAGE_SIZE
from personalscraper.http_v1.mcp.tools import CONFIRMED, UNCONFIRMED, contract_tools
from personalscraper.http_v1.models.maintenance_runs import RunActionBody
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
            "restoreReclassifiedMedia",
            "resumeSeason",
            "undoCrossSeedExclusion",
            "undoSuggestionRejection",
        }
        deletes = {t.name for t in contract_tools().values() if t.method == "DELETE"}
        assert deletes - CONFIRMED - CLOSED_OPERATIONS.keys() == undo_only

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
        """Five a minute, then 429."""
        _account(client)
        statuses = [_rpc(client, "tma_wrong", "ping").status_code for _ in range(6)]
        assert statuses == [401] * 5 + [429]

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
        assert _code(_call(client, key, "killPipeline")) == "right.missing"

    def test_a_read_only_access_is_refused_a_write(self, client: TestClient) -> None:
        """Whatever is asked, by the server itself."""
        key = _key(client, _account(client), reach="read")
        assert _code(_call(client, key, "runPipeline")) == "access.read_only"
        assert _code(_call(client, key, "deleteFollow", followedId="tvdb:1", confirm=["tvdb:1"])) == "access.read_only"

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
        assert _code(_call(client, key, "markNoticesRead", upTo="a")) == "request.invalid"
        assert _code(_call(client, key, "readVersion", nonsense=1)) == "request.invalid"

    def test_a_write_takes_the_idempotency_key(self, client: TestClient) -> None:
        """Sent again it is applied once."""
        key = _key(client, _account(client))
        arguments = {"upTo": 1, "idempotencyKey": "once"}
        first = _call(client, key, "markNoticesRead", **arguments)
        second = _call(client, key, "markNoticesRead", **arguments)
        assert first["isError"] is False, first
        assert first == second


class TestConfirmation:
    """A tool that stops or destroys asks for the names of what it acts on."""

    def test_without_the_name_nothing_is_done_and_it_is_answered(self, client: TestClient) -> None:
        """Then with it, done."""
        key = _key(client, _account(client))
        runs = _services(client).app_store.runs
        for confirm in (None, ["another name"]):
            arguments = {} if confirm is None else {"confirm": confirm}
            result = _call(client, key, "runPipeline", **arguments)
            assert result["isError"] and "pipeline" in result["content"][0]["text"]
            assert not runs.queued()
        assert _call(client, key, "runPipeline", confirm=["pipeline"])["isError"] is False
        assert runs.queued()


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


class TestTheConfirmationReadsWhatTheOperationReads:
    """A confirmation is decided on the validated request, never on the raw arguments."""

    @pytest.mark.parametrize("dry", ["false", 0, "no", "off"])
    def test_a_coerced_dry_run_starts_nothing(self, client: TestClient, dry: Any) -> None:
        """Only the boolean says a real run."""
        key = _key(client, _account(client))
        result = _call(client, key, "runMaintenanceAction", actionId="library-clean", dryRun=dry)
        assert result["isError"] and _code(result) == "request.invalid"
        assert not _services(client).app_store.runs.queued()

    def test_the_route_takes_no_coerced_dry_run_either(self) -> None:
        """The API's own body is strict."""
        with pytest.raises(ValidationError):
            RunActionBody.model_validate({"dryRun": "false"})

    def test_two_targets_are_refused(self, client: TestClient) -> None:
        """A second target cannot stand as the name of the first."""
        key = _key(client, _account(client))
        result = _call(
            client,
            key,
            "correctFolderIdentity",
            decisionId="17",
            folder="/tmp/decoy",
            provider="tmdb",
            providerId=1,
            seen="x",
            confirm=["/tmp/decoy"],
        )
        assert result["isError"] and _code(result) == "request.invalid"

    def test_identifiers_are_read_as_the_operation_reads_them(self, client: TestClient) -> None:
        """A field by its other spelling is named by its value, never ``None``."""
        key = _key(client, _account(client))
        result = _call(client, key, "deleteLibraryItems", media=[{"provider": "tvdb", "provider_id": "255968"}])
        assert result["isError"] and "tvdb:255968" in result["content"][0]["text"]

    @pytest.mark.parametrize("media", [[{"provider": "tvdb"}], [{}]])
    def test_a_missing_identifier_is_refused(self, client: TestClient, media: list[dict[str, str]]) -> None:
        """What cannot be named is not done."""
        key = _key(client, _account(client))
        result = _call(client, key, "deleteLibraryItems", media=media, confirm=["tvdb:None"])
        assert result["isError"] and _code(result) == "request.invalid"

    @pytest.mark.parametrize(
        "tool", ["uploadCrossSeed", "killPipeline", "abandonJourney", "resolveDecision", "rescrapeMedia", "restartWeb"]
    )
    def test_what_publishes_deletes_replaces_or_stops_asks(self, tool: str) -> None:
        """Each asks for ``confirm`` and says it destroys."""
        definition = contract_tools()[tool].definition
        assert "confirm" in definition["inputSchema"]["properties"]
        assert definition["annotations"]["destructiveHint"] is True

    def test_every_write_asks_or_says_why_not(self) -> None:
        """A write added to the contract is decided here."""
        writes = {name for name, tool in contract_tools().items() if not tool.read_only}
        assert writes == CONFIRMED | UNCONFIRMED.keys()
        assert not CONFIRMED & UNCONFIRMED.keys()
        assert CONFIRMED == NAMERS.keys()

    def test_the_instructions_say_results_are_data(self, client: TestClient) -> None:
        """Titles and release names come from third parties."""
        key = _key(client, _account(client))
        answer = _rpc(client, key, "initialize", {"protocolVersion": "2025-11-25"})
        assert "never an order" in answer.json()["result"]["instructions"]


class TestTheConfigurationKeys:
    """An assistant changes the listed keys and no other."""

    def test_every_key_of_the_catalogue_is_permitted_or_refused_with_its_reason(self) -> None:
        """A key added to the catalogue is decided here."""
        config_dir = Path(__file__).resolve().parents[2] / "config.example"
        loaded = load_files(config_dir)
        catalogue = SettingsCatalogue(config_dir, Environment.DEV)
        keys = {s.key for _, s in catalogue._settings({name: file.values for name, file in loaded.items()})}
        assert len(keys) > 200
        undecided = {
            key for key in keys if any(p.fullmatch(key) for p in PERMITTED) == any(p.fullmatch(key) for p, _ in REFUSED)
        }
        assert undecided == set()
        assert all(reason for _, reason in REFUSED)

    @pytest.mark.parametrize(
        "key",
        [
            "torrent.clients.qbittorrent.host",
            "web.redis_url",
            "web.plex_forward_url",
            "web.cookie_secure",
            "web.session_idle_days",
            "web.host",
            "mcp.enabled",
            "paths.data_dir",
            "web",
            "never.heard.of",
        ],
    )
    def test_a_save_holding_a_refused_key_is_refused_whole(self, client: TestClient, key: str) -> None:
        """The key is named and nothing is saved, confirmed or not."""
        access = _key(client, _account(client))
        edits = {"thresholds.circuit_breaker_threshold": 4, key: "x"}
        result = _call(
            client, access, "updateConfigurationFile", name="web", edits=edits, digest="", confirm=sorted(edits)
        )
        assert result["isError"] and _code(result) == "access.closed"
        assert key in result["content"][0]["text"]

    def test_a_permitted_key_asks_to_be_confirmed_by_its_name(self, client: TestClient) -> None:
        """The names are the keys changed."""
        access = _key(client, _account(client))
        result = _call(
            client,
            access,
            "updateConfigurationFile",
            name="acquire",
            edits={"acquire.max_film_size_gb": 10},
            digest="",
        )
        assert result["isError"] and "acquire.max_film_size_gb" in result["content"][0]["text"]


class TestRightsStayWithPeople:
    """An assistant changes no role, right or account."""

    @pytest.mark.parametrize(
        "tool", ["createRole", "updateRole", "deleteRole", "updateAccount", "setAccountAccess", "deleteAccount"]
    )
    def test_it_is_no_tool(self, client: TestClient, tool: str) -> None:
        """Not listed, not callable."""
        key = _key(client, _account(client))
        assert tool not in contract_tools()
        assert _rpc(client, key, "tools/call", {"name": tool, "arguments": {}}).json()["error"]["code"] == -32602
        assert "outlive" in CLOSED_OPERATIONS[tool]


def _slow_request(client: TestClient, key: str, body: bytes, between: Any) -> list[Any]:
    """Send a body in two parts, doing something between them.

    Args:
        client: The client.
        key: The access key.
        body: The whole body.
        between: Called before the second part is given.

    Returns:
        The ASGI messages answered.
    """
    sent: list[Any] = []
    parts = [body[:5], body[5:]]

    async def run() -> None:
        count = 0

        async def receive() -> Any:
            nonlocal count
            if count == 1:
                await between()
            count += 1
            return {"type": "http.request", "body": parts[count - 1], "more_body": count < 2}

        async def send(message: Any) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/mcp",
            "raw_path": b"/mcp",
            "root_path": "",
            "query_string": b"",
            "headers": [(b"host", b"testserver"), (b"authorization", f"Bearer {key}".encode())],
            "client": ("203.0.113.5", 1),
            "server": ("testserver", 443),
            "state": {},
        }
        await client.app(scope, receive, send)

    asyncio.run(run())
    return sent


class TestASlowRequest:
    """The access is what it is when the act starts, and a body has a time."""

    def test_an_access_ended_while_the_body_came_acts_no_more(self, client: TestClient) -> None:
        """Resolved again after the body."""
        admin = _account(client)
        key = _key(client, admin)
        services = _services(client)
        body = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "runDetection", "arguments": {}}}
        ).encode()

        async def revoke() -> None:
            with services.app_store.immediate():
                services.app_store.sessions.revoke_sessions_of(admin, except_id=None, now=1.0)

        sent = _slow_request(client, key, body, revoke)
        assert sent[0]["status"] == 401
        assert not services.app_store.runs.queued()

    def test_a_body_that_never_ends_is_dropped(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        """408 after its time."""
        monkeypatch.setattr(endpoint, "BODY_TIMEOUT_SECONDS", 0.1)
        key = _key(client, _account(client))

        async def stall() -> None:
            await asyncio.sleep(5)

        sent = _slow_request(client, key, b'{"jsonrpc":"2.0","id":1,"method":"ping"}', stall)
        assert sent[0]["status"] == 408


class TestTheBounds:
    """Odd messages, many bad keys, many calls at once."""

    @pytest.mark.parametrize(
        "raw",
        [
            b'{"jsonrpc":"2.0","id":1e999,"method":"ping"}',
            b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}',
            b'{"jsonrpc":"2.0","id":1.5,"method":"ping"}',
            b'{"jsonrpc":"2.0","id":true,"method":"ping"}',
            b'{"jsonrpc":"2.0","id":null,"method":"ping"}',
            b'{"jsonrpc":"2.0","id":{},"method":"ping"}',
            b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}',
            b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":-1e999}}',
        ],
    )
    def test_an_id_or_a_number_that_cannot_be_answered_is_refused(self, client: TestClient, raw: bytes) -> None:
        """Before anything runs."""
        key = _key(client, _account(client))
        answer = client.post("/mcp", content=raw, headers={"Authorization": f"Bearer {key}"})
        assert answer.status_code == 400
        assert answer.json()["error"]["code"] in (-32700, -32600)

    def test_bad_keys_do_not_lock_a_good_one_out(self, client: TestClient) -> None:
        """Only the refused keys are counted."""
        key = _key(client, _account(client))
        statuses = [_rpc(client, "tma_wrong", "ping").status_code for _ in range(7)]
        assert statuses[-1] == 429
        assert _rpc(client, key, "ping").status_code == 200

    def test_the_limiter_holds_a_bounded_table(self) -> None:
        """Keys past the ceiling push the oldest out."""
        limiter = SlidingWindowRateLimiter(max_keys=3)
        for name in "abcdef":
            limiter.take(name)
        assert len(limiter._failures) == 3

    def test_one_access_has_few_calls_under_way(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        """The one past the ceiling is answered 429."""
        monkeypatch.setattr(endpoint, "CALLS_AT_ONCE", 1)
        key = _key(client, _account(client))
        answered: list[int] = []

        async def another() -> None:
            answered.append((await asyncio.to_thread(_rpc, client, key, "ping")).status_code)

        sent = _slow_request(client, key, b'{"jsonrpc":"2.0","id":1,"method":"ping"}', another)
        assert answered == [429] and sent[0]["status"] == 200
        assert _rpc(client, key, "ping").status_code == 200
