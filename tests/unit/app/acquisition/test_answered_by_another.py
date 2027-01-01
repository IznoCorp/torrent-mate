"""A film's request that brought another film says so, and searches again on the person's ask alone.

Asked « Harbour Lights », a file came and was filed under it, then corrected: it is « Quiet Quay ». The film asked for
is then neither held nor sought. Nothing opens its request by itself, since a second download is the person's ratio.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import WantedItem
from personalscraper.app.acquisition.follows import FollowView
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.tunnels.film_ending import FilmJourneys
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId
from personalscraper.conf.models.acquire import CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.models.acquisition import FollowModel
from tests.unit.app.acquisition.follow_world import NOW, SYSTEM, FollowWorld

FILM = AcquisitionKey.parse("tmdb:603")


class _World:
    """A film asked for, filed since, whose folder a correction may have made another medium's."""

    def __init__(self, tmp_path: Path) -> None:
        """Ask the film, and file what came for it."""
        self.base = FollowWorld(tmp_path)
        self.journeys = FilmJourneys(tmp_path / "app.db")
        self.acquire_db = tmp_path / "acquire.db"
        self.followed = self.base.legacy_follow(FILM.ref(), kind="movie", title="Harbour Lights")
        self.base.store._conn.execute("UPDATE followed_series SET added_at = ?", (NOW - 200,))
        self.base.store.wanted.add(
            WantedItem(
                media_ref=FILM.ref(), kind="movie", status="done", enqueued_at=NOW - 200, followed_id=self.followed
            )
        )
        self.file("came", NOW - 100, FILM.wire, "Harbour Lights (2020)")

    def file(self, name: str, at: int, key: str, folder: str) -> None:
        """Save a journey of the request whose folder is filed under a medium's name."""
        tunnel = Tunnel(id=TunnelId(name), created_at=at, updated_at=at, followed_id=self.followed, media_key=key)
        tunnel.advance(Rung.DISPATCH, at)
        tunnel.filed_path = f"/library/{folder}"
        tunnel.advance(Rung.PLEX, at)
        tunnel.done(at)
        self.base.app_store.tunnels.save(tunnel)

    def view(self) -> FollowView:
        """Read the film's follow, as Suivis does."""
        return next(one for one in self.base.follows.read_follows(SYSTEM) if one.key == FILM.wire)

    def detect(self) -> list[DetectOutcome]:
        """Run the daily detection over a library that does not hold the film."""
        ran = DetectService(
            store=self.base.store,
            ownership=SimpleNamespace(owns=lambda *_, **__: False),  # type: ignore[arg-type]
            registry=MagicMock(),
            event_bus=EventBus(),
            config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
            journeys=self.journeys,
        ).run(series=None, dry_run=False, today=date(2026, 1, 1), now=NOW + 100)
        return [one.outcome for one in ran.actions]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """A film asked for and filed.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    built = _World(tmp_path)
    try:
        yield built
    finally:
        built.base.close()


def test_the_request_and_the_sheet_name_the_film_that_came(world: _World) -> None:
    """The follow says it while it stands; the sheet, by the film's ids, once the detection ended it too."""
    world.file("corrected", NOW - 50, "tmdb:77", "Quiet Quay (2019)")

    view = world.view()
    assert view.answered_by == "Quiet Quay (2019)"
    served = FollowModel.from_view(view, float(NOW)).model_dump(by_alias=True, exclude_unset=True)
    assert served["answeredBy"] == "Quiet Quay (2019)"

    assert world.detect() == [DetectOutcome.SKIPPED_DUP], "nothing is searched by itself"
    row = world.base.store.follow.get(world.followed)
    assert row is not None and row.removed_at is not None
    assert world.journeys.answered_ids(world.acquire_db, {"tmdb": 603, "imdb": "tt1"}) == "Quiet Quay (2019)"
    assert world.journeys.answered_ids(world.acquire_db, {"tmdb": 77}) is None, "the film that came is held"


@pytest.mark.parametrize("ended", [False, True])
def test_asked_again_it_is_searched(world: _World, ended: bool) -> None:
    """One tap, whether the request still stands or ended since: it is asked from now, and the next look opens it."""
    world.file("corrected", NOW - 50, "tmdb:77", "Quiet Quay (2019)")
    if ended:
        world.detect()

    view = world.base.follows.create(SYSTEM, FILM, title="Harbour Lights", kind="movie", year=2020)

    assert view.answered_by is None
    assert view.status == "verifying", "its search is asked at once"
    assert world.detect() == [DetectOutcome.SKIPPED_DUP], "its ask is open from the tap"


@pytest.mark.parametrize(
    ("key", "folder"),
    [
        # The film asked for came after all, a correction still being scraped, an id nothing compares.
        ("tmdb:603", "Harbour Lights (2020)"),
        ("tvdb:9", "Harbour Lights (2020)"),
    ],
)
def test_its_own_film_is_never_another(world: _World, key: str, folder: str) -> None:
    """Nothing is said, and following it once more changes nothing: it is not asked a second time."""
    world.file("again", NOW - 50, key, folder)

    assert world.view().answered_by is None
    world.base.follows.create(SYSTEM, FILM, title="Harbour Lights", kind="movie", year=2020)
    assert DetectOutcome.ENQUEUED not in world.detect()
