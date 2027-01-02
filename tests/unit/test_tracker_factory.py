"""Unit tests for build_tracker_registry — tracker-wiring RP5a.

All I/O mocked (HttpTransport patched). Part A: error cases and silent boot.
Part B (phase-03b): warning case, severity split, happy path.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api._contracts import MediaType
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
    def from_env(
        cls, *, env: Any, event_bus: Any, required: Any, provider_cfg: Any, retry: Any = None
    ) -> _StubSearchable:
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
    def from_env(
        cls, *, env: Any, event_bus: Any, required: Any, provider_cfg: Any, retry: Any = None
    ) -> _NotSearchable:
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

        codes = [i.code for i in exc_info.value.issues]
        assert "missing_credentials" in codes

    def test_error_names_the_provider(self) -> None:
        """The error issue must mention the provider that was missing credentials."""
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

        providers = [i.provider for i in exc_info.value.issues]
        assert "draupnirr" in providers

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
            providers={"draupnirr": TrackerProviderConfig(enabled=False)},
            priority=["draupnirr", "ghost"],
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
        cfg = _cfg({"draupnirr": True}, priority=["draupnirr"])

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"draupnirr": "tests.unit.test_tracker_factory:_NotSearchable"},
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
                    env=_env("DRAUPNIRR_API_KEY"),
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
        cfg = _cfg({"draupnirr": False, "c411": False}, priority=[])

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
                "draupnirr": TrackerProviderConfig(enabled=False),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["draupnirr", "c411"],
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
                "draupnirr": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["draupnirr", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {
                    "draupnirr": "tests.unit.test_tracker_factory:_StubSearchable",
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
                env=_env("DRAUPNIRR_API_KEY"),
            )

        assert isinstance(registry, TrackerRegistry)
        assert "draupnirr" in registry._trackers
        assert "c411" not in registry._trackers

    def test_disabled_in_priority_only_active_tracker_built(self) -> None:
        """Only the enabled tracker is present in the returned registry."""
        cfg = TrackerConfig(
            providers={
                "draupnirr": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["draupnirr", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"draupnirr": "tests.unit.test_tracker_factory:_StubSearchable"},
            ),
            patch("personalscraper.api.transport._http.HttpTransport"),
        ):
            registry = build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("DRAUPNIRR_API_KEY"),
            )

        assert list(registry._trackers) == ["draupnirr"]

    def test_disabled_in_priority_warning_is_emitted(self) -> None:
        """The disabled_in_priority warning IS logged when >=1 tracker is active."""
        cfg = TrackerConfig(
            providers={
                "draupnirr": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["draupnirr", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"draupnirr": "tests.unit.test_tracker_factory:_StubSearchable"},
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
                env=_env("DRAUPNIRR_API_KEY"),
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
        cfg = _cfg({"draupnirr": True}, priority=["draupnirr"])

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
                "draupnirr": TrackerProviderConfig(enabled=True),
                "c411": TrackerProviderConfig(enabled=False),
            },
            priority=["draupnirr", "c411"],
        )

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {"draupnirr": "tests.unit.test_tracker_factory:_StubSearchable"},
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
                env=_env("DRAUPNIRR_API_KEY"),
            )

        assert isinstance(registry, TrackerRegistry)


# ---------------------------------------------------------------------------
# Happy path: 2 enabled + credentialed trackers
# ---------------------------------------------------------------------------


class TestErrorAggregation:
    """Non-vacuous aggregation invariant: the factory never fails fast."""

    def test_multiple_missing_credentials_aggregated(self) -> None:
        """Two enabled, keyless trackers → TrackerConfigError carries BOTH issues."""
        cfg = _cfg({"draupnirr": True, "c411": True}, priority=["draupnirr", "c411"])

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
        assert providers == {"draupnirr", "c411"}


# ---------------------------------------------------------------------------
# Happy path: 2 enabled + credentialed trackers
# ---------------------------------------------------------------------------


class TestHappyPath:
    """Tests for the normal, error-free boot path."""

    def test_two_credentialed_trackers_returns_registry_with_both(self) -> None:
        """2 enabled+credentialed trackers → TrackerRegistry with 2 entries."""
        cfg = _cfg({"draupnirr": True, "c411": True}, priority=["draupnirr", "c411"])

        with (
            patch(
                "personalscraper.api.tracker._factory._TRACKER_CLASSES",
                {
                    "draupnirr": "tests.unit.test_tracker_factory:_StubSearchable",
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
                env=_env("DRAUPNIRR_API_KEY", "C411_API_KEY"),
            )

        assert isinstance(registry, TrackerRegistry)
        assert len(registry._trackers) == 2
        assert "draupnirr" in registry._trackers
        assert "c411" in registry._trackers


# ---------------------------------------------------------------------------
# K5 P11: a tracker the engine switched off for a failure
# ---------------------------------------------------------------------------

_STUB_CLASSES = {
    "draupnirr": "tests.unit.test_tracker_factory:_StubSearchable",
    "c411": "tests.unit.test_tracker_factory:_StubSearchable",
}


class TestDisabledByFailure:
    """``health`` answers ``True`` for a tracker ``tracker_health`` holds disabled: the factory does not build it."""

    def _build(self, **kwargs: Any) -> TrackerRegistry:
        """Build the two-tracker registry over stubs, with the given ``health`` / ``on_outcome``."""
        cfg = _cfg({"draupnirr": True, "c411": True}, priority=["draupnirr", "c411"])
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
                env=_env("DRAUPNIRR_API_KEY", "C411_API_KEY"),
                **kwargs,
            )

    def test_a_tracker_disabled_by_failure_is_not_built(self) -> None:
        """A tracker the health holds off is skipped, as ``enabled: false`` is; the other one is built."""
        asked: list[str] = []

        def health(name: str) -> bool:
            asked.append(name)
            return name == "c411"

        registry = self._build(health=health)

        assert list(registry._trackers) == ["draupnirr"]
        assert sorted(asked) == ["c411", "draupnirr"]

    def test_a_tracker_disabled_in_config_is_never_asked_to_the_health(self) -> None:
        """``enabled: false`` is decided first: the health is asked only about trackers that would be built."""
        asked: list[str] = []
        cfg = _cfg({"draupnirr": True, "c411": False}, priority=["draupnirr", "c411"])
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
                env=_env("DRAUPNIRR_API_KEY", "C411_API_KEY"),
                health=lambda name: asked.append(name) is not None,
            )

        assert asked == ["draupnirr"]

    def test_a_tracker_disabled_by_failure_needs_no_credentials(self) -> None:
        """A tracker off for a failure is skipped before its credentials are looked at: no boot error for it."""
        cfg = _cfg({"draupnirr": True}, priority=["draupnirr"])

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

    def test_a_tracker_off_at_boot_is_named_held_off_by_every_search(self) -> None:
        """Row 709: a process started after the switch-off has no client for the tracker, and still names it.

        A fresh pass builds its registry with the tracker already off: the search asked one tracker of the
        two enabled, so an empty answer is a search read in part, never a concluded miss.
        """
        registry = self._build(health=lambda name: name == "c411")

        outcome = registry.search_candidates("Test Show S01E03", MediaType.TV, None)

        assert outcome.queried_names == ["draupnirr"]
        assert outcome.held_off_names == ["c411"]
        assert outcome.partly_unread is True

    def test_without_health_the_path_is_unchanged(self) -> None:
        """``health=None`` (prod's path until the composition passes one): every enabled tracker is built."""
        registry = self._build()

        assert sorted(registry._trackers) == ["c411", "draupnirr"]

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


class TestEnabledTrackerAbsentFromPriority:
    """An enabled tracker missing from ``priority`` is searched after the listed ones, and the boot says so."""

    def _build(self, caplog: pytest.LogCaptureFixture) -> TrackerRegistry:
        """Build a registry whose file order is c411, draupnirr, ygg with only ``draupnirr`` listed."""
        classes = {**_STUB_CLASSES, "ygg": "tests.unit.test_tracker_factory:_StubSearchable"}
        cfg = _cfg({"c411": True, "draupnirr": True, "ygg": True}, priority=["draupnirr"])
        with (
            patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", classes),
            patch("personalscraper.api.transport._http.HttpTransport"),
            caplog.at_level("WARNING"),
        ):
            return build_tracker_registry(
                cfg,
                _ranking(),
                settings=_settings(),
                event_bus=EventBus(),
                cb_policy=_policy(),
                env=_env("DRAUPNIRR_API_KEY", "C411_API_KEY", "YGG_API_KEY"),
            )

    def test_unlisted_trackers_are_searched_after_the_listed_ones_in_file_order(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The listed tracker comes first; the unlisted ones follow in the order of ``providers``."""
        registry = self._build(caplog)

        assert registry._priority_for(None) == ["draupnirr", "c411", "ygg"]
        assert registry.queryable_for("movie") == {"draupnirr", "c411", "ygg"}

    def test_the_boot_names_the_unlisted_trackers_on_one_line(self, caplog: pytest.LogCaptureFixture) -> None:
        """One log line carries the names of the trackers the priority list left out."""
        self._build(caplog)

        lines = [r.getMessage() for r in caplog.records if "tracker_unlisted_in_priority" in r.getMessage()]
        assert len(lines) == 1
        assert "c411" in lines[0]
        assert "ygg" in lines[0]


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
            trackers={"draupnirr": stub},
            priority=["draupnirr"],
            ranking=RankingConfig(),
            priority_by_media_type={"movie": ["draupnirr"]},
        )
        assert r._priority == ["draupnirr"]
        assert r._priority_by_media_type == {"movie": ["draupnirr"]}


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
        """C411 / draupnirr both expose a callable from_env classmethod."""
        from personalscraper.api.tracker.c411 import C411Client  # noqa: PLC0415
        from personalscraper.api.tracker.draupnirr import DraupnirrClient  # noqa: PLC0415

        for cls in (C411Client, DraupnirrClient):
            assert hasattr(cls, "from_env"), f"{cls.__name__} missing from_env"
            assert callable(cls.from_env)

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
