"""``FollowCompleteness``: a follow's aired catalogue against the library, season by season (K3 P7).

v1's twin of v0's completeness: the detect-written aired cache, the library's ownership and the
follow's ``wanted`` rows, each episode's state from the single derivation. A season's tallies count
the aired episodes held, in motion and in all, the announced ones apart. A film has no seasons; a
follow with no cached catalogue reads ``unknown``; an unreadable source is ignorance, never a 500.
Reads are filtered by membership: a follow the actor may not read is not found.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.acquire._wanted_store import _WantedSubStore
from personalscraper.acquire.catalogue import CatalogueEpisode, CatalogueStore
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.download_readings import DownloadReading
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.tunnels.model import BlockReason, Resumes, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.follow_world import ALICE, BOB, DAVE, NOW, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:81189")
FILM = AcquisitionKey.parse("tmdb:603")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world with an empty acquire store, the seeded roster and an empty queue.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _followed(world: FollowWorld) -> int:
    """Alice follows :data:`SHOW`, its catalogue cached: season 1 aired 1–3, season 2 aired 1, 2 announced.

    Args:
        world: The world.

    Returns:
        The follow's row.
    """
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    (row,) = world.store.follow.find_all_by_ref(SHOW.ref(), kind="show")
    assert row.id is not None
    world.aired(
        row.id,
        [(1, 1, "2026-01-01"), (1, 2, "2026-01-08"), (1, 3, "2026-01-15"), (2, 1, "2026-11-01"), (2, 2, "2026-12-24")],
    )
    return row.id


def test_each_season_tallies_aired_owned_in_motion_and_announced(world: FollowWorld) -> None:
    """S1: e1 held, e2 grabbed, e3 never searched; S2: e1 available, e2 announced — newest season first."""
    row = _followed(world)
    world.ownership.pairs = {(1, 1)}
    world.episode(row, 1, 2, "grabbed")
    world.episode(row, 2, 1, "available")

    read = world.completeness.read(actor(ALICE), SHOW)

    assert (read.key, read.title, read.kind) == (SHOW.wire, "Breaking Bad", "show")
    assert read.catalog_refreshed_at == float(NOW - 100)
    second, first = read.seasons
    assert (first.season, first.owned, first.queued, first.total, first.announced) == (1, 1, 1, 3, 0)
    assert [one.state for one in first.episodes] == ["in_library", "acquiring", "unverified"]
    assert (second.season, second.owned, second.queued, second.total, second.announced) == (2, 0, 1, 1, 1)
    assert [one.state for one in second.episodes] == ["to_grab", "announced"]
    assert second.episodes[1].air_date == "2026-12-24"


def test_an_episode_grabbed_on_a_torrent_kept_for_seeding_says_so(world: FollowWorld) -> None:
    """Row 866: its torrent kept for seeding only, it is never filed and never searched again; the sheet says it.

    One client read for the follow's held torrents; an episode grabbed on another torrent stays plainly acquiring.
    """
    row = _followed(world)
    kept_row = world.episode(row, 1, 2, "grabbed")
    world.episode(row, 1, 3, "grabbed")
    asked: list[set[str]] = []

    def refused(torrents: Collection[str]) -> set[str]:
        asked.append(set(torrents))
        return {f"{kept_row:040x}"}

    world.never_filed = refused
    _, first = world.completeness.read(actor(ALICE), SHOW).seasons

    assert [(one.episode, one.state, one.kept) for one in first.episodes] == [
        (1, "unverified", False),
        (2, "acquiring", True),
        (3, "acquiring", False),
    ]
    assert len(asked) == 1 and len(asked[0]) == 2
    # The other screens say the same: one episode comes, and the one kept is neither coming nor under way.
    (follow,) = world.follows.read_follows(actor(ALICE))
    assert (first.on_its_way, first.queued, follow.on_its_way) == (1, 1, 1)


@pytest.mark.parametrize("season_status", ["fallback_episodes", "grabbed"])
def test_an_episode_grabbed_on_its_own_torrent_is_judged_on_it_not_on_its_seasons_kept_pack(
    world: FollowWorld, season_status: str
) -> None:
    """R6: the season's pack (kept) fell back on episodes; e2, re-enqueued, grabbed its OWN torrent and will be filed.

    Its own governing row speaks, never the pack it left — nor a season row still holding a pack (review c1, finding 2).
    """
    row = _followed(world)
    season = world.season_row(row, 1)
    world.store.wanted.mark_grabbed(season, "a" * 40)
    if season_status != "grabbed":
        world.store.wanted.set_status(season, season_status)  # type: ignore[arg-type]
    world.episode(row, 1, 2, "grabbed")

    world.never_filed = lambda torrents: {"a" * 40}
    _, first = world.completeness.read(actor(ALICE), SHOW).seasons

    assert (first.episodes[1].state, first.episodes[1].kept) == ("acquiring", False)


def test_a_client_that_fails_says_nothing_kept_and_hides_no_episode(world: FollowWorld) -> None:
    """Fail-soft for every error, not only the client's own: the episodes are served, acquiring, none kept."""
    row = _followed(world)
    world.episode(row, 1, 2, "grabbed")

    def refused(torrents: Collection[str]) -> set[str]:
        raise RuntimeError("the client could not be built")

    world.never_filed = refused
    _, first = world.completeness.read(actor(ALICE), SHOW).seasons

    assert [(one.state, one.kept) for one in first.episodes] == [
        ("unverified", False),
        ("acquiring", False),
        ("unverified", False),
    ]


