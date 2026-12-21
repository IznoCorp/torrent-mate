"""The question by hash: an unanswered sending is asked of a tracker that can be (K7 DESIGN § 2.6, P16).

The publisher is the fake of ``test_publication``, given the one capability it lacks. No request leaves for
any tracker; the engine is the real one over a real ``acquire.db``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError
from personalscraper.api.tracker._publish import Published, Refused, Unanswered
from personalscraper.conf.models.acquire import AcquireConfig
from tests.acquire.test_publication import _SOURCE, _TARGET, Publisher, World


class AskingPublisher(Publisher):
    """A publisher whose tracker can be asked by hash."""

    def __init__(self, world: World) -> None:
        """Start with a tracker that does not list the torrent."""
        super().__init__(world)
        self.asked: list[str] = []
        self.listed: Published | None | BaseException = None

    def ask_by_hash(self, info_hash: str) -> Published | None:
        """Record the hash and answer what the tracker is made to say."""
        self.asked.append(info_hash)
        if isinstance(self.listed, BaseException):
            raise self.listed
        return self.listed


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
    """Yield an origin ready to be published."""
    return World(tmp_path, store)


@pytest.fixture
def asking(world: World) -> AskingPublisher:
    """Give the world a publisher that can be asked."""
    world.publisher = AskingPublisher(world)
    return world.publisher


def test_an_unanswered_one_the_tracker_lists_is_sent(world: World, asking: AskingPublisher) -> None:
    """« It is there » makes it ``sent``, and its pair is finished, with no question for the operator."""
    asking.answer = Unanswered("timeout")
    asking.listed = Published(site_id="55", info_hash=world.built_hash())

    assert world.publish() == "published"

    assert asking.asked == [world.built_hash()]
    assert len(asking.sent) == 1
    row, pair = world.row(), world.pair()
    assert (row.state, row.site_id) == ("sent", "55")
    assert (pair.state, pair.via) == ("active", "upload")


def test_an_unanswered_one_the_tracker_does_not_list_waits(world: World, asking: AskingPublisher) -> None:
    """Not found proves nothing: the entry stays and shares, as without the question."""
    asking.answer = Unanswered("timeout")

    assert world.publish() == "unanswered"

    assert asking.asked == [world.built_hash()]
    built = world.built_hash()
    assert world.entries() == {built} and world.client.item(built).state == "uploading"
    assert world.row().state == "unanswered"
    assert world.pair().reason == "publish_failed"


@pytest.mark.parametrize(
    "failure", [ApiError("v3x", 503, message="busy"), ValueError("not understood")], ids=["error", "unreadable"]
)
def test_a_question_that_fails_proves_nothing(world: World, asking: AskingPublisher, failure: Exception) -> None:
    """Whatever it raises, the sending stays unanswered and nothing is sent again."""
    asking.answer = Unanswered("timeout")
    asking.listed = failure

    assert world.publish() == "unanswered"

    assert len(asking.sent) == 1 and world.row().state == "unanswered"


def test_a_taken_one_is_not_asked(world: World, asking: AskingPublisher) -> None:
    """The question belongs to the answers that never came."""
    assert world.publish() == "published"

    assert asking.asked == []


def test_a_refused_one_is_not_asked(world: World, asking: AskingPublisher) -> None:
    """A tracker that said no has nothing to be asked."""
    asking.answer = Refused("duplicate")

    assert world.publish() == "refused"

    assert asking.asked == []


def test_a_follow_asks_an_unanswered_one_by_hash_and_spends_no_search(world: World, asking: AskingPublisher) -> None:
    """The next day's question is the hash's, not a title search."""
    asking.answer = Unanswered("timeout")
    assert world.publish() == "unanswered"
    asking.asked.clear()
    asking.listed = Published(site_id="56")
    world.registry.last_media_type = None  # the publication's own search came first

    world.service().follow(_SOURCE, _TARGET)

    assert asking.asked == [world.built_hash()]
    assert world.row().state == "sent"
    assert world.pair().state == "active"
    assert world.registry.last_media_type is None  # no title search was made


def test_a_follow_that_is_told_nothing_waits_a_day(world: World, asking: AskingPublisher) -> None:
    """The row waits and the question is dated, as the search's is."""
    asking.answer = Unanswered("timeout")
    world.publish()

    world.service().follow(_SOURCE, _TARGET)

    assert world.row().state == "unanswered" and world.row().followed_at == world.wall.now
