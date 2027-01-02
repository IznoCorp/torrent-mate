"""« Ce n'est pas un média », its undo and « Abandonner », the process stopped after any of their writes.

Each act is stopped once after its first write, then once after its second, and so on to its last; the process then
starts again, twice. What is compared is the files by their bytes, the journeys, the requests and the question asked.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.library.cut_short import settle_what_is_due
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.facts import ProvenanceGrabDates
from personalscraper.app.tunnels.model import TunnelState
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.app.tunnels.staging import Confirmed, LibraryJournal, StagedVideo
from tests.http_v1.test_abandon_its_own import _Killed
from tests.http_v1.test_not_media_its_own import _Shared
from tests.http_v1.test_not_media_its_own import show as show

#: More stops than any of these acts makes writes: one that is never reached lets the act end.
_STOPS = range(1, 14)


@contextlib.contextmanager
def _stopped_after(at: int) -> Iterator[list[str]]:
    """End the process once the act's n-th write is made: a file moved, a store committed, a line journaled.

    Args:
        at: Which, from one.

    Yields:
        The writes made, in order.
    """
    made: list[str] = []
    rename, immediate, record = os.rename, AppStore.immediate, LibraryJournal.record

    def write(what: str) -> None:
        """Count one, and end there when it is the one."""
        made.append(what)
        if len(made) == at:
            raise _Killed

    def moved(old: Any, new: Any) -> None:
        """A rename."""
        rename(old, new)
        write("moved")

    @contextlib.contextmanager
    def committed(self: AppStore) -> Iterator[None]:
        """A transaction, an inner one being part of it."""
        outer = not self._writing
        with immediate(self):
            yield
        if outer:
            write("store")

    def journaled(self: LibraryJournal, *args: Any, **kwargs: Any) -> bool:
        """A line of the journal."""
        answer = record(self, *args, **kwargs)
        write("journal")
        return answer

    def told(name: str) -> Callable[..., None]:
        """A write of the acquisition's records."""
        real = getattr(ProvenanceGrabDates, name)

        def tell(self: ProvenanceGrabDates, *args: Any) -> None:
            """Make it."""
            real(self, *args)
            write(name)

        return tell

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "rename", moved)
        patch.setattr(AppStore, "immediate", committed)
        patch.setattr(LibraryJournal, "record", journaled)
        for name in ("move_path", "move_release", "end_replacements"):
            patch.setattr(ProvenanceGrabDates, name, told(name))
        yield made


class _Scene:
    """The show's two seasons, filed whole or one alone, and everything an act on them changes."""

    def __init__(self, show: _Shared, alone: bool) -> None:
        """Lay it.

        Args:
            show: The show.
            alone: Whether season 4 goes alone.
        """
        show.ask_identity(4, 5)
        show.requests()
        self.show = show
        self.acts = show.services.acts
        self.actor = show.services.sessions.asker(AccountId("account-1"))
        self.away = show.away if alone else show.away.parent / show.folder.name
        self.away_id = media_id_for(f"{self.away.parent.name}/{self.away.name}")
        self.named = ("season-4", None) if alone else (None, ["season-4", "season-5"])

    def say(self) -> None:
        """Say it is no medium."""
        self.acts.reclassify_staged(self.actor, self.show.media_id, self.show.destination, *self.named)

    def undo(self) -> None:
        """Take it back."""
        self.acts.restore_reclassified(self.actor, self.away_id)

    def start_again(self) -> None:
        """Start the process twice: the second finds nothing to do."""
        for _start in range(2):
            settle_what_is_due(self.show.services)

    def stands(self) -> tuple[Any, ...]:
        """Everything the act and its undo change.

        Returns:
            The files of both places by their bytes, the journeys, the requests, the question, the moves recorded.
        """
        journeys = [self.show.journey(one) for one in (4, 5)]
        return (
            _bytes_of(self.show.folder),
            _bytes_of(self.away),
            [(one.state, one.block_reason, one.staging_path) for one in journeys],
            self.show.requests(),
            self.show.question(),
            len(self.show.services.app_store.tunnels.reclassifications()),
        )


def _bytes_of(folder: Path) -> dict[str, str] | None:
    """The files of a folder, by what they hold.

    Args:
        folder: It.

    Returns:
        Their digests by path below it, ``None`` when it is not there.
    """
    if not folder.exists():
        return None
    return {
        one.relative_to(folder).as_posix(): hashlib.sha256(one.read_bytes()).hexdigest()
        for one in folder.rglob("*")
        if one.is_file()
    }


