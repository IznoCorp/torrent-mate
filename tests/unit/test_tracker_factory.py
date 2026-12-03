"""Unit tests for build_tracker_registry — tracker-wiring RP5a.

All I/O mocked (HttpTransport patched). Part A: error cases and silent boot.
Part B (phase-03b): warning case, severity split, happy path.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.tracker._errors import TrackerConfigError
from personalscraper.api.tracker._factory import build_tracker_client, build_tracker_registry
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.api.transport._policy import CircuitPolicy
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.core.event_bus import EventBus

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _ranking() -> RankingConfig:
    """Return a default RankingConfig for test boots."""
    return RankingConfig()


def _policy() -> CircuitPolicy:
    """Return a low-cooldown CircuitPolicy for test boots."""
    return CircuitPolicy(failure_threshold=5, cooldown_seconds=1.0)


def _settings() -> MagicMock:
    """Return a MagicMock stand-in for Settings."""
    return MagicMock()


def _cfg(providers: dict[str, bool], priority: list[str] | None = None) -> TrackerConfig:
    """Build a TrackerConfig from enabled flags with optional priority list."""
    return TrackerConfig(
        providers={k: TrackerProviderConfig(enabled=v) for k, v in providers.items()},
        priority=priority if priority is not None else list(providers),
    )


def _env(*names: str) -> dict[str, str]:
    """Build a fake env dict with one fake value per key name."""
    return {n: f"fake_{n}" for n in names}


# ---------------------------------------------------------------------------
# Stub clients
# ---------------------------------------------------------------------------


class _StubSearchable:
    """Forward stub for phase 3b happy-path tests — kept here as a shared helper."""

    provider_name: str = "stub"

    @classmethod
    def policy(cls, api_key: str) -> MagicMock:
        """Return a MagicMock transport policy."""
        return MagicMock()

    @classmethod
    def from_env(cls, *, env: Any, event_bus: Any, required: Any, provider_cfg: Any) -> _StubSearchable:
        """Build the stub via the uniform TrackerConstructible.from_env contract."""
        return cls(MagicMock())

    def __init__(self, transport: Any) -> None:
        """Initialise with a transport instance.

        Args:
            transport: The transport layer (mocked in tests).
        """
        self._transport = transport

    def search(self, query: str, media_type: Any = None, year: int | None = None) -> list[Any]:
        """Return an empty result list (stub)."""
        return []


class _NotSearchable:
    """Stub client that does NOT implement TorrentSearchable."""

    provider_name: str = "bad"

    @classmethod
    def policy(cls, api_key: str) -> MagicMock:
        """Return a MagicMock transport policy."""
        return MagicMock()

    @classmethod
    def from_env(cls, *, env: Any, event_bus: Any, required: Any, provider_cfg: Any) -> _NotSearchable:
        """Build the stub via the uniform from_env contract (still fails TorrentSearchable)."""
        return cls(MagicMock())

    def __init__(self, transport: Any) -> None:
        """Initialise with a transport instance.

        Args:
            transport: The transport layer (mocked in tests).
        """
        self._transport = transport


# ---------------------------------------------------------------------------
# Error: missing_credentials
# ---------------------------------------------------------------------------


class TestMissingCredentials:
    """Tests for the missing_credentials error code."""

    def test_enabled_tracker_no_key_raises(self) -> None:
        """A tracker enabled without its API key must raise TrackerConfigError."""
        cfg = _cfg({"tr4ker": True}, priority=["tr4ker"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        codes = [i.code for i in exc_info.value.issues]
        assert "missing_credentials" in codes

    def test_error_names_the_provider(self) -> None:
        """The error issue must mention the provider that was missing credentials."""
        cfg = _cfg({"tr4ker": True}, priority=["tr4ker"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        providers = [i.provider for i in exc_info.value.issues]
        assert "tr4ker" in providers

    def test_error_names_the_missing_key(self) -> None:
        """The error message must name the missing env var."""
        cfg = _cfg({"c411": True}, priority=["c411"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        assert any("C411_API_KEY" in i.message for i in exc_info.value.issues)


# ---------------------------------------------------------------------------
# Error: unknown_provider (name in priority absent from providers)
# ---------------------------------------------------------------------------


class TestUnknownProvider:
    """Tests for the unknown_provider error code."""

    def test_ghost_in_priority_raises(self) -> None:
        """A name in priority that is absent from providers must raise TrackerConfigError."""
        cfg = TrackerConfig(
            providers={"tr4ker": TrackerProviderConfig(enabled=False)},
            priority=["tr4ker", "ghost"],
        )

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        codes = [i.code for i in exc_info.value.issues]
        assert "unknown_provider" in codes
        providers = [i.provider for i in exc_info.value.issues]
        assert "ghost" in providers


# ---------------------------------------------------------------------------
# Error: protocol_mismatch
# ---------------------------------------------------------------------------


class TestProtocolMismatch:
    """Tests for the protocol_mismatch error code."""

    def test_non_searchable_client_raises(self) -> None:
        """A client that fails isinstance(client, TorrentSearchable) must raise."""
        cfg = _cfg({"tr4ker": True}, priority=["tr4ker"])

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"tr4ker": "tests.unit.test_tracker_factory:_NotSearchable"},
            ),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            with pytest.raises(TrackerConfigError) as exc_info:
                build_tracker_registry(
                    cfg,
                    _ranking(),
                    settings=_settings(),
                    event_bus=EventBus(),
                    cb_policy=_policy(),
                    env=_env("TR4KER_API_KEY"),
                )

        codes = [i.code for i in exc_info.value.issues]
        assert "protocol_mismatch" in codes


# ---------------------------------------------------------------------------
# All-disabled: silent boot, empty registry
# ---------------------------------------------------------------------------


class TestAllDisabled:
    """Tests for the all-disabled silent-boot case."""

    def test_all_disabled_returns_empty_registry(self) -> None:
        """When all trackers are disabled, an empty TrackerRegistry is returned."""
        cfg = _cfg({"tr4ker": False, "c411": False}, priority=[])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env={},
        )

        assert isinstance(registry, TrackerRegistry)
        assert registry._trackers == {}

    def test_all_disabled_no_warning_emitted(self, caplog: pytest.LogCaptureFixture) -> None:
        """disabled_in_priority must NOT be emitted when zero trackers are active."""
        cfg = TrackerConfig(
            providers={
                "tr4ker": TrackerProviderConfig(enabled=False),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["tr4ker", "c411"],
        )

        with caplog.at_level("WARNING"):
            registry = build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        assert registry._trackers == {}
        assert "disabled_in_priority" not in caplog.text


# ---------------------------------------------------------------------------
# Warning: disabled_in_priority (non-fatal, only when >=1 active)
# ---------------------------------------------------------------------------


class TestDisabledInPriority:
    """Tests for the disabled_in_priority warning code."""

    def test_disabled_in_priority_does_not_raise(self) -> None:
        """disabled_in_priority is a warning; boot must succeed."""
        cfg = TrackerConfig(
            providers={
                "tr4ker": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["tr4ker", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {
                    "tr4ker": "tests.unit.test_tracker_factory:_StubSearchable",
                    "c411": "tests.unit.test_tracker_factory:_StubSearchable",
                },
            ),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            registry = build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("TR4KER_API_KEY"),
            )

        assert isinstance(registry, TrackerRegistry)
        assert "tr4ker" in registry._trackers
        assert "c411" not in registry._trackers

    def test_disabled_in_priority_only_active_tracker_built(self) -> None:
        """Only the enabled tracker is present in the returned registry."""
        cfg = TrackerConfig(
            providers={
                "tr4ker": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["tr4ker", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"tr4ker": "tests.unit.test_tracker_factory:_StubSearchable"},
            ),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            registry = build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("TR4KER_API_KEY"),
            )

        assert list(registry._trackers) == ["tr4ker"]

    def test_disabled_in_priority_warning_is_emitted(self) -> None:
        """The disabled_in_priority warning IS logged when >=1 tracker is active."""
        cfg = TrackerConfig(
            providers={
                "tr4ker": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["tr4ker", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"tr4ker": "tests.unit.test_tracker_factory:_StubSearchable"},
            ),
            patch("personalscraper.api.transport._http.HttpTransport"),
            patch("personalscraper.api.tracker._factory.log") as mock_log,
        ):
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("TR4KER_API_KEY"),
            )

        warn_codes = [c.kwargs.get("code") for c in mock_log.warning.call_args_list]
        assert "disabled_in_priority" in warn_codes


# ---------------------------------------------------------------------------
# Severity split: error raises, warning does not
# ---------------------------------------------------------------------------


class TestSeveritySplit:
    """Tests confirming error-severity issues raise, warning-severity do not."""

    def test_error_severity_raises_tracker_config_error(self) -> None:
        """Missing key → error severity → TrackerConfigError raised."""
        cfg = _cfg({"tr4ker": True}, priority=["tr4ker"])

        with pytest.raises(TrackerConfigError):
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

    def test_warning_severity_does_not_raise(self) -> None:
        """disabled_in_priority → warning severity → no exception."""
        cfg = TrackerConfig(
            providers={
                "tr4ker": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["tr4ker", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"tr4ker": "tests.unit.test_tracker_factory:_StubSearchable"},
            ),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            # Must not raise:
            registry = build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("TR4KER_API_KEY"),
            )

        assert isinstance(registry, TrackerRegistry)


# ---------------------------------------------------------------------------
# Happy path: 2 enabled + credentialed trackers
# ---------------------------------------------------------------------------


class TestErrorAggregation:
    """Non-vacuous aggregation invariant: the factory never fails fast."""

    def test_multiple_missing_credentials_aggregated(self) -> None:
        """Two enabled, keyless trackers → TrackerConfigError carries BOTH issues."""
        cfg = _cfg({"tr4ker": True, "c411": True}, priority=["tr4ker", "c411"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        issues = exc_info.value.issues
        assert len(issues) == 2
        providers = {i.provider for i in issues}
        assert providers == {"tr4ker", "c411"}


# ---------------------------------------------------------------------------
# Happy path: 2 enabled + credentialed trackers
# ---------------------------------------------------------------------------


class TestHappyPath:
    """Tests for the normal, error-free boot path."""

    def test_two_credentialed_trackers_returns_registry_with_both(self) -> None:
        """2 enabled+credentialed trackers → TrackerRegistry with 2 entries."""
        cfg = _cfg({"tr4ker": True, "c411": True}, priority=["tr4ker", "c411"])

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {
                    "tr4ker": "tests.unit.test_tracker_factory:_StubSearchable",
                    "c411": "tests.unit.test_tracker_factory:_StubSearchable",
                },
            ),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            registry = build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("TR4KER_API_KEY", "C411_API_KEY"),
            )

        assert isinstance(registry, TrackerRegistry)
        assert len(registry._trackers) == 2
        assert "tr4ker" in registry._trackers
        assert "c411" in registry._trackers


# ---------------------------------------------------------------------------
# K5 P11: a tracker the engine switched off for a failure
# ---------------------------------------------------------------------------

_STUB_CLASSES = {
    "tr4ker": "tests.unit.test_tracker_factory:_StubSearchable",
    "c411": "tests.unit.test_tracker_factory:_StubSearchable",
}


class TestDisabledByFailure:
    """``health`` answers ``True`` for a tracker ``tracker_health`` holds disabled: the factory does not build it."""

    def _build(self, **kwargs: Any) -> TrackerRegistry:
        """Build the two-tracker registry over stubs, with the given ``health`` / ``on_outcome``."""
        cfg = _cfg({"tr4ker": True, "c411": True}, priority=["tr4ker", "c411"])
        with (
            patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", _STUB_CLASSES),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            return build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("TR4KER_API_KEY", "C411_API_KEY"),
                **kwargs,
            )

    def test_a_tracker_disabled_by_failure_is_not_built(self) -> None:
        """A tracker the health holds off is skipped, as ``enabled: false`` is; the other one is built."""
        asked: list[str] = []

        def health(name: str) -> bool:
            asked.append(name)
            return name == "c411"

        registry = self._build(health=health)

        assert list(registry._trackers) == ["tr4ker"]
        assert sorted(asked) == ["c411", "tr4ker"]

    def test_a_tracker_disabled_in_config_is_never_asked_to_the_health(self) -> None:
        """``enabled: false`` is decided first: the health is asked only about trackers that would be built."""
        asked: list[str] = []
        cfg = _cfg({"tr4ker": True, "c411": False}, priority=["tr4ker", "c411"])
        with (
            patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", _STUB_CLASSES),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("TR4KER_API_KEY", "C411_API_KEY"),
                health=lambda name: asked.append(name) is not None,
            )

        assert asked == ["tr4ker"]

    def test_a_tracker_disabled_by_failure_needs_no_credentials(self) -> None:
        """A tracker off for a failure is skipped before its credentials are looked at: no boot error for it."""
        cfg = _cfg({"tr4ker": True}, priority=["tr4ker"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env={},
            health=lambda name: True,
        )

        assert list(registry._trackers) == []

    def test_without_health_the_path_is_unchanged(self) -> None:
        """``health=None`` (prod's path until the composition passes one): every enabled tracker is built."""
        registry = self._build()

        assert sorted(registry._trackers) == ["c411", "tr4ker"]

    def test_the_health_reaches_the_registry(self) -> None:
        """``health`` is handed to the registry it builds too, so it asks it again at every search."""
        health = MagicMock(return_value=False)

        assert self._build(health=health)._health is health
        assert self._build()._health is None

    def test_the_outcome_callback_reaches_the_registry(self) -> None:
        """``on_outcome`` is handed to the registry it builds (``None`` by default)."""
        callback = MagicMock()

        assert self._build(on_outcome=callback)._on_outcome is callback
        assert self._build()._on_outcome is None


class TestBuildTrackerClient:
    """``build_tracker_client`` builds one fresh client, whatever the config's ``enabled`` says."""

    def test_builds_a_client_for_a_tracker_still_switched_off_in_config(self) -> None:
        """The operator is about to switch it on: the probe needs a client before ``enabled`` is true."""
        cfg = _cfg({"c411": False}, priority=["c411"])

        with (
            patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", _STUB_CLASSES),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            client = build_tracker_client("c411", cfg, event_bus=EventBus(), env=_env("C411_API_KEY"))

        # The factory imports the stub by dotted path: a second copy of this module, so compare by name.
        assert type(client).__name__ == "_StubSearchable"

    def test_a_missing_key_raises_the_config_error(self) -> None:
        """No credential in the env: the same ``missing_credentials`` issue the boot would raise."""
        cfg = _cfg({"c411": True}, priority=["c411"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_client("c411", cfg, event_bus=EventBus(), env={})

        assert [i.code for i in exc_info.value.issues] == ["missing_credentials"]

    def test_a_tracker_the_config_does_not_name_raises_unknown_provider(self) -> None:
        """A name absent from ``tracker.providers`` has no provider config to build from."""
        cfg = _cfg({"c411": True}, priority=["c411"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_client("ghost", cfg, event_bus=EventBus(), env=_env("C411_API_KEY"))

        assert [i.code for i in exc_info.value.issues] == ["unknown_provider"]


# ---------------------------------------------------------------------------
# Regression guard: pre-existing dict-ctor tests still compile
# ---------------------------------------------------------------------------


class TestDictCtorRegressionGuard:
    """Regression guard: the TrackerRegistry direct-ctor path is unchanged."""

    def test_tracker_registry_dict_ctor_unchanged(self) -> None:
        """TrackerRegistry.__init__ signature unchanged — factory layered above it."""
        stub = MagicMock()
        stub.search = MagicMock(return_value=[])
        r = TrackerRegistry(
            trackers={"tr4ker": stub},
            priority=["tr4ker"],
            ranking=RankingConfig(),
            priority_by_media_type={"movie": ["tr4ker"]},
        )
        assert r._priority == ["tr4ker"]
        assert r._priority_by_media_type == {"movie": ["tr4ker"]}


# ---------------------------------------------------------------------------
# TrackerConstructible conformance: every real client exposes from_env
# ---------------------------------------------------------------------------


class TestTrackerConstructibleConformance:
    """Every real tracker client implements the uniform from_env contract.

    The factory dispatches construction UNIFORMLY through
    ``TrackerConstructible.from_env`` (no provider-name literal, no cred-style
    branch). Every concrete client must therefore expose a callable
    ``from_env`` classmethod — a conformance guard so a future client that
    forgets it is caught here rather than at boot.
    """

    def test_all_real_clients_expose_from_env(self) -> None:
        """c411 / tr4ker both expose a callable from_env classmethod."""
        from personalscraper.api.tracker.c411 import C411Client  # noqa: PLC0415
        from personalscraper.api.tracker.tr4ker import Tr4kerClient  # noqa: PLC0415

        for cls in (C411Client, Tr4kerClient):
            assert hasattr(cls, "from_env"), f"{cls.__name__} missing from_env"
            assert callable(cls.from_env)

    def test_tr4ker_resolves_through_the_real_class_map(self) -> None:
        """tr4ker boots end-to-end through the REAL _TRACKER_CLASSES entry.

        No stub substitution: this is the wiring the operator gets once
        TR4KER_API_KEY is in the environment — the factory must import
        ``Tr4kerClient``, build it via the uniform ``from_env`` and expose its
        transport to the grab seam.
        """
        from personalscraper.api.tracker.tr4ker import Tr4kerClient  # noqa: PLC0415

        cfg = _cfg({"c411": True, "tr4ker": True}, priority=["c411", "tr4ker"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env=_env("C411_API_KEY", "TR4KER_API_KEY"),
        )

        assert isinstance(registry._trackers["tr4ker"], Tr4kerClient)
        assert sorted(registry.transports()) == ["c411", "tr4ker"]

    def test_tr4ker_enabled_without_key_fails_boot_loudly(self) -> None:
        """An enabled tr4ker with no API key is a boot ERROR, never a silent skip.

        The tracker factory's contract is fail-loud (parity with
        ``RegistryConfigError``): enabling tr4ker in config while removing
        ``TR4KER_API_KEY`` from the environment breaks boot on purpose, rather
        than quietly searching one tracker short.
        """
        cfg = _cfg({"tr4ker": True}, priority=["tr4ker"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        assert any("TR4KER_API_KEY" in i.message for i in exc_info.value.issues)
        assert [i.code for i in exc_info.value.issues] == ["missing_credentials"]

    def test_draupnirr_resolves_through_the_real_class_map(self) -> None:
        """Draupnirr boots end-to-end through the REAL _TRACKER_CLASSES entry.

        No stub substitution: the factory imports ``DraupnirrClient``, builds it
        via the uniform ``from_env`` and exposes its transport to the grab seam.
        """
        from personalscraper.api.tracker.draupnirr import DraupnirrClient  # noqa: PLC0415

        cfg = _cfg({"c411": True, "draupnirr": True}, priority=["c411", "draupnirr"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env=_env("C411_API_KEY", "DRAUPNIRR_API_KEY"),
        )

        assert isinstance(registry._trackers["draupnirr"], DraupnirrClient)
        assert sorted(registry.transports()) == ["c411", "draupnirr"]

    def test_draupnirr_enabled_without_key_fails_boot_loudly(self) -> None:
        """An enabled draupnirr with no key is a boot ERROR naming DRAUPNIRR_API_KEY, never a silent skip."""
        cfg = _cfg({"draupnirr": True}, priority=["draupnirr"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        assert any("DRAUPNIRR_API_KEY" in i.message for i in exc_info.value.issues)
        assert [i.code for i in exc_info.value.issues] == ["missing_credentials"]

    def test_draupnirr_present_but_disabled_builds_nothing(self) -> None:
        """Shipped inert: named in the config with its key in the env but ``enabled: false`` → not built."""
        cfg = _cfg({"c411": True, "draupnirr": False}, priority=["c411", "draupnirr"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env=_env("C411_API_KEY", "DRAUPNIRR_API_KEY"),
        )

        assert list(registry._trackers) == ["c411"]

    def test_v3x_resolves_through_the_real_class_map(self) -> None:
        """v3x boots end-to-end through the REAL _TRACKER_CLASSES entry.

        No stub substitution: the factory imports ``V3xClient``, builds it via the
        uniform ``from_env`` and exposes its transport to the grab seam.
        """
        from personalscraper.api.tracker.v3x import V3xClient  # noqa: PLC0415

        cfg = _cfg({"c411": True, "v3x": True}, priority=["c411", "v3x"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env=_env("C411_API_KEY", "V3X_API_KEY"),
        )

        assert isinstance(registry._trackers["v3x"], V3xClient)
        assert sorted(registry.transports()) == ["c411", "v3x"]

    def test_v3x_enabled_without_key_fails_boot_loudly(self) -> None:
        """An enabled v3x with no key is a boot ERROR naming V3X_API_KEY, never a silent skip."""
        cfg = _cfg({"v3x": True}, priority=["v3x"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        assert any("V3X_API_KEY" in i.message for i in exc_info.value.issues)
        assert [i.code for i in exc_info.value.issues] == ["missing_credentials"]

    def test_v3x_present_but_disabled_builds_nothing(self) -> None:
        """Shipped inert: named in the config with its key in the env but ``enabled: false`` → not built."""
        cfg = _cfg({"c411": True, "v3x": False}, priority=["c411", "v3x"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env=_env("C411_API_KEY", "V3X_API_KEY"),
        )

        assert list(registry._trackers) == ["c411"]

    def test_digitalcore_resolves_through_the_real_class_map(self) -> None:
        """Digitalcore boots end-to-end through the REAL _TRACKER_CLASSES entry.

        No stub substitution: the factory imports ``DigitalCoreClient``, builds it via the
        uniform ``from_env`` and exposes its transport to the grab seam.
        """
        from personalscraper.api.tracker.digitalcore import DigitalCoreClient  # noqa: PLC0415

        cfg = _cfg({"c411": True, "digitalcore": True}, priority=["c411", "digitalcore"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env=_env("C411_API_KEY", "DIGITALCORE_API_KEY"),
        )

        assert isinstance(registry._trackers["digitalcore"], DigitalCoreClient)
        assert sorted(registry.transports()) == ["c411", "digitalcore"]

    def test_digitalcore_enabled_without_key_fails_boot_loudly(self) -> None:
        """An enabled digitalcore with no key is a boot ERROR naming DIGITALCORE_API_KEY, never a silent skip."""
        cfg = _cfg({"digitalcore": True}, priority=["digitalcore"])

        with pytest.raises(TrackerConfigError) as exc_info:
            build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env={},
            )

        assert any("DIGITALCORE_API_KEY" in i.message for i in exc_info.value.issues)
        assert [i.code for i in exc_info.value.issues] == ["missing_credentials"]

    def test_digitalcore_present_but_disabled_builds_nothing(self) -> None:
        """Shipped inert: named in the config with its key in the env but ``enabled: false`` → not built."""
        cfg = _cfg({"c411": True, "digitalcore": False}, priority=["c411", "digitalcore"])

        registry = build_tracker_registry(
            cfg,
            _ranking(),
            settings=_settings(),
            event_bus=EventBus(),
            cb_policy=_policy(),
            env=_env("C411_API_KEY", "DIGITALCORE_API_KEY"),
        )

        assert list(registry._trackers) == ["c411"]

    def test_api_key_client_from_env_builds_instance(self) -> None:
        """C411Client.from_env builds a real client from a single API key (no network)."""
        from personalscraper.api.tracker.c411 import C411Client  # noqa: PLC0415

        with patch("personalscraper.api.tracker.torznab.HttpTransport") as mock_transport:
            client = C411Client.from_env(
                env={"C411_API_KEY": "secret"},
                event_bus=EventBus(),
                required=["C411_API_KEY"],
                provider_cfg=TrackerProviderConfig(enabled=True),
            )
        assert isinstance(client, C411Client)
        mock_transport.assert_called_once()
