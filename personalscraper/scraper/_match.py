"""One registry-chain iterator shared by every scraper match/details site.

Before this module the scraper carried **four** hand-synchronised copies of the
same ``registry.chain(Capability)`` loop (SCRAPER-01): movie match, movie
details, TV match (the ``tv_service_episodes`` helper) and TV details. Each
re-implemented the identical per-provider ``try/except`` classification
(``circuit_open`` / ``network`` / ``other`` / ``empty_result``),
:class:`AttemptOutcome` accumulation, :class:`ProviderFallbackTriggered`
emission, and the terminal :class:`ProviderExhaustedEvent` + raise. Keeping the
copies in step was a standing liability.

:func:`run_chain` owns that boilerplate **once**. It does **not** reinvent
registry semantics: the provider ORDER (and the settled TVDB-primary /
TMDB-fallback rule for TV) comes from ``registry.chain(capability)``; event
emission is delegated to the registry's fail-soft
:meth:`~personalscraper.api.metadata.registry.ProviderRegistry.emit_provider_fallback`
/ ``emit_provider_exhausted`` helpers (so the bus wiring, throttling and
error-swallowing stay in one place). ``run_chain`` only owns *who* iterates and
*how* failures are classified.
"""

from __future__ import annotations

from socket import gaierror
from typing import TYPE_CHECKING, Any, Literal, TypeVar

import requests

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata.registry import AttemptOutcome, RegistryProviderName
from personalscraper.api.metadata.registry._errors import ProviderExhausted
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReasonCode

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.scraper._shared import ScrapeResult

log = get_logger("scraper")

T = TypeVar("T")

# Reasons that mean "the chain actually broke" (as opposed to a provider that
# simply had nothing to offer). Only these trigger the terminal
# ``ProviderExhausted`` raise — a chain that returned nothing but never errored
# is the legacy "no confident match" path and returns ``None`` quietly.
_ERROR_REASONS = frozenset({"circuit_open", "network", "other"})


def failure_reason(exc: Exception) -> Literal["circuit_open", "network", "other"]:
    """Name why a provider did not answer, as :func:`run_chain` classifies it.

    Args:
        exc: What it raised.

    Returns:
        The reason a fallback event bears.
    """
    if isinstance(exc, CircuitOpenError):
        return "circuit_open"
    return "network" if isinstance(exc, (ApiError, requests.RequestException, OSError)) else "other"


def went_unanswered(exc: BaseException | None) -> bool:
    """Say whether a provider's failure is its silence: its circuit open, or no response at all.

    Args:
        exc: What asking it raised.

    Returns:
        Whether it is; an answered error (a 503, a refused key) is not.
    """
    silences = (CircuitOpenError, requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError, gaierror)
    return isinstance(exc, silences)


def to_wait_for(failures: Sequence[tuple[str, Exception]]) -> tuple[str, Exception]:
    """Choose, of several failures, the one that says what a medium waits for.

    Args:
        failures: The providers, each with what it raised, in the order they were asked; one at least.

    Returns:
        The first that stayed silent, whose return is worth waiting for; else the first.
    """
    return next((one for one in failures if went_unanswered(one[1])), failures[0])


