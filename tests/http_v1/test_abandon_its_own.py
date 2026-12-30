"""Two seasons of one show wait in one staged folder: an act on a card takes its own season, never the other's."""

from __future__ import annotations

import dataclasses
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
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import RunRequest, Settlement
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import CardReads, CardRequester, RequesterVia, media_id_for
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.staged_contents import Confirmed, StagedVideo
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch._item import merge_transfer
from personalscraper.indexer._fs_capability import resolve_capability
from personalscraper.verify.unplaced import unplaced_entries
from tests.http_v1.conftest import LISTED_ROLE_ID
from tests.http_v1.test_acts_routes import _LeftFolder
from tests.http_v1.test_acts_routes import staging as _staging

_CONTROL = frozenset(
    {Right.PIPELINE_CONTROL, Right.ACQUISITION_PILOT_ANY, Right.ACQUISITION_SEE_OTHERS, Right.SYSTEM_VIEW}
)
staging = _staging
_ACTS = pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")], ids=["abandon", "delete"])


class _Show:
    """A show whose seasons 4 and 5 each came with their own release, and each stopped before the filing.

    Attributes:
        folder: Its staged folder.
        media_id: Its id.
        services: The process's services.
    """

    def __init__(self, client: TestClient, config: Config) -> None:
        """Lay it.

        Args:
            client: The client whose services hold it.
            config: The configuration.
        """
        for one in config.staging_dirs:
            (config.paths.staging_dir / folder_name(one)).mkdir(parents=True, exist_ok=True)
        config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
        ensure_app_schema(config.app_db_path)
        entry = next(one for one in config.staging_dirs if one.file_type == "tvshow" and one.role is None)
        self.config = config
        self.client = client
        self.folder = config.paths.staging_dir / folder_name(entry) / "Owl (2020)"
        self.media_id = media_id_for(f"{folder_name(entry)}/Owl (2020)")
        self.services: AppServices = client.app.state.services  # type: ignore[attr-defined]
        for season in (4, 5):
            self._season(season)
        for name in ("tvshow.nfo", "poster.jpg"):
            (self.folder / name).write_bytes(b"x")

    def _season(self, season: int) -> None:
        """Lay a season, its journey stopped on a step.

        Args:
            season: Its number.
        """
        home = self.folder / f"Saison 0{season}"
        home.mkdir(parents=True)
        for episode in (1, 2):
            stem = f"S0{season}E0{episode} - Name"
            (home / f"{stem}.mkv").write_bytes(b"x" * (season * 10 + episode))
            for beside in (".fr.srt", ".nfo", "-thumb.jpg"):
                (home / f"{stem}{beside}").write_bytes(b"x")
        tunnel = Tunnel(
            id=TunnelId(f"season-{season}"),
            created_at=1000 + season,
            updated_at=1000,
            info_hash=str(season) * 40,
            release_name=f"Owl.S0{season}.1080p.WEB-GRP",
            staging_path=str(self.folder),
            brought_files=videos_brought(home),
        )
        tunnel.advance(Rung.VERIFY, 1100)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
        self.services.app_store.tunnels.save(tunnel)

    def files(self, below: Path | None = None) -> set[str]:
        """The files of a folder.

        Args:
            below: The folder; the show's by default.

        Returns:
            Their paths below it.
        """
        root = self.folder if below is None else below
        return {one.relative_to(root).as_posix() for one in root.rglob("*") if one.is_file()}

    def journey(self, season: int) -> Tunnel:
        """Read a season's journey.

        Args:
            season: Its number.

        Returns:
            It.
        """
        found = self.services.app_store.tunnels.get(TunnelId(f"season-{season}"))
        assert found is not None
        return found

    def shown(self, season: int | None = None) -> dict[str, Any]:
        """What the confirmation reads.

        Args:
            season: The season whose card is tapped; ``None`` as a page opened before the update asks.

        Returns:
            It.
        """
        params = {} if season is None else {"journeyId": f"season-{season}"}
        answer = self.client.get(f"/staging/media/{self.media_id}/copies", params=params)
        assert answer.status_code == 200, answer.text
        found: dict[str, Any] = answer.json()
        return found


