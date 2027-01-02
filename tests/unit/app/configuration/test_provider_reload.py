"""A metadata provider's order, and whether it runs, saved: taken by a running registry without a restart."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.metadata._contracts import RecommendationProvider, Searchable
from personalscraper.api.metadata.registry import ProviderRegistry, UnknownProviderError
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import (
    _build_library_registry,
    build_provider_registry,
    follow_provider_settings,
)
from personalscraper.app.configuration.restart import BootProcess, ConfigurationRestart, record_boot
from personalscraper.app.store.store import AppStore
from personalscraper.conf.loader import load_config_dir
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from tests.unit.app.configuration.test_save import Rig

_ORDER = "Searchable:            { tvdb: 1, tmdb: 2 }"
_SWAPPED = "Searchable:            { tvdb: 2, tmdb: 1 }"
_RECOMMENDERS = "RecommendationProvider: { tmdb: 1 }"
_WITH_TRAKT = "RecommendationProvider: { trakt: 1, tmdb: 2 }"


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Placeholder keys: every provider is built, none is called.

    Args:
        monkeypatch: Sets the credentials read from the environment.

    Returns:
        The settings.
    """
    monkeypatch.setenv("TRAKT_CLIENT_ID", "placeholder")
    return Settings(tmdb_api_key="placeholder", tvdb_api_key="placeholder")


@pytest.fixture
def loaded(config_dir: Path) -> Config:
    """The configuration a process booted with.

    Args:
        config_dir: The configuration directory.

    Returns:
        The configuration.
    """
    return load_config_dir(config_dir)


@pytest.fixture
def registry(config_dir: Path, loaded: Config, settings: Settings) -> Iterator[ProviderRegistry]:
    """A long-running process's registry, following the files.

    Args:
        config_dir: The configuration directory.
        loaded: The booted configuration.
        settings: The keys.

    Yields:
        The registry.
    """
    built = build_provider_registry(loaded, settings, event_bus=EventBus())
    follow_provider_settings(built, loaded.providers, config_dir)
    try:
        yield built
    finally:
        built.close()


def _edit(path: Path, old: str, new: str) -> None:
    """Change one text of a file, which holds it.

    Args:
        path: The file.
        old: The text.
        new: What replaces it.
    """
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _names(registry: ProviderRegistry, capability: type) -> list[str]:
    """Name a capability's providers as they are tried.

    Args:
        registry: The registry.
        capability: The capability.

    Returns:
        Their names.
    """
    return [provider.provider_name for provider in registry.providers_for(capability)]


def test_a_saved_order_changes_the_next_read_and_owes_no_restart(
    config_dir: Path, tmp_path: Path, registry: ProviderRegistry, actor_with: Callable[..., Actor]
) -> None:
    """The settings page's save: the next scrape asks in the new order, and no restart is asked for."""
    env_path = tmp_path / ".env"
    env_path.write_text("", encoding="utf-8")
    store: ConcreteAcquireStore = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    app_store = AppStore(tmp_path / "boots.db")
    try:
        record_boot(app_store.boots, BootProcess.WEB, config_dir=config_dir, env_path=env_path)
        rig = Rig(config_dir, env_path, store)
        assert _names(registry, Searchable) == ["tvdb", "tmdb"]

        outcome = rig.save.update(
            actor_with(Right.CONFIGURATION_WRITE),
            "providers",
            {"providers.Searchable.tvdb": 2, "providers.Searchable.tmdb": 1},
            rig.digest("providers"),
        )

        assert not outcome.conflict
        assert _names(registry, Searchable) == ["tmdb", "tvdb"]
        assert [provider.provider_name for provider in registry.chain(Searchable)] == ["tmdb", "tvdb"]
        assert ConfigurationRestart(config_dir, env_path=env_path, boots=app_store.boots).owed() is False
    finally:
        app_store.close()
        store.close()


def test_a_provider_turned_on_then_off_is_taken_and_left(config_dir: Path, registry: ProviderRegistry) -> None:
    """One listed after the start is built; one no longer listed is not served, as after a start."""
    with pytest.raises(UnknownProviderError):
        registry.get("trakt")

    _edit(config_dir / "providers.json5", _RECOMMENDERS, _WITH_TRAKT)
    assert _names(registry, RecommendationProvider) == ["trakt", "tmdb"]
    trakt = registry.get("trakt")

    _edit(config_dir / "providers.json5", _WITH_TRAKT, _RECOMMENDERS)
    assert _names(registry, RecommendationProvider) == ["tmdb"]
    assert "trakt" not in registry.status()
    with pytest.raises(UnknownProviderError):
        registry.get("trakt")

    # Turned on again: the same client, its breaker's memory with it.
    _edit(config_dir / "providers.json5", _RECOMMENDERS, _WITH_TRAKT)
    assert registry.get("trakt") is trakt


@pytest.mark.parametrize(
    ("new", "event"),
    [
        ("Searchable:            {", "configuration_providers_unreadable"),
        ("Searchable:            { tvdb: 1, tmdb: 1 }", "configuration_providers_unreadable"),
        ("Searchable:            {}", "registry_reload_refused"),
        ("Searchable:            { tmbd: 1 }", "registry_reload_refused"),
    ],
)
def test_a_wrong_file_keeps_the_former_providers_and_is_said(
    config_dir: Path, registry: ProviderRegistry, caplog: pytest.LogCaptureFixture, new: str, event: str
) -> None:
    """Half written, or refused by the registry's own checks: nothing moves, and the log says it once."""
    assert _names(registry, Searchable) == ["tvdb", "tmdb"]

    _edit(config_dir / "providers.json5", _ORDER, new)

    assert _names(registry, Searchable) == ["tvdb", "tmdb"]
    assert _names(registry, Searchable) == ["tvdb", "tmdb"]
    assert len([record for record in caplog.records if event in record.getMessage()]) == 1


def test_the_librarys_registry_takes_the_files_over_what_was_booted(
    config_dir: Path, loaded: Config, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Built long after the start, from the booted configuration: it reads the files as they are now."""
    monkeypatch.setattr("personalscraper.conf.loader.resolve_config_path", lambda *_: config_dir)
    _edit(config_dir / "providers.json5", _ORDER, _SWAPPED)

    built = _build_library_registry(loaded, settings, event_bus=EventBus())
    try:
        assert _names(built, Searchable) == ["tmdb", "tvdb"]
    finally:
        built.close()


def test_an_episode_order_saved_owes_no_restart_and_the_rest_of_its_file_does(config_dir: Path, tmp_path: Path) -> None:
    """``metadata.priorities`` is read by each scrape, a process of its own."""
    env_path = tmp_path / ".env"
    store = AppStore(tmp_path / "boots.db")
    try:
        record_boot(store.boots, BootProcess.SUPERVISOR, config_dir=config_dir, env_path=env_path)
        restart = ConfigurationRestart(config_dir, env_path=env_path, boots=store.boots)

        _edit(config_dir / "metadata.json5", "tvdb: 1, tmdb: 2", "tvdb: 2, tmdb: 1")
        assert restart.owed() is False

        _edit(config_dir / "metadata.json5", "priorities: {", "season_pack_policy: {},\n    priorities: {")
        assert restart.owed() is True
    finally:
        store.close()
