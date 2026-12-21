"""``HttpTransport``'s error path: an error body that is JSON but not an object is still an ``ApiError``.

digitalcore answers a wrong key with a bare JSON string (``docs/reference/_samples/digitalcore/error-auth.json``);
the answers are served by ``responses``, so nothing leaves the machine.
"""

from __future__ import annotations

from typing import Any

import pytest
import responses

from personalscraper.api._contracts import ApiError
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import RetryPolicy, TransportPolicy
from personalscraper.core.event_bus import EventBus

BASE = "https://tracker.example"
WORDS = "Authentication Required: No valid API Key."


def _transport() -> HttpTransport:
    policy = TransportPolicy(
        provider_name="t",
        base_url=BASE,
        auth=ApiKeyAuth("planted-key", param="X-API-KEY", location="header"),
        retry=RetryPolicy(max_attempts=1),
    )
    transport = HttpTransport(policy, event_bus=EventBus())
    transport._session.trust_env = False
    return transport


@pytest.mark.parametrize(
    ("body", "message"),
    [(WORDS, WORDS), (["a", "b"], "Unauthorized"), (None, "Unauthorized"), (7, "Unauthorized")],
    ids=["string", "list", "null", "number"],
)
def test_an_error_body_that_is_not_an_object_is_an_api_error(body: Any, message: str) -> None:
    """The status and the string's words survive; no ``AttributeError`` hides them."""
    with responses.RequestsMock() as mock:
        mock.get(f"{BASE}/api", status=401, json=body)

        with pytest.raises(ApiError) as raised:
            _transport().get_json_with_header_key("/api", header="X-API-KEY")

    assert raised.value.http_status == 401
    assert message in str(raised.value)
