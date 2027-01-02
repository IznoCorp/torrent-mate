"""The cross-seed switches read again from the files, so one saved shows without a restart (K6 DESIGN § 2.7).

Three settings are switches: the engine's ``cross_seed.enabled``, each tracker's
``tracker.providers.<name>.cross_seed`` and its ``accepts_uploads`` (K7 DESIGN § 2.10). RWK's settings
(``rwk``) are read with them, whole.
:class:`LiveSwitches` gives a process its configuration with them as the files say them now, and
:func:`without_switches` says what is left of a file without them: what a process still holds from its
start, which the restart owed is read on.

The metadata providers' settings are read again too: :class:`LiveProviders` gives a running registry the
providers section as the files say it now.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from personalscraper.app.configuration.catalogue import HOME_FILES
from personalscraper.app.configuration.files import load_files
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig
from personalscraper.conf.models.providers import ProvidersConfig
from personalscraper.conf.models.rwk import RwkConfig
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("app.configuration.switches")

#: The top-level keys holding a switch.
_ENGINE_KEY: Final = "cross_seed"
_TRACKER_KEY: Final = "tracker"
_ACQUIRE_KEY: Final = "acquire"
#: Read whole again: only the page that shows RWK's room reads it.
_RWK_KEY: Final = "rwk"

#: The metadata providers of each capability and their order, read again by each running registry.
_PROVIDERS_KEY: Final = "providers"
#: The metadata section, and its key of the order an episode is fetched in, which each scrape loads for itself.
_METADATA_KEY: Final = "metadata"
_PRIORITIES_KEY: Final = "priorities"

#: What only a search or a grab reads, each in a process of its own that loads the files as it starts:
#: saved, it is in force at the next pass, and no long-running process holds an older one. The search
#: cadence is not one: the next search's date is computed by the web.
_READ_BY_EACH_PASS: Final = (
    "max_episode_size_gb",
    "max_film_size_gb",
    "max_season_size_gb",
    "freeleech_only_trackers",
    "prefer_low_ratio_cost",
    "accepted_audio",
    "min_resolution",
    "accepted_sources",
    "accepted_codecs",
    "preferred_source",
    "preferred_codec",
    "bandwidth",
)

#: The switches of each tracker's own block.
_PROVIDER_SWITCHES: Final = ("cross_seed", "accepts_uploads")

#: The files a save writes those keys in: one of them may gain its first switch.
_SWITCH_FILES: Final = frozenset({HOME_FILES[key] for key in (_ENGINE_KEY, _TRACKER_KEY, _ACQUIRE_KEY, _RWK_KEY)})


def _files_digest(config_dir: Path) -> str:
    """Digest every configuration file: reading their bytes is cheap, parsing them is not.

    Args:
        config_dir: The configuration directory.

    Returns:
        The SHA-256 over their names and bytes; a file that cannot be read counts by its name.
    """
    digest = hashlib.sha256()
    for path in sorted(config_dir.glob("*.json5")):
        try:
            content = hashlib.sha256(path.read_bytes()).digest()
        except OSError:
            content = b""
        digest.update(path.name.encode() + b"\0" + content)
    return digest.hexdigest()


class LiveEconomies:
    """Each tracker's seeding rules as the files say them now (row 868).

    The delete permit of a long-lived process held the rules of its start: a block written, changed or
    removed since was not read before a restart, so a deletion was decided on rules the files no longer
    hold. The files are parsed only when their bytes changed.
    """

    def __init__(self, config_dir: Path, loaded: Config) -> None:
        """Start from what the process loaded.

        Args:
            config_dir: The configuration directory.
            loaded: The configuration the process booted with.
        """
        self._config_dir = config_dir
        self._current: dict[str, TrackerEconomyConfig] = {
            name: provider.economy
            for name, provider in loaded.tracker.providers.items()
            if provider.economy is not None
        }
        self._digest = _files_digest(config_dir)
        # The web's threadpool reads it from several threads.
        self._lock = threading.Lock()

    def read(self) -> Mapping[str, TrackerEconomyConfig]:
        """Answer each tracker's economy, reading the files again when one changed.

        Returns:
            Tracker name → its economy, for the trackers the files give one. NO rule at all when the
            files cannot be read or are refused: a rule that cannot be read is not known, and a
            deletion decided on it would be decided on the past (the permit then refuses what a
            tracker may still be owed).
        """
        with self._lock:
            digest = _files_digest(self._config_dir)
            if digest != self._digest:
                self._digest = digest
                try:
                    self._current = self._parse()
                except Exception as exc:  # noqa: BLE001 — whatever is wrong with a file, its rules are not known
                    log.warning("configuration_economies_unreadable", error=type(exc).__name__)
                    self._current = {}
            return self._current

    def _parse(self) -> dict[str, TrackerEconomyConfig]:
        """Read the trackers' economies from the files.

        Returns:
            Tracker name → its economy.

        Raises:
            Exception: A file is missing or refused, or the tracker section holds what its model refuses.
        """
        merged: dict[str, Any] = {}
        # In the loader's order, so ``local.json5``, read last, wins.
        for loaded in load_files(self._config_dir).values():
            merged.update(loaded.values)
        written = TrackerConfig.model_validate(merged.get(_TRACKER_KEY, {})).providers
        return {name: provider.economy for name, provider in written.items() if provider.economy is not None}


class LiveProviders:
    """The metadata providers' settings as the files say them now."""

    def __init__(self, config_dir: Path, loaded: ProvidersConfig) -> None:
        """Start from what the process loaded; the files are read at the first :meth:`read`.

        A registry can be built long after the process started, so the files may already differ.

        Args:
            config_dir: The configuration directory.
            loaded: The providers section the process booted with.
        """
        self._config_dir = config_dir
        self._current = loaded
        self._digest = ""
        # The web's threadpool reads it from several threads.
        self._lock = threading.Lock()

    def read(self) -> ProvidersConfig:
        """Answer the providers section, reading the files again when one changed.

        Returns:
            The files' section, the same object until a file changes; the last one answered when the files
            cannot be read or are refused.
        """
        with self._lock:
            digest = _files_digest(self._config_dir)
            if digest != self._digest:
                # Kept before the parse: a refused file is logged once, not at every read.
                self._digest = digest
                try:
                    merged: dict[str, Any] = {}
                    # In the loader's order, so ``local.json5``, read last, wins.
                    for loaded in load_files(self._config_dir).values():
                        merged.update(loaded.values)
                    self._current = ProvidersConfig.model_validate(merged.get(_PROVIDERS_KEY, {}))
                except Exception as exc:  # noqa: BLE001 — whatever is wrong with a file, the former settings stand
                    log.warning("configuration_providers_unreadable", error=type(exc).__name__)
            return self._current