@pytest.fixture
def show(v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Show:
    """The show, on a production instance."""
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    return _Show(v1_client(rights=_CONTROL), test_config)


@_ACTS
def test_a_page_opened_before_the_update_never_takes_the_neighbour(show: _Show, method: str, suffix: str) -> None:
    """It names no journey, and its confirmation listed the whole folder: refused, both seasons as they were."""
    held = show.files()

    answer = show.client.request(
        method, f"/staging/media/{show.media_id}{suffix}", json={"videos": show.shown()["videos"]}
    )

    left = show.files() if show.folder.is_dir() else set()
    assert left == held, (
        f"answered {answer.status_code}: {len(held - left)} files gone, season 5 is {show.journey(5).state}"
    )
    assert answer.status_code == 409
    assert [show.journey(one).state for one in (4, 5)] == [TunnelState.BLOCKED] * 2


_OWN = {f"Saison 04/S04E0{one} - Name{end}" for one in (1, 2) for end in (".mkv", ".fr.srt", ".nfo", "-thumb.jpg")}


def _ask(show: _Show, method: str, suffix: str, season: int, shown: dict[str, Any] | None = None) -> Any:
    """Confirm an act from a season's card, on what its confirmation read."""
    videos = (shown or show.shown(season))["videos"]
    address = f"/staging/media/{show.media_id}{suffix}"
    return show.client.request(method, address, json={"videos": videos, "journeyId": f"season-{season}"})


def _quarantined(show: _Show) -> set[str]:
    """What the quarantine holds, by path below its entry."""
    root = show.config.paths.staging_dir / "_quarantine"
    return {file for one in (root.iterdir() if root.is_dir() else ()) for file in show.files(one)}


@_ACTS
@pytest.mark.parametrize("season", [4, 5], ids=["the older", "the latest"])
def test_an_act_on_one_season_takes_its_files_alone(show: _Show, method: str, suffix: str, season: int) -> None:
    """Its videos and what bears their names go, all listed; the other's files and the show's own stay with it."""
    held, other = show.files(), 9 - season
    own = {one.replace("4/S04", f"{season}/S0{season}") for one in _OWN}
    shown = show.shown(season)
    assert [one["name"] for one in shown["videos"]] == sorted(one for one in own if one.endswith(".mkv"))
    assert (shown["staying"], shown["label"]) == ([], f"Owl · S0{season}E01, S0{season}E02")

    answer = _ask(show, method, suffix, season, shown)

    assert answer.status_code == 200, answer.text
    assert show.files() == held - own
    assert not (show.folder / f"Saison 0{season}").exists(), "an empty folder refuses the neighbour's verification"
    assert _quarantined(show) == (own if method == "POST" else set())
    assert show.journey(season).state is TunnelState.DONE
    left = show.journey(other)
    assert (left.state, left.block_reason, left.rung) == (TunnelState.BLOCKED, BlockReason.STEP_ERROR, Rung.VERIFY)
    [card] = show.client.get("/staging/media").json()["stuck"]
    assert (card["journeyId"], card["mediaId"]) == (f"season-{other}", show.media_id)
    assert show.client.post(f"/acquisition/journeys/season-{other}/requeue").status_code == 202


@_ACTS
def test_the_last_season_takes_the_folder_whole(show: _Show, method: str, suffix: str) -> None:
    """With the common files, and the video nobody brought: listed then, never before."""
    (show.folder / "Bonus.mkv").write_bytes(b"xyz")
    assert show.shown(4)["staying"] == ["Bonus.mkv"]
    assert _ask(show, method, suffix, 4).status_code == 200
    assert {"Bonus.mkv", "tvshow.nfo", "poster.jpg"} <= show.files()

    shown = show.shown(5)
    assert "Bonus.mkv" in {one["name"] for one in shown["videos"]}
    assert shown["staying"] is None
    assert _ask(show, method, suffix, 5, shown).status_code == 200

    assert not show.folder.exists()
    assert show.journey(5).state is TunnelState.DONE


@_ACTS
def test_a_video_two_journeys_may_have_brought_stays_and_is_named(show: _Show, method: str, suffix: str) -> None:
    """Neither knows its files, and both cover the episode: it goes with neither, while the sure one goes."""
    store = show.services.app_store.tunnels
    for season in (4, 5):
        journey = show.journey(season)
        journey.brought_files = ()
        journey.carried = ((4, 1), (4, 2)) if season == 4 else ()
        journey.release_name = "Owl.S04.1080p.WEB-GRP" if season == 4 else "Owl.S04E02.1080p.WEB-OTHER"
        store.save(journey)
    shown = show.shown(4)

    assert [one["name"] for one in shown["videos"]] == ["Saison 04/S04E01 - Name.mkv"]
    # NOR DOES IT TAKE WHAT NO OTHER CAN HAVE BROUGHT: season 5's own videos, whose journey forgot them.
    assert shown["staying"] == [f"Saison 0{one} - Name.mkv" for one in ("4/S04E02", "5/S05E01", "5/S05E02")]
    assert _ask(show, method, suffix, 4, shown).status_code == 200
    assert "Saison 04/S04E02 - Name.mkv" in show.files()
    assert "Saison 04/S04E01 - Name.mkv" not in show.files()


@_ACTS
def test_what_is_no_longer_what_was_shown_is_refused(show: _Show, method: str, suffix: str) -> None:
    """Its own video changed, or the neighbour's was listed: nothing goes."""
    shown, both = show.shown(4), show.shown()
    (show.folder / "Saison 04" / "S04E01 - Name.mkv").write_bytes(b"another")
    held = show.files()

    for one in (shown, both):
        answer = _ask(show, method, suffix, 4, one)
        assert (answer.status_code, answer.json()["code"]) == (409, "library.folders_changed")
    assert show.files() == held
    assert [show.journey(one).state for one in (4, 5)] == [TunnelState.BLOCKED] * 2


@_ACTS
def test_a_file_named_after_a_longer_video_stays_with_it(show: _Show, method: str, suffix: str) -> None:
    """« S04E01 - Name-BIS.mkv » is nobody's: its subtitles begin with the other's name, and stay."""
    home = show.folder / "Saison 04"
    (home / "S04E01 - Name-BIS.mkv").write_bytes(b"xyz")
    (home / "S04E01 - Name-BIS.fr.srt").write_bytes(b"x")

    assert _ask(show, method, suffix, 4).status_code == 200

    assert {one.name for one in home.iterdir()} == {"S04E01 - Name-BIS.mkv", "S04E01 - Name-BIS.fr.srt"}


class _Killed(BaseException):
    """The process ends here."""


@_ACTS
@pytest.mark.parametrize("taken", [0, 3, 7, 8])
@pytest.mark.parametrize("dies", [False, True], ids=["refused by the disk", "killed"])
def test_cut_short_it_is_taken_up_again(
    show: _Show, monkeypatch: pytest.MonkeyPatch, method: str, suffix: str, taken: int, dies: bool
) -> None:
    """What went went, the rest waits with its journey, and the act done again ends it: the neighbour never moves."""
    if taken == 8 and not dies:
        pytest.skip("every file went: the disk refused none")
    neighbour = {one for one in show.files() if "04" not in one}
    name = "rename" if method == "POST" else "unlink"
    real, count = getattr(os, name), [0]

    def cut(path: Any, *args: Any, **kwargs: Any) -> None:
        if "Saison 04" in str(path):
            if count[0] == taken:
                raise _Killed if dies else PermissionError("held")
            count[0] += 1
        real(path, *args, **kwargs)

    def die(*_args: Any, **_kwargs: Any) -> None:
        raise _Killed

    with monkeypatch.context() as patch:
        patch.setattr(os, name, cut)
        if taken == 8:
            patch.setattr(os, "rmdir", die)
        if dies:
            with pytest.raises(_Killed):
                show.services.acts.discard_staged(*_direct(show)) if method == "POST" else (
                    show.services.acts.delete_staged(*_direct(show))
                )
        else:
            assert _ask(show, method, suffix, 4).status_code >= 400

    assert show.journey(4).state is TunnelState.BLOCKED
    assert len(_OWN & show.files()) == len(_OWN) - taken
    assert len(_quarantined(show)) == (taken if method == "POST" else 0)
    assert _ask(show, method, suffix, 4).status_code == 200
    assert show.files() == neighbour
    assert not (show.folder / "Saison 04").exists()
    assert show.journey(4).state is TunnelState.DONE
    assert _quarantined(show) == (_OWN if method == "POST" else set())


def _direct(show: _Show) -> tuple[Any, ...]:
    """The service's arguments for season 4: a process that dies answers nobody."""
    actor = show.services.sessions.asker(AccountId("account-1"))
    shown = show.shown(4)
    videos = tuple(StagedVideo(one["name"], one["sizeBytes"]) for one in shown["videos"])
    return actor, show.media_id, Confirmed(videos), "season-4"


@_ACTS
def test_asked_while_the_neighbour_runs_it_waits_then_sets_it_going_again(
    show: _Show, method: str, suffix: str
) -> None:
    """The neighbour reads the folder: it is stopped, the act takes its own at its turn, then the neighbour goes on."""
    store = show.services.app_store
    assert show.client.post("/acquisition/journeys/season-5/requeue").status_code == 202
    [request] = store.runs.open_for_tunnel("season-5")
    request.admit(os.getpid(), time.time())
    store.runs.save(request)
    running = show.journey(5)
    running.advance(Rung.VERIFY, 1300)
    store.tunnels.save(running)
    held = show.files()

    answer = _ask(show, method, suffix, 4)
    assert answer.status_code == 202, answer.text
    assert show.files() == held
    # What the worker does of its mark at its next step.
    running.block(BlockReason.STEP_ERROR, {"error": "killed"}, 1400)
    store.tunnels.save(running)
    request.settle(Settlement.KILLED, time.time())
    store.runs.save(request)
    act = store.runs.get(answer.json()["act"])
    assert act is not None
    show.services.acts.perform(act, lambda: None)

    assert show.files() == held - _OWN
    assert show.journey(4).state is TunnelState.DONE
    assert show.journey(5).state is TunnelState.QUEUED
    assert len(store.runs.open_for_tunnel("season-5")) == 1


@_ACTS
def test_a_journey_with_no_file_surely_its_own_ends_alone(show: _Show, method: str, suffix: str) -> None:
    """It cannot stay on the screen for ever: it is over, and nothing of the folder moved."""
    journey = show.journey(4)
    journey.brought_files, journey.release_name = (), "Sharp.Objects.S01.1080p.WEB-GRP"
    show.services.app_store.tunnels.save(journey)
    held, shown = show.files(), show.shown(4)
    assert shown["videos"] == []

    answer = _ask(show, method, suffix, 4, shown)

    assert answer.status_code == 200, answer.text
    assert answer.json().get("quarantine_path") is None
    assert show.files() == held
    assert [show.journey(one).state for one in (4, 5)] == [TunnelState.DONE, TunnelState.BLOCKED]


def test_both_cards_name_the_folder_their_removal_takes_from(show: _Show) -> None:
    """The folder is the latest's for every other act: the earlier names it for its removal alone."""
    cards = {one["journeyId"]: one for one in show.client.get("/staging/media").json()["stuck"]}
    # An alike stop is answered from either card.
    alike = [cards[f"season-{one}"]["mediaId"] for one in (4, 5)]
    assert alike == [show.media_id] * 2

    journey = show.journey(4)
    journey.block_details = {"error": "another"}
    show.services.app_store.tunnels.save(journey)
    cards = {one["journeyId"]: one for one in show.client.get("/staging/media").json()["stuck"]}
    assert [cards["season-4"].get(one) for one in ("mediaId", "removalMediaId")] == [None, show.media_id]
    assert [cards["season-5"].get(one) for one in ("mediaId", "removalMediaId")] == [show.media_id, None]


def test_abandoned_twice_each_entry_of_the_quarantine_says_where_it_came_from(show: _Show) -> None:
    """The second finds its place taken, and takes the next one."""
    assert _ask(show, "POST", "/discard", 4).status_code == 200
    assert _ask(show, "POST", "/discard", 5).status_code == 200

    entries = show.client.get("/staging/quarantine").json()["entries"]

    assert len(entries) == 2
    assert {one["origin"] for one in entries} == {f"{show.folder.parent.name}/{show.folder.name}"}


@_ACTS
def test_an_account_removes_its_own_season_beside_one_it_does_not_see(
    show: _Show, monkeypatch: pytest.MonkeyPatch, method: str, suffix: str
) -> None:
    """The act takes nothing of the other account's, so it needs no right over it: that season is never named."""
    me = show.client.get("/auth/me").json()["id"]
    fewer = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_REQUEST})
    show.services.app_store.roles.update_role(RoleId(LISTED_ROLE_ID), name=None, rights=fewer, now=2.0)
    build = CardReads._tunnel_card

    def card(self: CardReads, tunnel: Tunnel, *args: Any, **kwargs: Any) -> Any:
        """The card, season 4 asked for by the reader and season 5 by somebody else."""
        asker = CardRequester(
            AccountId(me if tunnel.id == "season-4" else "account-9"), "Someone", RequesterVia.REQUEST
        )
        return dataclasses.replace(build(self, tunnel, *args, **kwargs), requesters=(asker,))

    monkeypatch.setattr(CardReads, "_tunnel_card", card)
    (show.folder / "Bonus.mkv").write_bytes(b"xyz")
    held, shown = show.files(), show.shown(4)
    assert [one["name"] for one in shown["videos"]] == sorted(one for one in _OWN if one.endswith(".mkv"))
    assert (shown["staying"], show.shown(5)["holdsOthers"]) == ([], True)

    assert _ask(show, method, suffix, 5, shown).status_code == 403
    assert _ask(show, method, suffix, 4, shown).status_code == 200
    assert show.files() == held - _OWN


