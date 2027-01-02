"""One quality for everyone who asks a medium: the operator's rule between several followers (2026-12-31).

His words: « tu peux la télécharger dans la plus grosse qualité demandée […] la demande de suivi pour ceux qui ont
demandé une plus basse qualité est résolue […] on peut toujours télécharger qu'une seule qualité […] je peux le
redemander dans une meilleure qualité uniquement si j'ai le droit de demander une autre qualité ».

The five points, for a film and for a show (a season, an episode): one search at the highest quality asked; what
arrived above another's ask ends it, and is never asked again; what is held is asked again by nobody but in a strictly
better quality, by who may choose theirs; a higher quality asked while a lower one downloads waits for its filing.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._filters import apply_hard_filters
from personalscraper.acquire._pass_gates import resolve_effective_profile
from personalscraper.acquire.desired import QualityProfile, Resolution, source_criteria_from_json
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import WantedCandidate, WantedItem
from personalscraper.acquire.reconcile import owned_for, reconcile_wanted
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.events import AccountRightsChanged, RightsChangeCause
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follows import ChosenProfile
from personalscraper.app.acquisition.held_films import HeldFilm
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor
from personalscraper.app.acquisition.releases import release_handle
from personalscraper.app.acquisition.seasons import HeldShow
from personalscraper.app.acquisition.triggers import AcquisitionRuns
from personalscraper.app.errors import AppConflict, AppForbidden, AppNotFound, RefusalCode
from personalscraper.app.notifications.askers import BetterCopy, better_copy_of
from personalscraper.app.tunnels.on_its_way import Coming
from personalscraper.conf.models.acquire import CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._aired import seed_show
from tests.fixtures.acquire_rows import file_journey
from tests.unit.app.acquisition.follow_world import (
    ALICE,
    BOB,
    DAVE,
    FRANK,
    GRACE,
    IVAN,
    MEMBER,
    MEMBER_RIGHTS,
    NOW,
    OWNER,
    FollowWorld,
    actor,
)

FILM = AcquisitionKey.parse("tmdb:603")
SHOW = AcquisitionKey.parse("tvdb:81189")
FOLDER = Path("/library/disk1/Films/Film (1999)")
LOW_HASH = "a" * 40


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world that holds nothing.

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


def _follow(world: FollowWorld, account: AccountId, key: AcquisitionKey, floor: QualityFloor | None = None) -> int:
    """An account follows a medium, with a floor of its own or none.

    Args:
        world: The world.
        account: The account.
        key: The medium.
        floor: Its floor.

    Returns:
        The follow's row.
    """
    kind = "movie" if key is FILM else "show"
    chosen = None if floor is None else ChosenProfile(floor=floor)
    world.follows.create(actor(account), key, title="Title", kind=kind, year=1999, profile=chosen)  # type: ignore[arg-type]
    (row,) = world.store.follow.find_all_by_ref(key.ref(), kind=kind)  # type: ignore[arg-type]
    assert row.id is not None
    world.settle_all()
    return row.id


def _want(world: FollowWorld, followed_id: int, kind: str, status: str = "pending") -> int:
    """Write the row the detection would: the film, season 1, or its first episode; a film's ask already open stands.

    Args:
        world: The world.
        followed_id: The follow.
        kind: ``movie``, ``season`` or ``episode``.
        status: Its status.

    Returns:
        Its row.
    """
    ref = world.row(followed_id).media_ref
    numbers = {"movie": (None, None), "season": (1, None), "episode": (1, 1)}[kind]
    if kind == "movie" and (
        asked := world.store.wanted.find(followed_id=followed_id, kind="movie", season=None, episode=None)
    ):
        assert asked.id is not None
        world.store.wanted.set_status(asked.id, status)  # type: ignore[arg-type]
        return asked.id
    return world.store.wanted.add(
        WantedItem(
            media_ref=ref,
            kind=kind,  # type: ignore[arg-type]
            status=status,  # type: ignore[arg-type]
            enqueued_at=NOW,
            followed_id=followed_id,
            season=numbers[0],
            episode=numbers[1],
        )
    )


def _taken(world: FollowWorld, wanted_id: int) -> set[str]:
    """What the engine keeps of a 1080p and a 2160p release offered to a row: its own profile, its own filter.

    Args:
        world: The world.
        wanted_id: The row.

    Returns:
        The resolutions kept.
    """
    item = world.store.wanted.get(wanted_id)
    assert item is not None
    offered = [
        TrackerResult(
            provider="t",
            tracker_id=one,
            title=f"Title.1999.MULTI.VFF.{one}.WEB-DL.x265-GRP",
            size=ByteSize(8_000_000_000),
            seeders=5,
            leechers=0,
            resolution=one,
            source="WEB-DL",
            language="MULTI",
        )
        for one in ("1080p", "2160p")
    ]
    profile = resolve_effective_profile(world.store, item, QualityProfile())
    return {one.resolution or "" for one in apply_hard_filters(offered, profile)}


def _held(world: FollowWorld, quality: str | None) -> None:
    """The library holds the film in a quality.

    Args:
        world: The world.
        quality: Its quality, ``None`` when nothing says it.
    """
    world.held_films.films["tmdb:603"] = HeldFilm(folders=(FOLDER,), disk_readable=True, quality=quality)
    world.ownership.movies = True


def _file(world: FollowWorld, followed_id: int, wanted_id: int, quality: str) -> None:
    """A film's download ends: filed, its want closed by the sweep and its follow ended, as the passes do.

    Args:
        world: The world.
        followed_id: The follow.
        wanted_id: The want.
        quality: What was filed.
    """
    item = world.store.wanted.get(wanted_id)
    assert item is not None and item.grabbed_hash is not None
    ref = world.row(followed_id).media_ref
    world.store.provenance.upsert_grab(
        item.grabbed_hash, followed_id=followed_id, media_ref=ref, kind="movie", grabbed_at=NOW
    )
    file_journey(world.store, item.grabbed_hash, dispatch_path=str(FOLDER), dispatched_at=NOW + 1)
    _held(world, quality)
    reconcile_wanted(world.store, world.ownership, client_items={}, event_bus=EventBus())  # type: ignore[arg-type]
    assert world.status(wanted_id) == "done"
    world.store.follow.delete(followed_id)


def _daily_pass(world: FollowWorld) -> None:
    """The day's detection, then the supervisor's look at what waits.

    Args:
        world: The world.
    """
    config = SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        DetectService(
            store=world.store,
            ownership=world.ownership,  # type: ignore[arg-type]
            registry=MagicMock(),
            event_bus=EventBus(),
            config=config,  # type: ignore[arg-type]
        ).run(series=None, dry_run=False, today=date(2026, 1, 1), now=NOW + 86_400)
    world.follows.end_left_asks()
    world.follows.ask_higher_after()


def _open(world: FollowWorld, followed_id: int) -> list[WantedItem]:
    """The rows of a follow still asked for.

    Args:
        world: The world.
        followed_id: The follow.

    Returns:
        The rows neither done nor abandoned.
    """
    return [
        one
        for kind in ("movie", "season", "episode")
        for one in world.store.wanted.list_for_followed(followed_id, kind=kind)  # type: ignore[arg-type]
        if one.status not in ("done", "abandoned", "absorbed")
    ]


def _catalogued(world: FollowWorld, episodes: int) -> None:
    """The catalogue lists season 1's aired episodes of the show.

    Args:
        world: The world.
        episodes: How many.
    """
    seed_show(world.acquire_db, int(SHOW.provider_id), [(1, one) for one in range(1, episodes + 1)])


class TestOneSearchAtTheHighestQualityAsked:
    """Point 1: two followers, one row searched, the highest floor in force at the engine's own filter."""

    @pytest.mark.parametrize(("key", "kind"), [(FILM, "movie"), (SHOW, "season"), (SHOW, "episode")])
    def test_the_engine_takes_the_highest_asked_and_no_lower(
        self, world: FollowWorld, key: AcquisitionKey, kind: str
    ) -> None:
        """1080p for one and 2160p for the other: one row, and the 1080p release is refused."""
        followed = _follow(world, ALICE, key, QualityFloor.P1080)
        assert _follow(world, BOB, key, QualityFloor.P2160) == followed
        wanted = _want(world, followed, kind)

        assert _taken(world, wanted) == {"2160p"}
        assert [one.id for one in _open(world, followed)] == [wanted]

    @pytest.mark.parametrize(("key", "kind"), [(FILM, "movie"), (SHOW, "season"), (SHOW, "episode")])
    def test_a_follower_whose_right_is_withdrawn_no_longer_counts(
        self, world: FollowWorld, key: AcquisitionKey, kind: str
    ) -> None:
        """The role loses « choose one's quality »: its floor stops at the engine's filter, at once."""
        bus = EventBus()
        world.follows.subscribe(bus)
        followed = _follow(world, BOB, key, QualityFloor.P2160)
        wanted = _want(world, followed, kind)

        world.app_store.roles.update_role(
            MEMBER, name=None, rights=MEMBER_RIGHTS - {Right.ACQUISITION_QUALITY_OWN}, now=2.0
        )
        bus.emit(AccountRightsChanged(account_ids=(BOB,), cause=RightsChangeCause.ROLE_RIGHTS_CHANGED))

        assert _taken(world, wanted) == {"1080p", "2160p"}


