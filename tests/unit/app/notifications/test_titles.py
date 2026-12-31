"""``medium_title``: the medium an obligation push names, as the engine composes it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.domain import FollowedSeries, SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.composition import _follow_titles
from personalscraper.app.library.one_title import OneTitle, TitleBook
from personalscraper.app.notifications.titles import medium_title
from personalscraper.commands.acquisition_queue import _matching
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


def _client(name: str | None) -> MagicMock:
    """A torrent client knowing :data:`_HASH` under *name*, or not at all.

    Args:
        name: The torrent's name, ``None`` when the client no longer holds it.

    Returns:
        The client.
    """
    client = MagicMock()
    client.get_by_hashes.return_value = [] if name is None else [SimpleNamespace(hash=_HASH, name=name)]
    return client


def _title(config: AcquireConfig, dispatched_path: str | None = None, client: MagicMock | None = None) -> str | None:
    """Ask the title of :data:`_HASH` over a fresh handle, as a process does.

    Args:
        config: Where ``acquire.db`` is.
        dispatched_path: The path the event carries.
        client: The process's torrent client, if it has one.

    Returns:
        The title, ``None`` when nothing names the torrent.
    """
    return medium_title(lambda: build_acquire_store(config), _HASH.upper(), dispatched_path, torrent_client=client)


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


@pytest.mark.parametrize(
    ("original", "expected"), [(None, "tvdb:81189 S01E02"), ("Harbour Lights", "Harbour Lights S01E02")]
)
def test_a_follow_with_no_title_is_never_an_episode_number_alone(
    config: AcquireConfig, store: ConcreteAcquireStore, original: str | None, expected: str
) -> None:
    """The push said « S01E02 » and nothing of the show: an old follow holds no title."""
    followed_id = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="", original_title=original, added_at=1)
    )
    store.provenance.upsert_grab(
        _HASH, followed_id=followed_id, media_ref=None, kind="episode", grabbed_at=1, season=1, episode=2
    )

    assert _title(config) == expected


@pytest.mark.parametrize(("original", "expected"), [(None, "tvdb:81189"), ("Harbour Lights", "Harbour Lights")])
def test_a_run_and_a_hand_command_name_a_follow_with_no_title(
    config: AcquireConfig, store: ConcreteAcquireStore, original: str | None, expected: str
) -> None:
    """A run's « lancé pour » said nothing of it, and ``--series`` did not find it by the name shown."""
    followed_id = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="", original_title=original, added_at=1)
    )
    follow = store.follow.get(followed_id)
    assert follow is not None

    assert _follow_titles(SimpleNamespace(acquire=config), frozenset({followed_id})) == {followed_id: expected}  # type: ignore[arg-type]
    assert _matching([follow], expected.lower()) == [follow]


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


def test_a_released_obligations_path_still_names_it(config: AcquireConfig, store: ConcreteAcquireStore) -> None:
    """``obligation.released`` is emitted once the row is released: its path must still be read."""
    obligation_id = store.seed.add(
        SeedObligation(_HASH, "c411", 3600, 1.0, 5, dispatched_path="/Volumes/Disk1/Movies/Heat (1995)")
    )
    store.seed.release(obligation_id, 10, "goneFromClient")

    assert _title(config) == "Heat (1995)"


def test_with_nothing_stored_the_clients_torrent_name_names_it(config: AcquireConfig) -> None:
    """A torrent with no grab record and no path: the name the client knows it by."""
    client = _client("Heat.1995.1080p-GRP")

    assert _title(config, client=client) == "Heat.1995.1080p-GRP"
    client.get_by_hashes.assert_called_once_with({_HASH})


def test_with_nothing_known_there_is_no_title_and_never_a_hash(config: AcquireConfig) -> None:
    """No record, no path, a client that no longer holds it: nothing is invented."""
    assert _title(config) is None
    assert _title(config, client=_client(None)) is None


def test_a_failing_client_costs_the_name_only(config: AcquireConfig) -> None:
    """The client read is fail-soft."""
    client = MagicMock()
    client.get_by_hashes.side_effect = RuntimeError("client down")

    assert _title(config, client=client) is None


def test_an_unreadable_store_falls_back_to_the_path_then_the_client() -> None:
    """The title is fail-soft: a push still goes."""

    def _broken() -> ConcreteAcquireStore:
        raise RuntimeError("acquire.db locked")

    assert medium_title(_broken, _HASH, "/x/Dune (2024)") == "Dune (2024)"
    assert medium_title(_broken, _HASH, None, torrent_client=_client("Dune.2024-GRP")) == "Dune.2024-GRP"
    assert medium_title(_broken, _HASH, None) is None


def test_a_push_says_the_title_the_library_says(config: AcquireConfig, store: ConcreteAcquireStore) -> None:
    """A medium the library holds under another title was pushed under its follow's: two names for one show."""
    followed = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="Dune", added_at=1))
    store.provenance.upsert_grab(
        _HASH, followed_id=followed, media_ref=None, kind="episode", grabbed_at=1, season=1, episode=4
    )
    titles = OneTitle(None)
    titles.book = lambda: TitleBook({("show", "tvdb", "1"): "Dune, la série"})  # type: ignore[method-assign]  # french-ok: a media title

    said = medium_title(lambda: build_acquire_store(config), _HASH, None, titles=titles)

    assert said == "Dune, la série S01E04"  # french-ok: a media title
