"""The replacement flag lives as long as the replacement (row 1012, condition 1).

``followed_series.replace_owned`` is raised by ``askReplacement`` and lowered in the very transaction that
ends the replacement: the filing closing the want (the sweep, or detect on its pass), the follow removed with
no torrent (``tests/unit/app/acquisition/test_replacement_ask.py``), the torrent removed and the staged medium
abandoned (:meth:`end_replacements_of`). The want abandoned by age is no end. And while it lives, the copy held
is not « owned » for the want: only the want's own release reaching the library is (``owned_for``).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.reconcile import owned_for, reconcile_wanted
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests.fixtures.acquire_rows import file_journey

REF = MediaRef(tmdb_id=603)
NEW_HASH = "c" * 40


class _Owns:
    """The library owns the film (its old copy) and nothing else."""

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Whether the work is held.

        Args:
            media_ref: The medium.
            kind: Its kind.
            season: Ignored.
            episode: Ignored.

        Returns:
            True for the film.
        """
        return kind == "movie" and media_ref == REF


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


def _replacing(store: ConcreteAcquireStore, *, status: str = "grabbed", replace_owned: bool = True) -> tuple[int, int]:
    """A film follow under a replacement, its want in *status* (grabbed: holding :data:`NEW_HASH`).

    Args:
        store: The store.
        status: The want's status.
        replace_owned: The flag.

    Returns:
        ``(followed_id, wanted_id)``.
    """
    fid = store.follow.add(
        FollowedSeries(media_ref=REF, title="Film", added_at=1, kind="movie", replace_owned=replace_owned)
    )
    wid = store.wanted.add(WantedItem(media_ref=REF, kind="movie", status="pending", enqueued_at=1, followed_id=fid))
    if status == "grabbed":
        assert store.wanted.mark_grabbed(wid, NEW_HASH)
    elif status != "pending":
        store.wanted.set_status(wid, status)  # type: ignore[arg-type]
    return fid, wid


def _land(store: ConcreteAcquireStore, fid: int) -> None:
    """The want's own release reaches the library: its journey is filed.

    Args:
        store: The store.
        fid: The follow.
    """
    store.provenance.upsert_grab(NEW_HASH, followed_id=fid, media_ref=REF, kind="movie", grabbed_at=2)
    file_journey(store, NEW_HASH, dispatch_path="/library/Film (1999)", dispatched_at=3)


def _flag(store: ConcreteAcquireStore, fid: int) -> bool:
    """The follow's flag.

    Args:
        store: The store.
        fid: The follow.

    Returns:
        ``replace_owned``.
    """
    row = store.follow.get(fid)
    assert row is not None
    return row.replace_owned


def _status(store: ConcreteAcquireStore, wid: int) -> str:
    """A want's status.

    Args:
        store: The store.
        wid: The want.

    Returns:
        Its status.
    """
    row = store.wanted.get(wid)
    assert row is not None
    return row.status


def _sweep(store: ConcreteAcquireStore) -> None:
    """Run the sweep with the new torrent still in the client.

    Args:
        store: The store.
    """
    reconcile_wanted(store, _Owns(), client_items={}, event_bus=EventBus())


def _detect(store: ConcreteAcquireStore) -> None:
    """Run detect over the follows.

    Args:
        store: The store.
    """
    config = SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        DetectService(store=store, ownership=_Owns(), registry=MagicMock(), event_bus=EventBus(), config=config).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100
        )


class TestOwnedFor:
    """The one predicate: the copy held is not what a replacement asked for."""

    def test_a_film_under_a_replacement_is_not_owned_on_the_old_copy(self, store: ConcreteAcquireStore) -> None:
        """The library holds the film, the want's release has not landed: not owned."""
        _fid, wid = _replacing(store)
        row = store.wanted.get(wid)
        assert row is not None

        assert owned_for(store, _Owns(), row) is False

    def test_it_is_owned_once_its_own_release_landed(self, store: ConcreteAcquireStore) -> None:
        """The want's own journey filed: owned."""
        fid, wid = _replacing(store)
        _land(store, fid)
        row = store.wanted.get(wid)
        assert row is not None

        assert owned_for(store, _Owns(), row) is True

    def test_a_film_with_no_replacement_reads_the_library(self, store: ConcreteAcquireStore) -> None:
        """No flag: the film the library holds is owned, as before."""
        _fid, wid = _replacing(store, replace_owned=False)
        row = store.wanted.get(wid)
        assert row is not None

        assert owned_for(store, _Owns(), row) is True