class TestWhatArrivedAnswersEveryone:
    """Point 2: filed above what one asked, it is asked again by nothing that happens next."""

    def test_the_film_filed_ends_both_asks_and_nothing_asks_it_again(self, world: FollowWorld) -> None:
        """Both stay among those told; a day's pass, and the supervisor's looks, ask nothing."""
        followed = _follow(world, ALICE, FILM, QualityFloor.P1080)
        _follow(world, BOB, FILM, QualityFloor.P2160)
        wanted = _want(world, followed, "movie")
        assert world.store.wanted.mark_grabbed(wanted, LOW_HASH)

        _file(world, followed, wanted, "2160p")
        _daily_pass(world)
        _daily_pass(world)

        assert set(world.requesters(followed)) == {ALICE, BOB}  # who the arrival is pushed to
        assert world.row(followed).removed_at is not None
        assert _open(world, followed) == []
        assert world.primes() == []

    def test_a_film_filed_and_awaited_in_plex_is_not_asked_again_by_a_lowered_floor_nor_a_leave(
        self, world: FollowWorld
    ) -> None:
        """The follow still stands: the floor falls, then its asker leaves, and nothing below what is held is asked."""
        followed = _follow(world, ALICE, FILM, QualityFloor.P1080)
        _follow(world, BOB, FILM, QualityFloor.P2160)
        _want(world, followed, "movie", "done")
        _held(world, "2160p")

        world.follows.set_profile(actor(BOB), FILM, ChosenProfile(floor=QualityFloor.P720))
        world.follows.remove(actor(BOB), FILM)
        _daily_pass(world)

        assert _open(world, followed) == []
        assert world.primes() == []

    @pytest.mark.parametrize("floor", [QualityFloor.P720, QualityFloor.P2160])
    def test_an_episode_held_is_not_asked_again_whatever_the_floor(
        self, world: FollowWorld, floor: QualityFloor
    ) -> None:
        """A show's floor is its next episodes': one held is asked again by no change of it."""
        followed = _follow(world, ALICE, SHOW, QualityFloor.P1080)
        _want(world, followed, "episode", "done")
        world.ownership.pairs = {(1, 1)}

        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=floor))
        _daily_pass(world)

        assert _open(world, followed) == []