@_ACTS
@pytest.mark.parametrize("season", [4, 5], ids=["the older", "the latest"])
def test_the_neighbour_s_request_keeps_its_release(show: _Show, method: str, suffix: str, season: int) -> None:
    """Both were put back to the search: a season nobody abandoned was searched, and paid for, again."""
    ids: dict[int, int] = {}
    with closing(build_acquire_store(show.config.acquire)) as store:
        ref = MediaRef(tvdb_id=910001)
        followed = store.follow.add(FollowedSeries(media_ref=ref, title="Owl", added_at=1))
        for one in (4, 5):
            ids[one] = store.wanted.add(
                WantedItem(
                    media_ref=ref, kind="season", status="grabbed", enqueued_at=1, followed_id=followed, season=one
                )
            )
            store.wanted.set_carried_grabbed_hash(ids[one], str(one) * 40)
    for one, wanted in ids.items():
        journey = show.journey(one)
        journey.wanted_id = wanted
        show.services.app_store.tunnels.save(journey)
    other, before = 9 - season, show.journey(9 - season)

    assert _ask(show, method, suffix, season).status_code == 200

    with closing(build_acquire_store(show.config.acquire)) as store:
        rows = {one: store.wanted.get(wanted) for one, wanted in ids.items()}
    assert {one: (row.status, row.grabbed_hash) for one, row in rows.items() if row is not None} == {
        season: ("pending", None),
        other: ("grabbed", str(other) * 40),
    }
    assert show.journey(other) == before


