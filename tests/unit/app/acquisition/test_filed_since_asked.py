"""A followed film says whether, deleted from the library, it would be searched again: the detection's own answer."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import WantedItem
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.tunnels.film_ending import FilmJourneys
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId
from personalscraper.conf.models.acquire import CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.models.acquisition import FollowModel
from tests.unit.app.acquisition.follow_world import NOW, SYSTEM, FollowWorld

FILM = AcquisitionKey.parse("tmdb:603")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A fresh world.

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


@pytest.mark.parametrize(
    ("filed_at", "status", "replaced", "expected"),
    [
        pytest.param(NOW + 60, "done", False, True, id="filed since it was asked"),
        pytest.param(NOW - 60, "done", False, False, id="filed before it was asked"),
        pytest.param(None, "done", False, False, id="filed by no journey"),
        pytest.param(NOW + 60, "done", True, False, id="under a replacement"),
        pytest.param(NOW + 60, "pending", False, False, id="sought again"),
    ],
)
def test_a_film_says_what_the_detection_would_do_of_its_deletion(
    world: FollowWorld, tmp_path: Path, filed_at: int | None, status: str, replaced: bool, expected: bool
) -> None:
    """The follow reads it, and the detection of the film once deleted searches nothing exactly where it does."""
    followed = world.legacy_follow(FILM.ref(), kind="movie", title="Film")
    world.store._conn.execute("UPDATE followed_series SET added_at = ?, replace_owned = ?", (NOW, int(replaced)))
    world.store.wanted.add(
        WantedItem(media_ref=FILM.ref(), kind="movie", status=status, enqueued_at=NOW, followed_id=followed)  # type: ignore[arg-type]
    )
    if filed_at is not None:
        tunnel = Tunnel(id=TunnelId("t"), created_at=1, updated_at=1, followed_id=followed, media_key="tmdb:603")
        tunnel.advance(Rung.DISPATCH, filed_at)
        tunnel.filed_path = "/library/Film (1999)"
        tunnel.advance(Rung.PLEX, filed_at)
        world.app_store.tunnels.save(tunnel)

    view = next(one for one in world.follows.read_follows(SYSTEM) if one.key == FILM.wire)

    assert view.filed_since_asked is expected
    served = FollowModel.from_view(view, float(NOW)).model_dump(by_alias=True, exclude_unset=True)
    assert served.get("filedSinceAsked", False) is expected
    detected = DetectService(
        store=world.store,
        ownership=SimpleNamespace(owns=lambda *_, **__: False),  # type: ignore[arg-type]
        registry=MagicMock(),
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
        journeys=FilmJourneys(tmp_path / "app.db"),
    ).run(series=None, dry_run=False, today=date(2026, 1, 1), now=NOW + 100)
    row = world.store.follow.get(followed)
    assert row is not None
    if expected:
        assert [action.outcome for action in detected.actions] == [DetectOutcome.SKIPPED_DUP]
    assert (status == "done" and DetectOutcome.ENQUEUED not in {one.outcome for one in detected.actions}) is expected
