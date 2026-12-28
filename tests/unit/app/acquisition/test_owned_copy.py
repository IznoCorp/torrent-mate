"""``SearchResult.ownedCopy``: the held copy of a film, as the replacement dialog reads it (row 1012).

The seeding answer is the delete authority's (``tests/acquire/test_replacement_seed_duty.py`` proves it the
filing's own); here, how a film held in several folders combines its folders' answers, what the reader says
when the authority cannot be opened, the follow's flag read back, and the search flagging owned films only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path

import pytest

from personalscraper.acquire.delete_authority import (
    SEED_DUTY_ELSEWHERE,
    SEED_DUTY_NONE,
    SEED_DUTY_UNKNOWN,
    SEED_DUTY_WAITS,
    ReplacementSeedDuty,
)
from personalscraper.acquire.desired import HeldCopy, ProfileOverride, SourceCriteria, source_criteria_to_json
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.acquisition.held_films import HeldFilm
from personalscraper.app.acquisition.owned_copy import (
    OwnedCopy,
    OwnedCopyReader,
    ProfileInForce,
    combined_duty,
    filing_authority,
)
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.models.acquisition_reads import OwnedCopyModel
from tests.fixtures.acquire_rows import remove_follow_row

FILM = MediaRef(tmdb_id=603)
ONE = Path("/library/disk1/Film (1999)")
TWO = Path("/library/disk2/Film (1999)")


class _Held:
    """The library holds the film in the folders given."""

    def __init__(self, *folders: Path, readable: bool = True) -> None:
        """Hold the folders.

        Args:
            *folders: The film's folders; none: the film is not held.
            readable: Whether every folder answers.
        """
        self.folders = folders
        self.readable = readable

    def held(self, ref: MediaRef) -> HeldFilm | None:
        """The film held.

        Args:
            ref: Ignored.

        Returns:
            The film, ``None`` with no folder.
        """
        return HeldFilm(folders=self.folders, disk_readable=self.readable) if self.folders else None


class _Authority:
    """A delete authority answering a duty per folder."""

    def __init__(self, duties: dict[Path, ReplacementSeedDuty | None]) -> None:
        """Hold the answers.

        Args:
            duties: The duty per folder.
        """
        self.duties = duties

    def replacement_seed_duty(self, folder: Path) -> ReplacementSeedDuty | None:
        """The folder's duty.

        Args:
            folder: The folder.

        Returns:
            Its duty.
        """
        return self.duties[folder]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An acquire store on a temp ``acquire.db``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    built = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield built
    finally:
        built.close()


def _reader(
    store: ConcreteAcquireStore, held: _Held, duties: dict[Path, ReplacementSeedDuty | None]
) -> OwnedCopyReader:
    """The reader over the fakes and the store.

    Args:
        store: The acquire store (its follows).
        held: The library.
        duties: The authority's answers.

    Returns:
        The reader.
    """

    @contextmanager
    def authority() -> Iterator[_Authority]:
        yield _Authority(duties)

    return OwnedCopyReader(
        held=held,
        authority=authority,  # type: ignore[arg-type]
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=store.db_path)),
    )


class TestCombinedDuty:
    """A film held in several folders reads its gravest folder; an unreadable one reads null."""

    @pytest.mark.parametrize(
        ("duties", "expected"),
        [
            ([SEED_DUTY_NONE, SEED_DUTY_ELSEWHERE], SEED_DUTY_ELSEWHERE),
            ([SEED_DUTY_ELSEWHERE, SEED_DUTY_UNKNOWN], SEED_DUTY_UNKNOWN),
            ([SEED_DUTY_UNKNOWN, SEED_DUTY_WAITS], SEED_DUTY_WAITS),
            ([SEED_DUTY_NONE], SEED_DUTY_NONE),
        ],
    )
    def test_the_gravest_folder_wins(self, duties: list[str], expected: str) -> None:
        """None < seedsElsewhere < unknown < waits."""
        combined = combined_duty([ReplacementSeedDuty(one, None) for one in duties])

        assert combined is not None and combined.duty == expected

    def test_an_unreadable_folder_reads_null(self) -> None:
        """One folder whose obligations cannot be read: the filing waits, the field is null."""
        assert combined_duty([ReplacementSeedDuty(SEED_DUTY_WAITS, 5), None]) is None

    def test_the_latest_instant_is_kept(self) -> None:
        """Owed until the latest instant any folder names."""
        combined = combined_duty(
            [
                ReplacementSeedDuty(SEED_DUTY_WAITS, 5),
                ReplacementSeedDuty(SEED_DUTY_NONE, None),
                ReplacementSeedDuty(SEED_DUTY_ELSEWHERE, 9),
            ]
        )

        assert combined == ReplacementSeedDuty(SEED_DUTY_WAITS, 9)


class TestTheReader:
    """The held copy as the dialog reads it."""

    def test_a_held_film_reads_its_duty_its_disk_and_no_replacement(self, store: ConcreteAcquireStore) -> None:
        """Both folders read, the gravest kept; no follow: ``replacing`` false."""
        reader = _reader(
            store,
            _Held(ONE, TWO, readable=False),
            {ONE: ReplacementSeedDuty(SEED_DUTY_NONE, None), TWO: ReplacementSeedDuty(SEED_DUTY_WAITS, 9)},
        )

        assert reader.owned_copy(FILM) == OwnedCopy(
            seed_duty=SEED_DUTY_WAITS, seed_owed_until=9, disk_readable=False, replacing=False
        )

    def test_a_replacement_asked_reads_replacing(self, store: ConcreteAcquireStore) -> None:
        """The film's follow carries the flag: ``replacing`` true."""
        followed = store.follow.add(FollowedSeries(media_ref=FILM, title="Film", added_at=1, kind="movie"))
        store.follow.set_replace_owned(followed)
        reader = _reader(store, _Held(ONE), {ONE: ReplacementSeedDuty(SEED_DUTY_NONE, None)})

        copy = reader.owned_copy(FILM)

        assert copy is not None and copy.replacing is True

    def test_the_profile_in_force_is_read_whoever_chose_it(self, store: ConcreteAcquireStore) -> None:
        """The confirmation shows it and fixes it; changed since the ask, it may be confirmed again."""
        followed = store.follow.add(FollowedSeries(media_ref=FILM, title="Film", added_at=1, kind="movie"))
        reader = _reader(store, _Held(ONE), {ONE: ReplacementSeedDuty(SEED_DUTY_NONE, None)})
        copy = reader.owned_copy(FILM)
        assert copy is not None and (copy.profile, copy.confirmable) == (ProfileInForce(), False)

        lower = ProfileOverride(prefers={"resolution": "720p"})
        store.follow.set_profile_override(followed, lower)
        copy = reader.owned_copy(FILM)
        assert copy is not None and (copy.profile, copy.confirmable) == (ProfileInForce(override=lower), False)

        store.follow.set_replace_owned(followed)
        criteria = SourceCriteria(held_copy=HeldCopy(resolution="2160p"))
        store.wanted.add(
            WantedItem(
                media_ref=FILM,
                kind="movie",
                status="pending",
                enqueued_at=1,
                followed_id=followed,
                criteria_json=source_criteria_to_json(criteria),
            )
        )
        copy = reader.owned_copy(FILM)
        assert copy is not None and (copy.replacing, copy.confirmable) == (True, True)

    def test_a_removed_follow_carrying_the_flag_reads_no_replacement(self, store: ConcreteAcquireStore) -> None:
        """``replacing`` is the standing follow's alone.

        The follow was removed while its torrent is in flight: the server would accept a new ask, so the
        screen must not read « demandé ».
        """
        followed = store.follow.add(FollowedSeries(media_ref=FILM, title="Film", added_at=1, kind="movie"))
        store.follow.set_replace_owned(followed)
        remove_follow_row(store, followed, now=5)
        reader = _reader(store, _Held(ONE), {ONE: ReplacementSeedDuty(SEED_DUTY_NONE, None)})

        copy = reader.owned_copy(FILM)

        assert copy is not None and copy.replacing is False

    def test_follows_that_cannot_be_read_read_no_replacement(self, store: ConcreteAcquireStore) -> None:
        """``acquire.db`` does not open for the flag: ``replacing`` false, the copy still read."""

        def unopenable() -> ConcreteAcquireStore:
            raise OSError("acquire.db does not open")

        reader = _reader(store, _Held(ONE), {ONE: ReplacementSeedDuty(SEED_DUTY_NONE, None)})
        reader._open_store = unopenable  # type: ignore[method-assign]

        copy = reader.owned_copy(FILM)

        assert copy is not None and copy.replacing is False and copy.seed_duty == SEED_DUTY_NONE
        assert copy.profile is None, "unread is not « the plain profile »"

    def test_a_film_not_held_reads_none(self, store: ConcreteAcquireStore) -> None:
        """No live file: no copy."""
        assert _reader(store, _Held(), {}).owned_copy(FILM) is None

    def test_an_authority_that_cannot_be_opened_reads_null(self, store: ConcreteAcquireStore) -> None:
        """The authority does not open: the obligations are unread, the field is null — never ``none``."""

        @contextmanager
        def broken() -> Iterator[_Authority]:
            raise OSError("acquire.db does not open")
            yield  # pragma: no cover

        reader = OwnedCopyReader(held=_Held(ONE), authority=broken, open_store=lambda: store)  # type: ignore[arg-type]

        copy = reader.owned_copy(FILM)

        assert copy is not None and copy.seed_duty is None and copy.seed_owed_until is None


