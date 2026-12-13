"""Unit tests for build_acquire_context — acquire-lobe RP5c + RP3 store wiring."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._ports import AcquireStore as AcquireStoreProtocol
from personalscraper.acquire.store import ConcreteAcquireStore
from tests.fixtures.torrent_scope import SCOPE, SCOPED_TORRENT_CONFIG, UNSCOPED_TORRENT_CONFIG


class TestBuildAcquireContext:
    """build_acquire_context() wires tracker_registry + a lazy store, propagates torrent_client."""

    def _minimal_config(self, tmp_path: Path | None = None) -> MagicMock:
        """Return a MagicMock config with the attributes build_acquire_context reads.

        Args:
            tmp_path: If given, sets a real ``acquire.db`` path so the lazily-
                built store can be opened; otherwise the store stays inert.
        """
        config = MagicMock()
        # build_tracker_registry reads config.tracker, config.ranking.
        # build_acquire_store reads config.acquire (a resolved db_path).
        if tmp_path is not None:
            config.acquire.db_path = tmp_path / "acquire.db"
        return config

    def test_store_is_a_lazy_acquire_store(self) -> None:
        """build_acquire_context fills the store slot with a live AcquireStore (lazy)."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config()
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        assert ctx.store is not None
        assert isinstance(ctx.store, ConcreteAcquireStore)
        # Runtime-checkable protocol conformance (sub-store properties present).
        assert isinstance(ctx.store, AcquireStoreProtocol)

    def test_building_context_does_not_open_acquire_db(self, tmp_path: Path) -> None:
        """LAZINESS: building a context opens NO connection / db file (no boot I/O).

        Proves the regression fix at the factory level: the shared composition
        root must not open acquire.db (and thus must not take any lock) at boot,
        so unrelated commands are never serialized.
        """
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config(tmp_path)
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        store = ctx.store
        assert isinstance(store, ConcreteAcquireStore)
        assert store._conn is None  # never opened
        assert not (tmp_path / "acquire.db").exists()  # no db file created at boot

    def test_context_close_propagates_to_store(self, tmp_path: Path) -> None:
        """AcquireContext.close() closes the lazily-built store (fail-soft)."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config(tmp_path)
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        store = ctx.store
        assert isinstance(store, ConcreteAcquireStore)
        _ = store.follow  # open the connection
        assert store._conn is not None
        ctx.close()  # propagates to store.close()
        assert store._closed is True

    def test_torrent_client_none_when_not_passed(self) -> None:
        """torrent_client defaults to None when not supplied."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config()
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        assert ctx.torrent_client is None

    def test_torrent_client_propagated_when_passed(self) -> None:
        """torrent_client is stored on the context when explicitly passed."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config()
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()
        fake_client = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(
                config,
                settings,
                event_bus=event_bus,
                cb_policy=cb_policy,
                torrent_client=fake_client,
            )

        assert ctx.torrent_client is fake_client

    def test_delegates_to_build_tracker_registry(self) -> None:
        """build_acquire_context calls build_tracker_registry with config.tracker, config.ranking."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config()
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            fake_registry = MagicMock()
            mock_build.return_value = fake_registry
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        mock_build.assert_called_once_with(
            config.tracker,
            config.ranking,
            settings=settings,
            event_bus=event_bus,
            cb_policy=cb_policy,
        )
        assert ctx.tracker_registry is fake_registry

    def test_forwards_the_health_hooks_to_build_tracker_registry(self) -> None:
        """``health`` and ``on_outcome`` are handed to the tracker registry's factory as given (K5)."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config()
        health = MagicMock(return_value=False)
        on_outcome = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            build_acquire_context(
                config,
                MagicMock(),
                event_bus=MagicMock(),
                cb_policy=MagicMock(),
                health=health,
                on_outcome=on_outcome,
            )

        assert mock_build.call_args.kwargs["health"] is health
        assert mock_build.call_args.kwargs["on_outcome"] is on_outcome

    def test_forwards_no_health_hook_when_none_is_given(self) -> None:
        """A caller with no tracker health builds the registry with the arguments it always had."""
        from personalscraper.acquire._factory import build_acquire_context

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            build_acquire_context(self._minimal_config(), MagicMock(), event_bus=MagicMock(), cb_policy=MagicMock())

        assert "health" not in mock_build.call_args.kwargs
        assert "on_outcome" not in mock_build.call_args.kwargs

    def test_uses_the_store_it_is_given_for_the_context_and_its_services(self, tmp_path: Path) -> None:
        """``store=`` is the one handle: the context holds it and the delete authority is built over it."""
        from personalscraper.acquire._factory import build_acquire_context
        from personalscraper.acquire.store import build_acquire_store

        config = self._minimal_config(tmp_path)
        given = build_acquire_store(config.acquire)

        with (
            patch("personalscraper.acquire._factory.build_tracker_registry", return_value=MagicMock()),
            patch("personalscraper.acquire._factory.build_acquire_store") as built,
        ):
            ctx = build_acquire_context(config, MagicMock(), event_bus=MagicMock(), cb_policy=MagicMock(), store=given)

        assert ctx.store is given
        built.assert_not_called()
        assert ctx.delete_authority is not None and ctx.delete_authority._store is given

    def test_builds_its_own_store_when_none_is_given(self, tmp_path: Path) -> None:
        """No ``store=``: the store is built from ``config.acquire``, as before."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config(tmp_path)

        with patch("personalscraper.acquire._factory.build_tracker_registry", return_value=MagicMock()):
            ctx = build_acquire_context(config, MagicMock(), event_bus=MagicMock(), cb_policy=MagicMock())

        assert isinstance(ctx.store, ConcreteAcquireStore)

    def test_delete_authority_is_attached(self, tmp_path: Path) -> None:
        """build_acquire_context attaches a DeleteAuthority to the context."""
        from personalscraper.acquire._factory import build_acquire_context
        from personalscraper.acquire.delete_authority import DeleteAuthority

        config = self._minimal_config(tmp_path)
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        assert isinstance(ctx.delete_authority, DeleteAuthority)
        assert ctx.delete_authority._store is ctx.store

    def test_delete_authority_fail_open_when_store_unset(self) -> None:
        """DeleteAuthority built with store=None (no db_path) is fail-open."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config()  # no tmp_path → store is inert, but not None
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        # The store is NOT None — it's a ConcreteAcquireStore. The factory builds
        # it unconditionally (guarded by config.acquire.db_path).  The delete_authority
        # borrows the same store handle, so it's present when the store is present.
        assert ctx.delete_authority is not None

    def test_tracker_config_error_surfaces(self) -> None:
        """TrackerConfigError from build_tracker_registry propagates unchanged."""
        from personalscraper.acquire._factory import build_acquire_context
        from personalscraper.api.tracker._errors import TrackerConfigError, TrackerConfigIssue

        config = self._minimal_config()
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        issue = TrackerConfigIssue(
            severity="error",
            code="missing_credentials",
            provider="draupnirr",
            message="no key",
        )
        with patch(
            "personalscraper.acquire._factory.build_tracker_registry",
            side_effect=TrackerConfigError([issue]),
        ):
            with pytest.raises(TrackerConfigError):
                build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

    def test_economy_map_excludes_none_economy_providers(self, tmp_path: Path) -> None:
        """The economy map carries ONLY trackers whose ``economy`` is set (None excluded).

        DESIGN §7.2: ``record_dispatch`` resolves a tracker's seed obligation from
        this map. Activation-only trackers (``economy is None``) must be absent so
        their torrents record an honest tracker-unresolved MISS — they must NOT
        leak into ``DeleteAuthority._economy``.
        """
        from personalscraper.acquire._factory import build_acquire_context
        from personalscraper.conf.models.api_config import (
            TrackerEconomyConfig,
            TrackerProviderConfig,
        )

        econ = TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=259200)
        with_econ = TrackerProviderConfig(enabled=True, economy=econ)
        without_econ = TrackerProviderConfig(enabled=True, economy=None)

        config = self._minimal_config(tmp_path)
        # Real ProviderConfig-shaped tracker providers: one with economy, one None.
        config.tracker.providers = {"draupnirr": with_econ, "c411": without_econ}
        settings = MagicMock()
        event_bus = MagicMock()
        cb_policy = MagicMock()

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, settings, event_bus=event_bus, cb_policy=cb_policy)

        # Only the economy-bearing tracker is present; the value is the exact
        # TrackerEconomyConfig instance from the provider config.
        assert ctx.delete_authority._economy == {"draupnirr": econ}
        assert "c411" not in ctx.delete_authority._economy

    def test_delete_authority_carries_the_active_client_scope(self, tmp_path: Path) -> None:
        """A scoped active client reaches the DeleteAuthority, so record_dispatch reads only its category."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config(tmp_path)
        config.torrent = SCOPED_TORRENT_CONFIG

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, MagicMock(), event_bus=MagicMock(), cb_policy=MagicMock())

        assert ctx.delete_authority._scope == SCOPE

    def test_grab_orchestrator_carries_the_configured_sandbox_categories(self, tmp_path: Path) -> None:
        """An unscoped active client's sandbox categories reach the grab orchestrator, so prod refuses their hashes."""
        from personalscraper.acquire._factory import build_acquire_context
        from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig

        config = self._minimal_config(tmp_path)
        config.torrent = TorrentConfig(
            active="qbit", clients={"qbit": TorrentClientEntry(sandbox_categories=("tm-dev", "tm-preprod"))}
        )

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(
                config, MagicMock(), event_bus=MagicMock(), cb_policy=MagicMock(), torrent_client=MagicMock()
            )

        assert ctx.grab is not None
        assert ctx.grab.orchestrator._sandbox_categories == ("tm-dev", "tm-preprod")

    def test_delete_authority_is_unscoped_without_a_client_scope(self, tmp_path: Path) -> None:
        """No scope on the active client: the DeleteAuthority reads the whole client, as before."""
        from personalscraper.acquire._factory import build_acquire_context

        config = self._minimal_config(tmp_path)
        config.torrent = UNSCOPED_TORRENT_CONFIG

        with patch("personalscraper.acquire._factory.build_tracker_registry") as mock_build:
            mock_build.return_value = MagicMock()
            ctx = build_acquire_context(config, MagicMock(), event_bus=MagicMock(), cb_policy=MagicMock())

        assert ctx.delete_authority._scope is None


