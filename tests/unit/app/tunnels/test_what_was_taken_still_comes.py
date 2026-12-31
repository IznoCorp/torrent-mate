"""From the request to the library, no instant at which nothing brings what was taken.

Preprod, 2026-12-31: while a downloaded episode was copied into the sorting area every screen said it missing, and the
engine could take it a second time, which spends ratio. Each passage is read by the screens, and by the engine's ask,
search and take.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire.domain import WantedKind
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import Lane
from personalscraper.app.tunnels.model import (
    BlockReason,
    FiledRelease,
    FilingUnit,
    Resumes,
    Rung,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)
from tests.unit.app.acquisition.follow_world import ALICE, NOW, FollowWorld, actor
from tests.unit.app.tunnels.test_engine_reads_the_way import World, _request, world

__all__ = ["world"]

HASH = "b" * 40
SHOW = AcquisitionKey.parse("tvdb:81189")
FOLDER = "/library/Nebula"
#: One episode of a request, or ``None`` for a film.
Pair = tuple[int, int] | None


class Taken:
    """A release taken for some requests, and how far it went."""

    def __init__(self, app: AppStore, root: Path, rows: Sequence[int], key: str, brings: Sequence[Pair]) -> None:
        """Hold it; nothing is written yet.

        Args:
            app: ``app.db``.
            root: Where the databases and the filings' records are.
            rows: The requests that hold its torrent.
            key: Its medium.
            brings: Its files' episodes.
        """
        self._app, self._root, self._rows, self._key, self._brings = app, root, rows, key, brings

    def requests(self, status: str) -> None:
        """Have each request hold the torrent.

        Args:
            status: Their status.
        """
        with closing(sqlite3.connect(self._root / "acquire.db")) as conn, conn:
            conn.executemany(
                "UPDATE wanted SET status = ?, grabbed_hash = ? WHERE id = ?",
                [(status, HASH.upper(), one) for one in self._rows],
            )

    def journey(self, state: TunnelState, rung: Rung | None = None, **facts: object) -> None:
        """Save its journey, opened by the arrival watch: a torrent, a request, and nothing named.

        Args:
            state: Where it stands.
            rung: Its rung.
            facts: What else it holds.
        """
        self._app.tunnels.save(
            Tunnel(
                id=TunnelId("t"),
                created_at=NOW,
                updated_at=NOW,
                info_hash=HASH,
                wanted_id=self._rows[0],
                followed_id=1,
                state=state,
                rung=rung,
                **facts,  # type: ignore[arg-type]
            )
        )

    def filed(self) -> None:
        """File it, its journey ended, while a scan holds the index: the filing's record is still owed."""
        carried = tuple(one for one in self._brings if one is not None)
        self.journey(TunnelState.DONE, Rung.PLEX, media_key=self._key, carried=carried, filed_path=FOLDER)
        for one in self._brings:
            unit = FilingUnit(self._key, *(one or (None, None)))
            self._app.tunnels.record_filed(FiledRelease(unit, TunnelId("t"), HASH, "Nebula", NOW, NOW + 5))
        owed = {"disk": "d", "folder": FOLDER, "parts": ["index"], "filed_at": NOW + 1.5, "next_at": NOW + 60.0}
        record = self._root / "filed-refreshes" / "one.json"
        record.parent.mkdir()
        record.write_text(json.dumps(owed), encoding="utf-8")


def _cut_short(taken: Taken) -> None:
    """A restart during the copy: the journey is stopped on it."""
    taken.requests("grabbed")
    taken.journey(
        TunnelState.BLOCKED,
        Rung.INGEST,
        rungs=[RungEntry(Rung.INGEST, RungState.BLOCKED, NOW, NOW)],
        block_reason=BlockReason.STEP_ERROR,
        resumes=Resumes.HAND,
        blocked_since=NOW,
        failed_step=Rung.INGEST,
    )


def _journeyed(state: TunnelState, rung: Rung | None = None, status: str = "grabbed") -> Callable[[Taken], None]:
    """A journey that names nothing yet.

    Args:
        state: Where it stands.
        rung: Its rung.
        status: Its requests' status.

    Returns:
        What puts the release there.
    """

    def put(taken: Taken) -> None:
        """Write both."""
        taken.requests(status)
        taken.journey(state, rung)

    return put


def _filed(taken: Taken) -> None:
    """Filed, and the library not told yet."""
    taken.requests("grabbed")
    taken.filed()


PASSAGES: dict[str, Callable[[Taken], None]] = {
    "handed to the client, its answer not written": lambda taken: taken.requests("searching"),
    "downloaded, its journey not opened": lambda taken: taken.requests("grabbed"),
    "its journey opened, not started": _journeyed(TunnelState.QUEUED),
    "being copied": _journeyed(TunnelState.RUNNING, Rung.INGEST),
    "being copied, its request given up": _journeyed(TunnelState.RUNNING, Rung.INGEST, "abandoned"),
    "a restart during the copy": _cut_short,
    "queued again after the restart": _journeyed(TunnelState.QUEUED, Rung.INGEST),
    "filed, the index not told": _filed,
}


