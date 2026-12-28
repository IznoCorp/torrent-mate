"""Canonical capability protocol of the notify family (DESIGN §4): :class:`HealthChecker`.

It is fail-soft: an implementation never raises on a transport or API error, it logs
and does nothing, so that a notification failure never aborts the pipeline.
"""

from __future__ import annotations

from typing import ClassVar, Protocol, runtime_checkable


@runtime_checkable
class HealthChecker(Protocol):
    """Protocol for dead-man's-switch health-check providers (healthchecks.io, …).

    Implementations are fail-soft: ping_* methods never raise, even when the
    backend is unreachable. They are pure side-effects (no return value) used
    to bracket pipeline runs so external monitoring can detect crashes.

    Required members:
        provider_name: Class-level provider identifier (matches every
            concrete provider declaring it as ``ClassVar[str]``).
        REQUIRED_CREDS: List of .env variable names needed by this provider.
        ping_start(): Signal that a pipeline run has started.
        ping_success(): Signal that a pipeline run completed successfully.
        ping_fail(): Signal that a pipeline run failed.
    """

    provider_name: ClassVar[str]
    REQUIRED_CREDS: ClassVar[list[str]]

    def ping_start(self) -> None: ...

    def ping_success(self) -> None: ...

    def ping_fail(self) -> None: ...


__all__ = ["HealthChecker"]
