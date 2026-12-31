"""A film's file far too short for it: another release is looked for in its place, where that can be done.

What the scrape reads of the file is the engine's own (``film_videos``); its providers are not asked.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.real_audio import (
    AudioAnswer,
    awaits_audio,
    may_keep,
    may_leave,
    may_look_again,
)
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._pieces import film_videos
from personalscraper.scraper._shared import ScrapeResult
from tests._destruction_journal import RecordingJournal
from tests._fake_lengths import UNKNOWN, video
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.tunnels.test_real_audio import _answer, _grabbed
from tests.unit.app.tunnels.test_unplaced_journeys import _read, store

__all__ = ["config", "disk", "store"]

_HASH = "a" * 40
_FILM = "Glass Harbour"
_RELEASE = "Glass.Harbour.2021.FRENCH.1080p.WEB-GRP"
_CUT = video(12, "cut off")


@dataclass
class World:
    """One film staged, and what a journey on it is run with.

    Attributes:
        config: The config.
        store: The journeys.
        acquire: The requests.
        folder: The film's folder.
        runtime: The film's length by its provider; ``None`` when it gives none.
        searches: The searches asked: the account, then the follow.
        clock: The time, one second a look.
    """

    config: Config
    store: AppStore
    acquire: ConcreteAcquireStore
    folder: Path
    runtime: int | None = 120
    searches: list[tuple[str, int]] = field(default_factory=list)
    clock: Callable[[], int] = field(default_factory=lambda: itertools.count(1000).__next__)

    def journey(self, name: str = "a", *, wanted: int | None, **fields: object) -> None:
        """Save a journey on the film, waiting for its scrape.

        Args:
            name: Its id.
            wanted: The request it answers, if any.
            **fields: What differs.
        """
        tunnel = Tunnel(id=TunnelId(name), created_at=900, updated_at=900, info_hash=name * 40, wanted_id=wanted)
        tunnel.release_name = _RELEASE
        tunnel.advance(Rung.CLEAN, 950)
        tunnel.staging_path = str(self.folder)
        tunnel.pass_rung(951)
        for key, value in fields.items():
            setattr(tunnel, key, value)
        self.store.tunnels.save(tunnel)

    def _ask(self, account: str, follow: int) -> str:
        """Ask a search.

        Args:
            account: Who asks.
            follow: What of.

        Returns:
            Its run.
        """
        self.searches.append((account, follow))
        return "run-1"

    def run(self, name: str = "a") -> TunnelRunOutcome:
        """Run a journey through its scrape.

        Args:
            name: Its id.

        Returns:
            How it ended.
        """
        kernels = EngineKernels(
            config=self.config,
            settings=Settings(),
            event_bus=EventBus(),
            registry=MagicMock(),
            torrent_client=None,
            acquire=cast("AcquireContext", SimpleNamespace(store=self.acquire, delete_authority=None)),
            destruction=RecordingJournal(),
            filings=self.store.tunnels,
            ask_search=self._ask,
        )
        context = TunnelRunContext(
            tunnels=self.store.tunnels,
            kernels={Rung.SCRAPE: kernels.scrape},
            data_dir=self.config.paths.data_dir,
            event_bus=EventBus(),
            clock=self.clock,
            writer_running=lambda: False,
        )
        return run_tunnel(TunnelId(name), context)

    def quarantined(self) -> list[bytes]:
        """The videos in the quarantine.

        Returns:
            Their bytes.
        """
        return [one.read_bytes() for one in (self.config.paths.staging_dir / "_quarantine").rglob("*.mkv")]


@pytest.fixture
def world(config: Config, store: AppStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    """A film of two hours whose one file lasts twelve minutes.

    Args:
        config: The config.
        store: The journeys.
        tmp_path: The test's directory.
        monkeypatch: The test's monkeypatch.

    Yields:
        It.
    """
    acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    folder = config.paths.staging_dir / "001-MOVIES" / f"{_FILM} (2021)"
    folder.mkdir(parents=True)
    (folder / f"{_RELEASE}.mkv").write_bytes(_CUT)
    made = World(config, store, acquire, folder)

    def scraped(path: Path, _context: object) -> ScrapeResult:
        """Read the folder as the scrape does, once its film is known.

        Args:
            path: The folder.
            _context: The scrape's.

        Returns:
            Its result.
        """
        held = film_videos(path, (_FILM,), (2021,), made.runtime).held
        if held is None:
            return ScrapeResult(media_path=path, media_type="movie", action="scraped")
        return ScrapeResult(media_path=path, media_type="movie", action="error", error="short", refusal=held)

    monkeypatch.setattr("personalscraper.scraper.run.open_scrape_context", lambda *_a, **_k: nullcontext(MagicMock()))
    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", scraped)
    monkeypatch.setattr(EngineKernels, "_keyed", lambda _self, _result: None)
    try:
        yield made
    finally:
        acquire.close()


def _added_by_hand(world: World) -> None:
    """The release answers no request."""
    world.journey(wanted=None)


def _asked(world: World) -> None:
    """A film's request, whose release this is."""
    world.journey(wanted=_grabbed(world.acquire, _HASH, "movie", None))


