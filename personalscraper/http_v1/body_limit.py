"""The ceiling on a request's body.

FastAPI reads a body whole before any dependency runs, the perimeter's included: without a ceiling
anyone could have the process hold what they send. The body is counted as it comes, declared length
or not, and refused before a byte of it is read as JSON.
"""

from __future__ import annotations

from typing import Final

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from personalscraper.app.errors import RefusalCode
from personalscraper.http_v1.problem import problem_response

#: The heaviest body v1 takes: its largest is a whole show's files, well under a megabyte.
MAX_BODY_BYTES: Final = 4 * 1024 * 1024


class BodyLimit:
    """Pure ASGI: a request whose body passes the ceiling is answered 413 ``request.invalid``."""

    def __init__(self, app: ASGIApp, *, max_bytes: int = MAX_BODY_BYTES) -> None:
        """Wrap an application.

        Args:
            app: The inner ASGI application.
            max_bytes: The heaviest body passed on.
        """
        self.app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Read the body under the ceiling, then hand it to the inner application.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length", "")
        body = bytearray()
        too_heavy = declared.isdigit() and int(declared) > self._max_bytes
        more = not too_heavy
        while more:
            message = await receive()
            if message["type"] != "http.request":
                # The client left before it had sent everything: there is nobody to answer.
                return
            body.extend(message.get("body", b""))
            too_heavy = len(body) > self._max_bytes
            more = message.get("more_body", False) and not too_heavy
        if too_heavy:
            answer = problem_response(413, RefusalCode.REQUEST_INVALID, "The request's body is too large.")
            await answer(scope, receive, send)
            return
        replayed = False

        async def _replay() -> Message:
            """Give the body read above once, then what the channel says next.

            Returns:
                The message.
            """
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, _replay, send)
