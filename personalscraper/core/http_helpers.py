"""Shared HTTP retry predicates and callbacks for tenacity.

Provides retry logger and retryable predicate factories used by
non-API HTTP consumers (artwork.py). Provider-specific error coupling
has been removed — these helpers are now provider-agnostic.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import requests.exceptions
from structlog.stdlib import BoundLogger
from tenacity import RetryCallState

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse the value of an HTTP ``Retry-After`` header.

    Accepts both forms permitted by RFC 7231:

    - integer seconds (``"42"``)
    - HTTP-date (``"Wed, 21 Oct 2026 07:28:00 GMT"``)

    Args:
        header_value: Raw ``Retry-After`` header value or ``None``.

    Returns:
        Number of seconds to wait, or ``None`` if the header is absent or
        malformed.
    """
    if header_value is None:
        return None
    header_value = header_value.strip()
    if not header_value:
        return None
    try:
        return max(0.0, float(header_value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(header_value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    delta = (when - datetime.now(tz=UTC)).total_seconds()
    return max(0.0, delta)


def build_retry_logger(log: BoundLogger, event: str) -> Callable[[RetryCallState], None]:
    """Build a tenacity before_sleep callback that logs a warning via structlog.

    Extracts the exception (if any) from the retry state and emits a structured
    warning with the attempt number, the upcoming wait duration, and exc_info for
    traceback capture.

    When no exception is available (outcome absent, or outcome was a non-exception
    result), the callback logs with ``exc_info=False`` and ``error=None`` — no
    traceback, no error field.

    Args:
        log: Bound structlog logger for the calling module.
        event: structlog event name to use for the warning log entry.  Must be
            snake_case and follow the event-naming convention described in
            docs/reference/logging.md (event-naming-guideline section).

    Returns:
        Callback accepted by tenacity's before_sleep parameter.

    Note:
        exc_info is passed as the exception instance (or False), NOT as True.
        See RULE D in docs/reference/logging.md: tenacity before_sleep callbacks
        run outside the active except block, so sys.exc_info() is empty there.
        Passing the exception INSTANCE directly lets structlog render the
        traceback from it even when sys.exc_info() is (None, None, None).
    """

    def _cb(retry_state: RetryCallState) -> None:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        # RULE D: tenacity before_sleep runs outside the active except block;
        # sys.exc_info() is empty there. Pass the exception INSTANCE (or False)
        # so structlog can render the traceback.
        log.warning(
            event,
            attempt=retry_state.attempt_number,
            wait=retry_state.next_action.sleep if retry_state.next_action else 0,
            exc_info=exc if exc is not None else False,
            error=str(exc) if exc is not None else None,
        )

    return _cb


def make_retryable_predicate(*provider_error_types: type) -> Callable[[BaseException], bool]:
    """Create a retry predicate for tenacity.

    Retries on:
    - Provider-specific errors with http_status in {429, 500, 502, 503, 504}
    - requests.HTTPError with status in {429, 500, 502, 503, 504}
    - Connection errors and timeouts

    Does NOT retry on 4xx client errors (401, 403, 404) or 501/505+.

    Args:
        *provider_error_types: Exception classes with an http_status attribute
            (built-in HTTP error types).

    Returns:
        A callable(BaseException) -> bool for retry_if_exception().
    """

    def _is_retryable(exc: BaseException) -> bool:
        for err_type in provider_error_types:
            if isinstance(exc, err_type):
                status = getattr(exc, "http_status", None)
                return status in _RETRYABLE_STATUS_CODES if status is not None else False
        if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
            return exc.response.status_code in _RETRYABLE_STATUS_CODES
        return isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))

    return _is_retryable
