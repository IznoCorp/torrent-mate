"""A publication kept as a draft, in order (K7 DESIGN § 2.13).

The fakes of :mod:`tests.acquire.test_publication`, and a keeper that holds a list of drafts as a
tracker would. No request leaves for any tracker. Whatever a test of this module does, the
publisher's ``send`` is never called: the fixture holds it after every test.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire import publication as publication_module
from personalscraper.acquire._cross_seed_injection import AttemptLocks
from personalscraper.acquire.events import CrossSeedDraftChanged, CrossSeedInjected
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import _bencode_info_hash
from personalscraper.api.tracker._publish import (
    Draft,
    DraftKeeper,
    NotSent,
    Publication,
    Refused,
    RulesUnread,
    Unanswered,
)
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.tags import SEED_PURE
from tests.acquire.test_publication import (
    _RELEASE,
    _SOURCE,
    _TARGET,
    Killed,
    Publisher,
    World,
    _die,
    _listed,
    _production,
    _scoped,
)

_OTHER = "b" * 40


class Keeper(Publisher):
    """A publisher whose tracker also keeps drafts, in a list of its own."""

    max_drafts = 15

    def __init__(self, world: World, *, seeds_first: bool = True) -> None:
        """Start with an empty list that answers."""
        super().__init__(world, seeds_first=seeds_first)
        self.kept: dict[str, str] = {}
        self.saved: list[Publication] = []
        self.deleted: list[str] = []
        self.listed = 0
        self.list_error: BaseException | None = None
        #: Raised by ``save_draft``; ``keeps`` says whether the site kept it all the same.
        self.save_error: BaseException | None = None
        self.keeps = True
        self.answers_id = True
        self.delete_error: BaseException | None = None
        self.on_save: Any = None
        self.checks: tuple[str, ...] = ()

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Add the issues the test chose."""
        return self.checks

    def drafts(self) -> tuple[Draft, ...]:
        """Return the list, or fail as an unread one does."""
        self.listed += 1
        if self.list_error is not None:
            raise self.list_error
        return tuple(Draft(id=identifier, title=title) for identifier, title in self.kept.items())

    def save_draft(self, publication: Publication) -> Draft:
        """Record the call and what exists, keep, then answer."""
        self.saved.append(publication)
        assert publication.torrent is not None
        entry = self.world.client.item(_bencode_info_hash(publication.torrent))
        # A second connection: only what is committed.
        other = sqlite3.connect(self.world.store.db_path)
        try:
            row = other.execute("SELECT state, act FROM cross_seed_publication").fetchone()
        finally:
            other.close()
        self.seen = {
            "row": tuple(row),
            "progress": None if entry is None else entry.progress,
            "state": None if entry is None else entry.state,
            "tags": None if entry is None else list(entry.tags),
        }
        identifier = f"d{len(self.saved)}"
        if self.keeps:
            self.kept[identifier] = publication.title
        if self.on_save is not None:
            self.on_save()
        if self.save_error is not None:
            raise self.save_error
        return Draft(id=identifier if self.answers_id else None, title=publication.title)

    def delete_draft(self, draft_id: str) -> bool:
        """Record the call and delete."""
        self.deleted.append(draft_id)
        if self.delete_error is not None:
            raise self.delete_error
        return self.kept.pop(draft_id, None) is not None

    def draft_url(self, draft_id: str | None) -> str:
        """Return the page of the drafts."""
        return "https://tracker.invalid/drafts"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def world(tmp_path: Path, store: ConcreteAcquireStore) -> Iterator[World]:
    """Yield an origin ready to be drafted, and hold that nothing was ever published."""
    made = World(tmp_path, store)
    made.publisher = Keeper(made)
    made.bus.subscribe(CrossSeedDraftChanged, made.events.append)
    yield made
    assert made.publisher.sent == []


def _keeper(world: World) -> Keeper:
    """Return the world's keeper."""
    assert isinstance(world.publisher, Keeper)
    return world.publisher


def _draft(world: World, digest: str | None = None) -> str:
    """Ask for the draft."""
    return world.service().publish(_SOURCE, _TARGET, digest or world.digest(), "account-1", act="draft")


def _statuses(world: World) -> list[str]:
    """Return what the draft events said."""
    return [event.status for event in world.events if isinstance(event, CrossSeedDraftChanged)]


def _to_missing(world: World) -> None:
    """Save a draft, then let it leave the tracker's list."""
    assert _draft(world) == "drafted"
    _keeper(world).kept.clear()
    world.service().follow_drafts(_TARGET)
    assert world.row().state == "draft_missing"