class TestWhatIsHeldIsNotTakenAgain:
    """Point 3: no act of an account downloads again what the library holds."""

    @pytest.mark.parametrize("account", [IVAN, BOB, GRACE])
    def test_a_held_film_is_not_followed(self, world: FollowWorld, account: AccountId) -> None:
        """« Suivre » a film held is refused to everyone, and writes nothing."""
        _held(world, "1080p")

        with pytest.raises(AppConflict) as refusal:
            _follow(world, account, FILM)

        assert refusal.value.code is RefusalCode.ACQUISITION_HELD
        assert world.store.follow.list_all() == []

    def test_a_held_film_another_still_asks_for_is_not_joined(self, world: FollowWorld) -> None:
        """Filed, awaited in Plex: another's card gives no second ask; its own asker reads its follow back."""
        followed = _follow(world, ALICE, FILM)
        _held(world, "1080p")

        with pytest.raises(AppConflict):
            _follow(world, IVAN, FILM)
        assert _follow(world, ALICE, FILM) == followed
        assert set(world.requesters(followed)) == {ALICE}

    def test_a_library_nobody_can_read_refuses_nothing(self, world: FollowWorld) -> None:
        """Unknown is no « held »: the follow is made, and the detection ends it if the film is there."""
        world.held_films.unreadable = True

        assert _follow(world, IVAN, FILM)

    def test_an_account_that_may_not_choose_its_quality_replaces_nothing(self, world: FollowWorld) -> None:
        """``askReplacement`` needs the deletion, or one's own quality."""
        _held(world, "720p")

        with pytest.raises(AppForbidden):
            world.follows.ask_replacement(actor(IVAN), FILM, title="Film", year=1999, asked=QualityFloor.P2160)

    @pytest.mark.parametrize(("key", "kind"), [(FILM, "movie"), (SHOW, "episode"), (SHOW, "season")])
    def test_a_release_is_not_picked_for_what_is_held(self, world: FollowWorld, key: AcquisitionKey, kind: str) -> None:
        """A row the sweep has not closed yet takes no pick; under a replacement it does."""
        followed = _follow(world, ALICE, key)
        _catalogued(world, 1) if kind == "season" else None
        wanted = _want(world, followed, kind, "available")
        candidate = WantedCandidate(
            rank=1, provider="c411", title="Title.1080p", info_hash="b" * 40, size_bytes=1, seeders=1, resolution=None,
            source=None, language=None, score=1, season=None, episode=None, searched_at=1,
        )  # fmt: skip
        world.store.candidates.replace(wanted, [candidate])
        world.ownership.movies, world.ownership.pairs = True, {(1, 1)}
        triggers = AcquisitionRuns(
            open_store=world.open_store,
            runs=world.runs,
            owner=lambda: OWNER,
            clock=lambda: world.clock,
            open_ownership=lambda: world.ownership,
        )

        with pytest.raises(AppConflict) as refusal:
            triggers.grab(actor(ALICE), key, release_handle(wanted, candidate))

        assert refusal.value.code is RefusalCode.ACQUISITION_HELD
        if kind == "movie":
            world.store.follow.set_replace_owned(followed)
            assert triggers.grab(actor(ALICE), key, release_handle(wanted, candidate))

    def test_a_season_mostly_held_is_asked_for_what_it_lacks(self, world: FollowWorld) -> None:
        """Four of six held: two episodes asked, no pack; asked twice, nothing more is written."""
        followed = _follow(world, ALICE, SHOW)
        _catalogued(world, 6)
        world.ownership.pairs = {(1, 1), (1, 2), (1, 3), (1, 4)}

        first = world.seasons.ask(actor(ALICE), SHOW, 1)
        again = world.seasons.ask(actor(ALICE), SHOW, 1)

        assert [(one.kind, one.episode, one.trigger) for one in _open(world, followed)] == [
            ("episode", 5, "manual"),
            ("episode", 6, "manual"),
        ]
        assert (first.absorbed_count, first.reused, again.reused) == (2, False, True)

    def test_a_season_held_whole_is_asked_for_nothing(self, world: FollowWorld) -> None:
        """No row, no search, the count says it."""
        followed = _follow(world, ALICE, SHOW)
        _catalogued(world, 2)
        world.ownership.pairs = {(1, 1), (1, 2)}

        answer = world.seasons.ask(actor(ALICE), SHOW, 1)

        assert (answer.absorbed_count, answer.queued, answer.reused) == (0, False, False)
        assert _open(world, followed) == []


