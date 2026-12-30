"""« Ce n'est pas un média » on one of two seasons that share a staged folder, and its undo into the folder in use."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.tunnels.decisions import DecisionRecords
from personalscraper.app.tunnels.model import BlockReason, Rung, TunnelState
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.identity import MediaRef
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.http_v1.test_abandon_its_own import _CONTROL, _OWN, _Killed, _Show

_VIDEO = "Saison 04/S04E01 - Name.mkv"


class _Shared(_Show):
    """The show, with what the act and its undo need: a directory to file into, and the seasons' requests."""

    def __init__(self, client: TestClient, config: Config) -> None:
        """Lay it.

        Args:
            client: The client whose services hold it.
            config: The configuration.
        """
        super().__init__(client, config)
        entry = next(one for one in config.staging_dirs if one.file_type == "app")
        self.destination = entry.name
        self.away = config.paths.staging_dir / folder_name(entry) / "Owl.S04.1080p.WEB-GRP"
        self.away_id = media_id_for(f"{folder_name(entry)}/{self.away.name}")

    def say(self, season: int | None = 4) -> Any:
        """Answer that a season is no medium.

        Args:
            season: The season; ``None`` as a page opened before the update asks.

        Returns:
            The answer.
        """
        journey = {} if season is None else {"journeyId": f"season-{season}"}
        address = f"/staging/media/{self.media_id}/reclassify"
        return self.client.post(address, json={"destination": self.destination, **journey})

    def undo(self) -> Any:
        """Take it back.

        Returns:
            The answer.
        """
        return self.client.delete(f"/staging/media/{self.away_id}/reclassify")

    def requests(self) -> dict[int, tuple[str, str | None]]:
        """How each season's request stands: its status and its release; laid at the first call.

        Returns:
            Them, by season.
        """
        with closing(build_acquire_store(self.config.acquire)) as store:
            if self.journey(4).wanted_id is None:
                ref = MediaRef(tvdb_id=910001)
                followed = store.follow.add(FollowedSeries(media_ref=ref, title="Owl", added_at=1))
                for one in (4, 5):
                    wanted = store.wanted.add(
                        WantedItem(
                            media_ref=ref,
                            kind="season",
                            status="grabbed",
                            enqueued_at=1,
                            followed_id=followed,
                            season=one,
                        )
                    )
                    store.wanted.set_carried_grabbed_hash(wanted, str(one) * 40)
                    journey = self.journey(one)
                    journey.wanted_id = wanted
                    self.services.app_store.tunnels.save(journey)
            rows = {one: store.wanted.get(self.journey(one).wanted_id or 0) for one in (4, 5)}
        return {one: (row.status, row.grabbed_hash) for one, row in rows.items() if row is not None}

    def ask_identity(self, *seasons: int) -> None:
        """Have the folder's question asked, and seasons stopped on it.

        Args:
            *seasons: Them.
        """
        DecisionWriter(self.config.app_db_path).upsert(self.folder, "show", "Owl", 2020, "no_match", "[]", None)
        for one in seasons:
            journey = self.journey(one)
            journey.rung = Rung.SCRAPE
            journey.block_reason = BlockReason.IDENTITY_PENDING
            self.services.app_store.tunnels.save(journey)

    def question(self) -> str:
        """The status of the folder's question.

        Returns:
            It.
        """
        row = DecisionRecords(self.config.app_db_path).of_folder(self.folder)
        assert row is not None
        return row.status