def _assert_shared_draft(world: World, state: str) -> None:
    """Hold what a living draft leaves: its entry shares, the pair has no match and claims it."""
    built = world.built_hash()
    assert world.row().state == state
    assert world.entries() == {built} and world.client.item(built).state == "uploading"
    pair = world.pair()
    assert (pair.state, pair.reason, pair.upload_issue, pair.entry_hash, pair.attempt_hash) == (
        "noMatch",
        None,
        None,
        None,
        built,
    )
    assert world.store.seed.find_active_by_hash(built) is None
    assert world.rejected() == []


# ---------------------------------------------------------------------------
# The order
# ---------------------------------------------------------------------------


def test_the_order_is_held(world: World) -> None:
    """The keeper, called once, sees a checked entry that shares and a committed ``sending``."""
    assert _draft(world) == "drafted"

    keeper = _keeper(world)
    assert len(keeper.saved) == 1
    assert keeper.seen == {
        "row": ("sending", "draft"),
        "progress": 1.0,
        "state": "uploading",
        "tags": [SEED_PURE],
    }
    row = world.row()
    assert (row.act, row.draft_id, row.sent_at, row.answered_at) == ("draft", "d1", None, None)
    assert row.draft_at == pytest.approx(world.wall.now, abs=1000)
    _assert_shared_draft(world, "draft")
    assert _statuses(world) == ["draft"]
    changed = world.events[-1]
    assert isinstance(changed, CrossSeedDraftChanged)
    assert (changed.info_hash, changed.tracker) == (_SOURCE, _TARGET)


def test_a_draft_is_shared_whatever_the_tracker_asks_of_a_publication(world: World) -> None:
    """He may submit it at any minute: it is announced before it is saved."""
    world.publisher = Keeper(world, seeds_first=False)

    assert _draft(world) == "drafted"

    assert world.publisher.seen["state"] == "uploading"
    assert world.client.announces == [world.built_hash()]


def test_an_id_the_answer_did_not_give_is_read_in_the_list(world: World) -> None:
    """By the title, which step 4 made sure no other draft had."""
    _keeper(world).answers_id = False

    assert _draft(world) == "drafted"

    assert world.row().draft_id == "d1"


def test_a_tracker_without_drafts_gets_nothing(world: World) -> None:
    """A publisher that keeps no draft is asked nothing."""
    world.publisher = Publisher(world)

    assert _draft(world) == "refused"

    assert world.client.injected == []
    assert (world.pair().reason, world.pair().upload_issue) == ("creation_failed", "tracker_unsupported")


# ---------------------------------------------------------------------------
# What a living draft leaves alone
# ---------------------------------------------------------------------------


def test_the_engine_searches_nothing_on_a_drafted_pair(world: World) -> None:
    """Neither by itself nor by hand: it would spend quota for nothing."""
    _draft(world)
    searched = world.store.cross_seed.last_searches()
    world.registry.last_media_type = None

    assert world.cross_seed().due_trackers(world.origin, by_hand=True) == []
    assert world.cross_seed().check(_SOURCE, by_hand=True).skipped

    assert world.registry.last_media_type is None
    assert world.store.cross_seed.last_searches() == searched
    _assert_shared_draft(world, "draft")


@pytest.mark.parametrize("change", ["excluded_title", "switched_off"])
def test_an_exclusion_or_a_switch_leaves_the_draft(world: World, change: str) -> None:
    """Its line and its entry stay."""
    _draft(world)
    if change == "excluded_title":
        world.store.cross_seed_pairs.exclude_title([f"hash:{_SOURCE}"])
    else:
        world.switch(cross_seed=False)

    assert not world.store.cross_seed_pairs.stop(_SOURCE, _TARGET, "switch", 1.0)
    world.service().settle_publications()
    world.service().follow_drafts(_TARGET)
    world.cross_seed().check(_SOURCE, by_hand=True)

    _assert_shared_draft(world, "draft")
    assert _keeper(world).deleted == []


def test_a_draft_published_with_the_switch_off_is_shared_and_its_pair_does_not_run(world: World) -> None:
    """Online in their name: the switch takes nothing back, it only keeps the pair from running."""
    _draft(world)
    entries = world.entries()
    world.switch(cross_seed=False)

    assert world.service().settle(_SOURCE, _TARGET, published=True) == "published"

    assert world.pair().state == "noMatch" and world.entries() == entries


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_nothing_is_sent_over_a_draft(world: World, state: str) -> None:
    """Whichever act is asked."""
    _draft(world) if state == "draft" else _to_missing(world)

    assert _draft(world) == "nothing"
    assert world.publish() == "nothing"

    assert len(_keeper(world).saved) == 1
    _assert_shared_draft(world, state)