class TestAStrictlyBetterCopy:
    """Point 4: who chooses its own quality asks a held film again above the copy in place, and only so."""

    def test_it_is_asked_above_the_copy_by_the_replacements_path(self, world: FollowWorld) -> None:
        """The want carries the copy in place and the quality asked: the engine takes nothing below it."""
        _held(world, "1080p")

        view = world.follows.ask_replacement(actor(BOB), FILM, title="Film", year=1999, asked=QualityFloor.P2160)

        (follow,) = world.store.follow.list_all()
        assert follow.id is not None and view.replacing is True
        (want,) = _open(world, follow.id)
        criteria = source_criteria_from_json(want.criteria_json)
        assert criteria.held_copy is not None and criteria.held_copy.resolution == "1080p"
        assert criteria.preferred_resolution is Resolution.R2160P
        assert _taken(world, want.id or 0) == {"2160p"}
        assert not owned_for(world.store, world.ownership, want)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("quality", "asked", "code"),
        [
            ("1080p", QualityFloor.P1080, RefusalCode.REPLACEMENT_NOT_BETTER),
            ("2160p", QualityFloor.P1080, RefusalCode.REPLACEMENT_NOT_BETTER),
            (None, QualityFloor.P2160, RefusalCode.REPLACEMENT_QUALITY_UNKNOWN),
            ("1080p", None, RefusalCode.RIGHT_MISSING),
        ],
    )
    def test_never_the_same_nor_lower_nor_over_an_unknown_one(
        self, world: FollowWorld, quality: str | None, asked: QualityFloor | None, code: RefusalCode
    ) -> None:
        """Refused, nothing written."""
        _held(world, quality)

        with pytest.raises((AppConflict, AppForbidden)) as refusal:
            world.follows.ask_replacement(actor(BOB), FILM, title="Film", year=1999, asked=asked)

        assert refusal.value.code is code
        assert world.store.follow.list_all() == []

    def test_it_also_asks_the_right_to_request(self, world: FollowWorld) -> None:
        """An account that asks for nothing asks for no better copy either."""
        _held(world, "1080p")

        with pytest.raises(AppForbidden):
            world.follows.ask_replacement(actor(FRANK), FILM, title="Film", year=1999, asked=QualityFloor.P2160)

    def test_an_instance_that_forbids_the_deletion_replaces_nothing(self, world: FollowWorld) -> None:
        """The filing would delete the copy in place: the ceiling on ``library.delete`` holds for a better copy too."""
        _held(world, "1080p")
        ceiling = InstanceCeiling(forbidden=frozenset({Right.LIBRARY_DELETE}), read_only=False)

        for account in (BOB, GRACE):
            with pytest.raises(AppForbidden):
                world.follows.ask_replacement(
                    actor(account, ceiling=ceiling), FILM, title="Film", year=1999, asked=QualityFloor.P2160
                )

    def test_who_deletes_from_the_library_keeps_what_they_had(self, world: FollowWorld) -> None:
        """No quality given, over a copy nothing says the quality of: asked, as before."""
        _held(world, None)

        assert world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999).replacing is True

    def test_what_a_replacement_asked_does_not_outlive_it(self, world: FollowWorld) -> None:
        """Abandoned, the film gone from the library, then followed: its want reopens on the profile alone."""
        _held(world, "1080p")
        world.follows.ask_replacement(actor(BOB), FILM, title="Film", year=1999, asked=QualityFloor.P2160)
        world.follows.remove(actor(BOB), FILM)
        world.held_films.films.clear()
        world.ownership.movies = False

        followed = _follow(world, BOB, FILM)
        _daily_pass(world)

        (want,) = _open(world, followed)
        assert _taken(world, want.id or 0) == {"1080p", "2160p"}