def _over(world: World) -> None:
    """The request was given up since."""
    _asked(world)
    world.acquire.wanted.set_status(_read(world.store, "a").wanted_id or 0, "abandoned")


def _of_an_episode(world: World) -> None:
    """An episode was asked, and a film came."""
    world.journey(wanted=_grabbed(world.acquire, _HASH))


def _whose_nobody_knows(world: World) -> None:
    """Two releases may have brought the file."""
    _asked(world)
    world.journey("b", wanted=None)


def _part(world: World) -> None:
    """One disc of two: the other may come."""
    _asked(world)
    (world.folder / f"{_RELEASE}.mkv").rename(world.folder / "Glass.Harbour.2021.CD1.mkv")


@pytest.mark.parametrize(
    ("arrange", "offered"),
    [
        pytest.param(_asked, True, id="a-request-s-own"),
        pytest.param(_added_by_hand, False, id="added-by-hand"),
        pytest.param(_over, False, id="request-over"),
        pytest.param(_of_an_episode, False, id="an-episode-s-request"),
        pytest.param(_whose_nobody_knows, False, id="of-two-releases"),
        pytest.param(_part, False, id="one-disc-of-two"),
    ],
)
def test_another_release_is_offered_only_where_it_can_be_looked_for(
    world: World, arrange: Callable[[World], None], offered: bool
) -> None:
    """The one answer, « look for another »; in any doubt the stop is what it was, and nothing moves.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: A film's file far too short for it lets another release be looked for in its place.
    """
    arrange(world)

    assert world.run() is TunnelRunOutcome.BLOCKED

    stopped = _read(world.store, "a")
    reason = step_reason_kept(stopped.block_details)
    assert reason is not None and reason.code is StepReasonCode.SCRAPE_PIECE_HELD
    assert (awaits_audio(stopped), reason.params.get("release")) == (offered, _RELEASE if offered else None)
    assert may_look_again(stopped) or not offered
    assert not may_keep(stopped) and not may_leave(stopped)
    assert (world.quarantined(), world.searches) == ([], [])


@pytest.mark.parametrize("unknown", ["length", "runtime"])
def test_a_length_nobody_knows_stops_nothing(world: World, unknown: str) -> None:
    """The file's or the film's: nothing says it is too short, and nothing is asked."""
    _asked(world)
    if unknown == "length":
        (world.folder / f"{_RELEASE}.mkv").write_bytes(video(UNKNOWN, "a film"))
    else:
        world.runtime = None

    assert world.run() is TunnelRunOutcome.DONE

    assert (world.quarantined(), world.searches) == ([], [])