@pytest.mark.parametrize("state", ["sent", "unanswered"])
def test_no_draft_over_a_publication_that_may_be_online(world: World, state: str) -> None:
    """Nothing is saved."""
    publications = world.store.publications
    assert publications.prepare(_SOURCE, _TARGET, title=_RELEASE, sheet_digest="d", asked_by="a", at=1.0)
    assert publications.claim_sending(_SOURCE, _TARGET, at=2.0)
    if state == "sent":
        assert publications.answered_sent(_SOURCE, _TARGET, at=3.0)
        world.store.cross_seed_pairs.write_outcome(_SOURCE, _TARGET, state="active", at=3.0)
    else:
        assert publications.unanswered(_SOURCE, _TARGET)

    assert _draft(world) == "nothing"

    assert _keeper(world).saved == [] and world.row().state == state and world.row().act == "publication"


# ---------------------------------------------------------------------------
# The list, read before anything is hashed and again before the saving
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kept", "issue"),
    [
        ({f"k{index}": f"Another.Release.{index}" for index in range(15)}, "drafts_full"),
        ({"k0": _RELEASE}, "draft_there"),
    ],
)
def test_a_list_with_no_room_stops_before_the_files_are_read(
    world: World, monkeypatch: pytest.MonkeyPatch, kept: dict[str, str], issue: str
) -> None:
    """Fifteen drafts, or one of the same title."""
    _keeper(world).kept.update(kept)
    monkeypatch.setattr(publication_module, "hash_pieces", _die)

    assert _draft(world) == "refused"

    assert _keeper(world).saved == [] and world.client.injected == []
    pair = world.pair()
    assert (pair.state, pair.reason, pair.upload_issue) == ("error", "creation_failed", issue)
    assert world.row().state == "refused"
    assert [event.reason for event in world.rejected()] == ["creation_failed"]