class TestAHigherQualityAskedWhileALowerOneDownloads:
    """Point 5: the download under way is filed; then the film is asked once above it."""

    def _downloading(self, world: FollowWorld) -> tuple[int, int]:
        """Ivan's film downloads in 1080p.

        Args:
            world: The world.

        Returns:
            The follow and its want.
        """
        followed = _follow(world, IVAN, FILM)
        wanted = _want(world, followed, "movie")
        assert world.store.wanted.mark_grabbed(wanted, LOW_HASH)
        return followed, wanted

    def test_the_download_goes_on_then_the_higher_one_is_asked_once(self, world: FollowWorld) -> None:
        """One want at a time; Ivan's ask is answered by the first copy, Bob's by the second."""
        followed, first = self._downloading(world)
        _follow(world, BOB, FILM, QualityFloor.P2160)
        assert world.status(first) == "grabbed"
        assert world.follows.ask_higher_after() == 0  # nothing while it downloads

        _file(world, followed, first, "1080p")
        _daily_pass(world)

        (want,) = _open(world, followed)
        assert want.id != first and _taken(world, want.id or 0) == {"2160p"}
        assert set(world.requesters(followed)) == {BOB}
        assert world.row(followed).replace_owned is True and world.primes() == [followed]
        world.settle_all()
        _daily_pass(world)
        assert [one.id for one in _open(world, followed)] == [want.id]

        assert world.store.wanted.mark_grabbed(want.id or 0, "c" * 40)
        _file(world, followed, want.id or 0, "2160p")
        _daily_pass(world)
        assert _open(world, followed) == []

    @pytest.mark.parametrize("filed", ["2160p"])
    def test_a_copy_filed_good_enough_asks_nothing(self, world: FollowWorld, filed: str) -> None:
        """What came was already what the other asked."""
        followed, first = self._downloading(world)
        _follow(world, BOB, FILM, QualityFloor.P2160)

        _file(world, followed, first, filed)
        _daily_pass(world)

        assert _open(world, followed) == []

    def test_the_wish_taken_back_before_the_filing_asks_nothing(self, world: FollowWorld) -> None:
        """Bob leaves: nobody asks more than the copy filed."""
        followed, first = self._downloading(world)
        _follow(world, BOB, FILM, QualityFloor.P2160)
        world.follows.remove(actor(BOB), FILM)

        _file(world, followed, first, "1080p")
        _daily_pass(world)

        assert _open(world, followed) == []

    def test_a_copy_picked_by_hand_below_the_floor_is_not_asked_again(self, world: FollowWorld) -> None:
        """A lower copy a person chose is their choice (ruling of 2026-12-29): no floor moved, nothing is asked."""
        followed = _follow(world, BOB, FILM, QualityFloor.P2160)
        first = _want(world, followed, "movie")
        assert world.store.wanted.mark_grabbed(first, LOW_HASH)

        _file(world, followed, first, "1080p")
        _daily_pass(world)

        assert _open(world, followed) == []

    def test_a_library_that_does_not_answer_is_asked_again(self, world: FollowWorld) -> None:
        """The wish is kept until the copy can be read."""
        followed, first = self._downloading(world)
        _follow(world, BOB, FILM, QualityFloor.P2160)
        _file(world, followed, first, "1080p")
        world.held_films.unreadable = True
        assert world.follows.ask_higher_after() == 0

        world.held_films.unreadable = False

        assert world.follows.ask_higher_after() == 1