@pytest.mark.parametrize("at", _STOPS)
@pytest.mark.parametrize("alone", [False, True], ids=["whole", "one season"])
def test_an_undo_stopped_anywhere_goes_to_its_end(show: _Shared, alone: bool, at: int) -> None:
    """All is as before the act: the request holds its release, where a search would have taken a second copy."""
    scene = _Scene(show, alone)
    before = scene.stands()
    scene.say()
    filed = scene.stands()

    with _stopped_after(at) as made, contextlib.suppress(_Killed):
        scene.undo()
    if at == 1:
        # Nothing was begun but the wait of whatever else stood there: it is asked again.
        assert scene.stands() == filed
        scene.undo()
    scene.start_again()

    assert scene.stands() == before, made


@pytest.mark.parametrize("at", _STOPS)
def test_an_undo_that_leaves_a_file_stopped_anywhere_goes_to_its_end(show: _Shared, at: int) -> None:
    """A video came in the place of one: the other is back with its journey and its request, and that one stays."""
    scene = _Scene(show, alone=True)
    _here, _away, journeys, requests, question, _recorded = scene.stands()
    scene.say()
    came = show.folder / "Saison 04" / "S04E01 - Name.mkv"
    came.parent.mkdir(exist_ok=True)
    came.write_bytes(b"came since")

    with _stopped_after(at) as made, contextlib.suppress(_Killed):
        scene.undo()
    if at == 1:
        scene.undo()
    scene.start_again()

    here, away, *rest = scene.stands()
    assert came.read_bytes() == b"came since"
    assert here is not None and "Saison 04/S04E02 - Name.mkv" in here, made
    assert away is not None and away and all("S04E01" in one for one in away), made
    assert rest == [journeys, requests, question, 1], made