def _filed_by_the_neighbour(show: _Show, dest: Path) -> set[str]:
    """What the dispatch's own copy puts in the library of the show, as its filing reads it.

    Args:
        show: The show.
        dest: The library's folder of it; made here.

    Returns:
        The files there, by path below it.
    """
    dest.mkdir(parents=True)
    capability = resolve_capability(str(dest), "apfs")
    assert merge_transfer(show.folder, dest, capability, leave=unplaced_entries(show.folder)).success
    return show.files(dest)


@_ACTS
def test_a_subtitle_two_videos_of_one_name_share_stays_and_is_named(show: _Show, method: str, suffix: str) -> None:
    """« S04E01 - Name.mkv » and « S04E01 - Name.mp4 »: nothing says whose the subtitle is, so neither act takes it."""
    twin = show.folder / "Saison 04" / "S04E01 - Name.mp4"
    twin.write_bytes(b"another release")
    neighbour = show.journey(5)
    neighbour.brought_files = videos_brought(twin)
    show.services.app_store.tunnels.save(neighbour)
    shared = {f"Saison 04/S04E01 - Name{end}" for end in (".fr.srt", ".nfo", "-thumb.jpg")}
    shown = show.shown(4)
    assert "Saison 04/S04E01 - Name.mp4" not in {one["name"] for one in shown["videos"]}
    assert shared <= set(shown["staying"])

    assert _ask(show, method, suffix, 4, shown).status_code == 200

    assert shared | {"Saison 04/S04E01 - Name.mp4"} <= show.files()
    assert "Saison 04/S04E01 - Name.mkv" not in show.files()
    assert not any("S04E02" in one for one in show.files())