def test_an_unread_list_stops_before_the_files_are_read(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whether there is room cannot be said."""
    _keeper(world).list_error = Unanswered("timeout")
    monkeypatch.setattr(publication_module, "hash_pieces", _die)

    assert _draft(world) == "refused"

    assert (world.pair().state, world.pair().reason) == ("error", "fetch_failed")


def test_a_draft_of_the_title_saved_while_the_files_were_read_is_seen(world: World) -> None:
    """The list is read again just before the saving."""
    keeper = _keeper(world)
    world.client.on_announce = lambda: keeper.kept.update({"k0": _RELEASE})

    assert _draft(world) == "refused"

    assert keeper.saved == [] and keeper.listed == 2
    assert world.pair().upload_issue == "draft_there"
    assert world.entries() == set() and world.files_are_there()


# ---------------------------------------------------------------------------
# The answers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "issue", "words"),
    [
        (Refused("duplicate content"), None, "duplicate content"),
        (RulesUnread("options unread"), "rules_unread", None),
        (NotSent("refused connection"), None, None),
    ],
)
def test_a_draft_the_tracker_did_not_take_ends_as_a_publication_does(
    world: World, error: Exception, issue: str | None, words: str | None
) -> None:
    """The entry goes without its files and the pair says why."""
    keeper = _keeper(world)
    keeper.save_error, keeper.keeps = error, False

    assert _draft(world) == "refused"

    pair = world.pair()
    said = (pair.state, pair.reason, pair.upload_issue, pair.tracker_reason)
    assert said == ("error", "publish_failed", issue, words)
    assert world.entries() == set() and world.files_are_there()
    assert world.row().state == "refused" and _statuses(world) == []
    assert [event.reason for event in world.rejected()] == ["publish_failed"]


@pytest.mark.parametrize("error", [Unanswered("timeout"), ValueError("a bug in the keeper")])
def test_a_silent_saving_the_list_holds_is_a_draft(world: World, error: Exception) -> None:
    """The list answers: it is not a question for him."""
    keeper = _keeper(world)
    keeper.save_error = error

    assert _draft(world) == "drafted"

    assert world.row().draft_id == "d1" and _statuses(world) == ["draft"]
    _assert_shared_draft(world, "draft")


def test_a_silent_saving_the_list_does_not_hold_was_not_kept(world: World) -> None:
    """Refused, the entry gone, its files there."""
    keeper = _keeper(world)
    keeper.save_error, keeper.keeps = Unanswered("timeout"), False

    assert _draft(world) == "refused"

    assert world.row().state == "refused" and world.entries() == set() and world.files_are_there()
    assert (world.pair().state, world.pair().reason) == ("error", "publish_failed")


def test_a_silent_saving_with_an_unread_list_is_a_missing_draft(world: World) -> None:
    """The entry keeps sharing."""
    keeper = _keeper(world)
    keeper.save_error = Unanswered("timeout")
    keeper.on_save = lambda: setattr(keeper, "list_error", Unanswered("timeout"))

    assert _draft(world) == "draft_missing"

    _assert_shared_draft(world, "draft_missing")
    row = world.row()
    assert row.draft_at is not None and row.sent_at is not None and row.sent_at >= row.draft_at
    assert _statuses(world) == ["draft_missing"]


# ---------------------------------------------------------------------------
# The process dies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("at", ["hashing", "announce"])
def test_killed_before_the_saving(world: World, monkeypatch: pytest.MonkeyPatch, at: str) -> None:
    """``creation_failed``, ``interrupted``; nothing was saved."""
    with monkeypatch.context() as patched:
        if at == "hashing":
            patched.setattr(publication_module, "hash_pieces", _die)
        else:
            world.client.on_announce = _die
        with pytest.raises(Killed):
            _draft(world)
    world.client.on_announce = None

    world.service().settle_publications()

    assert _keeper(world).saved == [] and world.entries() == set() and world.files_are_there()
    assert (world.pair().upload_issue, world.row().state) == ("interrupted", "refused")


@pytest.mark.parametrize(
    ("at", "state"),
    [
        ("saving_not_kept", "draft_missing"),
        ("saving_unread", "draft_missing"),
        ("saving_kept", "draft"),
        ("row_write", "draft"),
        ("pair_write", "draft"),
    ],
)
def test_killed_at_the_saving_or_after(world: World, monkeypatch: pytest.MonkeyPatch, at: str, state: str) -> None:
    """The next pass reads the list: ``draft``, else ``draft_missing``, never ``refused``."""
    keeper = _keeper(world)
    with monkeypatch.context() as patched:
        if at.startswith("saving"):
            keeper.save_error = Killed()
            keeper.keeps = at != "saving_not_kept"
        elif at == "row_write":
            patched.setattr(world.store.publications, "drafted", _die)
        else:
            patched.setattr(world.store.cross_seed_pairs, "write_outcome", _write_dies_after_the_search(world))
        with pytest.raises(Killed):
            _draft(world)
    if at == "saving_unread":
        keeper.list_error = Unanswered("timeout")

    world.service().settle_publications()
    world.service().settle_publications()
    keeper.save_error = None
    assert _draft(world) == "nothing"

    assert len(keeper.saved) == 1
    _assert_shared_draft(world, state)


@pytest.mark.parametrize(
    ("shape", "taken_by"), [(_scoped, "prod"), (_production, "tm-preprod")], ids=["sandbox", "production"]
)
def test_a_saving_left_on_an_entry_another_instance_took_leaves_it_alone(
    world: World, shape: Any, taken_by: str
) -> None:
    """The entry is another instance's by the time the pass settles: neither resumed nor tagged."""
    shape(world)
    keeper = _keeper(world)
    keeper.save_error = Killed()
    with pytest.raises(Killed):
        _draft(world)
    built = world.built_hash()
    resumed = list(world.client.resumed)
    world.client.change(built, category=taken_by)

    world.service().settle_publications()

    assert world.client.resumed == resumed
    assert (world.client.tags_added, world.client.deleted) == ({}, [])


def _write_dies_after_the_search(world: World) -> Any:
    """Return a pair write that dies once the draft is saved, and writes before that."""
    write = world.store.cross_seed_pairs.write_outcome

    def writing(*args: Any, **kwargs: Any) -> Any:
        if _keeper(world).saved:
            raise Killed
        return write(*args, **kwargs)

    return writing


# ---------------------------------------------------------------------------
# What he did on the site
# ---------------------------------------------------------------------------


def test_a_draft_that_leaves_the_list_removes_nothing(world: World) -> None:
    """``draft_missing``, one event; back in the list, ``draft``."""
    _draft(world)
    keeper = _keeper(world)

    keeper.kept.clear()
    world.service().follow_drafts(_TARGET)
    world.service().follow_drafts(_TARGET)

    _assert_shared_draft(world, "draft_missing")
    assert world.client.deleted == [] and _statuses(world) == ["draft", "draft_missing"]

    keeper.kept["d1"] = "a title he corrected on the site"
    world.service().follow_drafts(_TARGET)

    _assert_shared_draft(world, "draft")
    assert world.row().sent_at is None and _statuses(world) == ["draft", "draft_missing", "draft"]


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
@pytest.mark.parametrize("error", [Unanswered("timeout"), ApiError("c411", 401, "no"), ValueError("not understood")])
def test_an_unread_list_changes_nothing(world: World, state: str, error: Exception) -> None:
    """An unread list proves nothing."""
    _draft(world) if state == "draft" else _to_missing(world)
    held = world.row()
    said = _statuses(world)
    _keeper(world).list_error = error

    world.service().follow_drafts(_TARGET)

    assert world.row() == held and _statuses(world) == said


def test_one_list_is_read_whatever_the_number_of_drafts(world: World) -> None:
    """And none when no draft is open; no unit of the search quota either."""
    keeper = _keeper(world)
    world.service().follow_drafts(_TARGET)
    assert keeper.listed == 0

    _draft(world)
    publications = world.store.publications
    assert publications.prepare(_OTHER, _TARGET, title="Two", sheet_digest="d", asked_by="a", at=1.0, act="draft")
    assert publications.claim_sending(_OTHER, _TARGET, at=2.0)
    assert publications.drafted(_OTHER, _TARGET, draft_id="k2")
    keeper.kept["k2"] = "Two"
    keeper.listed = 0
    world.config = world.config.model_copy(
        update={"cross_seed": world.config.cross_seed.model_copy(update={"enabled": False})}
    )

    world.service().follow_drafts(_TARGET)

    assert keeper.listed == 1
    assert [one.state for one in publications.open_drafts(_TARGET)] == ["draft", "draft"]


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_he_published_it(world: World, state: str) -> None:
    """``sent``, one obligation, ``active``, ``via: upload``."""
    _draft(world) if state == "draft" else _to_missing(world)

    assert world.service().settle(_SOURCE, _TARGET, published=True) == "published"

    built = world.built_hash()
    row = world.row()
    assert (row.state, row.act, row.draft_id) == ("sent", "draft", "d1") and row.sent_at is not None
    pair = world.pair()
    assert (pair.state, pair.via, pair.entry_hash, pair.attempt_hash) == ("active", "upload", built, None)
    assert [one.info_hash for one in world.store.seed.list_unreleased()] == [built]
    assert [type(event) for event in world.events if not isinstance(event, CrossSeedDraftChanged)] == [
        CrossSeedInjected
    ]


def test_he_published_it_and_the_process_died(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next pass finishes it."""
    _draft(world)
    with monkeypatch.context() as patched:
        patched.setattr(world.store.seed, "add", _die)
        with pytest.raises(Killed):
            world.service().settle(_SOURCE, _TARGET, published=True)

    world.service().settle_publications()

    assert (world.row().state, world.pair().state) == ("sent", "active")


def test_he_deleted_it(world: World) -> None:
    """The entry goes without its files, and both acts are possible again."""
    _to_missing(world)

    assert world.service().settle(_SOURCE, _TARGET, published=False) == "deleted"

    assert world.entries() == set() and world.files_are_there()
    assert [files for _hash, files in world.client.deleted] == [False]
    pair = world.pair()
    assert (pair.state, pair.reason, pair.attempt_hash) == ("noMatch", None, None)
    assert world.row().state == "refused" and _statuses(world) == ["draft", "draft_missing", "deleted"]
    assert world.rejected() == []
    assert _draft(world) == "drafted"


def test_a_draft_still_listed_is_not_said_deleted(world: World) -> None:
    """From ``draft`` only « Je l'ai publié » is taken: the deletion has its own gesture."""
    _draft(world)
    held = world.row()

    assert world.service().settle(_SOURCE, _TARGET, published=False) == "nothing"

    assert world.row() == held
    _assert_shared_draft(world, "draft")


@pytest.mark.parametrize("published", [True, False])
def test_settling_what_is_no_draft_does_nothing(world: World, published: bool) -> None:
    """No row, nothing."""
    assert world.service().settle(_SOURCE, _TARGET, published=published) == "nothing"

    assert world.row() is None and world.events == []


def test_the_daily_search_finds_a_missing_draft_published(world: World) -> None:
    """Its hash in the results: ``listed``, finished without asking him."""
    _to_missing(world)
    _listed(world, world.built_hash())

    world.service().follow(_SOURCE, _TARGET)

    assert (world.row().state, world.pair().state, world.pair().via) == ("listed", "active", "upload")


# ---------------------------------------------------------------------------
# « Supprimer le brouillon »
# ---------------------------------------------------------------------------


def test_discard_deletes_the_recorded_id(world: World) -> None:
    """One DELETE, the entry gone without its files, the row ``refused``."""
    keeper = _keeper(world)
    keeper.kept["k0"] = "Another.Release"
    _draft(world)

    assert world.service().discard(_SOURCE, _TARGET) == "deleted"

    assert keeper.deleted == ["d1"] and keeper.kept == {"k0": "Another.Release"}
    assert world.entries() == set() and world.files_are_there()
    assert [files for _hash, files in world.client.deleted] == [False]
    assert (world.row().state, world.pair().state, world.pair().attempt_hash) == ("refused", "noMatch", None)
    assert _statuses(world) == ["draft", "deleted"]


def test_discard_works_with_the_engine_and_the_switches_off(world: World) -> None:
    """It only undoes."""
    _draft(world)
    world.switch(cross_seed=False, accepts_uploads=False)
    world.config = world.config.model_copy(
        update={"cross_seed": world.config.cross_seed.model_copy(update={"enabled": False})}
    )

    assert world.service().discard(_SOURCE, _TARGET) == "deleted"


@pytest.mark.parametrize("answer", ["absent", "no_such"])
def test_a_draft_the_tracker_does_not_have_is_not_discarded(world: World, answer: str) -> None:
    """``draft_missing``: the entry stays and the line asks."""
    _draft(world)
    keeper = _keeper(world)
    if answer == "absent":
        keeper.kept.clear()
    else:
        keeper.delete_draft = lambda draft_id: False  # type: ignore[method-assign]

    assert world.service().discard(_SOURCE, _TARGET) == "missing"

    assert keeper.deleted == []
    _assert_shared_draft(world, "draft_missing")
    assert _statuses(world) == ["draft", "draft_missing"]


def test_a_silent_client_stops_the_discard_before_the_tracker(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The client is asked first."""
    _draft(world)
    keeper = _keeper(world)
    keeper.listed = 0

    def away(*args: Any) -> Any:
        raise ApiError("qbittorrent", 0, "down")

    monkeypatch.setattr(world.client, "get_by_hashes", away)

    assert world.service().discard(_SOURCE, _TARGET) == "client_unavailable"

    assert keeper.listed == 0 and keeper.deleted == [] and world.row().state == "draft"


@pytest.mark.parametrize("silent", ["list", "delete"])
def test_a_tracker_that_does_not_answer_the_discard_changes_nothing(world: World, silent: str) -> None:
    """Nothing removed, nothing written."""
    _draft(world)
    keeper = _keeper(world)
    held = world.row()
    if silent == "list":
        keeper.list_error = Unanswered("timeout")
    else:
        keeper.delete_error = Refused("not yours")

    assert world.service().discard(_SOURCE, _TARGET) == "tracker_unavailable"

    assert world.row() == held
    _assert_shared_draft(world, "draft")


def test_a_pair_being_worked_on_is_not_discarded(world: World) -> None:
    """Under the pair's lock."""
    _draft(world)

    with AttemptLocks(world.store.db_path) as locks:
        assert locks.take(f"publication.{_SOURCE}.{_TARGET}")
        assert world.service().discard(_SOURCE, _TARGET) == "busy"
        assert world.service().settle(_SOURCE, _TARGET, published=True) == "nothing"
        world.service().follow_drafts(_TARGET)

    assert _keeper(world).deleted == [] and world.row().state == "draft"


def test_there_is_no_draft_to_discard(world: World) -> None:
    """No row."""
    assert world.service().discard(_SOURCE, _TARGET) == "no_draft"

    assert _keeper(world).deleted == [] and _keeper(world).listed == 0


@pytest.mark.parametrize("gesture", ["discard", "gone"])
def test_an_entry_the_client_would_not_remove_goes_at_the_next_pass(world: World, gesture: str) -> None:
    """The claim stays until it is gone; no failure is written for a deleted draft."""
    _draft(world) if gesture == "discard" else _to_missing(world)

    def refused(info_hash: str) -> None:
        raise ApiError("qbittorrent", 500, "no")

    world.client.on_delete = refused
    if gesture == "discard":
        assert world.service().discard(_SOURCE, _TARGET) == "deleted"
    else:
        assert world.service().settle(_SOURCE, _TARGET, published=False) == "deleted"
    assert world.entries() == {world.built_hash()} and world.pair().attempt_hash == world.built_hash()

    world.client.on_delete = None
    world.service().settle_publications()

    assert world.entries() == set() and world.files_are_there()
    assert (world.pair().state, world.pair().reason, world.pair().attempt_hash) == ("noMatch", None, None)
    assert world.rejected() == []


# ---------------------------------------------------------------------------
# What a draft may lack
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("issue", "absent"),
    [
        ("category_unknown", {"category": ""}),
        ("language_unknown", {"language": ""}),
        ("quality_unknown", {"source": "", "resolution": None}),
    ],
)
def test_a_missing_field_leaves_a_draft_possible_and_is_left_out(
    world: World, issue: str, absent: dict[str, Any]
) -> None:
    """Filled in on the site, never defaulted."""
    _keeper(world).checks = (issue,)

    assert _draft(world) == "drafted"

    sent = _keeper(world).saved[0]
    assert {name: getattr(sent, name) for name in absent} == absent
    kept = {"category", "language", "source", "resolution"} - set(absent)
    assert all(getattr(sent, name) for name in kept)


def test_any_other_issue_stops_a_draft(world: World) -> None:
    """An archive is not filled in on the site."""
    archive = f"{_RELEASE}/{_RELEASE}.rar"
    (world.save_path / archive).write_bytes(b"x")
    world.files = [*world.files, (archive, 1)]
    world.client.seed_files(_SOURCE, world.files)

    assert _draft(world) == "refused"

    assert _keeper(world).saved == [] and world.pair().upload_issue == "archive_files"


def test_a_kept_draft_keeps_its_files(world: World) -> None:
    """As under an open publication."""
    _draft(world)

    assert world.store.publications.keeps_files(_SOURCE)
    assert world.store.publications.keeps_files(world.built_hash())


def test_the_fake_keeper_is_one(world: World) -> None:
    """The capability is structural: a publisher without these methods keeps no draft."""
    assert isinstance(world.publisher, DraftKeeper)
    assert not isinstance(Publisher(world), DraftKeeper)


# ---------------------------------------------------------------------------
# A draft he published on an excluded title or pair
# ---------------------------------------------------------------------------


def _exclude(world: World, what: str) -> None:
    """Exclude the draft's title, or its pair."""
    if what == "title":
        world.store.cross_seed_pairs.exclude_title([f"hash:{_SOURCE}"])
    else:
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)


def _learn_published(world: World, way: str) -> str:
    """Let TorrentMate learn he published it: by the daily search, or by his answer."""
    if way == "follow":
        _listed(world, world.built_hash())
        world.service().follow(_SOURCE, _TARGET)
        return "published"
    return world.service().settle(_SOURCE, _TARGET, published=True)


def _assert_published_and_left_alone(world: World, state: str) -> None:
    """Hold what an exclusion leaves of a published draft: the entry shares and is owed, no running pair."""
    built = world.built_hash()
    assert world.row().state == state
    assert world.entries() == {built} and world.client.item(built).state == "uploading"
    assert world.client.deleted == []
    assert [one.info_hash for one in world.store.seed.list_unreleased()] == [built]
    pair = world.pair()
    assert (pair.state, pair.reason, pair.entry_hash, pair.attempt_hash) == ("noMatch", None, None, None)
    assert world.store.publications.keeps_files(built)
    assert world.rejected() == []


@pytest.mark.parametrize("what", ["title", "pair"])
@pytest.mark.parametrize(
    ("way", "before", "state"),
    [("follow", "draft_missing", "listed"), ("settle", "draft_missing", "sent"), ("settle", "draft", "sent")],
)
def test_an_exclusion_withdraws_nothing_of_a_draft_he_published(
    world: World, what: str, way: str, before: str, state: str
) -> None:
    """It is online in his name: it keeps its seeder and its obligation, and the pair does not run."""
    _draft(world) if before == "draft" else _to_missing(world)
    _exclude(world, what)

    assert _learn_published(world, way) == "published"
    world.service().settle_publications()

    _assert_published_and_left_alone(world, state)
    assert [type(event) for event in world.events if not isinstance(event, CrossSeedDraftChanged)] == [
        CrossSeedInjected
    ]


@pytest.mark.parametrize("way", ["follow", "settle"])
def test_killed_once_an_excluded_draft_is_known_published(
    world: World, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    """The next pass writes the obligation and removes nothing."""
    _to_missing(world)
    _exclude(world, "title")
    write = world.store.publications.answered_sent

    def writing_then_dying(*args: Any, **kwargs: Any) -> Any:
        write(*args, **kwargs)
        raise Killed

    with monkeypatch.context() as patched:
        patched.setattr(world.store.publications, "answered_sent", writing_then_dying)
        with pytest.raises(Killed):
            _learn_published(world, way)

    world.service().settle_publications()
    world.service().settle_publications()

    _assert_published_and_left_alone(world, "sent")


def test_an_exclusion_made_while_a_published_draft_is_finished_withdraws_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read again before the pair may run, and as harmless there."""
    _draft(world)
    add = world.store.seed.add

    def adding_then_excluding(*args: Any, **kwargs: Any) -> Any:
        added = add(*args, **kwargs)
        _exclude(world, "pair")
        return added

    monkeypatch.setattr(world.store.seed, "add", adding_then_excluding)

    assert world.service().settle(_SOURCE, _TARGET, published=True) == "published"

    _assert_published_and_left_alone(world, "sent")


# ---------------------------------------------------------------------------
# Only the draft TorrentMate sent, and only while it is one
# ---------------------------------------------------------------------------


def test_a_draft_of_the_same_title_under_another_id_is_not_ours(world: World) -> None:
    """Once the id is known the title is never read: his is neither deleted nor taken for ours."""
    _draft(world)
    keeper = _keeper(world)
    keeper.kept = {"his": _RELEASE}

    assert world.service().discard(_SOURCE, _TARGET) == "missing"
    assert keeper.deleted == [] and keeper.kept == {"his": _RELEASE}

    keeper.kept = {"d1": _RELEASE}
    world.service().follow_drafts(_TARGET)
    assert world.row().state == "draft"
    keeper.kept = {"his": _RELEASE}
    world.service().follow_drafts(_TARGET)
    assert world.row().state == "draft_missing"


def _no_longer_a_draft(world: World, state: str) -> None:
    """Bring the publication to a state that is no draft."""
    if state == "sent":
        _draft(world)
        assert world.service().settle(_SOURCE, _TARGET, published=True) == "published"
        return
    publications = world.store.publications
    assert publications.prepare(_SOURCE, _TARGET, title=_RELEASE, sheet_digest="d", asked_by="a", at=1.0)
    assert publications.claim_sending(_SOURCE, _TARGET, at=2.0)
    if state == "unanswered":
        assert publications.unanswered(_SOURCE, _TARGET)
    else:
        assert publications.answered_refused(_SOURCE, _TARGET, at=3.0)


@pytest.mark.parametrize("state", ["sent", "unanswered", "refused"])
def test_discard_deletes_nothing_once_it_is_no_draft(world: World, state: str) -> None:
    """A published one the site still lists included: it is online."""
    _no_longer_a_draft(world, state)
    keeper = _keeper(world)
    held = world.row()

    assert world.service().discard(_SOURCE, _TARGET) == "no_draft"

    assert keeper.deleted == [] and world.row() == held


@pytest.mark.parametrize("published", [True, False])
@pytest.mark.parametrize("state", ["sent", "unanswered", "refused"])
def test_settle_takes_no_answer_about_what_is_no_draft(world: World, state: str, published: bool) -> None:
    """The row stays as it was."""
    _no_longer_a_draft(world, state)
    held, pair, events = world.row(), world.pair(), list(world.events)

    assert world.service().settle(_SOURCE, _TARGET, published=published) == "nothing"

    assert world.row() == held and world.pair() == pair and world.events == events


def test_publish_has_no_default_act(world: World) -> None:
    """A caller that says nothing must not publish."""
    with pytest.raises(TypeError):
        world.service().publish(_SOURCE, _TARGET, world.digest(), "account-1")  # type: ignore[call-arg]

    assert world.row() is None


# ---------------------------------------------------------------------------
# An identifier the saving never recorded
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("way", ["dead_process", "unread_list"])
def test_a_draft_whose_id_the_saving_never_recorded_is_not_deleted(world: World, way: str) -> None:
    """A title alone does not say whose it is: one he made later under it must stay.

    The list, read after the saving, still says whether a draft of that title is there; it never
    gives the publication an identifier to delete.
    """
    keeper = _keeper(world)
    if way == "dead_process":
        keeper.save_error, keeper.keeps = Killed(), False
        with pytest.raises(Killed):
            _draft(world)
    else:
        keeper.save_error, keeper.keeps = Unanswered("timeout"), False
        keeper.on_save = lambda: setattr(keeper, "list_error", Unanswered("timeout"))
        assert _draft(world) == "draft_missing"
        keeper.list_error = None
    keeper.kept = {"his": _RELEASE}

    world.service().settle_publications()
    world.service().follow_drafts(_TARGET)

    assert (world.row().state, world.row().draft_id) == ("draft", None)
    held = world.row()
    assert world.service().discard(_SOURCE, _TARGET) == "no_draft"
    assert keeper.deleted == [] and keeper.kept == {"his": _RELEASE}
    assert world.row() == held
    _assert_shared_draft(world, "draft")