@pytest.mark.parametrize("alone", [False, True], ids=["whole", "one season"])
@pytest.mark.parametrize("said_again", [False, True])
def test_an_undo_its_own_process_ended_meanwhile_is_not_done_twice(
    show: _Shared, alone: bool, said_again: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Found under way, over before its folder is held: what a person did since stays."""
    scene = _Scene(show, alone)
    scene.say()
    with _stopped_after(2), pytest.raises(_Killed):
        scene.undo()
    staged = show.services.acts._staged
    found = staged.cut_filings()
    assert found
    scene.undo()
    if said_again:
        scene.say()
    else:
        for one in scene.show.services.app_store.tunnels.on_staging_path(str(show.folder)):
            one.staging_path = None
            show.services.app_store.tunnels.save(one)
    held = scene.stands()
    monkeypatch.setattr(staged, "cut_filings", lambda: found)

    scene.start_again()

    assert scene.stands() == held


def test_another_undo_cut_in_the_same_second_keeps_its_mark(show: _Shared, monkeypatch: pytest.MonkeyPatch) -> None:
    """Told by its time in whole seconds, it lost its mark to the one before it, and nothing took it up."""
    scene = _Scene(show, alone=True)
    staged = show.services.acts._staged
    monkeypatch.setattr(staged, "_now", lambda: 5000)
    scene.say()
    with _stopped_after(2), pytest.raises(_Killed):
        scene.undo()
    found = staged.cut_filings()
    assert found
    scene.undo()
    scene.say()
    with _stopped_after(2), pytest.raises(_Killed):
        scene.undo()
    marked = staged.cut_filings()
    assert [one.at for one in marked] == [one.at for one in found]

    with monkeypatch.context() as patch:
        patch.setattr(staged, "cut_filings", lambda: found)
        scene.start_again()

    assert staged.cut_filings() == marked


@pytest.mark.parametrize("at", _STOPS)
def test_a_whole_folder_filed_away_and_stopped_anywhere_is_ended_or_never_left(show: _Shared, at: int) -> None:
    """At its place, everything is as if it had not been stopped; still where it was, it can be asked again."""
    scene = _Scene(show, alone=False)
    files = scene.stands()[0]

    with _stopped_after(at) as made, contextlib.suppress(_Killed):
        scene.say()
    scene.start_again()
    here, _away, journeys, requests, question, recorded = scene.stands()
    if here is not None:
        assert (here, recorded, question) == (files, 0, "pending"), made
        assert [one[0] for one in journeys] == [TunnelState.BLOCKED] * 2
        assert {one[0] for one in requests.values()} == {"grabbed"}
        scene.say()

    here, away, journeys, requests, question, recorded = scene.stands()
    assert (here, away, recorded, question) == (None, files, 1, "dismissed"), made
    assert [one[0] for one in journeys] == [TunnelState.DONE] * 2
    assert set(requests.values()) == {("pending", None)}
    scene.undo()
    here, away, journeys, requests, question, recorded = scene.stands()
    assert (here, away, recorded, question) == (files, None, 0, "pending"), made
    assert [one[0] for one in journeys] == [TunnelState.BLOCKED] * 2
    assert {one[0] for one in requests.values()} == {"grabbed"}


def test_an_undo_stopped_whose_place_was_taken_since_is_left_to_be_asked_again(show: _Shared) -> None:
    """Another folder came where it goes back: both stay as they are, and the undo is refused with that reason."""
    scene = _Scene(show, alone=False)
    scene.say()
    with _stopped_after(2), pytest.raises(_Killed):
        scene.undo()
    show.folder.mkdir()
    (show.folder / "another.mkv").write_bytes(b"another")
    held = scene.stands()[:2]

    scene.start_again()

    assert scene.stands()[:2] == held
    answer = show.client.delete(f"/staging/media/{scene.away_id}/reclassify")
    assert (answer.status_code, answer.json()["code"]) == (409, "staging.place_taken")


def test_an_undo_stopped_before_its_move_never_moves_another_folder(show: _Shared) -> None:
    """The folder it was to put back was replaced by another where it was filed: that one stays there."""
    scene = _Scene(show, alone=False)
    scene.say()
    with _stopped_after(2), pytest.raises(_Killed):
        scene.undo()
    another = scene.away.with_name("another")
    another.mkdir()
    (another / "another.mkv").write_bytes(b"another")
    shutil.rmtree(scene.away)
    another.rename(scene.away)
    held = scene.stands()

    scene.start_again()

    assert scene.stands() == held


def test_an_undo_stopped_once_back_never_takes_another_folder_for_its_own(show: _Shared) -> None:
    """The folder it had put back was removed by hand and another came at its name: nothing is tied to that one."""
    scene = _Scene(show, alone=False)
    scene.say()
    with _stopped_after(3) as made, pytest.raises(_Killed):
        scene.undo()
    assert made[-1] == "moved"
    another = show.folder.with_name("another")
    another.mkdir()
    (another / "another.mkv").write_bytes(b"another")
    shutil.rmtree(show.folder)
    another.rename(show.folder)
    held = scene.stands()

    scene.start_again()

    assert scene.stands() == held


def test_a_filing_stopped_whose_folder_was_replaced_since_ties_nothing_to_the_other(show: _Shared) -> None:
    """The filed folder was taken elsewhere by hand and another made at its name: it is not said never to have left."""
    scene = _Scene(show, alone=False)
    with _stopped_after(2) as made, pytest.raises(_Killed):
        scene.say()
    assert made[-1] == "moved"
    scene.away.rename(show.folder.parent.parent / "elsewhere")
    show.folder.mkdir()
    (show.folder / "another.mkv").write_bytes(b"another")
    held = scene.stands()

    scene.start_again()

    assert scene.stands() == held


def test_an_undo_over_two_filesystems_stopped_once_copied_goes_to_its_end(
    show: _Shared, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Copied, the folder has another number for the disk: it is its own all the same."""
    scene = _Scene(show, alone=False)
    before = scene.stands()
    scene.say()
    rename = os.rename

    def across(old: Any, new: Any) -> None:
        """Refuse the folder's own rename, as from one filesystem to another."""
        if Path(old) == scene.away:
            raise OSError(errno.EXDEV, "Cross-device link")
        rename(old, new)

    monkeypatch.setattr(os, "rename", across)

    def ended(*_args: object) -> None:
        """Stop there."""
        raise _Killed

    with monkeypatch.context() as patch, pytest.raises(_Killed):
        patch.setattr(ProvenanceGrabDates, "move_path", ended)
        scene.undo()
    scene.start_again()

    assert scene.stands() == before


@pytest.mark.parametrize("at", _STOPS)
def test_what_abandon_had_put_in_the_quarantine_says_where_it_came_from(show: _Shared, at: int) -> None:
    """Stopped right after the move, the entry can still be put back: the line written before says its folder."""
    scene = _Scene(show, alone=False)
    shown = show.client.get(f"/staging/media/{show.media_id}/copies").json()["videos"]
    videos = tuple(StagedVideo(one["name"], one["sizeBytes"]) for one in shown)

    with _stopped_after(at) as made, contextlib.suppress(_Killed):
        scene.acts.discard_staged(
            scene.actor, show.media_id, Confirmed(videos, journeys=("season-4", "season-5")), None
        )
    scene.start_again()

    entries = show.client.get("/staging/quarantine").json()["entries"]
    if show.folder.exists():
        assert entries == [], made
    else:
        [entry] = entries
        assert (entry["title"], entry["origin"]) == (show.folder.name, f"{show.folder.parent.name}/{show.folder.name}")
