"""``medium_title``: the medium an obligation push names, as the engine composes it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.notifications.titles import medium_title
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef

_HASH = "ab" * 20


@pytest.fixture
def config(tmp_path: Path) -> AcquireConfig:
    """A fresh ``acquire.db``'s configuration.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The configuration.
    """
    return AcquireConfig(db_path=tmp_path / "acquire.db")


@pytest.fixture
def store(config: AcquireConfig) -> Iterator[ConcreteAcquireStore]:
    """The store the facts are written in.

    Args:
        config: Its configuration.

    Yields:
        The store.
    """
    built = build_acquire_store(config)
    yield built
    built.close()


def _title(config: AcquireConfig, dispatched_path: str | None = None) -> str:
    """Ask the title of :data:`_HASH` over a fresh handle, as a process does.

    Args:
        config: Where ``acquire.db`` is.
        dispatched_path: The path the event carries.

    Returns:
        The title.
    """
    return medium_title(lambda: build_acquire_store(config), _HASH.upper(), dispatched_path)


@pytest.mark.parametrize(
    ("season", "episode", "expected"),
    [(None, None, "Dune"), (1, None, "Dune S01"), (1, 4, "Dune S01E04")],
)
def test_a_followed_grab_is_named_by_its_follow(
    config: AcquireConfig,
    store: ConcreteAcquireStore,
    season: int | None,
    episode: int | None,
    expected: str,
) -> None:
    """The follow's title, with the season and episode the grab was for."""
    followed_id = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=1, tmdb_id=None, imdb_id=None), title="Dune", added_at=1)
    )
    store.provenance.upsert_grab(
        _HASH,
        followed_id=followed_id,
        media_ref=None,
        kind="episode",
        grabbed_at=1,
        season=season,
        episode=episode,
        release_name="Dune.2024.1080p-GRP",
    )

    assert _title(config) == expected


def test_a_grab_with_no_follow_is_named_by_its_release(config: AcquireConfig, store: ConcreteAcquireStore) -> None:
    """The release the grab chose."""
    store.provenance.upsert_grab(
        _HASH, followed_id=None, media_ref=None, kind="movie", grabbed_at=1, release_name="Dune.2024.1080p-GRP"
    )

    assert _title(config) == "Dune.2024.1080p-GRP"


def test_with_no_provenance_the_events_path_names_it(config: AcquireConfig, store: ConcreteAcquireStore) -> None:
    """The dispatched folder or file, a video extension stripped."""
    assert _title(config, "/Volumes/Disk1/Movies/Dune (2024)/") == "Dune (2024)"
    assert _title(config, "/Volumes/Disk1/Movies/Dune.mkv") == "Dune"


def test_with_no_event_path_the_obligations_names_it(config: AcquireConfig, store: ConcreteAcquireStore) -> None:
    """A running obligation says where its files went."""
    store.seed.add(SeedObligation(_HASH, "c411", 3600, 1.0, 5, dispatched_path="/Volumes/Disk1/Movies/Heat (1995)"))

    assert _title(config) == "Heat (1995)"


def test_with_nothing_known_the_short_hash_stands(config: AcquireConfig) -> None:
    """Never an invented title."""
    assert _title(config) == _HASH[:12]


def test_an_unreadable_store_falls_back_to_the_path() -> None:
    """The title is fail-soft: a push still goes."""

    def _broken() -> ConcreteAcquireStore:
        raise RuntimeError("acquire.db locked")

    assert medium_title(_broken, _HASH, "/x/Dune (2024)") == "Dune (2024)"
    assert medium_title(_broken, _HASH, None) == _HASH[:12]
