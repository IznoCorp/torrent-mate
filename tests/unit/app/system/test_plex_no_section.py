"""A category whose folder no Plex section covers is said by the watch, before a medium is filed there.

Each environment's Plex sections are made by hand. One missing was learnt medium by medium, from the card of
each one filed: nothing the application read at its start named the category.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.api.plex import PlexClient, PlexSection
from personalscraper.app.store.component_repository import ComponentKind
from personalscraper.app.store.store import AppStore
from personalscraper.app.system.components import ComponentWatch, PlexLook, SupervisorLooks, dependency_probes
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.app.system.reads import ComponentFact
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.models.system import DependencyFact

_UNCOVERED = (("tv_programs", "/Volumes/Disk/emissions"),)


class _Plex(PlexClient):
    """A Plex whose sections the test gives, a fresh reading at each client as the supervisor's factory makes it."""

    def __init__(self, locations: list[str]) -> None:
        """Hold the one section's folders.

        Args:
            locations: Them; none for a Plex that does not answer.
        """
        super().__init__("http://plex.invalid", "token")
        self._found = [PlexSection("1", "All", locations)] if locations else []

    def sections(self) -> list[PlexSection]:
        """List the sections.

        Returns:
            Them.
        """
        return self._found


def _config() -> Any:
    """Two disks: films and a book shelf on the first, two kinds of shows on the second.

    Returns:
        What the probes read of a configuration.
    """
    names = {"movies": "films", "audiobooks": "livres", "tv_shows": "series", "tv_programs": "emissions"}
    return SimpleNamespace(
        web=SimpleNamespace(enabled=False, redis_url=""),
        torrent=SimpleNamespace(client_off=lambda: True),
        disks=[
            DiskConfig(id="first", path=Path("/Volumes/First"), categories=["movies", "audiobooks"]),
            DiskConfig(id="second", path=Path("/Volumes/Disk"), categories=["tv_shows", "tv_programs"]),
        ],
        category=lambda category: CategoryConfig(folder_name=names[category]),
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


def test_the_look_at_plex_names_the_folders_no_section_covers() -> None:
    """Films and shows alone: Plex has no use for the audiobooks. A Plex that does not answer says nothing of them."""
    locations = ["/Volumes/First/films", "/Volumes/Disk/series"]
    probes = dependency_probes(_config(), registry=None, plex=lambda: _Plex(locations))

    assert probes["plex"]() == PlexLook(_UNCOVERED)

    locations.append("/Volumes/Disk/emissions")
    assert probes["plex"]() == PlexLook()

    locations.clear()
    assert probes["plex"]() is False


def test_what_is_uncovered_is_kept_announced_once_and_gone_when_a_section_covers_it(store: AppStore) -> None:
    """One event per change; an outage keeps what the last reading said."""
    bus, events = EventBus(), []
    bus.subscribe(ServiceStateChanged, events.append)
    now = [1000.0]
    look: list[Any] = [PlexLook(_UNCOVERED)]
    looks = SupervisorLooks(
        ComponentWatch(store, bus, clock=lambda: now[0]), services={}, dependencies={"plex": lambda: look[0]}, pm2=dict
    )

    def tick() -> tuple[tuple[str, str], ...]:
        """Look once more.

        Returns:
            What the row holds of the uncovered folders.
        """
        now[0] += 300
        looks.tick(now[0])
        looks.join()
        row = store.components.get(ComponentKind.DEPENDENCY, "plex")
        assert row is not None
        return row.no_section

    assert (tick(), tick()) == (_UNCOVERED, _UNCOVERED)
    assert len(events) == 1

    look[0] = False
    assert tick() == _UNCOVERED
    look[0] = PlexLook()
    assert tick() == ()
    assert [event.state for event in events] == [ServiceState.REACHABLE] * 2


def test_the_answer_names_the_category_and_its_folder_only_when_there_is_one() -> None:
    """The field is absent of a Plex whose sections cover everything."""
    fact = ComponentFact("plex", ServiceState.REACHABLE, 1.0, 2.0, no_section=_UNCOVERED)

    said = DependencyFact.from_fact(fact).model_dump(exclude_unset=True)
    assert said["without_section"] == [{"category": "tv_programs", "folder": "/Volumes/Disk/emissions"}]
    covered = DependencyFact.from_fact(ComponentFact("plex", ServiceState.REACHABLE, 1.0, 2.0))
    assert "without_section" not in covered.model_dump(exclude_unset=True)