def without_switches(stem: str, values: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return a file's content without its switches, nor what is read again without a restart.

    Read again: what each search and grab loads for itself, and the metadata providers' settings.

    Args:
        stem: The file's name, without extension.
        values: What it holds.

    Returns:
        The content less those; ``None`` for a file none of them lives in.
    """
    read_again = {_ENGINE_KEY, _TRACKER_KEY, _ACQUIRE_KEY, _RWK_KEY, _PROVIDERS_KEY, _METADATA_KEY}
    if stem not in _SWITCH_FILES and not read_again & values.keys():
        return None
    held = dict(values)
    held.pop(_RWK_KEY, None)
    held.pop(_PROVIDERS_KEY, None)
    metadata = held.pop(_METADATA_KEY, None)
    if isinstance(metadata, dict):
        metadata = {key: value for key, value in metadata.items() if key != _PRIORITIES_KEY}
    if metadata not in (None, {}):
        held[_METADATA_KEY] = metadata
    engine = held.pop(_ENGINE_KEY, None)
    if isinstance(engine, dict):
        engine = {key: value for key, value in engine.items() if key != "enabled"}
    # A section holding the switch alone is the same as no section.
    if engine not in (None, {}):
        held[_ENGINE_KEY] = engine
    acquire = held.pop(_ACQUIRE_KEY, None)
    if isinstance(acquire, dict):
        acquire = {key: value for key, value in acquire.items() if key not in _READ_BY_EACH_PASS}
    if acquire not in (None, {}):
        held[_ACQUIRE_KEY] = acquire
    tracker = held.get(_TRACKER_KEY)
    if isinstance(tracker, dict) and isinstance(tracker.get("providers"), dict):
        providers = {
            name: {key: value for key, value in provider.items() if key not in _PROVIDER_SWITCHES}
            if isinstance(provider, dict)
            else provider
            for name, provider in tracker["providers"].items()
        }
        held[_TRACKER_KEY] = {**tracker, "providers": providers}
    return held


class LiveSwitches:
    """The configuration a process booted with, its switches as the files say them now."""

    def __init__(self, config_dir: Path, loaded: Config) -> None:
        """Start from what the process loaded: the files are parsed only once they differ from now.

        Args:
            config_dir: The configuration directory.
            loaded: The configuration the process booted with.
        """
        self._config_dir = config_dir
        self._loaded = loaded
        self._current = loaded
        self._digest = self._digest_of()
        # The web's threadpool reads it from several threads.
        self._lock = threading.Lock()

    def read(self) -> Config:
        """Answer the configuration, reading the switches again when a file changed.

        Returns:
            The boot configuration under the files' switches; the last one answered when the files
            cannot be read or are refused.
        """
        with self._lock:
            digest = self._digest_of()
            if digest != self._digest:
                # Kept before the parse: a refused file is logged once, not at every read.
                self._digest = digest
                try:
                    self._current = self._parse()
                except Exception as exc:  # noqa: BLE001 — whatever is wrong with a file, the last switches stand
                    log.warning("configuration_switches_unreadable", error=type(exc).__name__)
            return self._current

    def _digest_of(self) -> str:
        """Digest every configuration file: reading their bytes is cheap, parsing them is not.

        Returns:
            The SHA-256 over their names and bytes; a file that cannot be read counts by its name.
        """
        return _files_digest(self._config_dir)

    def _parse(self) -> Config:
        """Put the files' switches on the boot configuration.

        Returns:
            The configuration. A tracker the process did not boot with is not added; one the files no longer
            hold reads switched off.

        Raises:
            Exception: A file is missing or refused, or a section holds what its model refuses.
        """
        merged: dict[str, Any] = {}
        # In the loader's order, so ``local.json5``, read last, wins.
        for loaded in load_files(self._config_dir).values():
            merged.update(loaded.values)
        engine = CrossSeedConfig.model_validate(merged.get(_ENGINE_KEY, {}))
        written = TrackerConfig.model_validate(merged.get(_TRACKER_KEY, {})).providers
        boot = self._loaded
        passes = AcquireConfig.model_validate(
            {key: value for key, value in merged.get(_ACQUIRE_KEY, {}).items() if key in _READ_BY_EACH_PASS}
        )
        providers = {
            name: provider.model_copy(
                update={key: name in written and getattr(written[name], key) for key in _PROVIDER_SWITCHES}
            )
            for name, provider in boot.tracker.providers.items()
        }
        return boot.model_copy(
            update={
                "cross_seed": boot.cross_seed.model_copy(update={"enabled": engine.enabled}),
                "tracker": boot.tracker.model_copy(update={"providers": providers}),
                "acquire": boot.acquire.model_copy(update={key: getattr(passes, key) for key in _READ_BY_EACH_PASS}),
                "rwk": RwkConfig.model_validate(merged.get(_RWK_KEY, {})),
            }
        )