def say_unanswered(
    registry: ProviderRegistry,
    capability: type,
    item_context: dict[str, Any],
    asked: Mapping[str, Exception | None] | None = None,
) -> ProviderExhausted | None:
    """Say that a chain settled nothing while some of its providers stayed silent.

    What the others answer, nothing or a doubt, is no last word: :class:`ProviderExhaustedEvent` is emitted, the
    silent ones first, so that the medium waits for them.

    Args:
        registry: The provider registry.
        capability: The chain capability.
        item_context: Diagnostic context carried on the event.
        asked: The providers that were asked, each with what it raised, if it did.

    Returns:
        What the caller says or raises; ``None`` when no provider was held off by its circuit, nor asked in vain.
    """
    answers = dict(asked or {})
    silent: dict[str, Exception] = {name: CircuitOpenError(name, 0.0) for name in registry.held_off(capability)}
    silent = {name: exc for name, exc in answers.items() if exc is not None and went_unanswered(exc)} | silent
    if not silent:
        return None
    attempted = [
        AttemptOutcome(provider=RegistryProviderName(name), reason="circuit_open")
        if isinstance(exc, CircuitOpenError)
        else AttemptOutcome(provider=RegistryProviderName(name), reason="network", detail=type(exc).__name__)
        for name, exc in silent.items()
    ]
    attempted += [
        AttemptOutcome(provider=RegistryProviderName(name), reason="empty_result")
        for name in answers
        if name not in silent
    ]
    registry.emit_provider_exhausted(capability=capability.__name__, attempted=attempted, item=item_context)
    return ProviderExhausted(
        capability=capability,
        attempted=attempted,
        item_context=item_context,
        last_exception=next(iter(silent.values())),
    )


def details_failed(
    registry: ProviderRegistry, capability: type, source: str, exc: Exception, result: ScrapeResult
) -> None:
    """Write why the sheet of a medium whose identity is already known could not be read.

    Its provider SILENT, the medium waits for it, as one still to be matched does: nobody has anything to settle.

    Args:
        registry: The provider registry.
        capability: The chain capability its provider answers.
        source: The provider.
        exc: What asking it raised.
        result: The medium's result, mutated in place.
    """
    result.action = "error"
    result.code, result.error_class = StepReasonCode.SCRAPE_DETAILS_FAILED, type(exc).__name__
    if went_unanswered(exc):
        result.code, result.error_class = StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, None
        say_unanswered(registry, capability, {"title": result.media_path.name}, {source: exc})


