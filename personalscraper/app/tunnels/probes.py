"""The engine's lift probes: what the lift watch reads of the world, once per cause per cycle (K4b P9).

:class:`EngineLiftProbes` answers :class:`~personalscraper.app.tunnels.lifts.LiftProbes` over the
supervisor's own torrent client and provider registry, the mount table and the disks:

- the client answers when it lists its hashes; the torrents it still holds, whatever their category,
  are one ``get_by_hashes`` call; the ratios are one ``get_by_hashes`` call, the floor
  each is held against is the global ``ingest.min_ratio`` the config holds now;
- a metadata provider answers when one search of it returns — a provider whose circuit is open in
  this process refuses at once, so a dead provider costs one timeout per circuit cooldown; one that
  answers 401 or 403 refuses the key it is given, which :meth:`EngineLiftProbes.provider_look` tells
  from a silence (a block is lifted by neither);
- Plex answers when a fresh client lists its sections — a client kept would answer from its cache;
- a volume is mounted per ``is_mounted`` (``core/sqlite/_fs_probe.py``);
- a library disk receives when it is mounted, can be listed and is not read-only (``disk_fault``);
- the room is the ingest directory's free bytes and each library disk's free GB, an unmounted disk
  at ``0``, with the disks each category may be filed on and the floors the config holds now (a
  block's lift is judged on these, not on the need the block recorded).

- a tracker answers when the engine's health record says so (``TrackerHealth.answering``, from
  ``tracker_health``): the record is written by the real calls and by the sweep's bounded probe, so this probe
  makes no call of its own.

Plex has no probe without a ``PLEX_TOKEN``, and a tracker has none without a health record: those probes answer
« not lifted », so such a block waits for its own probe rather than resuming blind.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from personalscraper.app.tunnels.lifts import SpaceReading
from personalscraper.app.tunnels.model import BlockReason
from personalscraper.core import disk_space, refuses_key
from personalscraper.core.sqlite import is_mounted
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.plex import PlexClient
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.conf.models.config import Config

__all__ = ["EngineLiftProbes", "ProviderLook"]

log = get_logger("app.tunnels.probes")


class ProviderLook(StrEnum):
    """What one search of a metadata provider came to."""

    ANSWERS = "answers"
    KEY_REFUSED = "key_refused"
    SILENT = "silent"


#: The title one search of a provider asks, to see it answer.
PROBE_TITLE: Final = "Inception"


class EngineLiftProbes:
    """The lift probes over the supervisor's client, registry, mount table and disks."""

    def __init__(
        self,
        config: Config,
        *,
        torrent_client: QBitClient | None,
        registry: ProviderRegistry | None,
        plex: Callable[[], PlexClient] | None = None,
        mounted: Callable[[str], bool] = is_mounted,
        tracker_answering: Callable[[str], bool] | None = None,
    ) -> None:
        """Hold what the probes read.

        Args:
            config: Loaded configuration (the staging, the disks).
            torrent_client: The supervisor's torrent client; ``None`` when none was built.
            registry: The supervisor's provider registry; ``None`` when none was built.
            plex: Builds a fresh Plex client; ``None`` without a ``PLEX_TOKEN``.
            mounted: Whether a volume is mounted.
            tracker_answering: Whether a tracker answers, by name (``TrackerHealth.answering``); ``None`` when
                no health record is wired, and a tracker block then never lifts.
        """
        self._config = config
        self._client = torrent_client
        self._registry = registry
        self._plex = plex
        self._mounted = mounted
        self._tracker_answering = tracker_answering

    def answering(self, reason: BlockReason, subject: str | None) -> bool:
        """Say whether a service answers.

        Args:
            reason: The cause, naming the kind of service.
            subject: Which provider, for ``provider_unreachable``, or which tracker, for ``tracker_unreachable``.

        Returns:
            Whether it answers; ``False`` for a service with no probe (a tracker with no health record wired;
            Plex without a token).
        """
        from personalscraper.api.torrent import TorrentClientError  # noqa: PLC0415

        if reason is BlockReason.CLIENT_UNREACHABLE:
            if self._client is None:
                return False
            try:
                self._client.get_all_hashes()
            except TorrentClientError:
                return False
            return True
        if reason is BlockReason.PLEX_UNREACHABLE and self._plex is not None:
            return bool(self._plex().sections())
        if reason is BlockReason.PROVIDER_UNREACHABLE and subject is not None:
            return self._provider_answers(subject)
        if reason is BlockReason.TRACKER_UNREACHABLE and subject is not None and self._tracker_answering is not None:
            return self._tracker_answering(subject)
        log.debug("tunnel.lift_probe_absent", reason=reason, subject=subject)
        return False

    def _provider_answers(self, name: str) -> bool:
        """Search one provider once, to see it answer.

        Args:
            name: The provider, as the registry names it.

        Returns:
            Whether the search returned; ``False`` for a provider the registry does not hold or that
            cannot search.
        """
        return self.provider_look(name) is ProviderLook.ANSWERS

    def provider_look(self, name: str) -> ProviderLook:
        """Search one provider once, and say what came of it.

        Args:
            name: The provider, as the registry names it.

        Returns:
            Whether the search returned, was refused for its key (401 or 403, read through the
            failure's causes), or got no answer; silent for a provider the registry does not hold or
            that cannot search.
        """
        import requests  # noqa: PLC0415

        from personalscraper.api.metadata.registry import UnknownProviderError  # noqa: PLC0415
        from personalscraper.core import ApiError, CircuitOpenError  # noqa: PLC0415

        if self._registry is None:
            return ProviderLook.SILENT
        try:
            provider = self._registry.get(name)
        except UnknownProviderError:
            return ProviderLook.SILENT
        search = getattr(provider, "search", None)
        if search is None:
            return ProviderLook.SILENT
        try:
            search(PROBE_TITLE)
        except (ApiError, CircuitOpenError, requests.RequestException, OSError) as exc:
            return ProviderLook.KEY_REFUSED if refuses_key(exc) else ProviderLook.SILENT
        return ProviderLook.ANSWERS

    def mounted(self, volume: str) -> bool:
        """Say whether a volume is mounted.

        Args:
            volume: The volume.

        Returns:
            Whether it is.
        """
        return self._mounted(volume)

    def receives(self, disk: str) -> bool:
        """Say whether a library disk is there, can be listed and takes writes.

        Args:
            disk: The disk's id.

        Returns:
            Whether it can receive a filing; ``True`` for a disk no longer configured.
        """
        from personalscraper.dispatch.disk_scanner import disk_fault  # noqa: PLC0415

        return all(disk_fault(config) is None for config in self._config.disks if config.id == disk)

    def space(self) -> SpaceReading:
        """Read the ingest directory's free bytes, every library disk's free GB and the floors in force.

        Returns:
            The reading.
        """
        from personalscraper.conf.staging import find_ingest_dir, staging_path  # noqa: PLC0415
        from personalscraper.dispatch.disk_scanner import get_disk_configs, get_disk_status  # noqa: PLC0415

        ingest_dir = staging_path(self._config, find_ingest_dir(self._config))
        staging_free = disk_space.free_for_filing(ingest_dir if ingest_dir.exists() else self._config.paths.staging_dir)
        disks = get_disk_configs(self._config)
        free: dict[str, float] = {}
        category_disks: dict[str, list[str]] = {}
        for disk in disks:
            status = get_disk_status(disk)
            free[disk.id] = (
                status.free_space_gb - (disk_space.promised_by_filings(disk.path) or 0) / 1024**3
                if status.is_mounted
                else 0.0
            )
            for category in disk.categories:
                category_disks.setdefault(category, []).append(disk.id)
        return SpaceReading(
            staging_free_bytes=staging_free,
            disk_free_gb=free,
            category_disks={category: tuple(ids) for category, ids in category_disks.items()},
            min_free_disk_gb=float(self._config.thresholds.min_free_space_disk_gb),
            min_free_staging_gb=float(self._config.thresholds.min_free_space_staging_gb),
        )

    def whole(self, info_hash: str) -> bool:
        """Say whether a torrent is complete and its videos proven to have the sizes the client gives them.

        A client that checks the files again lists none as whole: its silence is no proof, and the ingest would refuse
        a torrent not completed for good.

        Args:
            info_hash: The torrent.

        Returns:
            Whether they do; ``False`` too for a torrent not completed, or whose files are not listed or not there.
        """
        from personalscraper.ingest.ingest import videos_proven_whole  # noqa: PLC0415 — the engine loads lazily

        client = self._client
        if client is None:
            return False
        torrent = next((one for one in client.get_completed() if one.hash == info_hash), None)
        # Checked again, a torrent may still be listed among the completed: its progress says it is not.
        if torrent is None or torrent.progress < 1:
            return False
        return videos_proven_whole(client, info_hash, client.get_content_path(torrent))

    def ratio_floor(self, tracker: str | None) -> float:
        """Read the ratio floor the config holds now for a torrent of a tracker.

        Every torrent waits on the global ``ingest.min_ratio``, as v0 reads it: a tracker's
        ``economy.min_ratio`` is its obligations' floor, never the ingest's (rows 826, 832).

        Args:
            tracker: The tracker a block recorded before that rule named; it no longer changes the floor.

        Returns:
            ``ingest.min_ratio``.
        """
        del tracker  # the lift watch's port names it; no tracker has a floor of its own here
        return self._config.ingest.min_ratio

    def ratios(self, hashes: frozenset[str]) -> Mapping[str, float]:
        """Read the live ratio of some torrents in one client call.

        Args:
            hashes: The torrents.

        Returns:
            The ratio of each one the client knows.

        Raises:
            RuntimeError: No torrent client was built, so no ratio can be read.
        """
        if self._client is None:
            raise RuntimeError("no torrent client to read the ratios from")
        return {item.hash: float(item.ratio or 0.0) for item in self._client.get_by_hashes(set(hashes))}

    def held(self, hashes: frozenset[str]) -> frozenset[str]:
        """Read which of some torrents the client still holds, whatever their category, in one call.

        Args:
            hashes: The torrents.

        Returns:
            Those it holds.

        Raises:
            RuntimeError: No torrent client was built, so nothing can be known gone.
        """
        if self._client is None:
            raise RuntimeError("no torrent client to read the torrents from")
        return frozenset(item.hash for item in self._client.get_by_hashes(set(hashes)))