class TestAReplacementAnotherAlreadyAsked:
    """A replacement runs: another account joins it, whether or not it sees whose it is."""

    def _ask(self, world: FollowWorld, account: AccountId, asked: QualityFloor | None = QualityFloor.P2160) -> int:
        """An account asks the held film again.

        Args:
            world: The world.
            account: The account.
            asked: The quality asked.

        Returns:
            The follow.
        """
        view = world.follows.ask_replacement(actor(account), FILM, title="Film", year=1999, asked=asked)
        assert view.replacing is True
        (follow,) = world.store.follow.list_all()
        assert follow.id is not None
        world.settle_all()
        return follow.id

    @pytest.mark.parametrize("second", [BOB, DAVE])
    def test_it_is_joined_with_no_second_search(self, world: FollowWorld, second: AccountId) -> None:
        """Same quality: a requester more, the same request, nothing asked of the supervisor."""
        _held(world, "1080p")
        followed = self._ask(world, ALICE)
        (want,) = _open(world, followed)
        primes = world.primes()

        assert self._ask(world, second) == followed

        assert set(world.requesters(followed)) == {ALICE, second}
        assert _open(world, followed) == [want] and world.primes() == primes

    def test_a_lower_quality_joins_the_higher_search(self, world: FollowWorld) -> None:
        """What arrives in 2160p answers who asked 1080p."""
        _held(world, "720p")
        followed = self._ask(world, ALICE)
        (want,) = _open(world, followed)

        self._ask(world, BOB, QualityFloor.P1080)

        assert _open(world, followed) == [want]
        assert _taken(world, want.id or 0) == {"2160p"}

    def test_a_higher_quality_raises_the_search_once(self, world: FollowWorld) -> None:
        """One row still, now searched in 2160p."""
        _held(world, "720p")
        followed = self._ask(world, ALICE, QualityFloor.P1080)
        (want,) = _open(world, followed)
        assert _taken(world, want.id or 0) == {"1080p", "2160p"}

        self._ask(world, BOB)

        assert [one.id for one in _open(world, followed)] == [want.id]
        assert _taken(world, want.id or 0) == {"2160p"}

    @pytest.mark.parametrize("again", [QualityFloor.P2160, QualityFloor.P1080, None])
    def test_who_already_asks_it_is_refused_unless_it_asks_higher(
        self, world: FollowWorld, again: QualityFloor | None
    ) -> None:
        """Its own ask stands: the same, a lower or no quality is refused; nothing is written."""
        _held(world, "720p")
        followed = self._ask(world, GRACE)
        before = _open(world, followed)

        with pytest.raises(AppConflict) as refusal:
            world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999, asked=again)

        assert refusal.value.code is RefusalCode.REPLACEMENT_ALREADY_ASKED
        assert _open(world, followed) == before

    def test_who_already_asks_it_may_ask_higher(self, world: FollowWorld) -> None:
        """Its own quality rises, and the search's with it."""
        _held(world, "720p")
        followed = self._ask(world, BOB, QualityFloor.P1080)
        (want,) = _open(world, followed)

        assert self._ask(world, BOB) == followed

        assert [one.id for one in _open(world, followed)] == [want.id]
        assert _taken(world, want.id or 0) == {"2160p"}
        assert set(world.requesters(followed)) == {BOB}

    def test_the_first_asker_leaves_and_the_second_stays(self, world: FollowWorld) -> None:
        """The request goes on for who stays, in the quality who stays asked."""
        _held(world, "720p")
        followed = self._ask(world, ALICE)
        self._ask(world, BOB, QualityFloor.P1080)
        (want,) = _open(world, followed)

        world.follows.remove(actor(ALICE), FILM)

        assert set(world.requesters(followed)) == {BOB}
        assert world.row(followed).replace_owned is True
        assert [one.id for one in _open(world, followed)] == [want.id]
        assert _taken(world, want.id or 0) == {"1080p", "2160p"}

    def test_the_last_one_leaving_ends_it(self, world: FollowWorld) -> None:
        """Nobody asks any more: the replacement ends, as it did for one asker."""
        _held(world, "1080p")
        followed = self._ask(world, ALICE)
        self._ask(world, BOB)

        world.follows.remove(actor(ALICE), FILM)
        world.follows.remove(actor(BOB), FILM)

        assert world.row(followed).replace_owned is False and _open(world, followed) == []

    def test_joined_while_its_release_downloads_nothing_more_is_asked(self, world: FollowWorld) -> None:
        """The same quality is already coming: it goes to its end, answers both, and no search follows."""
        _held(world, "1080p")
        followed = self._ask(world, ALICE)
        (want,) = _open(world, followed)
        assert world.store.wanted.mark_grabbed(want.id or 0, "c" * 40)

        self._ask(world, BOB)
        assert world.status(want.id or 0) == "grabbed"
        _file(world, followed, want.id or 0, "2160p")
        _daily_pass(world)

        assert set(world.requesters(followed)) == {ALICE, BOB}
        assert _open(world, followed) == []

    @pytest.mark.parametrize("second", [BOB, GRACE])
    def test_a_higher_one_asked_while_it_downloads_is_asked_once_after(
        self, world: FollowWorld, second: AccountId
    ) -> None:
        """The 1080p on its way is filed over the 720p; then 2160p is asked, for who asked it alone."""
        _held(world, "720p")
        followed = self._ask(world, ALICE, QualityFloor.P1080)
        (first,) = _open(world, followed)
        assert world.store.wanted.mark_grabbed(first.id or 0, LOW_HASH)

        self._ask(world, second)
        assert [one.id for one in _open(world, followed)] == [first.id]
        assert world.status(first.id or 0) == "grabbed"
        _file(world, followed, first.id or 0, "1080p")
        world.store.follow.clear_replace_owned(followed)
        _daily_pass(world)

        (want,) = _open(world, followed)
        assert want.id != first.id and _taken(world, want.id or 0) == {"2160p"}
        assert set(world.requesters(followed)) == {second}
        _daily_pass(world)
        assert [one.id for one in _open(world, followed)] == [want.id]

    def test_a_replacement_asked_over_a_film_just_filed_is_not_asked_twice(self, world: FollowWorld) -> None:
        """The film's first want is closed; the lower copy then picked by hand is the person's choice."""
        followed = _follow(world, BOB, FILM)
        first = _want(world, followed, "movie")
        assert world.store.wanted.mark_grabbed(first, LOW_HASH)
        world.store.wanted.mark_done(first)
        _held(world, "720p")
        self._ask(world, BOB)
        (want,) = _open(world, followed)
        assert world.store.wanted.mark_grabbed(want.id or 0, "c" * 40)

        _file(world, followed, want.id or 0, "1080p")
        _daily_pass(world)

        assert _open(world, followed) == []

    def test_a_quality_of_its_own_changed_moves_the_search(self, world: FollowWorld) -> None:
        """The quality page writes the same ask: the running search follows it."""
        _held(world, "720p")
        followed = self._ask(world, BOB, QualityFloor.P1080)
        (want,) = _open(world, followed)

        world.follows.set_profile(actor(BOB), FILM, ChosenProfile(floor=QualityFloor.P2160))

        assert _taken(world, want.id or 0) == {"2160p"}