@_ACTS
def test_both_videos_of_one_name_go_with_their_subtitle(show: _Show, method: str, suffix: str) -> None:
    """The two are the journey's: there is no doubt left, and the subtitle is taken once."""
    home = show.folder / "Saison 04"
    (home / "S04E01 - Name.mp4").write_bytes(b"its second")
    mine = show.journey(4)
    mine.brought_files = videos_brought(home)
    show.services.app_store.tunnels.save(mine)

    assert _ask(show, method, suffix, 4).status_code == 200

    assert not home.exists()


def _raw_release(show: _Show, home: str = "") -> Path:
    """Lay season 4's release folder: a video its scrape left, a sample, and subtitles that do not bear its name.

    Args:
        show: The show.
        home: The folder it lies in, below the show's; the show's own by default.

    Returns:
        The release's folder, by path below the show's.
    """
    below = Path(home) / "Owl.S04.1080p.WEB-GRP"
    release = show.folder / below
    for name in ("owl.s04e03.mkv", "Subs/2_French.srt", "Sample/owl.s04e03.sample.mkv", "release.txt"):
        (release / name).parent.mkdir(parents=True, exist_ok=True)
        (release / name).write_bytes(name.encode())
    mine = show.journey(4)
    mine.brought_files = tuple(sorted({*mine.brought_files, *videos_brought(release)}))
    show.services.app_store.tunnels.save(mine)
    return below


