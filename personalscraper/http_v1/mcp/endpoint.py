"""The MCP endpoint: Streamable HTTP, stateless, one JSON answer per POST.

It speaks the revision in force (2026-07-28: every request carries its version, no handshake) and
the earlier ones that open with ``initialize``. No protocol session exists, so a restart loses
nothing. Every request is authenticated by an access key (``Authorization: Bearer``), and what the
access may do is read again each time.
"""

from __future__ import annotations

import base64
import binascii
import json
import threading
from collections.abc import Mapping
from typing import Any, Final

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from personalscraper.app.accounts.assistant_access import AssistantAccessService, ResolvedAccess
from personalscraper.app.accounts.authorise import authorise
from personalscraper.app.accounts.model import AccessReach
from personalscraper.app.accounts.ratelimit import SlidingWindowRateLimiter, rate_limit_key
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.http_v1.assistant_scope import AssistantCall
from personalscraper.http_v1.body_limit import BodyLimit
from personalscraper.http_v1.mcp.confirm import NAMERS, confirmed
from personalscraper.http_v1.mcp.dispatch import Answer, ArgumentsRefused, call_operation
from personalscraper.http_v1.mcp.tools import CONFIRM_ARGUMENT, Tool, contract_tools, is_tool_name
from personalscraper.http_v1.perimeter import is_cross_origin
from personalscraper.logger import get_logger

log = get_logger("http_v1.mcp")

#: The revision in force, whose requests carry their version and no handshake.
CURRENT_VERSION: Final = "2026-07-28"
#: The revisions opened by ``initialize``, the newest first.
HANDSHAKE_VERSIONS: Final = ("2025-11-25", "2025-06-18", "2025-03-26")

#: The heaviest request body: a tool call's arguments are far under it.
MAX_BODY_BYTES: Final = 1024 * 1024
#: The heaviest picture handed back as image content, and the heaviest text answer.
MAX_IMAGE_BYTES: Final = 2 * 1024 * 1024
MAX_TEXT_BYTES: Final = 1024 * 1024
#: How many tools one page of ``tools/list`` holds.
PAGE_SIZE: Final = 50
#: The requests one access may make in a minute.
CALLS_PER_MINUTE: Final = 300

_PARSE_ERROR: Final = -32700
_INVALID_REQUEST: Final = -32600
_UNKNOWN_METHOD: Final = -32601
_INVALID_PARAMS: Final = -32602
_INTERNAL_ERROR: Final = -32603
_HEADER_MISMATCH: Final = -32020
_UNSUPPORTED_VERSION: Final = -32022

_META_VERSION: Final = "io.modelcontextprotocol/protocolVersion"
_META_CAPABILITIES: Final = "io.modelcontextprotocol/clientCapabilities"
_META_SERVER: Final = "io.modelcontextprotocol/serverInfo"

_INSTRUCTIONS: Final = (
    "TorrentMate's own operations, as the account this access belongs to: its rights apply at each call. "
    "A tool error carries the server's refusal code. A tool that destroys asks for `confirm` with the exact "
    "names of what goes: call it without first, show the names to the person, then call again."
)


class _Refused(Exception):
    """A JSON-RPC error to answer.

    Attributes:
        code: The JSON-RPC code.
        message: Its words.
        status: The HTTP status.
        data: The error's data.
    """

    def __init__(self, code: int, message: str, *, status: int = 400, data: Any = None) -> None:
        """Carry one error.

        Args:
            code: The JSON-RPC code.
            message: Its words.
            status: The HTTP status.
            data: The error's data.
        """
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.data = data


def _error(request_id: Any, refused: _Refused) -> JSONResponse:
    """A JSON-RPC error answer.

    Args:
        request_id: The request's id, if it was read.
        refused: The error.

    Returns:
        The answer.
    """
    error: dict[str, Any] = {"code": refused.code, "message": refused.message}
    if refused.data is not None:
        error["data"] = refused.data
    body: dict[str, Any] = {"jsonrpc": "2.0", "error": error}
    if request_id is not None:
        body["id"] = request_id
    return JSONResponse(body, status_code=refused.status)


def _tool_error(text: str) -> dict[str, Any]:
    """A tool result that failed.

    Args:
        text: What the assistant reads.

    Returns:
        The result.
    """
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _refusal(code: RefusalCode, detail: str) -> dict[str, Any]:
    """A refusal of the server's own, worded as the API words one.

    Args:
        code: The refusal's code.
        detail: The reason.

    Returns:
        The tool result.
    """
    return _tool_error(json.dumps({"code": code.value, "detail": detail}))


