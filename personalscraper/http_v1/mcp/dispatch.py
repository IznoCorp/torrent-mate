"""One tool call as the operation's own request, made to the v1 application inside the process."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from starlette.types import ASGIApp, Message, Scope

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


def _request(tool: Tool, arguments: Mapping[str, Any]) -> tuple[str, str, bytes, list[tuple[bytes, bytes]]]:
    """The request a call makes.

    Args:
        tool: The tool.
        arguments: The call's arguments, ``confirm`` taken out.

    Returns:
        The path, the query string, the body and the request's own headers.

    Raises:
        ArgumentsRefused: An argument the tool does not take, a path argument missing or holding a
            separator, or a value the wire cannot carry.
    """
    left = dict(arguments)
    key = left.pop(IDEMPOTENCY_ARGUMENT, None) if tool.method != "GET" else None
    path = _path(tool, left)
    query: list[tuple[str, str]] = []
    for name in tool.query_arguments:
        value = left.pop(name, None)
        if value is not None:
            query.extend((name, _text(item)) for item in (value if isinstance(value, list) else [value]))
    body = b""
    if tool.body_arguments is not None:
        body = json.dumps({name: left.pop(name) for name in tool.body_arguments if name in left}).encode()
    elif tool.has_body and "body" in left:
        body = json.dumps(left.pop("body")).encode()
    if left:
        raise ArgumentsRefused(f"Unknown argument: {', '.join(sorted(left))}.")
    headers: list[tuple[bytes, bytes]] = []
    if tool.has_body:
        headers.append((b"content-type", b"application/json"))
    if key is not None:
        if not isinstance(key, str) or not key.isascii() or not key.isprintable():
            raise ArgumentsRefused(f"`{IDEMPOTENCY_ARGUMENT}` is a short string of visible ASCII characters.")
        headers.append((b"idempotency-key", key.encode()))
    return path, urlencode(query), body, headers


async def call_operation(
    v1_app: ASGIApp, outer: Scope, tool: Tool, arguments: Mapping[str, Any], call: AssistantCall
) -> Answer:
    """Run one operation through the v1 application, as the access's account.

    Args:
        v1_app: The v1 sub-application: its perimeter, validation, admission and idempotency apply.
        outer: The MCP request's scope, for the host, the client and the scheme.
        tool: The tool.
        arguments: The call's arguments, ``confirm`` taken out.
        call: The mark the perimeter takes the actor from.

    Returns:
        The operation's answer.

    Raises:
        ArgumentsRefused: The arguments make no request of the operation.
    """
    path, query, body, headers = _request(tool, arguments)
    full = V1_PREFIX + path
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
