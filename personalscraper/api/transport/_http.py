"""HttpTransport — provider-agnostic HTTP client.

Implements DESIGN S3.7: consumes a TransportPolicy, enforces retry/circuit/
rate-limit/auth uniformly, and returns parsed responses based on response_format.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, TypeVar, cast, overload

import requests
from tenacity import RetryCallState, retry, retry_if_exception, stop_after_attempt, wait_exponential_jitter
from tenacity.wait import wait_base
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata.registry._events import ProviderCallCompleted
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._outbound import guard_session, same_home
from personalscraper.api.transport._policy import TransportPolicy
from personalscraper.api.transport._rate import RateLimiter
from personalscraper.core.circuit import CircuitBreaker
from personalscraper.core.http_helpers import _parse_retry_after
from personalscraper.core.visible_text import visible_json
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.core.event_bus import EventBus

# Default cap for ``get_bytes`` streamed downloads (10 MiB). Torrent metainfo
# files are kilobytes; the cap is a defensive guard against a misbehaving
# tracker streaming an unbounded HTML error page in place of a ``.torrent``.
_DEFAULT_MAX_BYTES = 10_485_760

# « Retry in 29 seconds » — how C411 words its 429 in the body of an XML ``<error/>``,
# with no ``Retry-After`` header.
_RETRY_IN_BODY = re.compile(r"retry in (\d+(?:\.\d+)?) ?s", re.IGNORECASE)

# Slack added to a delay the provider named: its countdown is rounded down, so the
# very second it names is still refused.
_RETRY_AFTER_MARGIN = 1.0

# Return type of the ``response_mapper`` threaded through ``_request_outer`` —
# ``dict | str`` for the search path, ``bytes`` for the download path.
_T = TypeVar("_T")


def _retry_after_of(resp: requests.Response) -> float | None:
    """Read the delay a provider asks for before a retry, from a failed response.

    Looks at the ``Retry-After`` header first, then at a « Retry in N seconds »
    sentence in the body (C411 sends only the latter).

    Args:
        resp: The non-2xx response.

    Returns:
        The delay in seconds, or ``None`` when the provider named none.
    """
    header = resp.headers.get("Retry-After")
    if isinstance(header, str):
        parsed = _parse_retry_after(header)
        if parsed is not None:
            return parsed
    body = resp.text
    if isinstance(body, str) and (found := _RETRY_IN_BODY.search(body)):
        return float(found.group(1))
    return None


class _wait_honouring_retry_after(wait_base):  # noqa: N801 — tenacity's own naming style
    """Tenacity wait that sleeps the delay the provider asked for, else backs off.

    Args:
        fallback: Strategy used when the failure names no delay.
        max_retry_after: Ceiling on the delay honoured; a longer one never reaches
            this wait, ``HttpTransport._is_retryable`` refuses it first.
    """

    def __init__(self, fallback: wait_base, max_retry_after: float) -> None:
        """Store the fallback strategy and the ceiling."""
        self._fallback = fallback
        self._max_retry_after = max_retry_after

    def __call__(self, retry_state: RetryCallState) -> float:
        """Return the seconds to sleep before the next attempt."""
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        if isinstance(exc, ApiError) and exc.retry_after is not None:
            return min(exc.retry_after, self._max_retry_after) + _RETRY_AFTER_MARGIN
        return float(self._fallback(retry_state))


@dataclass(frozen=True)
class FormAnswer:
    """What came back from :meth:`HttpTransport.post_form_once`, unjudged.

    Attributes:
        status: The HTTP status, a refusal or a redirect included.
        body: The body as text. It is the server's, so it may echo what was sent: left out of the
            ``repr``.
    """

    status: int
    body: str = field(repr=False)


class NotSent(Exception):
    """A one-shot request never left: the connection was never made."""


class Unanswered(Exception):
    """A one-shot request may have left, and no answer came back. The server may have taken it."""


def _never_connected(exc: Exception) -> bool:
    """Tell whether a failed request proves that nothing left.

    Only a connect timeout and a refused or unresolved connection do. ``urllib3`` reports the three
    as a :class:`ConnectTimeoutError` (its ``NewConnectionError`` is one), which ``requests`` hands
    over either as ``ConnectTimeout`` or as the ``reason`` of a wrapped :class:`MaxRetryError`.

    Args:
        exc: What the request raised.

    Returns:
        True when the connection was never made.
    """
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if not isinstance(exc, requests.exceptions.ConnectionError) or not exc.args:
        return False
    cause = exc.args[0]
    return isinstance(cause, MaxRetryError) and isinstance(cause.reason, ConnectTimeoutError)


def _body_text(response: requests.Response) -> str:
    """Read a streamed answer's whole body, as text, whatever its encodings claim.

    The status is already held, so a body that cannot be decoded costs only the details: it is
    empty when its ``Content-Encoding`` is not what it says, and read as UTF-8 with replacement
    characters when its charset is unusable. A body the network cut short is another matter: that
    error is left to the caller.

    Args:
        response: An answer whose body has not been read.

    Returns:
        The body as text, possibly empty.
    """
    try:
        content = response.content
    except requests.exceptions.ContentDecodingError:
        return ""
    try:
        return response.text
    except Exception:  # a codec the server names can raise what it likes; the bytes are all here
        return content.decode("utf-8", errors="replace")


class HttpTransport:
    """Provider-agnostic HTTP transport consuming a TransportPolicy.

    Enforces retry, circuit breaker, rate limiting, and auth uniformly
    for all API providers. Each provider declares its behavior via a
    TransportPolicy dataclass; HttpTransport is fully decoupled from
    any specific provider.

    Implements the context manager protocol so bootstrap flows (e.g.
    TVDB login) can deterministically close sessions.

    Attributes:
        _policy: The TransportPolicy declaring provider behavior.
    """

    def __init__(self, policy: TransportPolicy, *, event_bus: EventBus) -> None:
        """Initialize the HTTP transport from ``policy`` and thread ``event_bus``.

        Args:
            policy: The :class:`TransportPolicy` declaring provider behavior
                (auth, retry, circuit, rate limit).
            event_bus: Required :class:`EventBus` forwarded to the internal
                :class:`CircuitBreaker` so transitions emit
                :class:`CircuitBreakerOpened` / ``Closed`` / ``HalfOpened``.
                Tests that don't care about emit can pass a fresh
                ``EventBus()`` with no subscribers.
        """
        self._policy = policy
        self._log = get_logger(f"api.{policy.provider_name.lower()}")

        # Event bus threading — the transport emits ProviderCallCompleted on
        # the same bus the circuit uses so the web relay receives it.
        self._event_bus = event_bus
        self._last_latency_emit: float = 0.0
        self._latency_emit_error_logged: bool = False

        self._session = requests.Session()
        self._session.headers["Accept"] = "application/json"
        for k, v in policy.extra_headers.items():
            self._session.headers[k] = v
        unauthenticated = dict(self._session.headers)
        policy.auth.apply(self._session)
        # What the authentication put on the session, and ``Authorization``, which basic auth adds per request.
        credentials = {"Authorization"} | {
            name for name, value in self._session.headers.items() if unauthenticated.get(name) != value
        }
        # A download address or a redirect comes from the provider's answer: only the configured host may be local.
        guard_session(self._session, trusted_url=policy.base_url, credential_headers=credentials)

        self._circuit = CircuitBreaker(name=policy.provider_name, failure_threshold=policy.circuit.failure_threshold, cooldown_seconds=policy.circuit.cooldown_seconds, event_bus=event_bus)  # noqa: E501  # fmt: skip
        self._rate_limiter = RateLimiter(policy.rate_limit.requests_per_second)

        # Download circuit + limiter — used exclusively by get_bytes() (D3).
        # Named "<provider>-download" so CircuitBreakerOpened events stay
        # distinguishable from the search breaker, and a download 5xx never
        # opens (or is gated by) the search circuit.
        self._download_circuit = CircuitBreaker(
            name=f"{policy.provider_name}-download",
            failure_threshold=policy.circuit.failure_threshold,
            cooldown_seconds=policy.circuit.cooldown_seconds,
            event_bus=event_bus,
        )
        self._download_rate_limiter = RateLimiter(policy.rate_limit.requests_per_second)

    # -- Public API ----------------------------------------------------------

    @property
    def provider_name(self) -> str:
        """Return the provider name declared by the transport's policy.

        Public accessor so callers (e.g. the tracker→torrent fetch boundary)
        can read the provider name for error context without reaching into the
        private ``_policy`` attribute.

        Returns:
            The provider name from the underlying :class:`TransportPolicy`.
        """
        return self._policy.provider_name

    @overload
    def get(self, path: str = "", params: dict[str, Any] | None = None) -> dict[str, Any] | str: ...

    @overload
    def get(
        self, path: str = "", params: dict[str, Any] | None = None, *, reader: Callable[[requests.Response], _T]
    ) -> _T: ...

    def get(
        self,
        path: str = "",
        params: dict[str, Any] | None = None,
        *,
        reader: Callable[[requests.Response], Any] | None = None,
    ) -> Any:
        """Send a GET request.

        Args:
            path: URL path appended to the base URL.
            params: Query parameters merged with auth params.
            reader: Reads the 2xx answer in place of ``policy.response_format``, for a provider whose
                successful answers are not all of that format (digitalcore answers a search that found
                nothing with no body at all). It runs inside the call: what it returns is the call's
                success, and an :exc:`ApiError` it raises is the call's failure, counted by the circuit like
                any other. With none, a body that is not of the policy's format raises, as it always did.

        Returns:
            Parsed response body (dict for json/xml, str for text), or what ``reader`` returned.
        """
        return self._request_outer(
            "GET",
            path,
            circuit=self._circuit,
            rate_limiter=self._rate_limiter,
            response_mapper=reader if reader is not None else self._format_response,
            params=params,
        )

    def get_json_with_header_key(self, path: str, *, header: str, prefix: str = "") -> Any:
        """Send a GET with the policy's API key in a header, and read the answer as JSON.

        For an endpoint of the same provider that authenticates and answers differently from the
        rest of its surface: the key leaves the query string for ``header``, and the body is JSON
        whatever ``policy.response_format`` says. Circuit, rate limit, retry and error
        classification are those of :meth:`get`. A redirect is not followed.

        Args:
            path: URL path appended to the base URL.
            header: Name of the header carrying the key.
            prefix: Text before the key in the header's value (``"Bearer "``).

        Returns:
            The decoded JSON body.

        Raises:
            TypeError: The policy's auth is not an :class:`ApiKeyAuth`, so there is no key to send.
            ValueError: The body of a 2xx answer is not JSON.
            ApiError: If the server returns a non-2xx status.
            CircuitOpenError: If the circuit is OPEN.
        """
        auth = self._policy.auth
        if not isinstance(auth, ApiKeyAuth):
            raise TypeError(f"{self._policy.provider_name}: no API key to send in {header!r}")
        return self._request_outer(
            "GET",
            path,
            circuit=self._circuit,
            rate_limiter=self._rate_limiter,
            response_mapper=lambda resp: resp.json(),
            override_url=f"{self._policy.base_url.rstrip('/')}{path}",  # no auth-param merge
            headers=auth.header_form(header, prefix),
        )

    def post(self, path: str = "", data: dict[str, Any] | None = None) -> dict[str, Any] | str:
        """Send a POST request.

        Args:
            path: URL path appended to the base URL.
            data: JSON body sent as the request payload.

        Returns:
            Parsed response body (dict for json/xml, str for text).
        """
        return self._request_outer(
            "POST",
            path,
            circuit=self._circuit,
            rate_limiter=self._rate_limiter,
            response_mapper=self._format_response,
            data=data,
        )

    def get_bytes(
        self, url: str, *, max_bytes: int = _DEFAULT_MAX_BYTES, header: str | None = None, prefix: str = ""
    ) -> bytes:
        """Download a raw binary body via a streamed GET, size-capped.

        Provider-agnostic binary fetch used to pull ``.torrent`` metainfo
        files (and similar small binaries). The response body is streamed and
        read incrementally so an oversized payload is aborted before it is
        fully buffered into memory.

        URL handling (D10): an absolute URL (``http://`` / ``https://``) is
        used verbatim; a relative URL is joined onto ``policy.base_url``.

        Auth (D9): the absolute/override URL is sent as-is — ``auth_params()``
        is **not** re-merged onto the query string. This avoids appending a duplicate
        ``apikey=`` when the tracker download URL already carries its passkey/token.
        A credential header leaves only towards the host of ``policy.base_url``, on the
        first request and on each redirect; the download goes on without it elsewhere.

        Isolation (D3): uses the dedicated download circuit + rate limiter, so
        a flaky download endpoint never opens (or is throttled by) the search
        breaker.

        Args:
            url: Absolute download URL, or a path relative to ``base_url``.
            max_bytes: Hard cap on the downloaded size in bytes. Exceeding it
                aborts the stream immediately.
            header: Name of a header carrying the policy's API key on this request only. A request
                that carries it follows no redirect (the key would go wherever it points), and a
                3xx answer is an :class:`ApiError`.
            prefix: Text before the key in that header's value (``"Bearer "``).

        Returns:
            The raw response body as ``bytes`` (never parsed, regardless of
            ``policy.response_format``).

        Raises:
            TypeError: ``header`` is given and the policy's auth is not an :class:`ApiKeyAuth`.
            ValueError: If the body is empty, or exceeds ``max_bytes``. This
                is a provider-agnostic error by design — the transport stays
                decoupled from any provider family. Callers (e.g. the torrent
                fetcher) map it to a domain-specific error.
            ApiError: If the server returns a non-2xx status.
            CircuitOpenError: If the download circuit is OPEN.
        """
        # D10: absolute URL verbatim; relative joined onto base_url.
        if url.lower().startswith(("http://", "https://")):
            full_url = url
        else:
            full_url = f"{self._policy.base_url.rstrip('/')}{url}"

        key_headers: dict[str, str] | None = None
        if header is not None:
            auth = self._policy.auth
            if not isinstance(auth, ApiKeyAuth):
                raise TypeError(f"{self._policy.provider_name}: no API key to send in {header!r}")
            # Away from the configured address the request goes without the key, and still follows no redirect.
            key_headers = auth.header_form(header, prefix) if same_home(self._policy.base_url, full_url) else {}

        def _download_mapper(resp: requests.Response) -> bytes:
            """Stream the response body, enforcing the size cap and non-empty rule."""
            if key_headers is not None and 300 <= resp.status_code < 400:
                # Not followed (the key is in the request): ``ok`` is true of a 3xx, which is no torrent.
                resp.close()
                raise ApiError(
                    provider=self._policy.provider_name,
                    http_status=resp.status_code,
                    provider_code=0,
                    message=resp.reason or "redirect not followed",
                )
            # ``stream=True`` keeps the underlying connection open until the body
            # is consumed or the response is closed. The oversize path raises
            # mid-stream, so close on EVERY exit (success, oversize, empty) to
            # avoid leaking the connection on the exact path defending against
            # an unbounded stream.
            try:
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    total += len(chunk)
                    if total > max_bytes:
                        # D5 oversize — agnostic ValueError, NOT a tracker error.
                        raise ValueError(f"download exceeds max_bytes={max_bytes}")
                    chunks.append(chunk)
                data = b"".join(chunks)
                if not data:
                    # D5 empty — agnostic ValueError, NOT a tracker error.
                    raise ValueError("empty download body")
                return data
            finally:
                resp.close()

        return self._request_outer(
            "GET",
            "",
            circuit=self._download_circuit,
            rate_limiter=self._download_rate_limiter,
            response_mapper=_download_mapper,
            override_url=full_url,  # D9: skip auth_params() merge.
            stream=True,
            headers=key_headers,
        )

    def post_form_once(
        self,
        path: str,
        fields: Mapping[str, str],
        files: Mapping[str, tuple[str, bytes, str]],
        *,
        header: str,
        prefix: str = "",
        connect_s: float = 10.0,
        read_s: float = 120.0,
    ) -> FormAnswer:
        """Send one multipart POST that is never sent again, whatever comes back.

        For an act that cannot be undone: a second request could do it twice. It shares nothing
        with :meth:`post` — no retry, no redirect, no circuit of the searches, no query parameter —
        and the policy's API key travels in ``header``. No URL is logged.

        Args:
            path: URL path appended to the base URL.
            fields: The form's text parts, by name.
            files: The form's file parts: name to (file name, content, content type).
            header: Name of the header carrying the key.
            prefix: Text before the key in the header's value (``"Bearer "``).
            connect_s: Seconds to make the connection.
            read_s: Seconds to wait for the answer.

        Returns:
            The status and the body, whatever the status, and whether or not the body could be
            decoded (:func:`_body_text`).

        Raises:
            TypeError: The policy's auth is not an :class:`ApiKeyAuth`, so there is no key to send.
            NotSent: The connection was never made: nothing left.
            Unanswered: Anything else that gave no answer, a body cut short included: the server may
                have taken the form.
        """
        return self._once(
            self._session.post,
            path,
            event="api_form_post",
            header=header,
            prefix=prefix,
            timeout=(connect_s, read_s),
            data=dict(fields),
            files=dict(files),
        )

    def json_once(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        header: str,
        prefix: str = "",
        connect_s: float = 10.0,
        read_s: float = 120.0,
    ) -> FormAnswer:
        """Send one write carrying JSON that is never sent again, whatever comes back.

        :meth:`post_form_once`'s promises: no retry, no redirect, no circuit of the searches, no query
        parameter, the key in ``header``, no URL in the log.

        Args:
            method: The HTTP method (``"POST"``, ``"DELETE"``…).
            path: URL path appended to the base URL.
            body: The JSON object sent, ``None`` for a request with no body.
            header: Name of the header carrying the key.
            prefix: Text before the key in the header's value (``"Bearer "``).
            connect_s: Seconds to make the connection.
            read_s: Seconds to wait for the answer.

        Returns:
            The status and the body, as :meth:`post_form_once` hands them back.

        Raises:
            TypeError: The policy's auth is not an :class:`ApiKeyAuth`, so there is no key to send.
            NotSent: The connection was never made: nothing left.
            Unanswered: Anything else that gave no answer: the server may have taken it.
        """
        return self._once(
            partial(self._session.request, method),
            path,
            event="api_json_once",
            header=header,
            prefix=prefix,
            timeout=(connect_s, read_s),
            json=None if body is None else dict(body),
        )

    def _once(
        self,
        send: Callable[..., requests.Response],
        path: str,
        *,
        event: str,
        header: str,
        prefix: str,
        timeout: tuple[float, float],
        **content: Any,
    ) -> FormAnswer:
        """Make the one request of :meth:`post_form_once` and :meth:`json_once`.

        Args:
            send: The session's call, taking the URL and the keyword arguments.
            path: URL path appended to the base URL.
            event: The log event of the answer; ``_failed`` is appended to that of a silence.
            header: Name of the header carrying the key.
            prefix: Text before the key in the header's value.
            timeout: Seconds to connect, then to read.
            **content: What the request carries.

        Returns:
            The status and the body.

        Raises:
            TypeError: The policy's auth is not an :class:`ApiKeyAuth`.
            NotSent: The connection was never made.
            Unanswered: Anything else that gave no answer.
        """
        auth = self._policy.auth
        if not isinstance(auth, ApiKeyAuth):
            raise TypeError(f"{self._policy.provider_name}: no API key to send in {header!r}")
        self._rate_limiter.acquire()

        start = time.monotonic()
        try:
            # Streamed, so that the status is held before the body is read and decoded.
            with send(
                f"{self._policy.base_url.rstrip('/')}{path}",
                headers=auth.header_form(header, prefix),
                allow_redirects=False,
                timeout=timeout,
                stream=True,
                **content,
            ) as response:
                answer = FormAnswer(status=response.status_code, body=_body_text(response))
        except Exception as exc:
            # Every exception, not only the library's: ``requests`` also raises bare ``ValueError``
            # and ``UnicodeError`` once the form has left (a redirect's target).
            outcome = NotSent if _never_connected(exc) else Unanswered
            error = type(exc).__name__
        else:
            self._log.info(
                event,
                provider=self._policy.provider_name,
                status=answer.status,
                duration_ms=int((time.monotonic() - start) * 1000),
            )
            return answer

        self._log.warning(
            f"{event}_failed",
            provider=self._policy.provider_name,
            outcome=outcome.__name__,
            error=error,
            duration_ms=int((time.monotonic() - start) * 1000),
        )
        # Raised outside the handler, so that no ``__context__`` keeps the original error: its text
        # or its ``repr`` can hold the URL, or the header and its key.
        raise outcome(f"{self._policy.provider_name}: {error}")

    # -- Context manager -----------------------------------------------------

    def close(self) -> None:
        """Close the underlying requests session."""
        self._session.close()

    def __enter__(self) -> HttpTransport:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # -- Internal ------------------------------------------------------------

    def _maybe_emit_latency(self, elapsed_ms: float, ok: bool) -> None:
        """Emit :class:`ProviderCallCompleted` throttled to once per ~10 s.

        Provider calls are high-frequency; a per-call emit would flood the
        Redis stream and WS clients.  The throttle keeps the stream
        dominated by rare circuit-transition events.

        Fail-soft: a bus error is logged once per transport instance and
        never breaks the HTTP call.

        Args:
            elapsed_ms: Wall-clock duration of the HTTP call in milliseconds.
            ok: ``True`` on success, ``False`` on failure.
        """
        now = time.monotonic()
        if now - self._last_latency_emit < 10.0:
            return
        self._last_latency_emit = now
        try:
            self._event_bus.emit(
                ProviderCallCompleted(
                    provider=self._policy.provider_name,
                    latency_ms=elapsed_ms,
                    ok=ok,
                ),
            )
        except Exception:
            if not self._latency_emit_error_logged:
                self._log.warning(
                    "latency_emit_failed",
                    provider=self._policy.provider_name,
                )
                self._latency_emit_error_logged = True

    def _request_outer(
        self,
        method: str,
        path: str,
        *,
        circuit: CircuitBreaker,
        rate_limiter: RateLimiter,
        response_mapper: Callable[[requests.Response], _T],
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        override_url: str | None = None,
        stream: bool = False,
        headers: dict[str, str] | None = None,
    ) -> _T:
        """Wrap the tenacity retry loop with circuit breaker gating.

        Parameterized over ``circuit``/``rate_limiter`` so the search path
        (``get``/``post``) and the download path (``get_bytes``) share the
        retry/circuit machinery without duplication while keeping their
        breakers and limiters isolated (D3). ``response_mapper`` turns the
        raw :class:`requests.Response` into the caller's return shape (parsed
        body for search, raw bytes for download).

        When ``count_retries=False`` (default), only the final failure after
        retries exhaust increments the circuit breaker. When True, each retry
        attempt inside ``_do_request_raw`` counts.

        Args:
            method: HTTP method.
            path: URL path appended to ``base_url`` (ignored when
                ``override_url`` is set).
            circuit: Circuit breaker gating this call (search vs download).
            rate_limiter: Rate limiter acquired before each attempt.
            response_mapper: Callable mapping the raw response to the result.
            params: Query parameters merged with auth params (search path).
            data: JSON body for the request (search path).
            override_url: Verbatim URL bypassing path-join and auth-param
                merge (download path, D9/D10).
            stream: Whether to stream the response body (download path, D5).
            headers: Headers of this request only, on top of the session's.

        Returns:
            The value produced by ``response_mapper``.
        """
        circuit.guard()

        retry_decorator = retry(
            retry=retry_if_exception(self._is_retryable),
            wait=_wait_honouring_retry_after(
                wait_exponential_jitter(
                    initial=self._policy.retry.initial_wait,
                    max=self._policy.retry.max_wait,
                    jitter=0.5,
                ),
                self._policy.retry.max_retry_after,
            ),
            stop=stop_after_attempt(self._policy.retry.max_attempts),
            reraise=True,
        )

        @retry_decorator
        def _attempt() -> _T:
            return self._do_request_raw(
                method,
                path,
                params,
                data,
                rate_limiter=rate_limiter,
                response_mapper=response_mapper,
                override_url=override_url,
                stream=stream,
                headers=headers,
            )

        start = time.monotonic()
        try:
            result = _attempt()
        except (ApiError, requests.RequestException) as exc:
            elapsed_ms = (time.monotonic() - start) * 1000.0
            circuit._last_latency_ms = elapsed_ms
            self._maybe_emit_latency(elapsed_ms, ok=False)
            if not self._policy.circuit.count_retries:
                circuit.record_failure(exc)
            raise

        elapsed_ms = (time.monotonic() - start) * 1000.0
        circuit._last_latency_ms = elapsed_ms
        self._maybe_emit_latency(elapsed_ms, ok=True)
        circuit.record_success()
        return result

    def _do_request_raw(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None,
        data: dict[str, Any] | None,
        *,
        rate_limiter: RateLimiter,
        response_mapper: Callable[[requests.Response], _T],
        override_url: str | None = None,
        stream: bool = False,
        headers: dict[str, str] | None = None,
    ) -> _T:
        """Execute a single HTTP request and map the response.

        Acquires ``rate_limiter`` inside the retry loop, builds the URL,
        sends the request, logs the call, raises :class:`ApiError` on non-2xx,
        then delegates the success path to ``response_mapper``.

        Auth query params are merged before every request so providers like
        OMDB (apikey in query string) work correctly — UNLESS ``override_url``
        is set, in which case the URL is used verbatim and ``auth_params()``
        is NOT merged (D9). Session-header auth applied at init still applies.

        Args:
            method: HTTP method.
            path: URL path appended to ``base_url`` (ignored if
                ``override_url`` is set).
            params: Query parameters merged with auth params.
            data: JSON body for the request.
            rate_limiter: Limiter acquired at the start of the call.
            response_mapper: Callable mapping the raw response to the result.
            override_url: Verbatim URL bypassing path-join + auth merge.
            stream: Whether to stream the response body.
            headers: Headers of this request only, on top of the session's.

        Returns:
            The value produced by ``response_mapper``.

        Raises:
            ApiError: If the server returns a non-2xx status.
        """
        rate_limiter.acquire()

        if override_url is not None:
            # D9: verbatim URL, no auth-param re-merge. ``requests`` would
            # otherwise append a second copy of any query key already present
            # (e.g. a tracker download URL carrying its own apikey/passkey).
            url = override_url
            merged_params: dict[str, Any] | None = None
        else:
            merged_params = {**self._policy.auth.auth_params(), **(params or {})}
            url = f"{self._policy.base_url.rstrip('/')}{path}" if path else self._policy.base_url

        start = time.monotonic()
        resp = self._session.request(
            method,
            url,
            params=merged_params,
            json=data,
            headers=headers,
            # Per-request headers carry a credential: a redirect would take it to wherever it points.
            allow_redirects=headers is None,
            timeout=self._policy.timeout_seconds,
            stream=stream,
        )
        duration = time.monotonic() - start
        self._log.debug(
            "api_call",
            provider=self._policy.provider_name,
            method=method,
            path=path,
            status=resp.status_code,
            duration_ms=int(duration * 1000),
        )

        if not resp.ok:
            try:
                err = resp.json()
            except ValueError:
                # Body is not JSON (often HTML from a proxy/gateway on 5xx).
                # Without this preview the resulting ApiError carries only
                # resp.reason and callers lose all context for upstream
                # debugging. Logged at warning (not debug) — volume is bounded
                # by the failure rate. ``url`` and ``method`` are included
                # because providers expose multiple endpoints and the body
                # preview alone won't pinpoint which one drifted.
                err = {}
                self._log.warning(
                    "api_error_body_unparsable",
                    provider=self._policy.provider_name,
                    method=method,
                    url=str(resp.url),
                    status=resp.status_code,
                    body_preview=resp.text[:200],
                )
            if not isinstance(err, dict):
                # A bare JSON string is digitalcore's answer to a wrong key: its words are the message, and
                # anything else that is not an object (a list, a number) says nothing more than the status.
                err = {"message": err} if isinstance(err, str) else {}
            # Only a status we would retry carries a delay: it is what the wait sleeps.
            retryable = resp.status_code in self._policy.retry.retryable_statuses
            raise ApiError(
                provider=self._policy.provider_name,
                http_status=resp.status_code,
                provider_code=err.get("status_code", err.get("code", 0)),
                message=err.get("status_message", err.get("message", err.get("Error", resp.reason))),
                retry_after=_retry_after_of(resp) if retryable else None,
            )

        return response_mapper(resp)

    def _format_response(self, resp: requests.Response) -> dict[str, Any] | str:
        """Parse a successful response body per ``policy.response_format``.

        Default ``response_mapper`` for the search path (``get``/``post``).
        Extracted from the former ``_do_request`` tail so the download path
        can substitute a raw-bytes mapper without touching this logic.

        Args:
            resp: The successful (2xx) response.

        Returns:
            Parsed body — ``dict`` for json/xml, ``str`` for text.
        """
        if self._policy.response_format == "json":
            answer = resp.json()
            return cast("dict[str, Any]", visible_json(answer) if self._policy.visible_text else answer)
        if self._policy.response_format == "xml":
            import xmltodict  # type: ignore[import-untyped]

            return cast("dict[str, Any]", xmltodict.parse(resp.text))
        if self._policy.response_format == "text":
            return resp.text
        return cast("dict[str, Any]", resp.json())

    def _is_retryable(self, exc: BaseException) -> bool:
        """Determine if an exception should trigger a tenacity retry.

        Checks ApiError status codes against the policy's retryable_statuses
        and retries network-level failures (connection errors, timeouts).

        Args:
            exc: The exception raised by _do_request_raw.

        Returns:
            True if the call should be retried.
        """
        retryable = self._policy.retry.retryable_statuses

        if isinstance(exc, ApiError):
            if exc.retry_after is not None and exc.retry_after > self._policy.retry.max_retry_after:
                # Asked to wait longer than the ceiling: sleeping that long would
                # stall the caller, and retrying sooner is refused again.
                return False
            return exc.http_status in retryable

        if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
            return exc.response.status_code in retryable

        return isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))
