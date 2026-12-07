"""``HttpTransport.get_json_with_header_key``: the policy's key in a header, the body read as JSON.

A tracker's account endpoint authenticates differently from its search (a header where the search
sends a query parameter) and answers JSON even where the search is XML. The call still goes through
the transport's own circuit, rate limit and error classification.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.transport._auth import ApiKeyAuth, NoAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import AuthMethod, RetryPolicy, TransportPolicy
from personalscraper.core.event_bus import EventBus


def _transport(auth: AuthMethod, response: MagicMock) -> HttpTransport:
    """Build an XML-policy transport whose session answers *response*."""
    transport = HttpTransport(
        TransportPolicy(
            provider_name="t",
            base_url="https://t.example",
            auth=auth,
            retry=RetryPolicy(max_attempts=1),
            response_format="xml",
        ),
        event_bus=EventBus(),
    )
    transport._session.request = MagicMock(return_value=response)  # type: ignore[method-assign]
    return transport


def test_the_key_travels_in_the_header_and_the_body_is_json() -> None:
    """No query parameter carries the key, the header does, and XML policy or not the body is JSON."""
    response = MagicMock(ok=True, status_code=200)
    response.json.return_value = {"a": 1}
    transport = _transport(ApiKeyAuth("k", param="apikey", location="query"), response)

    assert transport.get_json_with_header_key("/api/me", header="Authorization", prefix="Bearer ") == {"a": 1}
    request = transport._session.request
    assert request.call_args.args == ("GET", "https://t.example/api/me")  # type: ignore[attr-defined]
    assert request.call_args.kwargs["headers"] == {"Authorization": "Bearer k"}  # type: ignore[attr-defined]
    assert not request.call_args.kwargs["params"]  # type: ignore[attr-defined]
    assert "Authorization" not in transport._session.headers
    # A redirect would carry the header to wherever it points.
    assert request.call_args.kwargs["allow_redirects"] is False  # type: ignore[attr-defined]


def test_a_refusal_keeps_its_status() -> None:
    """A non-2xx raises the transport's ``ApiError`` with the status, as ``get`` does."""
    response = MagicMock(ok=False, status_code=401, reason="Unauthorized")
    response.json.return_value = {}
    transport = _transport(ApiKeyAuth("k", location="query"), response)

    with pytest.raises(ApiError) as exc_info:
        transport.get_json_with_header_key("/api/me", header="X-Api-Key")

    assert exc_info.value.http_status == 401


def test_a_policy_without_an_api_key_is_refused_before_any_request() -> None:
    """There is no key to move into a header: the call is a programming error."""
    transport = _transport(NoAuth(), MagicMock())

    with pytest.raises(TypeError):
        transport.get_json_with_header_key("/api/me", header="X-Api-Key")

    transport._session.request.assert_not_called()  # type: ignore[attr-defined]
