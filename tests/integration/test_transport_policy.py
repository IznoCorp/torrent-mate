"""Reference integration test for HttpTransport consuming TransportPolicy."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from typing import Any

import pytest
import responses
import tenacity

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.transport._auth import ApiKeyAuth, NoAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import CircuitPolicy, RetryPolicy, TransportPolicy
from personalscraper.core.event_bus import EventBus

BASE = "http://test-api.example.com"


def _make_policy(**overrides: Any) -> TransportPolicy:
    kwargs: dict[str, Any] = {
        "provider_name": "TestAPI",
        "base_url": BASE,
        "auth": ApiKeyAuth("test-key", location="query"),
        "retry": RetryPolicy(max_attempts=3, initial_wait=0.001, max_wait=0.01),
        # Far longer than the test: a short cooldown elapses on a slow runner and lets the next call through.
        "circuit": CircuitPolicy(failure_threshold=2, cooldown_seconds=300.0, count_retries=False),
    }
    kwargs.update(overrides)
    return TransportPolicy(**kwargs)


class TestQueryAuthParam:
    """Auth query param is sent on every request."""

    @responses.activate
    def test_query_auth_sent(self) -> None:
        """ApiKeyAuth(location='query') adds api_key to query params."""
        responses.add(responses.GET, re.compile(rf"{BASE}/test"), json={"ok": True})

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        transport.get("/test")
        transport.close()

        req = responses.calls[0].request
        assert req.url is not None
        assert "api_key=test-key" in req.url


class TestRetryBehavior:
    """Retry on 503, success on 3rd call."""

    @responses.activate
    def test_retries_on_503(self) -> None:
        """Retries 503 twice, succeeds on third attempt."""
        url = f"{BASE}/flaky"
        responses.add(responses.GET, url, json={"error": "boom"}, status=503)
        responses.add(responses.GET, url, json={"error": "boom"}, status=503)
        responses.add(responses.GET, url, json={"ok": True}, status=200)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        result = transport.get("/flaky")
        transport.close()

        assert isinstance(result, dict)
        assert result["ok"] is True
        assert len(responses.calls) == 3


class TestRetryAfterHonoured:
    """A 429 that names its delay is waited out, not retried at the backoff pace."""

    @responses.activate
    def test_waits_the_delay_named_in_the_body(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """C411 answers 429 « Retry in 29 seconds » in an XML body, no header.

        Before the fix the retry slept the 0.001-0.01 s backoff and was refused again until
        the attempts ran out; it must sleep the 29 s the tracker named (plus the margin),
        then succeed, and never wait longer than ``max_retry_after`` for one attempt.
        """
        url = f"{BASE}/api"
        rate_limited = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<error code="500" description="Rate limit exceeded. Retry in 29 seconds." />'
        )
        responses.add(responses.GET, url, body=rate_limited, status=429)
        responses.add(responses.GET, url, json={"ok": True}, status=200)
        slept: list[float] = []
        # tests/conftest.py makes every Retrying sleep a no-op; record its sleeps instead.
        original_init = tenacity.Retrying.__init__

        def _recording_init(self: tenacity.Retrying, *args: Any, **kwargs: Any) -> None:
            original_init(self, *args, **kwargs)
            self.sleep = slept.append

        monkeypatch.setattr(tenacity.Retrying, "__init__", _recording_init)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        result = transport.get("/api")
        transport.close()

        assert result == {"ok": True}
        assert slept == [30.0]
        assert len(responses.calls) == 2

    @pytest.fixture
    def slept(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        """Record the sleeps of every Retrying (tests/conftest.py makes them no-ops)."""
        recorded: list[float] = []
        original_init = tenacity.Retrying.__init__

        def _recording_init(self: tenacity.Retrying, *args: Any, **kwargs: Any) -> None:
            original_init(self, *args, **kwargs)
            self.sleep = recorded.append

        monkeypatch.setattr(tenacity.Retrying, "__init__", _recording_init)
        return recorded

    @responses.activate
    def test_delay_above_the_ceiling_fails_fast(self, slept: list[float]) -> None:
        """« Retry in 120 seconds » exceeds ``max_retry_after`` (60 s): one request, no sleep."""
        url = f"{BASE}/api"
        body = '<error code="500" description="Rate limit exceeded. Retry in 120 seconds." />'
        responses.add(responses.GET, url, body=body, status=429)
        responses.add(responses.GET, url, json={"ok": True}, status=200)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        with pytest.raises(ApiError) as excinfo:
            transport.get("/api")
        transport.close()

        assert excinfo.value.http_status == 429
        assert excinfo.value.retry_after == 120.0
        assert len(responses.calls) == 1
        assert slept == []

    @responses.activate
    def test_delay_at_the_ceiling_is_waited_out(self, slept: list[float]) -> None:
        """« Retry in 60 seconds » is exactly the ceiling: waited (60 s + 1 s margin), then succeeds."""
        url = f"{BASE}/api"
        body = '<error code="500" description="Rate limit exceeded. Retry in 60 seconds." />'
        responses.add(responses.GET, url, body=body, status=429)
        responses.add(responses.GET, url, json={"ok": True}, status=200)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        result = transport.get("/api")
        transport.close()

        assert result == {"ok": True}
        assert slept == [61.0]

    @responses.activate
    def test_retry_after_header_is_honoured(self, slept: list[float]) -> None:
        """A ``Retry-After: 5`` header on a JSON 429 body sleeps 5 s + 1 s margin."""
        url = f"{BASE}/api"
        responses.add(responses.GET, url, json={"message": "slow down"}, status=429, headers={"Retry-After": "5"})
        responses.add(responses.GET, url, json={"ok": True}, status=200)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        result = transport.get("/api")
        transport.close()

        assert result == {"ok": True}
        assert slept == [6.0]

    @responses.activate
    def test_retry_after_http_date_is_honoured(self, slept: list[float]) -> None:
        """A ``Retry-After`` HTTP-date a few seconds ahead is converted to a delay and waited."""
        url = f"{BASE}/api"
        when = datetime.now(tz=timezone.utc) + timedelta(seconds=30)
        responses.add(
            responses.GET,
            url,
            json={"message": "slow down"},
            status=429,
            headers={"Retry-After": format_datetime(when, usegmt=True)},
        )
        responses.add(responses.GET, url, json={"ok": True}, status=200)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        result = transport.get("/api")
        transport.close()

        assert result == {"ok": True}
        assert len(slept) == 1
        assert 29.0 <= slept[0] <= 31.0  # 30 s ahead, the date's second precision, + 1 s margin

    @responses.activate
    def test_server_error_naming_a_delay_follows_the_same_rule(self, slept: list[float]) -> None:
        """A 503 with ``Retry-After: 120`` fails fast, and one with ``Retry-After: 2`` waits 3 s."""
        url = f"{BASE}/api"
        responses.add(responses.GET, url, json={"error": "busy"}, status=503, headers={"Retry-After": "120"})

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        with pytest.raises(ApiError) as excinfo:
            transport.get("/api")
        assert excinfo.value.http_status == 503
        assert len(responses.calls) == 1
        assert slept == []

        responses.add(responses.GET, url, json={"error": "busy"}, status=503, headers={"Retry-After": "2"})
        responses.add(responses.GET, url, json={"ok": True}, status=200)
        result = transport.get("/api")
        transport.close()

        assert result == {"ok": True}
        assert slept == [3.0]

    @responses.activate
    def test_unparsable_delay_falls_back_to_the_backoff(self, slept: list[float]) -> None:
        """« Retry in soon » names no number: the exponential backoff applies, nothing crashes."""
        url = f"{BASE}/api"
        responses.add(responses.GET, url, body="Rate limited. Retry in soon.", status=429)
        responses.add(responses.GET, url, json={"ok": True}, status=200)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())
        result = transport.get("/api")
        transport.close()

        assert result == {"ok": True}
        assert len(slept) == 1
        assert slept[0] <= 0.01  # the policy's max_wait, not a named delay


class TestCircuitBreaker:
    """Circuit opens after 2 final failures (not 2 attempts inside one call)."""

    @responses.activate
    def test_circuit_opens_after_two_failures(self) -> None:
        """Circuit opens after 2 final failures (count_retries=False)."""
        url = f"{BASE}/down"

        # Call 1: fails after 3 attempts (max_attempts=3), 1 final failure
        for _ in range(3):
            responses.add(responses.GET, url, json={"error": "down"}, status=500)
        # Call 2: fails after 3 attempts, 2nd final failure -> circuit opens
        for _ in range(3):
            responses.add(responses.GET, url, json={"error": "down"}, status=500)

        transport = HttpTransport(_make_policy(), event_bus=EventBus())

        # Call 1 — fails, circuit records 1 final failure
        with pytest.raises(ApiError):
            transport.get("/down")
        # Call 2 — fails, circuit records 2nd final failure -> opens
        with pytest.raises(ApiError):
            transport.get("/down")
        # Call 3 — circuit is open
        with pytest.raises(CircuitOpenError, match="Circuit breaker OPEN"):
            transport.get("/down")

        transport.close()

    def test_circuit_breaker_ignores_internal_typeerror(self) -> None:
        """TypeError (internal bug) propagates WITHOUT tripping the circuit breaker."""
        transport = HttpTransport(_make_policy(), event_bus=EventBus())

        def _raise_typeerror(*_args: Any, **_kwargs: Any) -> Any:
            raise TypeError("internal bug")

        transport._do_request_raw = _raise_typeerror  # type: ignore[method-assign]
        failure_before = transport._circuit._failure_count

        with pytest.raises(TypeError, match="internal bug"):
            transport.get("/bug")

        assert transport._circuit._failure_count == failure_before
        transport.close()


class TestResponseFormats:
    """response_format controls body parsing."""

    @responses.activate
    def test_text_format(self) -> None:
        """'text' response_format returns resp.text unchanged."""
        url = f"{BASE}/text"
        responses.add(responses.GET, url, body="plain text response", status=200)

        transport = HttpTransport(_make_policy(response_format="text", auth=NoAuth()), event_bus=EventBus())
        result = transport.get("/text")
        transport.close()

        assert result == "plain text response"

    @responses.activate
    def test_xml_format(self) -> None:
        """'xml' response_format parses XML into a dict."""
        url = f"{BASE}/xml"
        responses.add(
            responses.GET,
            url,
            body="<root><item>value</item></root>",
            status=200,
            content_type="application/xml",
        )

        transport = HttpTransport(_make_policy(response_format="xml", auth=NoAuth()), event_bus=EventBus())
        result = transport.get("/xml")
        transport.close()

        assert result == {"root": {"item": "value"}}


class TestPolicyImmutability:
    """``TransportPolicy`` is frozen — accidental mutation must raise."""

    def test_policy_is_frozen(self) -> None:
        """Reassigning a ``TransportPolicy`` field must raise ``FrozenInstanceError``."""
        from dataclasses import FrozenInstanceError

        policy = _make_policy()
        with pytest.raises(FrozenInstanceError):
            policy.timeout_seconds = 99.0  # type: ignore[misc]