def test_the_completeness_names_the_follows_row(world: FollowWorld) -> None:
    """The completeness holds the follow's row beside its key, whatever key it is asked by."""
    row = _followed(world)

    assert world.completeness.read(actor(ALICE), SHOW).follow_id == row


def test_episodes_a_season_row_absorbed_read_its_season(world: FollowWorld) -> None:
    """A season asked absorbs its pending episode, which reads its season's facts: found, so ``to_grab``.

    The episodes with no row of their own are not the season's to speak for: never searched.
    """
    row = _followed(world)
    world.episode(row, 1, 1, "pending")
    world.seasons.ask(actor(ALICE), SHOW, 1)
    (season,) = world.store.wanted.list_for_followed(row, kind="season")
    assert season.id is not None
    world.store.wanted.set_status(season.id, "available")

    read = world.completeness.read(actor(ALICE), SHOW)

    first = read.seasons[-1]
    assert [one.state for one in first.episodes] == ["to_grab", "unverified", "unverified"]
    assert first.queued == 1


def test_a_searched_season_row_speaks_for_its_episodes_with_no_row_of_their_own(world: FollowWorld) -> None:
    """A season row searched and empty-handed reads ``pending`` on every episode no row carries.

    The engine holds the season as ONE row and no episode rows (a season ask on a show nobody
    absorbed): its verdict is the only fact there is. Season 1 was searched and found nothing, so
    its un-held episodes read « waiting for a torrent », not « never searched »; an episode with a
    row of its own keeps it, a held one stays held, and season 2, whose row never got a verdict,
    still reads never searched.
    """
    row = _followed(world)
    world.ownership.pairs = {(1, 1)}
    searched = world.season_row(row, 1)
    world.store.wanted.record_search_outcome(searched, "no_candidates", 0)
    world.season_row(row, 2)
    world.episode(row, 1, 3, "grabbed")

    read = world.completeness.read(actor(ALICE), SHOW)

    second, first = read.seasons
    assert [one.state for one in first.episodes] == ["in_library", "pending", "acquiring"]
    assert [one.state for one in second.episodes] == ["unverified", "announced"]
    assert first.episodes[1].last_search_outcome == "no_candidates"


def test_a_film_has_no_seasons(world: FollowWorld) -> None:
    """A film reads its facts and no season; with no catalogue its source is ``unknown``."""
    world.follows.create(actor(ALICE), FILM, title="The Matrix", kind="movie", year=1999)

    read = world.completeness.read(actor(ALICE), FILM)

    assert (read.kind, read.seasons, read.catalog_refreshed_at) == ("movie", (), None)


def test_a_show_with_no_cached_catalogue_reads_unknown(world: FollowWorld) -> None:
    """Never detected: no season, source ``unknown`` — never « up to date » on zero knowledge."""
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)

    read = world.completeness.read(actor(ALICE), SHOW)

    assert read.seasons == ()


#: Breaking Bad as a provider announces it: a special, an undated episode, three aired, one ahead.
_PROVIDER_EPISODES = (
    CatalogueEpisode(0, 1, date(2025, 12, 1), "Special"),
    CatalogueEpisode(1, 1, date(2026, 1, 1), None),
    CatalogueEpisode(1, 2, date(2026, 1, 8), None),
    CatalogueEpisode(1, 3, None, None),
    CatalogueEpisode(2, 1, date(2026, 11, 1), None),
    CatalogueEpisode(2, 2, date(2026, 12, 24), None),
)