@_ACTS
@pytest.mark.parametrize("home", ["", "Saison 05"], ids=["at the root", "in a season"])
def test_what_its_release_folder_holds_goes_with_it(
    show: _Show, tmp_path: Path, method: str, suffix: str, home: str
) -> None:
    """Left there, its subtitles were held back by nothing any more, and the neighbour filed them in the library."""
    below = _raw_release(show, home)
    shown = show.shown(4)
    assert {below.joinpath(one).as_posix() for one in ("owl.s04e03.mkv", "Sample/owl.s04e03.sample.mkv")} <= {
        one["name"] for one in shown["videos"]
    }
    assert shown["staying"] == []

    assert _ask(show, method, suffix, 4, shown).status_code == 200

    assert not (show.folder / below).exists()
    assert unplaced_entries(show.folder) == frozenset()
    neighbour = {one.replace("4/S04", "5/S05") for one in _OWN} | {"tvshow.nfo", "poster.jpg"}
    assert _filed_by_the_neighbour(show, tmp_path / "library" / "Owl (2020)") == neighbour


@_ACTS
def test_a_release_folder_holding_a_video_of_another_is_not_taken_whole(show: _Show, method: str, suffix: str) -> None:
    """Its own video goes with what bears its name; the rest stays, held back with the other's."""
    below = _raw_release(show)
    other = show.folder / below / "owl.s05e09.mkv"
    other.write_bytes(b"the neighbour's")
    neighbour = show.journey(5)
    neighbour.brought_files = (*neighbour.brought_files, *videos_brought(other))
    show.services.app_store.tunnels.save(neighbour)

    assert _ask(show, method, suffix, 4).status_code == 200

    left = {one for one in show.files() if one.startswith(below.as_posix())}
    kept = ("owl.s05e09.mkv", "Subs/2_French.srt", "Sample/owl.s04e03.sample.mkv", "release.txt")
    assert left == {(below / one).as_posix() for one in kept}
    assert below in unplaced_entries(show.folder)


