"""A credential header leaves only towards the host of the configured address.

``responses`` stands in for the adapter's wire and names are resolved by a double: no test here
reaches the network.
"""

from __future__ import annotations

import re
import socket
from typing import Any

import pytest
import responses

from personalscraper.api.transport import _outbound
from personalscraper.api.transport._auth import ApiKeyAuth, BearerAuth, LoginAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import (
    AuthMethod,
    CircuitPolicy,
    RateLimitPolicy,
    RetryPolicy,
    TransportPolicy,
)
from personalscraper.core.event_bus import EventBus

_HOME = "https://home.example"
_OTHER = "https://other.example"

#: Each authentication that travels in a header, with the header's name.
_AUTHS: list[tuple[AuthMethod, str]] = [
    (ApiKeyAuth("k-123", param="X-API-KEY"), "X-API-KEY"),
    (BearerAuth("t-123"), "Authorization"),
    (LoginAuth("user", "pass"), "Authorization"),
]


@pytest.fixture(autouse=True)
def _names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve every name to one public address.

    Args:
        monkeypatch: pytest's.
    """

    def resolve(_host: str, port: int, *_args: Any, **_kwargs: Any) -> list[tuple[Any, ...]]:
        """Answer as ``socket.getaddrinfo`` does.

        Args:
            _host: The name.
            port: The port.
            *_args: Ignored.
            **_kwargs: Ignored.

        Returns:
            One public address.
        """
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(_outbound, "_resolve", resolve)


def _transport(auth: AuthMethod, base_url: str = _HOME) -> HttpTransport:
    """A transport on a configured address.

    Args:
        auth: How it authenticates.
        base_url: The address the settings hold.

    Returns:
        The transport, which tries once.
    """
    policy = TransportPolicy(
        provider_name="tracker",
        base_url=base_url,
        auth=auth,
        retry=RetryPolicy(max_attempts=1, initial_wait=0.0, max_wait=0.0),
        circuit=CircuitPolicy(failure_threshold=5, cooldown_seconds=60),
        rate_limit=RateLimitPolicy(requests_per_second=0),
    )
    return HttpTransport(policy, event_bus=EventBus())


def _carried(header: str) -> list[bool]:
    """Whether each request made so far carried a header.

    Args:
        header: The header's name.

    Returns:
        One flag a request, in order.
    """
    return [header in call.request.headers for call in responses.calls]


@pytest.mark.parametrize(("auth", "header"), _AUTHS)
@pytest.mark.parametrize("url", ["/dl/1", f"{_HOME}/dl/1", "https://HOME.example:443/dl/1"])
@responses.activate
def test_the_configured_host_receives_the_credential(auth: AuthMethod, header: str, url: str) -> None:
    """A relative address and one naming the configured host carry the header."""
    responses.add(responses.GET, re.compile(r".*/dl/1"), body=b"torrent")

    assert _transport(auth).get_bytes(url) == b"torrent"

    assert _carried(header) == [True]


@pytest.mark.parametrize(("auth", "header"), _AUTHS)
@pytest.mark.parametrize("url", [f"{_OTHER}/dl/1", "http://home.example/dl/1", "https://home.example:8443/dl/1"])
@responses.activate
def test_another_origin_is_asked_without_the_credential(auth: AuthMethod, header: str, url: str) -> None:
    """Another host, port or a weaker scheme: the download goes on, the header stays home."""
    responses.add(responses.GET, url, body=b"torrent")

    assert _transport(auth).get_bytes(url) == b"torrent"

    assert _carried(header) == [False]


@pytest.mark.parametrize(("auth", "header"), _AUTHS)
@pytest.mark.parametrize("target", [f"{_OTHER}/file", "http://home.example/file"])
@responses.activate
def test_a_redirect_away_is_followed_without_the_credential(auth: AuthMethod, header: str, target: str) -> None:
    """Each hop of a redirect is judged as the first request is."""
    responses.add(responses.GET, f"{_HOME}/dl/1", status=302, headers={"Location": target})
    responses.add(responses.GET, target, body=b"torrent")

    assert _transport(auth).get_bytes("/dl/1") == b"torrent"

    assert _carried(header) == [True, False]


@responses.activate
def test_a_redirect_back_home_carries_the_credential_again() -> None:
    """The header is withheld from the other host only."""
    responses.add(responses.GET, f"{_HOME}/dl/1", status=302, headers={"Location": f"{_OTHER}/hop"})
    responses.add(responses.GET, f"{_OTHER}/hop", status=302, headers={"Location": f"{_HOME}/file"})
    responses.add(responses.GET, f"{_HOME}/file", body=b"torrent")

    assert _transport(ApiKeyAuth("k-123", param="X-API-KEY")).get_bytes("/dl/1") == b"torrent"

    assert _carried("X-API-KEY") == [True, False, True]


@responses.activate
def test_an_upgrade_to_https_on_the_same_host_keeps_the_credential() -> None:
    """A configured ``http`` address answered on ``https`` is the same host, better protected."""
    responses.add(responses.GET, f"{_HOME}/dl/1", body=b"torrent")

    _transport(ApiKeyAuth("k-123", param="X-API-KEY"), "http://home.example").get_bytes(f"{_HOME}/dl/1")

    assert _carried("X-API-KEY") == [True]


@pytest.mark.parametrize("url", [f"{_HOME}/dl/1", f"{_OTHER}/dl/1"])
@responses.activate
def test_a_request_header_key_leaves_only_towards_home(url: str) -> None:
    """The key of one request's own header follows the same rule."""
    responses.add(responses.GET, url, body=b"torrent")

    _transport(ApiKeyAuth("k-123", location="query")).get_bytes(url, header="X-API-KEY")

    assert _carried("X-API-KEY") == [url.startswith(_HOME)]