class TestTheSweepEnd:
    """END 1: the filing closes the want, and the flag falls in the same transaction."""

    def test_the_sweep_leaves_a_replacement_in_flight_open(self, store: ConcreteAcquireStore) -> None:
        """The old copy held, the new torrent not filed: the want stays grabbed, the flag raised."""
        fid, wid = _replacing(store)

        _sweep(store)

        assert _status(store, wid) == "grabbed"
        assert _flag(store, fid) is True

    def test_the_sweep_closes_a_landed_replacement_and_lowers_the_flag(self, store: ConcreteAcquireStore) -> None:
        """The new release filed: the want done, the flag lowered."""
        fid, wid = _replacing(store)
        _land(store, fid)

        _sweep(store)

        assert _status(store, wid) == "done"
        assert _flag(store, fid) is False

    def test_the_want_and_the_flag_end_in_one_transaction(self, store: ConcreteAcquireStore) -> None:
        """A flag that cannot be lowered leaves the want open: never a done want under a raised flag."""
        fid, wid = _replacing(store)
        _land(store, fid)

        with (
            patch.object(type(store.follow), "clear_replace_owned", side_effect=RuntimeError("disk I/O error")),
            pytest.raises(RuntimeError),
        ):
            _sweep(store)

        assert _status(store, wid) == "grabbed"
        assert _flag(store, fid) is True


class TestDetect:
    """Detect reads the same predicate: it neither closes the replacement on the old copy nor ends it early."""

    def test_detect_closes_a_landed_replacement_and_lowers_the_flag(self, store: ConcreteAcquireStore) -> None:
        """The new release filed: the want done and the flag lowered, together."""
        fid, wid = _replacing(store)
        _land(store, fid)

        _detect(store)

        assert _status(store, wid) == "done"
        assert _flag(store, fid) is False

    def test_detect_itself_ends_a_landed_replacement_when_its_sweep_could_not_run(
        self, store: ConcreteAcquireStore
    ) -> None:
        """Its pre-pass sweep failed: detect's own film closure ends the want and lowers the flag, together."""
        fid, wid = _replacing(store)
        _land(store, fid)

        with patch("personalscraper.acquire.detect.reconcile_wanted", side_effect=RuntimeError("sweep down")):
            _detect(store)

        assert _status(store, wid) == "done"
        assert _flag(store, fid) is False

    def test_detect_leaves_a_replacement_in_flight(self, store: ConcreteAcquireStore) -> None:
        """The old copy held, the new release not filed: nothing closed, the flag raised."""
        fid, wid = _replacing(store)

        _detect(store)

        assert _status(store, wid) == "grabbed"
        assert _flag(store, fid) is True

    def test_a_want_abandoned_by_age_is_no_end(self, store: ConcreteAcquireStore) -> None:
        """The want aged out: the replacement stands, detect reopens the want and the flag stays raised."""
        fid, wid = _replacing(store, status="abandoned")

        _detect(store)

        assert _status(store, wid) == "pending"
        assert _flag(store, fid) is True


class TestEndReplacementsOf:
    """ENDS 3 and 4: the torrent removed, the staged medium abandoned, by the replacement's hash."""

    def test_it_lowers_the_flag_of_the_follow_whose_want_holds_the_hash(self, store: ConcreteAcquireStore) -> None:
        """Matched in any letter case; another follow's flag is left raised."""
        fid, _wid = _replacing(store)
        other = store.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=604), title="Other", added_at=1, kind="movie", replace_owned=True)
        )

        ended = store.follow.end_replacements_of([NEW_HASH.upper(), "f" * 40])

        assert ended == [fid]
        assert _flag(store, fid) is False
        assert _flag(store, other) is True

    def test_a_closed_want_holding_the_hash_ends_nothing(self, store: ConcreteAcquireStore) -> None:
        """The OLD copy's torrent, held by the follow's closed want, is no torrent of the replacement.

        The film was first acquired by this very follow: its ``done`` want keeps the hash of the copy in
        place. The replacement runs on a second, open want. Removing the old torrent must leave it running.
        """
        old_hash = "a" * 40
        fid = store.follow.add(FollowedSeries(media_ref=REF, title="Film", added_at=1, kind="movie"))
        first = store.wanted.add(
            WantedItem(media_ref=REF, kind="movie", status="pending", enqueued_at=1, followed_id=fid)
        )
        assert store.wanted.mark_grabbed(first, old_hash)
        assert store.wanted.mark_done(first)
        store.follow.set_replace_owned(fid)
        second = store.wanted.add(
            WantedItem(media_ref=REF, kind="movie", status="pending", enqueued_at=2, followed_id=fid)
        )
        assert store.wanted.mark_grabbed(second, NEW_HASH)

        assert store.follow.end_replacements_of([old_hash]) == []
        assert _flag(store, fid) is True

        assert store.follow.end_replacements_of([NEW_HASH]) == [fid]
        assert _flag(store, fid) is False

    def test_an_abandoned_want_holding_the_hash_ends_nothing(self, store: ConcreteAcquireStore) -> None:
        """A want given up keeps its hash: a later replacement of the film is not ended by that torrent."""
        fid, wid = _replacing(store)
        store.wanted.set_status(wid, "abandoned")

        assert store.follow.end_replacements_of([NEW_HASH]) == []
        assert _flag(store, fid) is True

    def test_no_hash_lowers_nothing(self, store: ConcreteAcquireStore) -> None:
        """An empty list touches nothing."""
        fid, _wid = _replacing(store)

        assert store.follow.end_replacements_of([]) == []
        assert _flag(store, fid) is True
