"""One tool call as the operation's own request, made to the v1 application inside the process."""

from __future__ import annotations

import functools
import importlib
import json
import pkgutil
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter
from fastapi.routing import APIRoute
from pydantic import TypeAdapter, ValidationError
from starlette.types import ASGIApp, Message, Scope

from personalscraper.http_v1 import routes
from personalscraper.http_v1.assistant_scope import ASSISTANT_CALL_KEY, AssistantCall
from personalscraper.http_v1.contract import V1_PREFIX
from personalscraper.http_v1.mcp.tools import IDEMPOTENCY_ARGUMENT, Tool


class ArgumentsRefused(ValueError):
    """Arguments that make no request of the operation."""


@dataclass(frozen=True)
class Answer:
    """What the operation answered.

    Attributes:
        status: The HTTP status.
        content_type: The body's ``Content-Type``, lower case; empty without one.
        body: The body.
    """

    status: int
    content_type: str
    body: bytes


def _text(value: Any) -> str:
    """A path or query value as the wire carries it.

    Args:
        value: A string, a number or a boolean.

    Returns:
        Its text.

    Raises:
        ArgumentsRefused: Anything else.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | int | float):
        return str(value)
    raise ArgumentsRefused("A path or query argument is a string, a number or a boolean.")


@dataclass(frozen=True)
class Prepared:
    """The request a call makes.

    Attributes:
        path: The path, filled in.
        path_values: The path arguments, by name.
        query: The query string.
        body: The body's JSON value; ``None`` when the call gives none.
        headers: The request's own headers.
    """

    path: str
    path_values: Mapping[str, str]
    query: str
    body: Any
    headers: list[tuple[bytes, bytes]]


@functools.cache
def _body_adapters() -> Mapping[str, TypeAdapter[Any]]:
    """Each operation's body, as its route declares it.

    Returns:
        The validators, by operation.
    """
    adapters: dict[str, TypeAdapter[Any]] = {}
    for found in pkgutil.iter_modules(routes.__path__):
        module = importlib.import_module(f"{routes.__name__}.{found.name}")
        for router in (value for value in vars(module).values() if isinstance(value, APIRouter)):
            for route in router.routes:
                if isinstance(route, APIRoute) and route.operation_id and route.body_field is not None:
                    adapters[route.operation_id] = TypeAdapter(route.body_field.field_info.annotation)
    return adapters


def validated(tool: Tool, prepared: Prepared) -> tuple[Any, Prepared]:
    """Read a call's body as its operation reads it, strictly, and send that.

    Args:
        tool: The tool.
        prepared: The request.

    Returns:
        The body's model (``None`` for an operation without one) and the request carrying exactly it.

    Raises:
        ArgumentsRefused: The body is not what the operation takes; a value of another type is no
            value of it (``"false"`` is no boolean).
    """
    adapter = _body_adapters().get(tool.name)
    if adapter is None:
        return None, prepared
    try:
        model = adapter.validate_json(json.dumps({} if prepared.body is None else prepared.body), strict=True)
    except ValidationError as exc:
        fields = sorted({".".join(str(part) for part in error["loc"]) or "body" for error in exc.errors()})
        raise ArgumentsRefused(f"Invalid argument: {', '.join(fields)}.") from exc
    body = adapter.dump_python(model, mode="json", by_alias=True, exclude_unset=True)
    return model, replace(prepared, body=body if prepared.body is not None else None)


def _path(tool: Tool, left: dict[str, Any]) -> str:
    """The operation's path, its arguments filled in.

    Args:
        tool: The tool.
        left: The arguments not yet placed; the path's are taken out.

    Returns:
        The path.

    Raises:
        ArgumentsRefused: A path argument is missing or holds a separator.
    """
    path = tool.path
    for name in tool.path_arguments:
        value = _text(left.pop(name, None))
        # A separator would route the request to another operation.
        if value in ("", ".", "..") or "/" in value:
            raise ArgumentsRefused(f"`{name}` is missing or holds a `/`.")
        path = path.replace("{" + name + "}", value)
    return path


def prepare(tool: Tool, arguments: Mapping[str, Any]) -> Prepared:
    """The request a call makes, before it is sent.

    Args:
        tool: The tool.
        arguments: The call's arguments, ``confirm`` taken out.

    Returns:
        The request.

    Raises:
        ArgumentsRefused: An argument the tool does not take, a path argument missing or holding a
            separator, or a value the wire cannot carry.
    """
    left = dict(arguments)
    key = left.pop(IDEMPOTENCY_ARGUMENT, None) if tool.method != "GET" else None
    named = {name: _text(left.get(name)) for name in tool.path_arguments}
    path = _path(tool, left)
    query: list[tuple[str, str]] = []
    for name in tool.query_arguments:
        value = left.pop(name, None)
        if value is not None:
            query.extend((name, _text(item)) for item in (value if isinstance(value, list) else [value]))
    body: Any = None
    if tool.body_arguments is not None:
        body = {name: left.pop(name) for name in tool.body_arguments if name in left}
    elif tool.has_body and "body" in left:
        body = left.pop("body")
    if left:
        raise ArgumentsRefused(f"Unknown argument: {', '.join(sorted(left))}.")
    headers: list[tuple[bytes, bytes]] = []
    if tool.has_body:
        headers.append((b"content-type", b"application/json"))
    if key is not None:
        if not isinstance(key, str) or not key.isascii() or not key.isprintable():
            raise ArgumentsRefused(f"`{IDEMPOTENCY_ARGUMENT}` is a short string of visible ASCII characters.")
        headers.append((b"idempotency-key", key.encode()))
    return Prepared(path, named, urlencode(query), body, headers)


async def call_operation(v1_app: ASGIApp, outer: Scope, tool: Tool, prepared: Prepared, call: AssistantCall) -> Answer:
    """Run one operation through the v1 application, as the access's account.

    Args:
        v1_app: The v1 sub-application: its perimeter, validation, admission and idempotency apply.
        outer: The MCP request's scope, for the host, the client and the scheme.
        tool: The tool.
        prepared: The request.
        call: The mark the perimeter takes the actor from.

    Returns:
        The operation's answer.
    """
    body = b"" if prepared.body is None else json.dumps(prepared.body).encode()
    query, headers = prepared.query, prepared.headers
    full = V1_PREFIX + prepared.path
    kept = [(name, value) for name, value in outer.get("headers", []) if name in (b"host", b"user-agent")]
    scope: Scope = {
        "type": "http",
        "asgi": outer.get("asgi", {"version": "3.0"}),
        "http_version": "1.1",
        "method": tool.method,
        "scheme": outer.get("scheme", "http"),
        "path": full,
        "raw_path": quote(full).encode(),
        "root_path": V1_PREFIX,
        "query_string": query.encode(),
        "headers": [*kept, *headers, (b"content-length", str(len(body)).encode())],
        "client": outer.get("client"),
        "server": outer.get("server"),
        "state": {ASSISTANT_CALL_KEY: call},
    }
    sent = False

    async def receive() -> Message:
        """Give the body once, then say the caller left.

        Returns:
            The message.
        """
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    status = 500
    content_type = ""
    received = bytearray()

    async def send(message: Message) -> None:
        """Keep the answer.

        Args:
            message: The ASGI message.
        """
        nonlocal status, content_type
        if message["type"] == "http.response.start":
            status = message["status"]
            for name, value in message.get("headers", []):
                if name.lower() == b"content-type":
                    content_type = value.decode("latin-1").lower()
        elif message["type"] == "http.response.body":
            received.extend(message.get("body", b""))

    await v1_app(scope, receive, send)
    return Answer(status=status, content_type=content_type, body=bytes(received))