class TestASeasonOthersAskFor:
    """Asked of a show an unseen account follows, a season joins what stands, and says nothing of them."""

    def _held_show(self, world: FollowWorld, owned: set[tuple[int, int]]) -> int:
        """Alice follows a show the library holds in part.

        Args:
            world: The world.
            owned: The episodes held.

        Returns:
            The follow.
        """
        followed = _follow(world, ALICE, SHOW)
        _catalogued(world, 3)
        world.ownership.pairs = owned
        world.shows.shows["tvdb:81189"] = HeldShow(
            title="Title",
            year=1999,
            ref=MediaRef(tvdb_id=81189),
            owned=frozenset(owned),
        )
        return followed

    def test_it_joins_with_one_search(self, world: FollowWorld) -> None:
        """Nothing asked yet: the season is written once, on the standing follow, both its askers."""
        followed = self._held_show(world, {(1, 1)})

        answer = world.seasons.ask(actor(BOB), SHOW, 1)

        assert (answer.queued, answer.reused) == (True, False)
        assert set(world.requesters(followed)) == {ALICE, BOB}
        assert len(_open(world, followed)) == 1

    def test_already_asked_it_answers_as_if_it_opened_it(self, world: FollowWorld) -> None:
        """Its search waits already: no second one, and no word that somebody asked before."""
        followed = self._held_show(world, {(1, 1)})
        world.seasons.ask(actor(ALICE), SHOW, 1)

        answer = world.seasons.ask(actor(BOB), SHOW, 1)

        assert (answer.queued, answer.reused) == (True, False)
        assert set(world.requesters(followed)) == {ALICE, BOB}
        assert len(_open(world, followed)) == 1 and world.primes() == [followed]

    def test_on_its_way_it_is_joined_too(self, world: FollowWorld) -> None:
        """Its episodes are downloading one by one: theirs too, nothing more is asked."""
        followed = self._held_show(world, {(1, 1), (1, 2)})
        world.grabbed(world.episode(followed, 1, 3, "grabbed"), LOW_HASH)

        answer = world.seasons.ask(actor(BOB), SHOW, 1)

        assert (answer.queued, answer.reused) == (True, False)
        assert set(world.requesters(followed)) == {ALICE, BOB}
        assert world.primes() == []

    def test_on_its_way_with_no_episode_list_it_is_joined_too(self, world: FollowWorld) -> None:
        """The season's pack downloads and no list says what aired: joined, never searched again."""
        followed = _follow(world, ALICE, SHOW)
        world.shows.shows["tvdb:81189"] = HeldShow(
            title="Title", year=1999, ref=MediaRef(tvdb_id=81189), owned=frozenset()
        )
        coming = Coming({SHOW.wire: frozenset({(1, None)})})
        world.seasons._on_its_way = lambda: coming  # noqa: SLF001 — a journey's pack, no row of the follow
        asked = len(_open(world, followed))

        answer = world.seasons.ask(actor(BOB), SHOW, 1)

        assert (answer.queued, answer.reused) == (True, False)
        assert set(world.requesters(followed)) == {ALICE, BOB}
        assert (len(_open(world, followed)), world.primes()) == (asked, [])

    def test_held_whole_it_is_a_held_season(self, world: FollowWorld) -> None:
        """The answer of any held season, and nobody joined."""
        followed = self._held_show(world, {(1, 1), (1, 2), (1, 3)})

        answer = world.seasons.ask(actor(BOB), SHOW, 1)

        assert (answer.absorbed_count, answer.queued, answer.reused) == (0, False, False)
        assert set(world.requesters(followed)) == {ALICE}

    def test_who_sees_it_joins_by_following_it(self, world: FollowWorld) -> None:
        """Dave sees everyone's follows: he is told it is not his, as before."""
        self._held_show(world, {(1, 1)})

        with pytest.raises(AppForbidden):
            world.seasons.ask(actor(DAVE), SHOW, 1)

    def test_a_show_the_library_does_not_hold_answers_as_one_nobody_follows(self, world: FollowWorld) -> None:
        """No sheet offers its seasons: the answer is the same whether somebody follows it or not."""
        _follow(world, ALICE, SHOW)

        with pytest.raises(AppNotFound):
            world.seasons.ask(actor(BOB), SHOW, 1)


