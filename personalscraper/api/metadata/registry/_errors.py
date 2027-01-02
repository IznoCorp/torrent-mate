"""Exception hierarchy for the provider registry (DESIGN §7.1)."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from personalscraper.api.metadata.registry import (
        AttemptOutcome,
        ConfigIssue,
    )


class RegistryError(Exception):
    """Base class for all registry errors."""


class IssueCode(StrEnum):
    """What a providers section is refused for, at a start as at a save."""

    MISSING_CREDENTIALS = "missing_credentials"
    PROTOCOL_MISMATCH = "protocol_mismatch"
    UNKNOWN_PROVIDER = "unknown_provider"
    EMPTY_CHAIN_SECTION = "empty_chain_section"
    LOCKED_CAPABILITY_ORPHAN = "locked_capability_orphan"


class RegistryConfigError(RegistryError):
    """Config inconsistency detected at boot.

    Carries structured ``list[ConfigIssue]`` so tests assert on ``code``
    rather than substring-matching the human message.

    Attributes:
        issues: The list of structured config issues.
    """

    def __init__(self, issues: list[ConfigIssue]) -> None:
        self.issues = issues
        super().__init__(self._format(issues))

    @staticmethod
    def _format(issues: list[ConfigIssue]) -> str:
        lines = ["RegistryConfigError — provider config is invalid:"]
        for issue in issues:
            lines.append(f"  [{issue.code}] section={issue.section} provider={issue.provider}: {issue.message}")
        return "\n".join(lines)


class UnknownProviderError(RegistryError):
    """``registry.get(name)`` called with an unregistered name.

    Attributes:
        name: The provider name that was not found.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"Unknown provider: {name!r}")


class ProviderExhausted(RegistryError):
    """All chain providers failed for an item.

    Carries the last underlying exception so the immediate caller can
    surface the original error message in legacy fail-soft contracts
    (DESIGN §6.2 + §10) — ACC-13 requires that ``"<original detail>"``
    appears in ``result.error`` after the chain raises.

    Attributes:
        capability: The capability Protocol type that was exhausted.
        attempted: Per-provider outcomes for the exhausted chain, stored
            as a ``tuple`` so the exception payload is immutable (PR
            review cycle 4, finding I5).
        item_context: Optional dict with item details for diagnostics.
        last_exception: The last exception raised by a chain provider
            (``CircuitOpenError`` / ``ApiError`` / ``OSError`` …) — used
            by callers to preserve the original error message.
    """

    attempted: tuple[AttemptOutcome, ...]

    def __init__(
        self,
        capability: type,
        attempted: Sequence[AttemptOutcome],
        item_context: dict[str, Any] | None = None,
        last_exception: Exception | None = None,
    ) -> None:
        self.capability = capability
        # Freeze at the constructor boundary so callers can keep
        # accumulating into a mutable ``list`` while the exception
        # payload itself remains immutable.
        self.attempted = tuple(attempted)
        self.item_context = item_context
        self.last_exception = last_exception
        last_msg = f": {last_exception}" if last_exception is not None else ""
        super().__init__(
            f"Chain exhausted for {capability.__name__}{last_msg} (attempted: {[a.provider for a in self.attempted]})"
        )


class WrongSemanticBug(RegistryError):
    """Caller invoked wrong registry operation for a capability.

    Programmer bug — must NOT be caught. The name "Bug" (not "Error") signals
    that this exception is never recoverable.
    """
