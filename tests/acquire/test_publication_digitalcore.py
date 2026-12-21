"""digitalcore's answer with no usable id, through the real engine (K7 DESIGN § 2.6 row 2, P16).

The publisher is the fake of ``test_publication`` whose ``fetch`` is digitalcore's own: the engine decides what
the raise means. No request leaves for any tracker; the engine is the real one over a real ``acquire.db``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._publish import Published
from personalscraper.api.tracker.digitalcore_publish import DigitalCorePublisher
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from tests.acquire.test_publication import Publisher, World

_ENV = {"DIGITALCORE_API_KEY": "PLANTEDdcsearch1111111aaaa", "DIGITALCORE_PASSKEY": "PLANTEDdcpass3333333dddd"}


class DigitalCoreFetchPublisher(Publisher):
    """The engine's fake publisher, with digitalcore's real download."""

    def __init__(self, world: World) -> None:
        """Build digitalcore's publisher from planted keys: nothing is ever sent."""
        super().__init__(world)
        self.real = DigitalCorePublisher.from_env(_ENV, event_bus=EventBus())

    def fetch(self, published: Published) -> bytes:
        """Download as digitalcore does."""
        return self.real.fetch(published)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def world(tmp_path: Path, store: ConcreteAcquireStore) -> World:
    """Yield an origin whose tracker is digitalcore's, as far as its download goes."""
    one = World(tmp_path, store)
    one.publisher = DigitalCoreFetchPublisher(one)
    return one


def test_an_answer_with_no_id_ends_active_and_sent(world: World) -> None:
    """The site gave nothing to download: ours is the entry, the pair is finished, the sending stands."""
    world.publisher.answer = Published(site_id=None, info_hash=None)

    assert world.publish() == "published"

    row, pair = world.row(), world.pair()
    assert (row.state, row.site_id) == ("sent", None)
    assert (pair.state, pair.reason) == ("active", None)
    assert world.entries() == {world.built_hash()}