class TestFilingAuthority:
    """The authority opened for one read: a client that cannot be borrowed is no client."""

    def test_a_client_that_cannot_be_borrowed_builds_the_authority_with_none(self, tmp_path: Path) -> None:
        """The client's borrow raises: the authority is built with no client (it then answers ``unknown``)."""
        built: list[object | None] = []

        def borrow() -> nullcontext[None]:
            raise ConnectionError("client unreachable")

        def build(store: ConcreteAcquireStore, client: object | None) -> object:
            built.append(client)
            return object()

        with filing_authority(
            lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
            borrow,  # type: ignore[arg-type]
            build,  # type: ignore[arg-type]
        ):
            pass

        assert built == [None]


class TestTheModel:
    """The contract's ``OwnedCopy``."""

    def test_the_model_serves_the_five_answers_by_their_wire_names(self) -> None:
        """``seedDuty`` is one of the four words, or null."""
        for duty in (SEED_DUTY_NONE, SEED_DUTY_ELSEWHERE, SEED_DUTY_WAITS, SEED_DUTY_UNKNOWN, None):
            copy = OwnedCopy(duty, None, True, False, folders=("films/Film (1999)",), quality="1080p")
            body = OwnedCopyModel.from_copy(copy).model_dump(by_alias=True)

            assert body == {
                "seedDuty": duty,
                "seedOwedUntil": None,
                "diskReadable": True,
                "replacing": False,
                "folders": ["films/Film (1999)"],
                "quality": "1080p",
                "profile": {"floor": None, "subtitlesAccepted": False, "override": {}},
                "confirmable": False,
            }