def run_chain(
    registry: ProviderRegistry,
    capability: type,
    attempt: Callable[[Any], T | None],
    *,
    item_context: dict[str, Any],
    source_filter: Callable[[Any], bool] | None = None,
) -> T | None:
    """Iterate a capability chain, returning the first usable result.

    Walks ``registry.chain(capability)`` in the registry's configured order and
    calls ``attempt(provider)`` on each eligible provider. Per-provider failures
    are classified and surfaced as :class:`ProviderFallbackTriggered` events
    (via the registry's emit helpers); when every attempted provider *errored*
    and none produced a usable result, a :class:`ProviderExhaustedEvent` is
    emitted and :class:`ProviderExhausted` is raised.

    Failure classification (closed list — DESIGN §6.2):

    - ``circuit_open`` — :class:`CircuitOpenError`; record, emit fallback,
      continue.
    - ``network`` — :class:`ApiError`, :class:`requests.RequestException` or
      :class:`OSError`; record with ``exc_type``, emit fallback, continue.
    - ``other`` — any other exception (DESIGN §6.2 fallback-on-unknown-failure);
      record with ``exc_type``, emit fallback, continue.
    - ``empty_result`` — ``attempt`` returned ``None`` (the provider had no
      candidates); emit fallback, continue. This is *not* an error reason, so an
      all-empty chain returns ``None`` without raising.

    Args:
        registry: The provider registry that owns the chain order and the
            event-bus emit helpers.
        capability: The chain capability Protocol (e.g.
            ``MovieDetailsProvider`` / ``TvDetailsProvider``).
        attempt: Per-provider operation. Returns the usable result ``T`` on
            success, or ``None`` to signal an empty result (roll forward to the
            next provider). Raising is classified into a fallback reason.
        item_context: Diagnostic context (title/year/media_type/…) carried on
            every emitted event.
        source_filter: Optional predicate; when supplied, providers for which it
            returns ``False`` are skipped silently (no attempt, no event). Used
            by the details sites to honour the source-of-match invariant (only
            consult the provider that produced the :class:`MatchResult`).

    Returns:
        The first non-``None`` result from ``attempt``, or ``None`` when no
        provider was eligible / matched the filter, or every provider returned
        an empty result without erroring.

    Raises:
        ProviderExhausted: When at least one provider raised a classified error
            (``circuit_open`` / ``network`` / ``other``) and no provider
            returned a usable result. The last underlying exception is carried
            on :attr:`ProviderExhausted.last_exception` so the caller can
            preserve the ACC-13 fail-soft ``result.error`` shape.
    """
    capability_name = capability.__name__
    attempted: list[AttemptOutcome] = []
    last_exception: Exception | None = None

    for provider in registry.chain(capability):
        if source_filter is not None and not source_filter(provider):
            continue
        provider_name = getattr(provider, "provider_name", "?")
        try:
            outcome = attempt(provider)
        except CircuitOpenError as exc:
            last_exception = exc
            attempted.append(AttemptOutcome(provider=RegistryProviderName(provider_name), reason="circuit_open"))
            log.debug(
                "registry_provider_skip",
                provider=provider_name,
                capability=capability_name,
                reason="circuit_open",
            )
            registry.emit_provider_fallback(
                capability=capability_name,
                from_provider=provider_name,
                reason="circuit_open",
                item=item_context,
            )
            continue
        except (ApiError, requests.RequestException, OSError) as exc:
            last_exception = exc
            attempted.append(
                AttemptOutcome(
                    provider=RegistryProviderName(provider_name),
                    reason="network",
                    detail=type(exc).__name__,
                    http_status=getattr(exc, "http_status", None),
                )
            )
            log.warning(
                "registry_provider_fail",
                provider=provider_name,
                capability=capability_name,
                exc_type=type(exc).__name__,
            )
            registry.emit_provider_fallback(
                capability=capability_name,
                from_provider=provider_name,
                reason="network",
                exc_type=type(exc).__name__,
                item=item_context,
            )
            continue
        except Exception as exc:  # noqa: BLE001 — DESIGN §6.2 fallback on unclassified
            # Unclassified provider failure — DESIGN §6.2 promises chain
            # fallback ("first provider that returns a usable result wins"),
            # so record the attempt, emit a ``reason="other"`` fallback for
            # observers, and continue rather than short-circuiting.
            last_exception = exc
            attempted.append(
                AttemptOutcome(
                    provider=RegistryProviderName(provider_name),
                    reason="other",
                    detail=type(exc).__name__,
                )
            )
            log.warning(
                "registry_provider_fail",
                provider=provider_name,
                capability=capability_name,
                exc_type=type(exc).__name__,
            )
            registry.emit_provider_fallback(
                capability=capability_name,
                from_provider=provider_name,
                reason="other",
                exc_type=type(exc).__name__,
                item=item_context,
            )
            continue

        if outcome is None:
            attempted.append(AttemptOutcome(provider=RegistryProviderName(provider_name), reason="empty_result"))
            log.debug(
                "registry_provider_skip",
                provider=provider_name,
                capability=capability_name,
                reason="empty_result",
            )
            registry.emit_provider_fallback(
                capability=capability_name,
                from_provider=provider_name,
                reason="empty_result",
                item=item_context,
            )
            continue

        return outcome

    # Every eligible provider was attempted and none produced a usable result.
    if attempted and any(a.reason in _ERROR_REASONS for a in attempted):
        # At least one attempt errored (the chain actually broke). Emit the
        # exhausted event for observers, then RAISE ``ProviderExhausted`` per
        # DESIGN §6.2. The immediate caller surfaces the original exception's
        # detail in ``result.error`` (ACC-13 contract).
        registry.emit_provider_exhausted(
            capability=capability_name,
            attempted=attempted,
            item=item_context,
        )
        log.error(
            "registry_chain_exhausted",
            capability=capability_name,
            attempted=[(a.provider, a.reason) for a in attempted],
            item=item_context,
        )
        raise ProviderExhausted(
            capability=capability,
            attempted=attempted,
            item_context=item_context,
            last_exception=last_exception,
        )
    # Empty chain, all providers filtered out, or every attempt was an
    # ``empty_result`` → legacy "no confident match" path. The caller branches
    # on the ``None`` return.
    return None