def _result_of(answer: Answer) -> dict[str, Any]:
    """An operation's answer as a tool result.

    Args:
        answer: The answer.

    Returns:
        The result: the API's own JSON, an image, or the reason nothing is given.
    """
    failed = answer.status >= 400
    if not answer.body:
        return {"content": [{"type": "text", "text": f"Done ({answer.status})."}], "isError": failed}
    media_type = answer.content_type.split(";")[0].strip()
    if media_type.startswith("image/"):
        if len(answer.body) > MAX_IMAGE_BYTES:
            return _tool_error("The picture is too large to hand to an assistant.")
        image = base64.b64encode(answer.body).decode()
        return {"content": [{"type": "image", "data": image, "mimeType": media_type}], "isError": False}
    if not (media_type.endswith("json") or media_type.startswith("text/")):
        return _tool_error(f"This answer is a stream of {media_type or 'unknown data'}: an assistant reads none.")
    if len(answer.body) > MAX_TEXT_BYTES:
        return _tool_error("The answer is too large: narrow it with the tool's own filters or pages.")
    return {"content": [{"type": "text", "text": answer.body.decode("utf-8", "replace")}], "isError": failed}


def _header_name(value: str) -> str:
    """A mirrored header's value, its Base64 form decoded.

    Args:
        value: The header.

    Returns:
        The value it mirrors.

    Raises:
        _Refused: The encoded form cannot be decoded.
    """
    if value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except (binascii.Error, UnicodeDecodeError) as exc:
            raise _Refused(_HEADER_MISMATCH, "Header mismatch: an encoded header cannot be read.") from exc
    return value