def _catalogued(world: FollowWorld, status: str = "Continuing") -> None:
    """The library catalogue holds :data:`SHOW` under its TVDB id, fetched at ``NOW - 50``.

    Args:
        world: The world.
        status: What its provider says of the show.
    """
    catalogue = CatalogueStore(world.acquire_db)
    try:
        catalogue.replace_show("tvdb", "81189", status, _PROVIDER_EPISODES, float(NOW - 50))
    finally:
        catalogue.close()


def test_a_follow_no_detection_has_read_reads_the_library_catalogue(world: FollowWorld) -> None:
    """No detect pass yet (v1's first day): the follow reads the catalogue's seasons, not ``unknown``.

    The catalogue's rows go through the cache's own admission: the special and the undated
    episode are not counted, the episode ahead reads ``announced``.
    """
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    _catalogued(world)
    world.ownership.pairs = {(1, 1)}

    read = world.completeness.read(actor(ALICE), SHOW)

    assert read.catalog_refreshed_at == float(NOW - 50)
    second, first = read.seasons
    assert [(one.episode, one.state) for one in first.episodes] == [(1, "in_library"), (2, "unverified")]
    assert [(one.episode, one.state) for one in second.episodes] == [(1, "unverified"), (2, "announced")]


def test_an_undated_episode_of_a_show_that_is_over_is_counted(
    world: FollowWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library catalogue gives the follow the episodes its own sheet counts, the forgotten date read as unknown."""
    monkeypatch.setitem(globals(), "_PROVIDER_EPISODES", _PROVIDER_EPISODES[:4])
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    _catalogued(world, "Ended")

    (first,) = world.completeness.read(actor(ALICE), SHOW).seasons

    assert first.total == 3
    assert [(one.episode, one.air_date, one.state) for one in first.episodes][-1] == (3, None, "unverified")


def test_a_show_catalogued_under_its_tmdb_id_only_is_found(world: FollowWorld) -> None:
    """A show the library keys at TMDB (its canonical provider) answers for a follow holding both ids."""
    key = AcquisitionKey.parse("tvdb:81189")
    world.legacy_follow(MediaRef(tvdb_id=81189, tmdb_id=1396), title="Breaking Bad")
    catalogue = CatalogueStore(world.acquire_db)
    try:
        catalogue.replace_show("tmdb", "1396", "Continuing", _PROVIDER_EPISODES, float(NOW - 50))
    finally:
        catalogue.close()

    read = world.completeness.read(actor(DAVE), key)

    assert read.catalog_refreshed_at == float(NOW - 50)
    assert [(s.season, s.total, s.announced) for s in read.seasons] == [(2, 1, 1), (1, 2, 0)]


def test_the_tvdb_catalogue_answers_before_the_tmdb_one(world: FollowWorld) -> None:
    """Both ids catalogued: the TVDB rows answer, as detect polls TVDB first."""
    key = AcquisitionKey.parse("tvdb:81189")
    world.legacy_follow(MediaRef(tvdb_id=81189, tmdb_id=1396), title="Breaking Bad")
    catalogue = CatalogueStore(world.acquire_db)
    try:
        catalogue.replace_show("tvdb", "81189", "Continuing", _PROVIDER_EPISODES[:3], float(NOW - 50))
        catalogue.replace_show("tmdb", "1396", "Continuing", _PROVIDER_EPISODES, float(NOW - 10))
    finally:
        catalogue.close()

    read = world.completeness.read(actor(DAVE), key)

    assert read.catalog_refreshed_at == float(NOW - 50)
    assert [(s.season, s.total) for s in read.seasons] == [(1, 2)]


def test_a_catalogue_row_never_fetched_is_passed_over(world: FollowWorld) -> None:
    """A TVDB row that only ever failed (no fetch time) is skipped: the fetched TMDB rows answer."""
    key = AcquisitionKey.parse("tvdb:81189")
    world.legacy_follow(MediaRef(tvdb_id=81189, tmdb_id=1396), title="Breaking Bad")
    catalogue = CatalogueStore(world.acquire_db)
    try:
        catalogue.record_failure("tvdb", "81189", float(NOW - 70))
        catalogue.replace_show("tmdb", "1396", "Continuing", _PROVIDER_EPISODES, float(NOW - 10))
    finally:
        catalogue.close()

    read = world.completeness.read(actor(DAVE), key)

    assert read.catalog_refreshed_at == float(NOW - 10)


def test_a_show_in_neither_table_reads_unknown(world: FollowWorld) -> None:
    """The catalogue holds another show only: still ``unknown``, no season."""
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    catalogue = CatalogueStore(world.acquire_db)
    try:
        catalogue.replace_show("tvdb", "1", "Ended", _PROVIDER_EPISODES, float(NOW))
    finally:
        catalogue.close()

    read = world.completeness.read(actor(ALICE), SHOW)

    assert (read.seasons, read.catalog_refreshed_at) == ((), None)


def test_an_unreadable_cache_is_ignorance(world: FollowWorld) -> None:
    """The aired cache failing reads as no catalogue, never an error."""
    _followed(world)

    with patch.object(CatalogueStore, "followed", side_effect=RuntimeError("corrupt")):
        read = world.completeness.read(actor(ALICE), SHOW)

    assert read.seasons == ()


def test_an_unreadable_queue_reads_never_searched(world: FollowWorld) -> None:
    """The wanted rows failing: every aired episode not held reads ``unverified``, the catalogue still shown."""
    row = _followed(world)
    world.episode(row, 1, 2, "available")

    with patch.object(_WantedSubStore, "list_for_followed", side_effect=RuntimeError("corrupt")):
        read = world.completeness.read(actor(ALICE), SHOW)

    assert [one.state for one in read.seasons[-1].episodes] == ["unverified"] * 3


def test_a_follow_the_actor_may_not_read_is_not_found(world: FollowWorld) -> None:
    """Bob asked nothing and does not see the others': ``acquisition.not_found``; Dave sees every follow."""
    _followed(world)

    with pytest.raises(AppNotFound) as refused:
        world.completeness.read(actor(BOB), SHOW)

    assert refused.value.code is RefusalCode.ACQUISITION_NOT_FOUND
    assert world.completeness.read(actor(DAVE), SHOW).key == SHOW.wire


def test_a_removed_follow_is_not_found(world: FollowWorld) -> None:
    """A follow its last requester left has no completeness to read, even for who sees every follow."""
    _followed(world)
    world.follows.remove(actor(ALICE), SHOW)

    with pytest.raises(AppNotFound):
        world.completeness.read(actor(DAVE), SHOW)


def test_a_legacy_follow_reads_as_the_owners(world: FollowWorld) -> None:
    """A follow with no requester row is the owner's: only ``see.others`` reads it."""
    world.legacy_follow(MediaRef(tvdb_id=2), title="Legacy")
    key = AcquisitionKey.parse("tvdb:2")

    with pytest.raises(AppNotFound):
        world.completeness.read(actor(ALICE), key)
    assert world.completeness.read(actor(DAVE), key).title == "Legacy"


def _torrent(world: FollowWorld, wanted_id: int, info_hash: str, *, removed: bool) -> None:
    """Give a request its torrent, as the watcher last read it.

    Args:
        world: The world.
        wanted_id: The request.
        info_hash: Its torrent.
        removed: Whether two answers of the client lacked it; else it downloads.
    """
    world.grabbed(wanted_id, info_hash)
    gone = {"missed_at": NOW - 90, "removed_at": NOW - 30} if removed else {}
    world.store.download_readings.settle([DownloadReading(info_hash, "running", 0.4, NOW - 100, **gone)])


@pytest.mark.parametrize("asked", ["season", "absorbed", "episodes"])
def test_a_season_whose_torrent_was_removed_says_one_thing_of_itself_and_of_its_episodes(
    world: FollowWorld, asked: str
) -> None:
    """Nothing on its way and « acquiring » six times over is two answers of one read (2026-12-31)."""
    row = _followed(world)
    if asked == "episodes":
        rows = [world.episode(row, 1, number, "grabbed") for number in (1, 2, 3)]
    else:
        rows = [world.searched_row(row, 1, last_search_at=NOW - 60, status="grabbed", outcome="found")]
        if asked == "absorbed":
            absorbed = [world.episode(row, 1, number, "pending") for number in (1, 2, 3)]
            world.store.wanted.absorb_episodes(rows[0], tuple(absorbed))
    for one in rows:
        _torrent(world, one, "a" * 40, removed=False)
    coming = world.episode(row, 2, 1, "grabbed")
    _torrent(world, coming, "b" * 40, removed=False)

    def read() -> list[tuple[int, int, set[str]]]:
        seasons = world.completeness.read(actor(ALICE), SHOW).seasons
        return [
            (one.on_its_way, one.queued, {e.state for e in one.episodes if e.state != "announced"}) for one in seasons
        ]

    assert read() == [(1, 1, {"acquiring"}), (3, 3, {"acquiring"})]
    _torrent(world, rows[0], "a" * 40, removed=True)
    # Season 2 still comes; season 1 waits for a search, as its card says, and « Suivis » counts the same.
    assert read() == [(1, 1, {"acquiring"}), (0, 0, {"pending"})]
    (follow,) = world.follows.read_follows(actor(ALICE))
    assert (follow.status, follow.on_its_way) == ("acquiring", 1)


def test_a_film_whose_torrent_was_removed_is_no_longer_acquiring(world: FollowWorld) -> None:
    """« Suivis » says of a film what its card says."""
    world.follows.create(actor(ALICE), FILM, title="Matrix", kind="movie", year=1999)
    world.settle_all()
    (row,) = world.store.follow.find_all_by_ref(FILM.ref(), kind="movie")
    assert row.id is not None
    film = world.store.wanted.add(
        WantedItem(media_ref=FILM.ref(), kind="movie", status="grabbed", enqueued_at=NOW, followed_id=row.id)
    )
    _torrent(world, film, "a" * 40, removed=False)
    assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["acquiring"]

    _torrent(world, film, "a" * 40, removed=True)

    assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["pending"]


def test_a_season_only_asked_never_reads_acquiring_through_a_pointer_to_a_gone_row(world: FollowWorld) -> None:
    """Nothing taken is nothing acquiring: an episode absorbed by a season row that went waits, as its season does."""
    row = _followed(world)
    asked = world.searched_row(row, 1, last_search_at=NOW - 60, outcome="all_filtered")
    episodes = [world.episode(row, 1, number, "pending") for number in (1, 2, 3)]
    world.store.wanted.absorb_episodes(asked, tuple(episodes))
    world.searched_row(row, 1, last_search_at=NOW - 30, outcome="all_filtered")
    world.store.wanted._conn.execute("DELETE FROM wanted WHERE id = ?", (asked,))

    _, first = world.completeness.read(actor(ALICE), SHOW).seasons

    assert {(one.state, one.only_asked) for one in first.episodes} == {("pending", True)}


def _journey_at_plex(world: FollowWorld, media_key: str, state: TunnelState, *, season: int | None) -> None:
    """A journey that filed its medium, on its Plex check or stopped there.

    Args:
        world: The world.
        media_key: Its medium.
        state: Where it stands.
        season: Its season; ``None`` for a film.
    """
    blocked = state is TunnelState.BLOCKED
    world.app_store.tunnels.save(
        Tunnel(
            id=TunnelId("t"),
            created_at=NOW,
            updated_at=NOW,
            info_hash="c" * 40,
            media_key=media_key,
            season=season,
            carried=() if season is None else ((season, 1),),
            rung=Rung.PLEX,
            state=state,
            filed_path="/library/filed",
            block_reason=BlockReason.PLEX_MATCH if blocked else None,
            resumes=Resumes.HAND if blocked else None,
            blocked_since=NOW if blocked else None,
        )
    )


def test_a_show_still_checked_in_plex_is_not_said_finished(world: FollowWorld) -> None:
    """« Terminé » beside « vérification dans Plex » on « En cours »: one show, two answers."""
    _followed(world)
    world.settle_all()
    world.ownership.pairs = {(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)}
    _journey_at_plex(world, SHOW.wire, TunnelState.RUNNING, season=2)
    assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["acquiring"]

    # Past its bound the check stops for a person: « À traiter » says it, and the follow waits for nothing.
    _journey_at_plex(world, SHOW.wire, TunnelState.BLOCKED, season=2)
    assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["up_to_date"]


def test_a_film_still_checked_in_plex_is_not_said_up_to_date(world: FollowWorld) -> None:
    """The same hole for a film, owned the moment it is filed."""
    world.follows.create(actor(ALICE), FILM, title="Matrix", kind="movie", year=1999)
    world.settle_all()
    world.ownership.movies = True
    _journey_at_plex(world, FILM.wire, TunnelState.RUNNING, season=None)

    assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["acquiring"]
