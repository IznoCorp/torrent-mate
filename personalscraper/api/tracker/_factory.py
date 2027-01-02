"""Config-driven factory for TrackerRegistry — tracker-wiring RP5a.

Builds a live :class:`TrackerRegistry` from ``TrackerConfig`` at the
composition-root boundary, mirroring ``api/torrent/_factory.py``.
Design: tracker-wiring §Components.1.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, cast

from personalscraper.api._activation import PROVIDER_CREDS
from personalscraper.api.tracker._contracts import AccountStatsReadable, TorrentSearchable, TrackerConstructible
from personalscraper.api.tracker._errors import TrackerConfigError, TrackerConfigIssue
from personalscraper.api.tracker._registry import OutcomeCallback, TrackerRegistry
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.transport._policy import CircuitPolicy, RetryPolicy
    from personalscraper.conf.models.api_config import RankingConfig, TrackerConfig, TrackerProviderConfig
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger("api.tracker.factory")

_TRACKER_CLASSES: dict[str, str] = {
    "c411": "personalscraper.api.tracker.c411:C411Client",
    "draupnirr": "personalscraper.api.tracker.draupnirr:DraupnirrClient",
    "v3x": "personalscraper.api.tracker.v3x:V3xClient",
    "digitalcore": "personalscraper.api.tracker.digitalcore:DigitalCoreClient",
}


def _resolve_tracker_class(name: str) -> type:
    """Import and return the tracker client class for *name*.

    Args:
        name: Tracker name key (e.g. ``"c411"``).

    Returns:
        The concrete client class.
    """
    dotted = _TRACKER_CLASSES[name]
    module_path, _, class_name = dotted.partition(":")
    module = importlib.import_module(module_path)
    return getattr(module, class_name)  # type: ignore[no-any-return]


def publishes_account_stats(name: str) -> bool:
    """Say whether a tracker's client claims :class:`AccountStatsReadable`, without building one.

    The roster asks it for a tracker with no reading, to tell a tracker that publishes no account (digitalcore: no
    statistics endpoint for a normal key) from one whose read has not landed or was refused.

    Args:
        name: Tracker name key (e.g. ``"c411"``).

    Returns:
        ``True`` when the client class reads the account; ``False`` when it does not, or has no implementation.
    """
    return name in _TRACKER_CLASSES and issubclass(_resolve_tracker_class(name), AccountStatsReadable)


def _build_client(
    name: str,
    provider_cfg: TrackerProviderConfig,
    *,
    env: Mapping[str, str],
    event_bus: EventBus,
    retry: RetryPolicy | None = None,
) -> tuple[TorrentSearchable | None, TrackerConfigIssue | None]:
    """Build one tracker's client from its provider config and the env, or say why it cannot be built.

    Ignores ``provider_cfg.enabled``: whether to build is the caller's decision.

    Args:
        name: Tracker name key (e.g. ``"c411"``).
        provider_cfg: The tracker's ``tracker.providers`` entry.
        env: Credential source.
        event_bus: In-process event bus forwarded to the client's ``HttpTransport``.
        retry: The attempts its calls get; ``None`` keeps the tracker's own.

    Returns:
        ``(client, None)`` when built, ``(None, issue)`` with the error-severity issue otherwise (missing
        credentials, no client implementation, a client that is not searchable).
    """
    required = PROVIDER_CREDS.get(name, [])
    missing = [k for k in required if not env.get(k)]
    if missing:
        return None, TrackerConfigIssue(
            severity="error",
            code="missing_credentials",
            provider=name,
            message=f"Tracker {name!r} enabled but missing: {', '.join(missing)}",
        )

    if name not in _TRACKER_CLASSES:
        return None, TrackerConfigIssue(
            severity="error",
            code="unknown_provider",
            provider=name,
            message=f"Tracker {name!r} enabled but has no client implementation.",
        )

    client_cls = _resolve_tracker_class(name)
    # Uniform construction contract (TrackerConstructible.from_env): every
    # tracker builds itself from resolved env creds + its provider config.
    # No provider-name literal, no cred-style branch — every current tracker
    # (c411, v3x…) is api-key style and builds a single-key transport
    # eagerly. The contract also covers a login-style tracker that would
    # self-build its authed transport lazily and read extra options off
    # provider_cfg; none is wired today.
    client = cast("type[TrackerConstructible]", client_cls).from_env(
        env=env,
        event_bus=event_bus,
        required=required,
        provider_cfg=provider_cfg,
        retry=retry,
    )

    if not isinstance(client, TorrentSearchable):
        return None, TrackerConfigIssue(
            severity="error",
            code="protocol_mismatch",
            provider=name,
            message=f"Built client for {name!r} does not satisfy TorrentSearchable.",
        )
    return client, None


def build_tracker_client(
    name: str,
    tracker_config: TrackerConfig,
    *,
    event_bus: EventBus,
    env: Mapping[str, str] | None = None,
    retry: RetryPolicy | None = None,
) -> TorrentSearchable:
    """Build ONE fresh tracker client, whatever the config's ``enabled`` says (K5 health probe, activation).

    The probe of a tracker the engine switched off for a failure, and the one made before the operator switches a
    tracker on, both need a client the registry does not hold: a fresh one, with its own transport and breaker.

    Args:
        name: Tracker name key (e.g. ``"c411"``).
        tracker_config: Parsed ``tracker.json5`` config.
        event_bus: In-process event bus forwarded to the client's ``HttpTransport``.
        env: Credential source. Defaults to ``os.environ``; injectable for tests.
        retry: The attempts its calls get; ``None`` keeps the tracker's own. One made inside a request gets one.

    Returns:
        The built client.

    Raises:
        TrackerConfigError: The tracker is not in ``tracker.providers``, its credential is missing, it has no
            client implementation, or its client is not searchable.
    """
    if env is None:
        env = os.environ
    provider_cfg = tracker_config.providers.get(name)
    if provider_cfg is None:
        raise TrackerConfigError(
            [
                TrackerConfigIssue(
                    severity="error",
                    code="unknown_provider",
                    provider=name,
                    message=f"Tracker {name!r} is not present in tracker.providers.",
                )
            ]
        )
    client, issue = _build_client(name, provider_cfg, env=env, event_bus=event_bus, retry=retry)
    if client is None:
        assert issue is not None  # noqa: S101 — _build_client returns an issue exactly when it builds nothing
        raise TrackerConfigError([issue])
    return client


def build_tracker_registry(
    tracker_config: TrackerConfig,
    ranking: RankingConfig,
    *,
    settings: Settings,
    event_bus: EventBus,
    cb_policy: CircuitPolicy,
    env: Mapping[str, str] | None = None,
    health: Callable[[str], bool] | None = None,
    on_outcome: OutcomeCallback | None = None,
) -> TrackerRegistry:
    """Build a live TrackerRegistry from config, at parity with the metadata registry.

    Args:
        tracker_config: Parsed ``tracker.json5`` config.
        ranking: Ranking config applied to merged search results.
        settings: Pydantic env-var settings (passed for API parity; tracker
            credentials are resolved from ``env``, not ``settings`` fields).
        event_bus: In-process event bus forwarded to each ``HttpTransport``.
        cb_policy: Circuit-breaker policy. Reserved for future circuit-wiring;
            the tracker clients' ``policy()`` does not accept a ``circuit=``
            argument yet (unlike the metadata clients), so it is not threaded
            into the transports in this phase.
        env: Credential source. Defaults to ``os.environ``; injectable for tests.
        health: Answers ``True`` for a tracker the engine switched off for a failure
            (``TrackerHealth.disabled``, from ``tracker_health``); such a tracker is skipped like one with
            ``enabled: false``, before its credentials are looked at; the registry is given the same callable and
            asks it again at every search. ``None`` (the default) is today's path: nothing is skipped for a failure.
        on_outcome: The registry's per-search outcome callback (``TrackerHealth.on_search_outcome``);
            ``None`` records nothing.

    Returns:
        A populated :class:`TrackerRegistry`.

    Raises:
        TrackerConfigError: Any error-severity issue found during validation.
    """
    if env is None:
        env = os.environ

    issues: list[TrackerConfigIssue] = []
    built: dict[str, TorrentSearchable] = {}
    unbuilt_for_failure: list[str] = []

    # Step 1: resolve enabled trackers; collect errors for missing creds.
    for name, provider_cfg in tracker_config.providers.items():
        if not provider_cfg.enabled:
            continue

        if health is not None and health(name):
            log.warning("tracker_disabled_by_failure", provider=name)
            unbuilt_for_failure.append(name)
            continue

        client, issue = _build_client(name, provider_cfg, env=env, event_bus=event_bus)
        if issue is not None:
            issues.append(issue)
            continue
        assert client is not None  # noqa: S101 — _build_client returns an issue exactly when it builds nothing

        built[name] = client

    # Step 2: unknown_provider — names in priority absent from providers.
    # priority_by_media_type unknown names are already rejected at config-load
    # by TrackerConfig._validate_priority_by_media_type.
    known_providers = set(tracker_config.providers)
    priority_names: set[str] = set(tracker_config.priority)
    for names_list in tracker_config.priority_by_media_type.values():
        priority_names.update(names_list)
    for name in sorted(set(tracker_config.priority) - known_providers):
        issues.append(
            TrackerConfigIssue(
                severity="error",
                code="unknown_provider",
                provider=name,
                message=f"Priority references {name!r} not present in tracker.providers.",
            )
        )

    # Step 3: disabled_in_priority warning — only when ≥1 tracker active.
    if built:
        disabled_names = {n for n, c in tracker_config.providers.items() if not c.enabled}
        for name in sorted(priority_names & disabled_names & known_providers):
            issues.append(
                TrackerConfigIssue(
                    severity="warning",
                    code="disabled_in_priority",
                    provider=name,
                    message=f"Tracker {name!r} in priority but disabled; will be skipped.",
                )
            )

    # Step 4: raise on errors; log warnings; return registry.
    error_issues = [i for i in issues if i.severity == "error"]
    if error_issues:
        raise TrackerConfigError(error_issues)

    for issue in issues:
        log.warning("tracker_boot_warning", code=issue.code, provider=issue.provider, message=issue.message)

    # An enabled tracker the list leaves out is searched after the listed ones, in the file's order: the
    # list orders trackers, it never switches one off (``enabled: false`` does). Said once at boot.
    unlisted = [name for name in built if name not in tracker_config.priority]
    if unlisted:
        log.warning("tracker_unlisted_in_priority", trackers=unlisted, message=f"searched last: {', '.join(unlisted)}")

    log.info("tracker_registry_built", active_trackers=list(built), total=len(built))
    return TrackerRegistry(
        trackers=built,
        priority=[*tracker_config.priority, *unlisted],
        ranking=ranking,
        priority_by_media_type=tracker_config.priority_by_media_type or None,
        on_outcome=on_outcome,
        health=health,
        unbuilt_for_failure=unbuilt_for_failure,
    )


__all__ = ["build_tracker_client", "build_tracker_registry", "publishes_account_stats"]