@pytest.fixture
def screens(tmp_path: Path) -> Iterator[FollowWorld]:
    """A followed show whose season 3 aired two episodes, none held.

    Args:
        tmp_path: The test's directory.

    Yields:
        It.
    """
    built = FollowWorld(tmp_path)
    built.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2008)
    built.settle_all()
    built.aired(1, [(3, 1, "2026-01-01"), (3, 2, "2026-01-08")])
    try:
        yield built
    finally:
        built.close()


@pytest.mark.parametrize("passage", PASSAGES.values(), ids=PASSAGES)
@pytest.mark.parametrize("asked", ["season", "its episodes"])
def test_no_screen_says_it_missing_and_the_season_is_not_asked_twice(
    screens: FollowWorld, tmp_path: Path, asked: str, passage: Callable[[Taken], None]
) -> None:
    """Taken for the season, or a pack for the list of its episodes: « 2 en cours » everywhere, and no second search."""
    rows = [screens.season_row(1, 3)] if asked == "season" else [screens.episode(1, 3, n, "pending") for n in (1, 2)]
    passage(Taken(screens.app_store, tmp_path, rows, SHOW.wire, [(3, 1), (3, 2)]))

    (follow,) = screens.follows.read_follows(actor(ALICE))
    (season,) = screens.completeness.read(actor(ALICE), SHOW).seasons
    assert (follow.on_its_way, follow.only_asked, season.on_its_way) == (2, 0, 2)
    assert screens.seasons.ask(actor(ALICE), SHOW, 3).reused
    assert screens.app_store.runs.queued(Lane.ACQUISITION) == ()


def test_one_episode_being_copied_is_the_only_one_that_comes(screens: FollowWorld, tmp_path: Path) -> None:
    """Its journey names nothing: its request does, and the other episode stays missing."""
    row = screens.episode(1, 3, 1, "pending")
    PASSAGES["being copied"](Taken(screens.app_store, tmp_path, [row], SHOW.wire, [(3, 1)]))
    (season,) = screens.completeness.read(actor(ALICE), SHOW).seasons
    assert [one.on_its_way for one in season.episodes] == [True, False]


def test_what_was_filed_before_the_index_was_owed_does_not_come(screens: FollowWorld, tmp_path: Path) -> None:
    """An episode deleted since, its folder written in again later: it is missing."""
    taken = Taken(screens.app_store, tmp_path, [screens.season_row(1, 3)], SHOW.wire, [(3, 1), (3, 2)])
    _filed(taken)
    record = tmp_path / "filed-refreshes" / "one.json"
    record.write_text(json.dumps({**json.loads(record.read_text()), "filed_at": NOW + 3_600.0}), encoding="utf-8")
    (follow,) = screens.follows.read_follows(actor(ALICE))
    assert follow.on_its_way == 0


@pytest.mark.parametrize("passage", PASSAGES.values(), ids=PASSAGES)
@pytest.mark.parametrize(
    ("kind", "holding", "brings"),
    [
        ("season", [1, 2, 3], [(2, 1), (2, 2), (2, 3)]),
        ("episode", [None], [(2, 1), (2, 2), (2, 3)]),
        ("movie", [None], [None]),
    ],
    ids=["a season, a pack taken for its list", "an episode, its season taken", "a film"],
)
def test_the_engine_takes_no_second_release(
    world: World,  # noqa: F811 — the fixture imported above
    tmp_path: Path,
    kind: WantedKind,
    holding: list[int | None],
    brings: list[Pair],
    passage: Callable[[Taken], None],
) -> None:
    """Another request of what was taken is neither searched nor taken."""
    film = kind == "movie"
    follow = world.follow(kind)
    asked = _request("movie" if film else "episode", follow)
    rows = [
        world.acquire.wanted.add(
            replace(asked, episode=one) if one is not None else _request("movie" if film else "season", follow)
        )
        for one in holding
    ]
    passage(Taken(world.app, tmp_path, rows, "tmdb:10001" if film else "tvdb:81189", brings))

    second = world.acquire.wanted.add(_request(kind, follow))
    world.engine().run_search()
    world.trackers.search.assert_not_called()
    world.acquire.wanted.set_status(second, "available")
    world.engine().run()
    world.trackers.grab.assert_not_called()


@pytest.mark.parametrize("passage", PASSAGES.values(), ids=PASSAGES)
def test_the_detection_opens_no_second_request(
    world: World,  # noqa: F811 — the fixture imported above
    tmp_path: Path,
    passage: Callable[[Taken], None],
) -> None:
    """Nothing of a season taken is asked again by the daily pass."""
    follow = world.follow("season")
    row = world.acquire.wanted.add(_request("season", follow))
    passage(Taken(world.app, tmp_path, [row], "tvdb:81189", [(2, 1), (2, 2), (2, 3)]))
    assert world.detect() == []
