"""« Ce n'est pas un média » on one of two seasons that share a staged folder, and its undo into the folder in use."""

from __future__ import annotations

import errno
import os
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.cut_short import settle_what_is_due
from personalscraper.app.supervisor.model import (
    RunKind,
    RunRequest,
    RunTrigger,
    Settlement,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.tunnels import staging as staging_module
from personalscraper.app.tunnels.blocks import removal_unfinished
from personalscraper.app.tunnels.decisions import DecisionRecords
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import CardReads, CardRequester, RequesterVia, media_id_for
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.identity import MediaRef
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.http_v1.test_abandon_its_own import _CONTROL, _OWN, _Killed, _Show
from tests.http_v1.test_acts_routes import _run as run_act
from tests.http_v1.test_acts_routes import _with_rights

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


@pytest.mark.parametrize("gone", [4, 5], ids=["the earlier", "the latest"])
def test_the_card_goes_on_for_the_season_left_under_its_own_name(show: _Shared, gone: int) -> None:
    """Two seasons stopped on one folder: one said no medium, the other is served with its own name."""
    show.requests()
    show.ask_identity(4, 5)

    def served() -> dict[str, tuple[Any, ...]]:
        """What names each stopped card of the folder."""
        cards = show.client.get("/acquisition/to-handle").json()["arrivals"]
        return {one["journeyId"]: (one.get("season"), one.get("mediaId"), one.get("folderHolds")) for one in cards}

    both = served()
    assert {key: one[:2] for key, one in both.items()} == {
        "season-4": (4, show.media_id),
        "season-5": (5, show.media_id),
    }
    assert all(one[2] for one in both.values())

    assert show.say(gone).status_code == 200

    left = 9 - gone
    assert served() == {f"season-{left}": (left, show.media_id, None)}


def _named(card: dict[str, Any]) -> list[tuple[str, int | None]]:
    """The journeys a card's folder is said to hold at rest, with their season."""
    return [(one["journeyId"], one.get("season")) for one in card.get("folderJourneys", [])]


@pytest.mark.parametrize("asked", [True, False], ids=["asked", "added by hand"])
def test_a_folder_left_as_it_is_names_each_season_it_still_holds(show: _Shared, asked: bool) -> None:
    """Set aside, its one card named the latest season alone; that one deleted, the other read its raw name."""
    if asked:
        show.requests()
    show.ask_identity(4, 5)
    for one in (4, 5):
        journey = show.journey(one)
        journey.season = one
        show.services.app_store.tunnels.save(journey)
    both = [("season-4", 4), ("season-5", 5)]

    def cards() -> list[dict[str, Any]]:
        """The folder's cards."""
        served: list[dict[str, Any]] = show.client.get("/acquisition/to-handle").json()["arrivals"]
        return served

    assert [_named(one) for one in cards()] == [both, both]

    left_as_is = show.client.post(f"/staging/media/{show.media_id}/continue", json={"outcome": "left"})
    assert left_as_is.status_code == 200

    [card] = cards()
    assert (card["journeyId"], _named(card), card["title"]) == ("season-5", both, "Owl")
    [staged] = show.client.get("/staging/media").json()["stuck"]
    assert _named(staged) == both

    address, latest = f"/staging/media/{show.media_id}", {"journeyId": "season-5"}
    shown = show.client.get(f"{address}/copies", params=latest).json()
    gone = show.client.request("DELETE", address, json={"videos": shown["videos"], **latest})
    assert gone.status_code == 200, gone.text

    [left] = cards()
    assert (left["journeyId"], left["title"], left["season"], _named(left)) == ("season-4", "Owl", 4, [])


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


def _filed(show: _Shared) -> None:
    """The season is said no medium."""
    answer = show.say()
    assert answer.status_code == 200, answer.text


def _undone(show: _Shared) -> None:
    """It is taken back."""
    assert show.undo().status_code == 200


def _another_came(show: _Shared) -> None:
    """A video comes where one of the season's was."""
    (show.folder / _VIDEO).parent.mkdir(exist_ok=True)
    (show.folder / _VIDEO).write_bytes(b"came since")


def _twins_came(show: _Shared) -> None:
    """What was filed is linked into the folder once more, by its torrent say: the season's own files again."""
    for one in show.files(show.away):
        os.link(show.away / one, show.folder / one)


def _twins_left(show: _Shared) -> None:
    """Those links leave."""
    for one in show.files(show.away):
        (show.folder / one).unlink()


def _the_other_left(show: _Shared) -> None:
    """That video leaves."""
    (show.folder / _VIDEO).unlink()


def _killed(at: int) -> Callable[[_Shared], None]:
    """The process ends on the way of the act.

    Args:
        at: As :func:`_cut`.

    Returns:
        The step.
    """

    def step(show: _Shared) -> None:
        """Run it."""
        actor = show.services.sessions.asker(AccountId("account-1"))
        assert actor is not None
        with pytest.MonkeyPatch.context() as patch, pytest.raises(_Killed):
            _cut(patch, at, _Killed)
            show.services.acts.reclassify_staged(actor, show.media_id, show.destination, "season-4")

    return step


def _place_taken(show: _Shared) -> None:
    """Filed again, a file would come on one that is there: refused with that reason, nothing moves."""
    stood = (show.files(), show.files(show.away), show.journey(4))
    answer = show.say()
    assert (answer.status_code, answer.json()["code"]) == (409, "staging.place_taken")
    assert (show.files(), show.files(show.away), show.journey(4)) == stood


def _held_by_the_disk(show: _Shared) -> None:
    """Filed again, the disk refuses: what an undo had left there is still to put back."""
    with pytest.MonkeyPatch.context() as patch:
        _cut(patch, 1, PermissionError)
        assert show.say().status_code >= 400


@pytest.mark.parametrize(
    "steps",
    [
        (_filed, _another_came, _undone, _the_other_left, _filed),
        (_filed, _another_came, _undone, _the_other_left, _killed(1), _filed),
        (_filed, _another_came, _undone, _the_other_left, _killed(-4), _filed),
        (_filed, _another_came, _undone, _the_other_left, _killed(-4)),
        (_filed, _another_came, _undone, _the_other_left, _held_by_the_disk),
        (_filed, _another_came, _undone, _filed, _the_other_left),
        (_filed, _another_came, _undone, _the_other_left, _twins_came, _place_taken, _twins_left),
        (_killed(3), _twins_came, _place_taken, _twins_left, _filed),
        (_killed(-8),),
        (_killed(-8), _filed),
    ],
    ids=[
        "again after a part came back",
        "again, killed on the way, again",
        "again, killed after the last, again",
        "again, killed after the last",
        "again, refused by the disk",
        "again beside another's video",
        "again on a file that is there",
        "killed, then on a file that is there",
        "killed after the last",
        "killed after the last, again",
    ],
)
def test_whatever_came_between_the_undo_puts_everything_back(
    show: _Shared, steps: tuple[Callable[[_Shared], None], ...]
) -> None:
    """Every file, the journey, its request and its place are as before the first act, and nothing is left to undo."""
    held, asked, stood = show.files(), show.requests(), show.journey(4)

    for step in steps:
        step(show)

    assert show.undo().json() == {"ok": True, "left": []}
    assert show.files() == held
    assert not show.away.exists()
    back = show.journey(4)
    assert (back.state, back.block_reason, back.staging_path) == (stood.state, stood.block_reason, stood.staging_path)
    assert show.requests() == asked
    assert show.services.app_store.tunnels.reclassifications() == []


@pytest.mark.parametrize(
    ("steps", "ended"),
    [((_killed(-8),), True), ((_killed(3),), False), ((_killed(-8), _twins_came), False)],
    ids=["after the last file", "before it", "a file at both places"],
)
def test_the_next_start_ends_what_was_cut_after_its_last_file(
    show: _Shared, steps: tuple[Callable[[_Shared], None], ...], ended: bool
) -> None:
    """The person has nothing to ask again, and the neighbour is as it was; a doubt changes nothing."""
    show.ask_identity(4)
    held, asked = show.files(), show.requests()
    for step in steps:
        step(show)
    files, season, neighbour = (show.files(), show.files(show.away)), show.journey(4), show.journey(5)

    for _start in range(2):
        settle_what_is_due(show.services)

    assert (show.files(), show.files(show.away)) == files
    assert show.journey(5) == neighbour
    if not ended:
        assert (show.journey(4), show.requests(), show.question()) == (season, asked, "pending")
        return
    assert (show.journey(4).state, show.journey(4).staging_path) == (TunnelState.DONE, None)
    assert show.requests() == {4: ("pending", None), 5: asked[5]}
    assert show.question() == "dismissed"
    assert show.undo().json() == {"ok": True, "left": []}
    assert (show.files(), show.requests(), show.question()) == (held, asked, "pending")
    assert show.journey(4).state is TunnelState.BLOCKED


def test_an_account_that_does_not_see_the_neighbour_is_told_so(
    show: _Shared, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its own season it may file; the whole folder is refused for that right, never as a folder that changed."""
    client = _with_rights(v1_client, frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_REQUEST}))
    me, build = client.get("/auth/me").json()["id"], CardReads._tunnel_card

    def card(self: CardReads, tunnel: Tunnel, *args: Any, **kwargs: Any) -> Any:
        """The card, season 4 asked for by this account."""
        one = build(self, tunnel, *args, **kwargs)
        asker = CardRequester(AccountId(me), "Me", RequesterVia.REQUEST)
        return replace(one, requesters=(asker,)) if tunnel.id == "season-4" else one

    monkeypatch.setattr(CardReads, "_tunnel_card", card)
    held, address = show.files(), f"/staging/media/{show.media_id}/reclassify"

    refused = client.post(address, json={"destination": show.destination})

    assert (refused.status_code, refused.json()["code"]) == (403, "right.missing")
    assert show.files() == held
    filed = client.post(address, json={"destination": show.destination, "journeyId": "season-4"})
    assert filed.status_code == 200, filed.text
    assert show.files() == held - _OWN


def _cut(monkeypatch: pytest.MonkeyPatch, at: int, how: type[BaseException]) -> None:
    """Have one rename of season 4's files fail, or the process end there; those that put back are let through.

    Args:
        monkeypatch: The patcher.
        at: Which, from zero; ``-n`` for once the n-th is done.
        how: What is raised.
    """
    real, count = os.rename, [0]

    def cut(old: Any, new: Any) -> None:
        if "S04" in Path(old).name:
            count[0] += 1
            if count[0] == at + 1:
                raise how("held")
        real(old, new)
        if count[0] == -at:
            raise how("held after it")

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


@pytest.mark.parametrize("at", [0, 3, 7, -8])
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


@pytest.mark.parametrize(
    ("why", "code"), [("its place taken", "staging.place_taken"), ("no file its own", "library.folders_changed")]
)
def test_what_cannot_be_filed_is_refused_before_the_neighbour_is_stopped(show: _Shared, why: str, code: str) -> None:
    """Found once the neighbour had been stopped for it, the refusal cost that one its work for nothing."""
    store = show.services.app_store
    assert show.client.post("/acquisition/journeys/season-5/requeue").status_code == 202
    [request] = store.runs.open_for_tunnel("season-5")
    request.admit(os.getpid(), time.time())
    store.runs.save(request)
    running = show.journey(5)
    running.advance(Rung.VERIFY, 1300)
    store.tunnels.save(running)
    if why == "its place taken":
        show.away.mkdir(parents=True)
    else:
        for one in _OWN:
            (show.folder / one).unlink()
    held = show.files()

    answer = show.say()

    assert (answer.status_code, answer.json()["code"]) == (409, code), answer.text
    assert show.files() == held
    assert show.journey(5) == running
    assert [one.uid for one in store.runs.open_for_tunnel("season-5")] == [request.uid]
    assert show.client.get("/acts").json()["acts"] == []


@pytest.mark.parametrize("stays", [False, True], ids=["everything goes back", "a file stays"])
def test_the_undo_ends_the_journey_opened_on_the_files_only_when_they_all_go(show: _Shared, stays: bool) -> None:
    """A journey put on the folder they were filed in goes with it; where a file stays, it has its folder still."""
    assert show.say().status_code == 200
    opened = Tunnel(id=TunnelId("opened"), created_at=5000, updated_at=5000, staging_path=str(show.away))
    opened.advance(Rung.SCRAPE, 5100)
    opened.block(BlockReason.STEP_ERROR, {"error": "boom"}, 5200)
    show.services.app_store.tunnels.save(opened)
    if stays:
        (show.away / "added-since.mkv").write_bytes(b"x")

    assert show.undo().status_code == 200

    assert (show.folder / _VIDEO).is_file() and show.away.exists() is stays
    after = show.services.app_store.tunnels.get(opened.id)
    assert after is not None
    assert after.state is (TunnelState.BLOCKED if stays else TunnelState.DONE)


@pytest.mark.parametrize("why", ["a file added since", "one place taken"])
def test_an_undo_that_waited_and_leaves_a_file_sets_going_the_journey_it_stopped(show: _Shared, why: str) -> None:
    """The act stopped it at its next step; its folder is there still, so it goes on."""
    assert show.say().status_code == 200
    store = show.services.app_store
    opened = Tunnel(id=TunnelId("opened"), created_at=5000, updated_at=5000, staging_path=str(show.away))
    opened.advance(Rung.SCRAPE, 5100)
    store.tunnels.save(opened)
    job = TunnelJob(TunnelAction.START, "opened")
    running = RunRequest.ask(RunKind.TUNNEL, RunTrigger.SYSTEM, job, AccountId("account-1"), 5000.0)
    running.admit(os.getpid(), time.time())
    store.runs.insert(running)
    asked = show.undo()
    assert asked.status_code == 202
    opened = _read(show, opened.id)
    opened.block(BlockReason.STEP_ERROR, {"error": "killed"}, 5200)
    store.tunnels.save(opened)
    request = store.runs.get(running.uid)
    assert request is not None
    request.settle(Settlement.KILLED, time.time())
    store.runs.save(request)
    if why == "one place taken":
        back = show.folder / _VIDEO
        back.parent.mkdir(parents=True, exist_ok=True)
        back.write_bytes(b"another")
    else:
        (show.away / "added-since.mkv").write_bytes(b"x")

    run_act(show.client, show.config, asked.json()["act"])

    assert show.away.is_dir()
    assert _read(show, opened.id).state is TunnelState.QUEUED


def test_an_undo_cut_with_files_on_each_side_leaves_the_journey_waiting_for_a_person(
    show: _Shared, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither ended nor said as it stood: part of its folder went, and somebody must look."""
    assert show.say().status_code == 200
    opened = Tunnel(id=TunnelId("opened"), created_at=5000, updated_at=5000, staging_path=str(show.away))
    opened.advance(Rung.SCRAPE, 5100)
    opened.block(BlockReason.STEP_ERROR, {"error": "boom"}, 5200)
    show.services.app_store.tunnels.save(opened)
    rename, done = staging_module.rename_folder, list[Path]()

    def moves_one_alone(source: Path, target: Path) -> None:
        """The first file goes, then the disk refuses the others, and its way back."""
        if done:
            raise PermissionError(errno.EACCES, "Permission denied")
        rename(source, target)
        done.append(target)

    monkeypatch.setattr(staging_module, "rename_folder", moves_one_alone)

    assert show.undo().status_code == 500

    assert done[0].is_file() and any(show.away.rglob("*.mkv"))
    after = _read(show, opened.id)
    assert after.state is TunnelState.BLOCKED
    assert removal_unfinished(after) is not None


def _read(show: _Shared, tunnel_id: TunnelId) -> Tunnel:
    """Read a journey.

    Args:
        show: The show.
        tunnel_id: The journey.

    Returns:
        It.
    """
    tunnel = show.services.app_store.tunnels.get(tunnel_id)
    assert tunnel is not None
    return tunnel