@pytest.fixture
def show(v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Shared:
    """The show, on a production instance."""
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    return _Shared(v1_client(rights=_CONTROL), test_config)


def test_one_season_leaves_alone_and_its_undo_puts_it_back(show: _Shared) -> None:
    """Its files go, the neighbour is as it was; undone, everything is as before the act."""
    held, asked, stood = show.files(), show.requests(), {one: show.journey(one) for one in (4, 5)}

    answer = show.say()

    assert answer.status_code == 200, answer.text
    assert answer.json()["mediaId"] == show.away_id
    assert show.files(show.away) == _OWN
    assert show.files() == held - _OWN
    assert not (show.folder / "Saison 04").exists()
    assert (show.journey(4).state, show.journey(5)) == (TunnelState.DONE, stood[5])
    assert show.requests() == {4: ("pending", None), 5: asked[5]}

    undone = show.undo()

    assert (undone.status_code, undone.json()) == (200, {"ok": True, "left": []})
    assert show.files() == held
    assert not show.away.exists()
    back = show.journey(4)
    assert (back.state, back.block_reason, back.staging_path) == (
        stood[4].state,
        stood[4].block_reason,
        str(show.folder),
    )
    assert show.journey(5) == stood[5]
    assert show.requests() == asked


def test_a_page_opened_before_the_update_never_takes_the_neighbour(show: _Shared) -> None:
    """It names no season: refused, nothing moves."""
    held = show.files()

    answer = show.say(None)

    assert (answer.status_code, answer.json()["code"]) == (409, "library.folders_changed")
    assert show.files() == held


def test_both_seasons_leave_one_after_the_other(show: _Shared) -> None:
    """The second takes the folder whole, under its own name: the first did not take that place."""
    assert show.say(4).status_code == 200
    assert show.say(5).status_code == 200

    assert not show.folder.exists()
    assert (show.away.parent / show.folder.name / "tvshow.nfo").is_file()
    assert [show.journey(one).state for one in (4, 5)] == [TunnelState.DONE] * 2
    # The folder's place is free: the first comes back to it all the same.
    assert show.undo().json() == {"ok": True, "left": []}
    assert show.files() == _OWN


@pytest.mark.parametrize(
    ("waiting", "after"), [((4,), "dismissed"), ((4, 5), "pending")], ids=["it alone", "the neighbour too"]
)
def test_the_question_stays_while_the_neighbour_waits_on_it(
    show: _Shared, waiting: tuple[int, ...], after: str
) -> None:
    """One question is asked for the folder: the neighbour would wait on nothing."""
    show.ask_identity(*waiting)
    neighbour = show.journey(5)

    assert show.say().status_code == 200
    assert show.question() == after
    assert show.journey(5) == neighbour

    assert show.undo().status_code == 200
    assert show.question() == "pending"


def test_the_undo_writes_over_nothing_and_says_what_it_left(show: _Shared) -> None:
    """A video came in the place of one, and a sheet in that of another: they stay, and those are named."""
    assert show.say().status_code == 200
    came = {_VIDEO: b"came since", "Saison 04/S04E02 - Name.nfo": b"a new sheet"}
    for name, content in came.items():
        (show.folder / name).parent.mkdir(exist_ok=True)
        (show.folder / name).write_bytes(content)

    undone = show.undo()

    # THE FILES OF A VIDEO THAT STAYS stay with it: beside the other's video they would pass for its own.
    left = sorted([*(one for one in _OWN if "S04E01" in one), "Saison 04/S04E02 - Name.nfo"])
    assert (undone.status_code, undone.json()) == (200, {"ok": True, "left": left})
    assert {name: (show.folder / name).read_bytes() for name in came} == came
    assert (show.folder / "Saison 04" / "S04E02 - Name.mkv").is_file()
    assert show.files(show.away) == set(left)
    assert show.journey(4).state is TunnelState.BLOCKED

    # Their places free again, the same undo brings the rest.
    for name in came:
        (show.folder / name).unlink()
    assert show.undo().json() == {"ok": True, "left": []}
    assert _OWN <= show.files()
    assert not show.away.exists()


def test_the_undo_is_refused_when_no_video_can_come_back(show: _Shared) -> None:
    """Every place is taken: nothing moves, and the season stays where it was filed."""
    assert show.say().status_code == 200
    (show.folder / "Saison 04").mkdir()
    for one in _OWN:
        if one.endswith(".mkv"):
            (show.folder / one).write_bytes(b"came since")

    undone = show.undo()

    assert (undone.status_code, undone.json()["code"]) == (409, "staging.place_taken")
    assert show.files(show.away) == _OWN
    assert show.journey(4).state is TunnelState.DONE


def test_a_season_with_no_file_surely_its_own_is_refused(show: _Shared) -> None:
    """There is nothing to file: it is not said done."""
    journey = show.journey(4)
    journey.brought_files, journey.release_name = (), "Sharp.Objects.S01.1080p.WEB-GRP"
    show.services.app_store.tunnels.save(journey)
    held = show.files()

    assert show.say().status_code == 409

    assert show.files() == held
    assert show.journey(4).state is TunnelState.BLOCKED


@pytest.mark.parametrize("named", [("season-4",), ("season-4", "season-5")], ids=["one is missing", "both"])
def test_the_whole_folder_leaves_when_every_season_is_named(show: _Shared, named: tuple[str, ...]) -> None:
    """The person was shown both: it goes with both. A season it was not shown to hold keeps it."""
    held, whole = show.files(), len(named) == 2
    ask = {"destination": show.destination, "journeys": named}

    filed = show.client.post(f"/staging/media/{show.media_id}/reclassify", json=ask)

    assert filed.status_code == (200 if whole else 409)
    assert show.files() == (set() if whole else held)
    states = [show.journey(one).state is TunnelState.DONE for one in (4, 5)]
    assert states == [whole, whole]
    if whole:
        assert show.client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify").json()["left"] == []
        assert show.files() == held


def _cut(monkeypatch: pytest.MonkeyPatch, at: int, how: type[BaseException]) -> None:
    """Have one rename of season 4's files fail, or the process end there; those that put back are let through.

    Args:
        monkeypatch: The patcher.
        at: Which, from zero.
        how: What is raised.
    """
    real, count = os.rename, [0]

    def cut(old: Any, new: Any) -> None:
        if "S04" in Path(old).name:
            count[0] += 1
            if count[0] == at + 1:
                raise how("held")
        real(old, new)

    monkeypatch.setattr(os, "rename", cut)


@pytest.mark.parametrize("at", [0, 3, 7])
@pytest.mark.parametrize("undo", [False, True], ids=["the act", "its undo"])
def test_refused_by_the_disk_on_the_way_nothing_has_moved(
    show: _Shared, monkeypatch: pytest.MonkeyPatch, at: int, undo: bool
) -> None:
    """The files that went come back: both seasons are as they were, and the same act done again goes to its end."""
    if undo:
        assert show.say().status_code == 200
    held, away = show.files(), show.files(show.away)
    stood = show.journey(4)

    with monkeypatch.context() as patch:
        _cut(patch, at, PermissionError)
        assert (show.undo() if undo else show.say()).status_code >= 400

    assert (show.files(), show.files(show.away)) == (held, away)
    assert show.journey(4) == stood
    assert (show.undo() if undo else show.say()).status_code == 200


@pytest.mark.parametrize("at", [0, 3, 7])
@pytest.mark.parametrize("undo", [False, True], ids=["the act", "its undo"])
def test_killed_on_the_way_the_same_act_goes_to_its_end(
    show: _Shared, monkeypatch: pytest.MonkeyPatch, at: int, undo: bool
) -> None:
    """Some files are on each side: neither is lost, and done again it takes the rest."""
    asked = show.requests()
    if undo:
        assert show.say().status_code == 200
    actor = show.services.sessions.asker(AccountId("account-1"))
    assert actor is not None

    with monkeypatch.context() as patch:
        _cut(patch, at, _Killed)
        with pytest.raises(_Killed):
            if undo:
                show.services.acts.restore_reclassified(actor, show.away_id)
            else:
                show.services.acts.reclassify_staged(actor, show.media_id, show.destination, "season-4")

    assert show.files(show.away) | (show.files() & _OWN) == _OWN
    assert not show.files(show.away) & show.files()
    assert (show.undo() if undo else show.say()).status_code == 200
    assert show.files(show.away) == (set() if undo else _OWN)
    if not undo:
        assert show.undo().json() == {"ok": True, "left": []}
    assert _OWN <= show.files()
    assert show.journey(4).state is TunnelState.BLOCKED
    assert show.requests() == asked


def test_a_season_left_as_it_is_comes_back_left_as_it_was(show: _Shared) -> None:
    """« Laisser tel quel » then « Ce n'est pas un média »: undone, it is set aside again."""
    show.ask_identity(4, 5)
    left = show.client.post(f"/staging/media/{show.media_id}/continue", json={"outcome": "left"})
    assert left.status_code == 200, left.text
    assert [show.journey(one).holds_set_aside for one in (4, 5)] == [True, True]

    assert show.say().status_code == 200
    assert [show.journey(one).holds_set_aside for one in (4, 5)] == [False, True]
    assert show.undo().status_code == 200

    back = show.journey(4)
    assert (back.holds_set_aside, back.staging_path) == (True, str(show.folder))


def test_undone_while_the_neighbour_runs_it_waits_its_turn(show: _Shared) -> None:
    """The neighbour reads the folder: no file comes into it before it is done."""
    assert show.say().status_code == 200
    store = show.services.app_store
    assert show.client.post("/acquisition/journeys/season-5/requeue").status_code == 202
    [request] = store.runs.open_for_tunnel("season-5")
    request.admit(os.getpid(), time.time())
    store.runs.save(request)
    running = show.journey(5)
    running.advance(Rung.VERIFY, 1300)
    store.tunnels.save(running)
    held = show.files()

    assert show.undo().status_code == 202

    assert show.files() == held
    assert show.files(show.away) == _OWN