class McpEndpoint:
    """The ASGI application at ``/mcp``."""

    def __init__(
        self,
        v1_app: ASGIApp,
        accesses: AssistantAccessService,
        *,
        enabled: bool,
        version: str,
    ) -> None:
        """Build the endpoint.

        Args:
            v1_app: The v1 sub-application every call goes through.
            accesses: Resolves the keys.
            enabled: ``mcp.enabled``; off, every request answers 404.
            version: The application's version, told to clients.
        """
        self._v1_app = v1_app
        self._accesses = accesses
        self._enabled = enabled
        self._server = {"name": "torrentmate", "version": version}
        # Failed keys, counted per client as failed sign-ins are; requests, counted per access.
        self._failures = SlidingWindowRateLimiter()
        self._calls = SlidingWindowRateLimiter(max_attempts=CALLS_PER_MINUTE)
        # One key checked at a time: a budget's place is taken and given back with no other in between.
        self._checking = threading.Lock()

    def _authenticate(self, key: str, client: str) -> ResolvedAccess | None:
        """Resolve a key under the client's budget of failures.

        Args:
            key: The key presented.
            client: Who presents it, for the limiter.

        Returns:
            The access, or ``None`` when the key is refused.

        Raises:
            _Refused: The client failed too often; checked first, so a right key is refused too.
        """
        with self._checking:
            place = self._failures.take(client)
            if place is None:
                log.warning("mcp_keys_rate_limited", client_key=client)
                raise _Refused(_INVALID_REQUEST, "Too many refused keys; try again later.", status=429)
            resolved = self._accesses.resolve(key)
            if resolved is not None:
                self._failures.give_back(client, place)
            return resolved

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve one request.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] != "http":
            return
        request = Request(scope)
        try:
            access = await self._admit(request)
        except _Refused as refused:
            await _error(None, refused)(scope, receive, send)
            return
        if isinstance(access, Response):
            await access(scope, receive, send)
            return

        async def serve(inner_scope: Scope, inner_receive: Receive, inner_send: Send) -> None:
            """Answer the message, its body already under the ceiling.

            Args:
                inner_scope: The scope.
                inner_receive: The receive channel.
                inner_send: The send channel.
            """
            response = await self._answer(Request(inner_scope, inner_receive), access)
            await response(inner_scope, inner_receive, inner_send)

        await BodyLimit(serve, max_bytes=MAX_BODY_BYTES)(scope, receive, send)

    async def _admit(self, request: Request) -> ResolvedAccess | Response:
        """Everything asked of a request before its body is read.

        Args:
            request: The request.

        Returns:
            The access, or the answer that ends the request.

        Raises:
            _Refused: Another origin, or too many refused keys.
        """
        if not self._enabled:
            return Response(status_code=404)
        # A page of another origin reaching this server through the person's browser (DNS rebinding).
        if is_cross_origin(request):
            raise _Refused(_INVALID_REQUEST, "The request comes from another origin.", status=403)
        scheme, _, key = request.headers.get("authorization", "").partition(" ")
        resolved = None
        if scheme.lower() == "bearer" and key.strip():
            peer = request.client.host if request.client else None
            client = rate_limit_key(peer, request.headers.get("x-forwarded-for"))
            resolved = await run_in_threadpool(self._authenticate, key.strip(), client)
        if resolved is None:
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        if request.method != "POST":
            return Response(status_code=405, headers={"Allow": "POST"})
        if self._calls.take(str(resolved.access_id)) is None:
            raise _Refused(_INVALID_REQUEST, "Too many requests for this access; slow down.", status=429)
        return resolved

    async def _answer(self, request: Request, access: ResolvedAccess) -> Response:
        """Answer one JSON-RPC message.

        Args:
            request: The request.
            access: Its access.

        Returns:
            The answer.
        """
        request_id: Any = None
        try:
            try:
                message = json.loads(await request.body())
            except (ValueError, RecursionError) as exc:
                raise _Refused(_PARSE_ERROR, "The body is no JSON.") from exc
            if not isinstance(message, dict) or not isinstance(message.get("method"), str):
                raise _Refused(_INVALID_REQUEST, "The body is no JSON-RPC request.")
            if "id" not in message:
                return Response(status_code=202)
            request_id = message["id"]
            params = message.get("params", {})
            if not isinstance(params, dict):
                raise _Refused(_INVALID_PARAMS, "`params` is an object.")
            method = message["method"]
            current = self._current(request, method, params)
            result = await self._run(request, access, method, params, current)
        except _Refused as refused:
            return _error(request_id, refused)
        except Exception:
            log.error("mcp_request_failed", access_id=access.access_id, exc_info=True)
            return _error(request_id, _Refused(_INTERNAL_ERROR, "The server failed.", status=500))
        if current:
            result = {"resultType": "complete", "_meta": {_META_SERVER: self._server}, **result}
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _current(self, request: Request, method: str, params: Mapping[str, Any]) -> bool:
        """Which revision a request speaks, its headers checked against its body.

        Args:
            request: The request.
            method: The JSON-RPC method.
            params: Its parameters.

        Returns:
            True for the revision in force, False for one opened by ``initialize``.

        Raises:
            _Refused: An unsupported version, or headers that disagree with the body.
        """
        header = request.headers.get("mcp-protocol-version")
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        version = meta.get(_META_VERSION)
        if method == "initialize" or (version is None and (header is None or header in HANDSHAKE_VERSIONS)):
            return False
        asked = version if version is not None else header
        if asked != CURRENT_VERSION:
            supported = [CURRENT_VERSION, *HANDSHAKE_VERSIONS]
            raise _Refused(
                _UNSUPPORTED_VERSION,
                "Unsupported protocol version",
                data={"supported": supported, "requested": asked},
            )
        if header != version or request.headers.get("mcp-method") != method:
            raise _Refused(_HEADER_MISMATCH, "Header mismatch: the headers and the body disagree.")
        if method == "tools/call" and _header_name(request.headers.get("mcp-name", "")) != params.get("name"):
            raise _Refused(_HEADER_MISMATCH, "Header mismatch: Mcp-Name is not the tool called.")
        if not isinstance(meta.get(_META_CAPABILITIES), dict):
            raise _Refused(_INVALID_PARAMS, f"`_meta` lacks `{_META_CAPABILITIES}`.")
        return True

    async def _run(
        self, request: Request, access: ResolvedAccess, method: str, params: Mapping[str, Any], current: bool
    ) -> dict[str, Any]:
        """Run one method.

        Args:
            request: The request.
            access: Its access.
            method: The JSON-RPC method.
            params: Its parameters.
            current: Whether it speaks the revision in force.

        Returns:
            The result.

        Raises:
            _Refused: An unknown method or invalid parameters.
        """
        if method == "initialize" and not current:
            asked = params.get("protocolVersion")
            return {
                "protocolVersion": asked if asked in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[0],
                "capabilities": {"tools": {}},
                "serverInfo": self._server,
                "instructions": _INSTRUCTIONS,
            }
        if method == "server/discover":
            return {
                "supportedVersions": [CURRENT_VERSION],
                "capabilities": {"tools": {}},
                "instructions": _INSTRUCTIONS,
                "ttlMs": 0,
                "cacheScope": "private",
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return self._list(access, params.get("cursor"))
        if method == "tools/call":
            return await self._call(request, access, params)
        raise _Refused(_UNKNOWN_METHOD, "Method not found", status=404 if current else 200)

    @staticmethod
    def _may(access: ResolvedAccess, tool: Tool) -> bool:
        """Whether the access may call a tool now.

        Args:
            access: The access.
            tool: The tool.

        Returns:
            True when its account may, and it writes only where the access does.
        """
        if access.reach is AccessReach.READ and not tool.read_only:
            return False
        try:
            authorise(access.actor, OPERATION_RIGHTS[tool.name])
        except AppRefusal:
            return False
        return True

    def _list(self, access: ResolvedAccess, cursor: Any) -> dict[str, Any]:
        """One page of the tools the access may call.

        Args:
            access: The access.
            cursor: Where the page starts, as the last one answered it.

        Returns:
            The result.

        Raises:
            _Refused: A cursor this server did not answer.
        """
        if cursor is not None and not (isinstance(cursor, str) and cursor.isdigit() and len(cursor) <= 6):
            raise _Refused(_INVALID_PARAMS, "Unknown cursor.", status=200)
        start = int(cursor or 0)
        visible = [tool for tool in contract_tools().values() if self._may(access, tool)]
        result: dict[str, Any] = {
            "tools": [tool.definition for tool in visible[start : start + PAGE_SIZE]],
            "ttlMs": 0,
            "cacheScope": "private",
        }
        if start + PAGE_SIZE < len(visible):
            result["nextCursor"] = str(start + PAGE_SIZE)
        return result

    async def _call(self, request: Request, access: ResolvedAccess, params: Mapping[str, Any]) -> dict[str, Any]:
        """Call one tool.

        Args:
            request: The MCP request.
            access: Its access.
            params: ``name`` and ``arguments``.

        Returns:
            The tool's result.

        Raises:
            _Refused: No tool answers the name, or the arguments are no object.
        """
        name = params.get("name")
        tools = contract_tools()
        tool = tools.get(name) if isinstance(name, str) and is_tool_name(name) else None
        if tool is None:
            raise _Refused(_INVALID_PARAMS, "Unknown tool.", status=200)
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            raise _Refused(_INVALID_PARAMS, "`arguments` is an object.", status=200)
        account_id = access.actor.account_id
        log.info("mcp_tool_called", account_id=account_id, access_id=access.access_id, tool=tool.name)
        read_only = access.reach is AccessReach.READ
        if read_only and not tool.read_only:
            return _refusal(RefusalCode.ACCESS_READ_ONLY, "This assistant access only reads.")
        arguments = dict(arguments)
        given = arguments.pop(CONFIRM_ARGUMENT, None)
        try:
            # An account that may not do the act learns nothing of what it names: its call goes to the
            # perimeter, which refuses it in its own words.
            if tool.name in NAMERS and self._may(access, tool):
                names = await NAMERS[tool.name](arguments, self._reader(request, access, tools))
                if names and not confirmed(given, names):
                    return _tool_error(
                        "Nothing was done. This would destroy or write over: "
                        f"{json.dumps(names, ensure_ascii=False)}. To go ahead, call again with `confirm` set to "
                        "exactly these names."
                    )
            call = AssistantCall(actor=access.actor, operation_id=tool.name, read_only=read_only)
            answer = await call_operation(self._v1_app, request.scope, tool, arguments, call)
        except ArgumentsRefused as exc:
            return _refusal(RefusalCode.REQUEST_INVALID, str(exc))
        return _result_of(answer)

    def _reader(self, request: Request, access: ResolvedAccess, tools: Mapping[str, Tool]) -> Any:
        """Read a tool as the access, for a confirmation's names.

        Args:
            request: The MCP request.
            access: The access.
            tools: The tools.

        Returns:
            A coroutine function answering a read's body, ``None`` when it is refused.
        """

        async def read(name: str, arguments: dict[str, Any]) -> Any:
            """Read one operation.

            Args:
                name: The read's tool.
                arguments: Its arguments.

            Returns:
                The answer's body, or ``None``.
            """
            call = AssistantCall(actor=access.actor, operation_id=name, read_only=True)
            try:
                answer = await call_operation(self._v1_app, request.scope, tools[name], arguments, call)
                return json.loads(answer.body) if answer.status == 200 else None
            except (ArgumentsRefused, ValueError):
                return None

        return read
