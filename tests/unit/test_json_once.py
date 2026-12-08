"""``HttpTransport.json_once``: one JSON write, never retried, with ``post_form_once``'s promises.

A draft is saved and deleted through it. The answers are served by ``responses`` and a refused
connection by a closed loopback port, so nothing leaves the machine.
"""

from __future__ import annotations

import json
import logging
import socket
import traceback
from typing import Any

import pytest
import requests
import responses
import structlog

from personalscraper.api.transport._auth import ApiKeyAuth, NoAuth
from personalscraper.api.transport._http import FormAnswer, HttpTransport, NotSent, Unanswered
from personalscraper.api.transport._policy import AuthMethod, CircuitPolicy, RetryPolicy, TransportPolicy
from personalscraper.core.event_bus import EventBus

BASE = "https://tracker.example"
PATH = "/api/drafts"
KEY = "SENTINEL-upload-key-4f1c9a"


def _transport(base_url: str = BASE, auth: AuthMethod | None = None) -> HttpTransport:
    """Build a transport with a tracker's own policy shape: key in the query, three attempts."""
    policy = TransportPolicy(
        provider_name="t",
        base_url=base_url,
        auth=auth or ApiKeyAuth(KEY, param="apikey", location="query"),
        retry=RetryPolicy(max_attempts=3, initial_wait=0.001, max_wait=0.01),
        circuit=CircuitPolicy(failure_threshold=1, cooldown_seconds=300.0),
    )
    transport = HttpTransport(policy, event_bus=EventBus())
    transport._session.trust_env = False
    return transport


def _send(transport: HttpTransport, method: str = "POST", body: Any = None, path: str = PATH) -> FormAnswer:
    """Send with the key as a Bearer header."""
    return transport.json_once(method, path, body, header="Authorization", prefix="Bearer ")


@pytest.mark.parametrize("method", ["POST", "DELETE"])
@pytest.mark.parametrize("status", [200, 204, 302, 400, 401, 403, 429, 500, 502])
def test_every_status_is_handed_back_after_one_request(method: str, status: int) -> None:
    """No retry, no redirect: the caller reads the status and the body."""
    body = "" if status == 204 else "words"
    with responses.RequestsMock() as mock:
        mock.add(method, f"{BASE}{PATH}", status=status, body=body, headers={"Location": f"{BASE}/else"})

        assert _send(_transport(), method) == FormAnswer(status=status, body=body)
        assert len(mock.calls) == 1


def test_the_body_is_json_and_the_key_is_in_the_header_only() -> None:
    """No query parameter carries anything; ten seconds to connect, two minutes to answer."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=201)
        _send(_transport(), body={"title": "Some.Release", "files": [1]})
        sent = mock.calls[0].request
        timeout = sent.req_kwargs["timeout"]  # type: ignore[attr-defined]

    assert sent.url == f"{BASE}{PATH}"
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert sent.headers["Content-Type"] == "application/json"
    assert json.loads(sent.body or b"") == {"title": "Some.Release", "files": [1]}
    assert timeout == (10.0, 120.0)


def test_a_write_without_a_body_sends_none() -> None:
    """A deletion names its id in the path."""
    with responses.RequestsMock() as mock:
        mock.add(responses.DELETE, f"{BASE}{PATH}/d1", status=200)
        _send(_transport(), "DELETE", path=f"{PATH}/d1")

        assert mock.calls[0].request.body is None


def test_the_searches_circuit_neither_holds_it_back_nor_opens_on_it() -> None:
    """It shares nothing with the searches."""
    transport = _transport()
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=401)
        mock.add(responses.POST, f"{BASE}{PATH}", body=requests.ReadTimeout())
        mock.add(responses.GET, f"{BASE}/search", json={"ok": True})
        _send(transport)
        with pytest.raises(Unanswered):
            _send(transport)

        assert transport.get("/search") == {"ok": True}
    transport._circuit.record_failure(requests.ConnectionError("down"))
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=201)

        assert _send(transport).status == 201


def test_a_policy_without_an_api_key_is_refused_before_any_request() -> None:
    """There is no key to put in the header."""
    with responses.RequestsMock() as mock:
        with pytest.raises(TypeError):
            _send(_transport(auth=NoAuth()))

        assert len(mock.calls) == 0


def test_a_refused_connection_is_not_sent() -> None:
    """Nothing listens: nothing left."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    with pytest.raises(NotSent):
        _send(_transport(f"http://127.0.0.1:{port}"))


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 201, "body": f"echo {KEY}"},
        {"body": requests.ConnectionError(f"failed with header Bearer {KEY}")},
        {"body": requests.ReadTimeout(f"Bearer {KEY}")},
    ],
)
def test_the_key_is_in_no_url_log_line_or_exception_text(
    answer: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """A sentinel planted as the key is found in the request's header and nowhere else."""
    caplog.set_level(logging.DEBUG)
    with structlog.testing.capture_logs() as events, responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", **answer)
        try:
            _send(_transport(), body={"title": "x"})
        except (NotSent, Unanswered) as exc:
            assert exc.__cause__ is None and exc.__context__ is None
            assert KEY not in "".join(traceback.format_exception(exc))
        sent = mock.calls[0].request

    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    logged = f"{events}{caplog.text}"
    assert "api_json_once" in logged
    assert BASE not in logged
    assert KEY not in logged