@_ACTS
def test_what_nothing_holds_back_any_more_is_named_when_nobody_can_say_whose_it_is(
    show: _Show, method: str, suffix: str
) -> None:
    """The folder bears no release's name: the video goes, what lay beside it stays and is said."""
    below = _raw_release(show)
    (show.folder / below).rename(show.folder / "Owl")
    shown = show.shown(4)

    assert "Owl/owl.s04e03.mkv" in {one["name"] for one in shown["videos"]}
    beside = {"Owl/Subs/2_French.srt", "Owl/Sample/owl.s04e03.sample.mkv", "Owl/release.txt"}
    assert set(shown["staying"]) == beside
    assert _ask(show, method, suffix, 4, shown).status_code == 200
    assert beside <= show.files()


@_ACTS
def test_a_subtitle_at_the_root_goes_with_the_raw_video_it_is_named_after(
    show: _Show, tmp_path: Path, method: str, suffix: str
) -> None:
    """An earlier pass moved the video alone in its season: its subtitle, at the show's root, is held back with it."""
    raw = show.folder / "Saison 04" / "owl.s04e03.mkv"
    raw.write_bytes(b"raw")
    (show.folder / "owl.s04e03.fr.srt").write_bytes(b"x")
    mine = show.journey(4)
    mine.brought_files = videos_brought(show.folder / "Saison 04")
    show.services.app_store.tunnels.save(mine)

    assert _ask(show, method, suffix, 4).status_code == 200

    assert not any("s04e03" in one for one in _filed_by_the_neighbour(show, tmp_path / "library" / "Owl (2020)"))


@_ACTS
def test_every_journey_of_the_folder_named_takes_it_whole(show: _Show, method: str, suffix: str) -> None:
    """The deletion of the show sets its new copies aside in one act, on the list of all of them."""
    shown = show.shown()
    assert sorted(shown["journeys"]) == ["season-4", "season-5"]
    ask = {"videos": shown["videos"], "journeys": shown["journeys"]}

    answer = show.client.request(method, f"/staging/media/{show.media_id}{suffix}", json=ask)

    assert answer.status_code == 200, answer.text
    assert not show.folder.exists()
    assert [show.journey(one).state for one in (4, 5)] == [TunnelState.DONE] * 2


@_ACTS
@pytest.mark.parametrize("named", [["season-4"], ["season-4", "season-5", "season-6"]], ids=["one less", "one more"])
def test_a_list_that_is_not_every_journey_is_refused(show: _Show, method: str, suffix: str, named: list[str]) -> None:
    """One came, or left, since the confirmation: nothing goes."""
    held = show.files()

    ask = {"videos": show.shown()["videos"], "journeys": named}
    answer = show.client.request(method, f"/staging/media/{show.media_id}{suffix}", json=ask)

    assert (answer.status_code, answer.json()["code"]) == (409, "library.folders_changed")
    assert show.files() == held