def _replaced(world: World, *, shared: bool) -> Path:
    """Stop on the film's short file, answer « look for another », and run the journey to its end.

    Args:
        world: The film.
        shared: Another release's file lies in the folder.

    Returns:
        That file, there or not.
    """
    theirs = world.folder / "Featurettes" / "Harbour.Interview.mkv"
    mine = videos_brought(world.folder)
    if shared:
        theirs.parent.mkdir()
        theirs.write_bytes(video(30, "another's"))
        brought = tuple(one for one in videos_brought(world.folder) if one not in mine)
        world.journey("b", wanted=None, brought_files=brought)
    world.journey(wanted=_grabbed(world.acquire, _HASH, "movie", None), brought_files=mine)
    world.run()
    _answer(world.store, "a", AudioAnswer.REPLACE)
    assert world.run() is TunnelRunOutcome.DONE
    return theirs


@pytest.mark.parametrize("shared", [False, True], ids=["alone", "beside-another-release"])
def test_another_release_sets_the_short_file_aside_and_is_searched_once(world: World, shared: bool) -> None:
    """Its request waits without it, only its own files are in the quarantine, and its torrent still owes its share."""
    theirs = _replaced(world, shared=shared)

    ended = _read(world.store, "a")
    assert (ended.state, ended.filed_path) == (TunnelState.DONE, None)
    assert world.quarantined() == [_CUT]
    assert theirs.exists() is shared and world.folder.exists() is shared
    wanted = world.acquire.wanted.get(ended.wanted_id or 0)
    assert wanted is not None
    assert (wanted.status, wanted.grabbed_hash, wanted.tried_hashes) == ("pending", None, (_HASH,))
    assert world.searches == [("account-a", wanted.followed_id)]
    assert world.acquire.seed.find_active_by_hash(_HASH) is not None
    assert not awaits_audio(ended), "a second answer finds nothing to answer"


def test_an_answer_cut_short_once_its_files_had_gone_still_asks_its_search(world: World) -> None:
    """Another release's file alone is left in the folder: this journey does not scrape it as its own, and ends."""
    _replaced(world, shared=True)
    ended = _read(world.store, "a")
    # As the journey stood while its files were moving: nothing of the search was kept yet.
    world.journey(wanted=ended.wanted_id, brought_files=ended.brought_files)
    again = _read(world.store, "a")
    kept = {key: value for key, value in ended.blocks[-1].details.items() if not key.startswith("audio_search")}
    again.blocks = [replace(ended.blocks[-1], details=kept)]
    world.store.tunnels.save(again)
    world.searches.clear()

    assert world.run() is TunnelRunOutcome.DONE

    assert len(world.searches) == 1 and world.quarantined() == [_CUT]
    wanted = world.acquire.wanted.get(ended.wanted_id or 0)
    assert wanted is not None and (wanted.status, wanted.tried_hashes) == ("pending", (_HASH,))


def test_a_request_closed_since_the_question_moves_nothing(world: World) -> None:
    """Asked again under the folder's lock: the file stays, and the answer is offered no more."""
    _asked(world)
    world.run()
    _answer(world.store, "a", AudioAnswer.REPLACE)
    world.acquire.wanted.set_status(_read(world.store, "a").wanted_id or 0, "abandoned")

    assert world.run() is TunnelRunOutcome.BLOCKED

    assert not awaits_audio(_read(world.store, "a"))
    assert (world.quarantined(), world.searches) == ([], []) and world.folder.exists()


def test_a_file_put_right_since_the_answer_goes_on(world: World) -> None:
    """The scrape reads it again: whole, it is the film, and no other is searched."""
    _asked(world)
    world.run()
    _answer(world.store, "a", AudioAnswer.REPLACE)
    (world.folder / f"{_RELEASE}.mkv").write_bytes(video(118, "whole"))

    assert world.run() is TunnelRunOutcome.DONE

    assert (world.quarantined(), world.searches) == ([], [])