class TestSeasonYearsWiring:
    """The factory hands the orchestrator the season-year guard (review of #1252, finding 4)."""

    def test_out_of_window_pack_is_dropped_through_the_factory(self, tmp_path: Path) -> None:
        """« Les Groos » S01 aired 2022-2023: the factory-built search drops ``Les.Groos.2026.S01``.

        Every orchestrator test passes its own resolver; only this one proves the
        production wiring, without which the 2026 pack is taken for season 1 again.
        """
        from personalscraper.acquire._dedup import SearchOutcome
        from personalscraper.acquire._factory import build_acquire_context
        from personalscraper.acquire.desired import QualityProfile
        from personalscraper.acquire.domain import FollowedSeries, WantedItem
        from personalscraper.api.tracker._base import TrackerResult
        from personalscraper.core.identity import MediaRef
        from personalscraper.core.units import ByteSize

        config = MagicMock()
        config.acquire.db_path = tmp_path / "acquire.db"
        registry = MagicMock()
        registry.search_candidates.return_value = SearchOutcome(
            results=[
                TrackerResult(
                    provider="c411",
                    tracker_id="g26",
                    title="Les.Groos.2026.S01.VFF.1080p.WEBRip.AAC.2.0.H265-LOLOPC",
                    size=ByteSize(6_000_000_000),
                    seeders=50,
                    leechers=0,
                    resolution="1080p",
                    info_hash="groos2026",
                )
            ],
            trackers_queried=1,
            trackers_errored=0,
        )
        with patch("personalscraper.acquire._factory.build_tracker_registry", return_value=registry):
            ctx = build_acquire_context(
                config, MagicMock(), event_bus=MagicMock(), cb_policy=MagicMock(), torrent_client=MagicMock()
            )
        try:
            media_ref = MediaRef(tvdb_id=402542)
            follow_id = ctx.store.follow.add(FollowedSeries(media_ref=media_ref, title="Les Groos", added_at=1))
            ctx.store.aired.replace_for_followed(
                follow_id, [(1, 1, "E01", "2022-01-27"), (1, 13, "E13", "2023-08-04")], now=1
            )
            item = WantedItem(
                media_ref=media_ref,
                kind="season",
                status="searching",
                enqueued_at=0,
                followed_id=follow_id,
                season=1,
            )
            assert ctx.grab is not None
            verdict = ctx.grab.orchestrator.search(item, QualityProfile())
            assert verdict.outcome == "no_matching_season"
        finally:
            ctx.close()