def _while_the_neighbour_runs(show: _Show, method: str, suffix: str, ask: dict[str, Any]) -> RunRequest:
    """Ask an act while season 5 runs, then let that journey stop: its turn has come.

    Args:
        show: The show.
        method: The act's method.
        suffix: The act's address, after the medium's.
        ask: Its body.

    Returns:
        The act's request, running.
    """
    store = show.services.app_store
    assert show.client.post("/acquisition/journeys/season-5/requeue").status_code == 202
    [request] = store.runs.open_for_tunnel("season-5")
    request.admit(os.getpid(), time.time())
    store.runs.save(request)
    running = show.journey(5)
    running.advance(Rung.VERIFY, 1300)
    store.tunnels.save(running)
    answer = show.client.request(method, f"/staging/media/{show.media_id}{suffix}", json=ask)
    assert answer.status_code == 202, answer.text
    running.block(BlockReason.STEP_ERROR, {"error": "killed"}, 1400)
    store.tunnels.save(running)
    request.settle(Settlement.KILLED, time.time())
    store.runs.save(request)
    act = store.runs.get(answer.json()["act"])
    assert act is not None
    act.admit(os.getpid(), time.time())
    store.runs.save(act)
    return act


@_ACTS
def test_every_journey_named_waits_for_the_one_that_runs(show: _Show, method: str, suffix: str) -> None:
    """The list goes with the act: at its turn, the folder goes whole."""
    shown = show.shown()
    act = _while_the_neighbour_runs(show, method, suffix, {"videos": shown["videos"], "journeys": shown["journeys"]})

    show.services.acts.perform(act, lambda: None)

    assert not show.folder.exists()
    assert [show.journey(one).state for one in (4, 5)] == [TunnelState.DONE] * 2


@_ACTS
def test_the_end_of_an_act_and_the_neighbour_set_going_are_one_write(
    show: _Show, monkeypatch: pytest.MonkeyPatch, method: str, suffix: str
) -> None:
    """Killed between the two, neither is written: never an act said done whose neighbour stays stopped unsaid."""
    ask = {"videos": show.shown(4)["videos"], "journeyId": "season-4"}
    act = _while_the_neighbour_runs(show, method, suffix, ask)
    store = show.services.app_store
    ends: list[str | None] = []

    def die(self: TunnelService, *_args: Any, **_kwargs: Any) -> None:
        """Read what is recorded of the act at the moment its neighbour goes on, then end the process."""
        found = store.runs.get(act.uid)
        ends.append(found.outcome_json if found is not None else None)
        raise _Killed

    with monkeypatch.context() as patch:
        patch.setattr(TunnelService, "resume", die)
        with pytest.raises(_Killed):
            show.services.acts.perform(act, lambda: None)

    [recorded] = ends
    assert recorded is not None and "done" in recorded
    cut = store.runs.get(act.uid)
    assert cut is not None and cut.outcome_json is None
    assert show.journey(5).state is TunnelState.BLOCKED


@_ACTS
def test_the_other_card_of_a_folder_left_as_it_is_comes_once_the_latest_went(
    v1_client: Callable[..., TestClient], staging: Config, method: str, suffix: str
) -> None:
    """Two journeys set aside on one folder are one card, the latest's: it takes its own, then the earlier's shows."""
    client = v1_client(rights=_CONTROL)
    left = _LeftFolder(client, staging)
    [card] = client.get("/staging/media").json()["stuck"]
    assert card["journeyId"] == "episode-2"

    assert client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.own(2)).status_code == 200

    [card] = client.get("/staging/media").json()["stuck"]
    assert (card["journeyId"], card["mediaId"], card.get("folderHolds")) == ("episode-1", left.media_id, None)
    shown = client.get(f"/staging/media/{left.media_id}/copies", params={"journeyId": "episode-1"}).json()
    assert [one["name"] for one in shown["videos"]] == ["Silo.S01E01.mkv"]