class TestTheBetterCopyIsTold:
    """The operator, 2026-12-31: who asked for a better copy is told it arrived, and nobody else is."""

    def _filed(self, world: FollowWorld, release: str, *, info_hash: str = "ab" * 20) -> int:
        """The replacement's download is filed over the copy held; its want is not closed yet.

        Args:
            world: The world, its film asked again.
            release: The release's name.
            info_hash: Its torrent.

        Returns:
            The want.
        """
        (follow,) = world.store.follow.list_all()
        assert follow.id is not None
        (want,) = _open(world, follow.id)
        assert want.id is not None
        world.grabbed(want.id, info_hash)
        world.store.provenance.upsert_grab(
            info_hash,
            followed_id=follow.id,
            media_ref=follow.media_ref,
            kind="movie",
            release_name=release,
            grabbed_at=NOW,
        )
        file_journey(world.store, info_hash, dispatch_path=str(FOLDER), dispatched_at=NOW + 1)
        return want.id

    def _told(self, world: FollowWorld) -> BetterCopy | None:
        """What the filing in the film's folder tells.

        Args:
            world: The world.

        Returns:
            It.
        """
        return better_copy_of(world.open_store, world.app_store, FILM.ref(), FOLDER)

    def test_who_asked_is_told_the_quality_and_a_mere_follower_is_not(self, world: FollowWorld) -> None:
        """Before the sweep closes the want, and after it: the push reads the same."""
        followed_id = _follow(world, ALICE, FILM)
        _held(world, "1080p")
        world.follows.ask_replacement(actor(BOB), FILM, title="Film", year=1999, asked=QualityFloor.P2160)
        want = self._filed(world, "Film.1999.MULTi.2160p.WEB-DL.x265-GRP")

        assert self._told(world) == BetterCopy(frozenset({str(BOB)}), "2160p")

        world.store.wanted.mark_done(want)
        world.store.follow.clear_replace_owned(followed_id)
        assert self._told(world) == BetterCopy(frozenset({str(BOB)}), "2160p")

    def test_a_better_source_of_one_quality_claims_no_new_quality(self, world: FollowWorld) -> None:
        """« est maintenant en 1080p » was already true."""
        _held(world, "1080p")
        world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999)
        self._filed(world, "Film.1999.MULTi.1080p.BluRay.x265-GRP")

        assert self._told(world) == BetterCopy(frozenset({str(GRACE)}), None)

    def test_a_copy_added_by_hand_since_is_told_to_nobody(self, world: FollowWorld) -> None:
        """The last filing is no release anybody asked for here."""
        _held(world, "1080p")
        world.follows.ask_replacement(actor(BOB), FILM, title="Film", year=1999, asked=QualityFloor.P2160)
        self._filed(world, "Film.1999.MULTi.2160p.WEB-DL.x265-GRP")
        by_hand = "cd" * 20
        world.store.provenance.upsert_grab(
            by_hand, followed_id=None, media_ref=FILM.ref(), kind="movie", release_name="Film.720p", grabbed_at=NOW
        )
        file_journey(world.store, by_hand, dispatch_path=str(FOLDER), dispatched_at=NOW + 2)

        assert self._told(world) is None

    def test_the_first_copy_of_a_film_is_no_better_copy(self, world: FollowWorld) -> None:
        """Nothing was held: its arrival is the ordinary one."""
        followed_id = _follow(world, BOB, FILM)
        _want(world, followed_id, "movie")
        self._filed(world, "Film.1999.MULTi.2160p.WEB-DL.x265-GRP")

        assert self._told(world) is None
