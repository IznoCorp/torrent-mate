"""One publication, in order (K7 DESIGN § 2.5, § 2.6, § 2.9).

A fake client, tracker and publisher over a real ``acquire.db`` and real files of a few hundred KiB.
No request leaves for any tracker. « The process dies » is a :class:`Killed` raised inside the pass:
it escapes every ``except Exception``, as a kill would, and the next pass runs on a fresh service.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire import publication as publication_module
from personalscraper.acquire._cross_seed_injection import AttemptLocks, CrossSeedInjection
from personalscraper.acquire._piece_hash import hash_pieces
from personalscraper.acquire.cross_seed import CrossSeedService
from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected
from personalscraper.acquire.publication import PublicationService
from personalscraper.acquire.publication_sheet import SheetMedium, build_sheet
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import TorrentItem, _bencode_info_hash, parse_torrent_layout
from personalscraper.api.torrent._create import build_torrent
from personalscraper.api.tracker._publish import (
    NotSent,
    Publication,
    PublicationRules,
    Published,
    Refused,
    RulesUnread,
    Unanswered,
)
from personalscraper.conf import ids
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    ProductionScope,
    TorrentClientEntry,
    TorrentConfig,
    TorrentScope,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.core.delete_permit import ObligationState
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.tags import SEED_PURE
from tests.integration.acquire.test_cross_seed_service import (
    FakeRegistry,
    FakeTorrentClient,
    FakeTracker,
    FakeTransport,
    FakeWallClock,
    _candidate_result,
    make_config,
)

_TARGET = "c411"
_ORIGIN_TRACKER = "draupnirr"
_SOURCE = "a" * 40
_RELEASE = "Movie.2024.MULTi.1080p.WEB-DL.x264-GRP"
_PIECE = 2**18
_PASSKEY_URL = "https://tracker.invalid/announce/not-a-passkey"


class Killed(BaseException):
    """The process died here."""


class Client(FakeTorrentClient):
    """K6's fake client, plus what a publication reads and a removal that removes."""

    def __init__(self) -> None:
        """Start empty."""
        super().__init__()
        self.announces: list[str] = []
        self.on_announce: Callable[[], None] | None = None
        self.on_delete: Callable[[str], None] | None = None
        self.fails_check: set[str] = set()

    def item(self, info_hash: str) -> TorrentItem | None:
        """Return the entry of that hash."""
        return next((one for one in self._completed if one.hash == info_hash), None)

    def set_state(self, info_hash: str, state: str) -> None:
        """Replace an entry's state."""
        self._completed = [replace(one, state=state) if one.hash == info_hash else one for one in self._completed]

    def inject(self, torrent_bytes: bytes, **kwargs: Any) -> str:
        """Add the entry with the torrent's own files and piece size."""
        info_hash = super().inject(torrent_bytes, **kwargs)
        layout = parse_torrent_layout(torrent_bytes)
        single = layout.files == ((layout.name, layout.total_size),)
        self._files[info_hash] = [(p if single else f"{layout.name}/{p}", s) for p, s in layout.files]
        self._props[info_hash] = {"piece_size": layout.piece_length}
        if info_hash in self.fails_check:
            self.change(info_hash, progress=0.5, state="pausedDL")
        return info_hash

    def change(self, info_hash: str, **values: Any) -> None:
        """Replace fields of an entry."""
        self._completed = [replace(one, **values) if one.hash == info_hash else one for one in self._completed]

    def drop(self, info_hash: str) -> None:
        """Take an entry out, as somebody else would."""
        self._completed = [one for one in self._completed if one.hash != info_hash]

    def resume(self, hash: str) -> None:
        """Start the entry."""
        super().resume(hash)
        self.set_state(hash, "uploading")

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Remove the entry."""
        if self.on_delete is not None:
            self.on_delete(hash)
        super().delete(hash, delete_files=delete_files)
        self._completed = [one for one in self._completed if one.hash != hash]

    def is_seeding(self, torrent: TorrentItem) -> bool:
        """Whether the entry is sharing."""
        current = self.item(torrent.hash)
        return current is not None and current.state in {"uploading", "stalledUP"}

    def announced(self, info_hash: str) -> bool:
        """Answer that the tracker took the announce."""
        self.announces.append(info_hash)
        if self.on_announce is not None:
            self.on_announce()
        return True


class Streams:
    """A file's headers: 1080p AVC, French and English."""

    class _Track:
        def __init__(self, kind: str, **values: Any) -> None:
            self.kind = kind
            self.lang = values.get("lang")
            self.codec = values.get("codec")
            self.channels = values.get("channels")
            self.width = values.get("width")
            self.height = values.get("height")
            self.forced = False
            self.title = values.get("title")

    def extract_streams(self, path: Path) -> Sequence[Any]:
        """Return the same tracks for every file."""
        return [
            self._Track("video", codec="AVC", width=1920, height=1080),
            self._Track("audio", lang="fr", channels=6),
            self._Track("audio", lang="en", channels=6),
        ]

    def text_report(self, path: Path) -> str:
        """Return a report."""
        return "General\n"


class Medium:
    """The medium of the origin."""

    def medium_of(self, info_hash: str) -> SheetMedium:
        """Return one film."""
        return SheetMedium(media_ref=MediaRef(tmdb_id=1), title="Movie", category=ids.MOVIES, year=2024)


class Publisher:
    """A publisher that records what exists when it is asked to send."""

    def __init__(self, world: World, *, seeds_first: bool = True) -> None:
        """Keep the world it looks at."""
        self.world = world
        self.rules = PublicationRules(
            source_tag="C411",
            piece_sizes=((None, _PIECE),),
            max_torrent_bytes=10_000_000,
            max_nfo_bytes=3_000_000,
            seeds_first=seeds_first,
        )
        self.sent: list[Publication] = []
        self.seen: dict[str, Any] = {}
        self.answer: Published | BaseException = Published(site_id="7")
        self.site_torrent: bytes | BaseException = NotImplementedError("no rewrite")

    def announce_url(self) -> str:
        """Return the announce URL."""
        return _PASSKEY_URL

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Add no issue."""
        return ()

    def send(self, publication: Publication) -> Published:
        """Record the call and what exists, then answer."""
        self.sent.append(publication)
        assert publication.torrent is not None
        info_hash = _bencode_info_hash(publication.torrent)
        entry = self.world.client.item(info_hash)
        # A second connection: only what is committed.
        other = sqlite3.connect(self.world.store.db_path)
        try:
            row = other.execute("SELECT state, info_hash FROM cross_seed_publication").fetchone()
        finally:
            other.close()
        self.seen = {
            "row": tuple(row),
            "progress": None if entry is None else entry.progress,
            "state": None if entry is None else entry.state,
            "tags": None if entry is None else list(entry.tags),
        }
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer

    def fetch(self, published: Published) -> bytes:
        """Return the site's own torrent."""
        if isinstance(self.site_torrent, BaseException):
            raise self.site_torrent
        return self.site_torrent


class World:
    """One origin torrent, its files, and everything a publication reaches."""

    def __init__(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Write the origin's files and seed the fakes."""
        self.store = store
        self.save_path = tmp_path / "complete"
        folder = self.save_path / _RELEASE
        folder.mkdir(parents=True)
        (folder / f"{_RELEASE}.mkv").write_bytes(bytes(range(256)) * 2048)
        (folder / f"{_RELEASE}.nfo").write_bytes(b"release notes\n")
        self.files = [(f"{_RELEASE}/{_RELEASE}.mkv", 256 * 2048), (f"{_RELEASE}/{_RELEASE}.nfo", 14)]
        self.client = Client()
        self.origin = TorrentItem(
            hash=_SOURCE,
            name="a display name nobody publishes",
            size_bytes=sum(size for _, size in self.files),
            progress=1.0,
            state="uploading",
            save_path=str(self.save_path),
            tags=[_ORIGIN_TRACKER],
        )
        self.client.seed_item(self.origin)
        self.client.seed_files(_SOURCE, self.files)
        self.client.seed_properties(_SOURCE, {"piece_size": _PIECE})
        self.config: Config = make_config(
            tmp_path,
            tracker_providers={name: self.provider() for name in (_TARGET, _ORIGIN_TRACKER)},
            tracker_priority=[_TARGET, _ORIGIN_TRACKER],
        )
        self.transport = FakeTransport(_TARGET)
        self.tracker = FakeTracker(_TARGET, transport=self.transport)
        self.registry = FakeRegistry({_TARGET: self.tracker}, [_TARGET, _ORIGIN_TRACKER])
        self.publisher = Publisher(self)
        self.events: list[Event] = []
        self.bus = EventBus()
        self.bus.subscribe(CrossSeedRejected, self.events.append)
        self.bus.subscribe(CrossSeedInjected, self.events.append)
        self.wall = FakeWallClock()

    @staticmethod
    def provider(**changed: Any) -> TrackerProviderConfig:
        """Return a tracker with both switches on."""
        values: dict[str, Any] = {
            "enabled": True,
            "cross_seed": True,
            "accepts_uploads": True,
            "economy": TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=86_400),
        }
        values.update(changed)
        return TrackerProviderConfig(**values)

    def switch(self, **changed: Any) -> None:
        """Rewrite the target's configuration, as the operator would."""
        providers = dict(self.config.tracker.providers)
        providers[_TARGET] = self.provider(**changed)
        self.config = self.config.model_copy(
            update={"tracker": self.config.tracker.model_copy(update={"providers": providers})}
        )

    def cross_seed(self) -> CrossSeedService:
        """Build K6's engine over the same fakes."""
        return CrossSeedService(
            registry=self.registry,  # type: ignore[arg-type]
            lister=self.client,
            injector=self.client,
            controller=self.client,
            tagger=self.client,
            store=self.store,
            config=self.config,
            event_bus=self.bus,
            sleep=self.wall.sleep,
            wall_clock=self.wall,
        )

    def service(self) -> PublicationService:
        """Build a service, as a fresh process would."""
        return PublicationService(
            cross_seed=self.cross_seed(),
            registry=self.registry,  # type: ignore[arg-type]
            client=self.client,
            publishers={_TARGET: self.publisher},
            medium=Medium(),
            streams=Streams(),
            store=self.store,
            read_config=lambda: self.config,
            event_bus=self.bus,
            sleep=self.wall.sleep,
            clock=self.wall,
            wall_clock=self.wall,
        )

    def digest(self) -> str:
        """Return the digest of the sheet the person read."""
        return build_sheet(self.origin, Medium(), self.client.list_files(_SOURCE), Streams(), self.publisher).digest

    def publish(self) -> str:
        """Ask for the publication."""
        return self.service().publish(_SOURCE, _TARGET, self.digest(), "account-1", act="publication")

    def torrent(self, *, source: str = "C411", piece: int = _PIECE) -> bytes:
        """Build the torrent of the origin's files."""
        relative = [(name.split("/", 1)[1], size) for name, size in self.files]
        pieces = hash_pieces(self.save_path, self.files, piece)
        return build_torrent(_RELEASE, relative, piece, pieces, _PASSKEY_URL, source)

    def built_hash(self) -> str:
        """Return the hash the publication builds."""
        return _bencode_info_hash(self.torrent())

    def listed_on_tracker(self, torrent: bytes) -> None:
        """Make the search find *torrent*."""
        url = "https://tracker.invalid/dl/1"
        self.transport.seed(url, torrent)
        found = _candidate_result(provider=_TARGET, title=_RELEASE, download_url=url)
        self.tracker.seed_results([replace(found, size=type(found.size)(bytes=self.origin.size_bytes))])

    def pair(self) -> Any:
        """Return the stored pair."""
        return self.store.cross_seed_pairs.get(_SOURCE, _TARGET)

    def row(self) -> Any:
        """Return the stored publication."""
        return self.store.publications.get(_SOURCE, _TARGET)

    def entries(self) -> set[str]:
        """Return the client's entries beside the origin."""
        return {one.hash for one in self.client.get_completed()} - {_SOURCE}

    def files_are_there(self) -> bool:
        """Whether the origin's files are untouched."""
        return all((self.save_path / name).stat().st_size == size for name, size in self.files)

    def rejected(self) -> list[CrossSeedRejected]:
        """Return the rejections announced."""
        return [event for event in self.events if isinstance(event, CrossSeedRejected)]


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


def _deleted_with_files(world: World) -> list[str]:
    """Return the entries removed with their files: there must never be one."""
    return [info_hash for info_hash, files in world.client.deleted if files]


# ---------------------------------------------------------------------------
# The order
# ---------------------------------------------------------------------------


def test_the_order_is_held(world: World) -> None:
    """When it is asked to send, the entry is checked and sharing and the row ``sending`` is committed."""
    assert world.publish() == "published"

    built = world.built_hash()
    assert len(world.publisher.sent) == 1
    assert world.publisher.seen == {
        "row": ("sending", built),
        "progress": 1.0,
        "state": "uploading",
        "tags": [SEED_PURE],
    }
    # Added paused and tagged from the start, never reprocessed as new work.
    assert world.client.injected[0][3] is True
    assert world.client.injected_scope[0] == (None, [SEED_PURE])
    pair = world.pair()
    assert (pair.state, pair.via, pair.entry_hash, pair.attempt_hash) == ("active", "upload", built, None)
    assert (world.row().state, world.row().site_id, world.row().title) == ("sent", "7", _RELEASE)
    assert world.store.seed.find_active_by_hash(built) is not None
    assert [type(event) for event in world.events] == [CrossSeedInjected]


def test_a_tracker_that_does_not_ask_for_seeds_receives_before_the_resume(world: World) -> None:
    """Without ``seeds_first`` the entry is paused at the sending and shares after it."""
    world.publisher = Publisher(world, seeds_first=False)

    assert world.publish() == "published"

    assert world.publisher.seen["state"] == "pausedUP"
    assert world.client.announces == []
    assert world.built_hash() in world.client.resumed


# ---------------------------------------------------------------------------
# The search that always precedes
# ---------------------------------------------------------------------------


def test_a_release_already_there_is_injected_and_nothing_is_published(world: World) -> None:
    """The search finds it: the pair is active ``via: search``."""
    world.listed_on_tracker(world.torrent(source="OTHER"))

    assert world.publish() == "found"

    assert world.publisher.sent == []
    assert (world.pair().state, world.pair().via) == ("active", "search")
    assert world.row().state == "refused"


def test_the_same_files_under_other_pieces_are_already_there(world: World) -> None:
    """Names and sizes are enough, whatever the piece size."""
    world.listed_on_tracker(world.torrent(source="OTHER", piece=2 * _PIECE))

    assert world.publish() == "refused"

    assert world.publisher.sent == []
    pair = world.pair()
    assert (pair.state, pair.reason, pair.upload_issue, pair.via) == (
        "error",
        "creation_failed",
        "already_there",
        "upload",
    )
    assert world.entries() == set()


def test_a_silent_tracker_gets_nothing(world: World) -> None:
    """No answer to the search is not « not there »."""
    world.registry.seed_errored({_TARGET})

    assert world.publish() == "refused"

    assert world.publisher.sent == []
    assert (world.pair().state, world.pair().reason) == ("error", "fetch_failed")
    assert world.row().state == "refused"
    assert [event.reason for event in world.rejected()] == ["fetch_failed"]


def test_a_candidate_that_cannot_be_read_stops_the_publication(world: World) -> None:
    """A candidate of the origin's size that cannot be downloaded may be the same torrent."""
    world.listed_on_tracker(b"not a torrent")

    assert world.publish() == "refused"

    assert world.publisher.sent == []
    assert world.pair().reason == "fetch_failed"


def test_a_spent_quota_leaves_the_publication_waiting(world: World) -> None:
    """Nothing is said and nothing is written on the pair: the lane keeps it « en file »."""
    world.config = world.config.model_copy(
        update={"cross_seed": world.config.cross_seed.model_copy(update={"max_searches_per_day": 1})}
    )
    world.store.cross_seed.claim_search(1, 0, world.wall.now)

    assert world.publish() == "waiting"

    assert world.publisher.sent == [] and world.events == [] and world.pair() is None
    assert world.row().state == "refused"


# ---------------------------------------------------------------------------
# The sheet and the torrent
# ---------------------------------------------------------------------------


def test_a_sheet_that_changed_is_not_sent(world: World) -> None:
    """What is published is what was read."""
    assert world.service().publish(_SOURCE, _TARGET, "another digest", "account-1", act="publication") == "refused"

    assert world.publisher.sent == []
    assert (world.pair().reason, world.pair().upload_issue) == ("creation_failed", "sheet_changed")


def test_a_hash_the_client_already_holds_is_never_touched(world: World) -> None:
    """Not recorded, not removed, now or by the next settlement."""
    built = world.built_hash()
    world.client.seed_item(replace(world.origin, hash=built, state="pausedUP"))

    assert world.publish() == "refused"
    world.service().settle_publications()

    assert world.publisher.sent == [] and world.client.deleted == [] and world.client.injected == []
    assert world.row().info_hash is None
    assert world.pair().reason == "inject_failed"


def test_a_folder_holding_one_file_of_its_own_name_stays_a_folder(world: World, tmp_path: Path) -> None:
    """``X/X`` is a multi-file torrent."""
    name = f"{_RELEASE}.mkv"
    folder = world.save_path / "deep" / name
    folder.mkdir(parents=True)
    (folder / name).write_bytes(b"x" * 4096)
    world.save_path = world.save_path / "deep"
    world.files = [(f"{name}/{name}", 4096)]
    world.origin = replace(world.origin, save_path=str(world.save_path), size_bytes=4096)
    world.client._completed = [world.origin]
    world.client.seed_files(_SOURCE, world.files)

    assert world.publish() == "published"

    torrent = world.publisher.sent[0].torrent
    assert torrent is not None and b"5:filesl" in torrent


def test_an_origin_of_no_byte_is_a_failed_creation(world: World) -> None:
    """Nothing to share."""
    (world.save_path / _RELEASE / f"{_RELEASE}.mkv").write_bytes(b"")
    (world.save_path / _RELEASE / f"{_RELEASE}.nfo").write_bytes(b"")
    world.files = [(name, 0) for name, _ in world.files]
    world.client.seed_files(_SOURCE, world.files)

    assert world.publish() == "refused"

    assert world.publisher.sent == [] and world.client.injected == []
    assert world.pair().reason == "creation_failed"


def test_a_file_that_cannot_be_hashed_is_a_failed_creation(world: World) -> None:
    """A size other than the client's."""
    digest = world.digest()
    (world.save_path / _RELEASE / f"{_RELEASE}.nfo").write_bytes(b"release notes, longer now\n")

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.publisher.sent == [] and world.pair().reason == "creation_failed"


# ---------------------------------------------------------------------------
# What changes while the files are read
# ---------------------------------------------------------------------------


def _during_hashing(monkeypatch: pytest.MonkeyPatch, change: Callable[[], None]) -> None:
    """Run *change* while the files are being read."""

    def hashing(*args: Any, **kwargs: Any) -> bytes:
        change()
        return hash_pieces(*args, **kwargs)

    monkeypatch.setattr(publication_module, "hash_pieces", hashing)


@pytest.mark.parametrize("change", ["switch", "excluded", "paused"])
def test_a_gate_closed_during_the_hashing_sends_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """The gates, the exclusions and the origin are read again just before the sending."""
    digest = world.digest()
    changes = {
        "switch": lambda: world.switch(accepts_uploads=False),
        "excluded": lambda: world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET),
        "paused": lambda: world.client.set_state(_SOURCE, "pausedUP"),
    }
    _during_hashing(monkeypatch, changes[change])

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.publisher.sent == []
    assert world.entries() == set() and _deleted_with_files(world) == [] and world.files_are_there()
    pair = world.pair()
    assert (pair.state, pair.reason, pair.upload_issue) == ("error", "creation_failed", "conditions_changed")
    assert world.row().state == "refused"
    assert [event.reason for event in world.rejected()] == ["creation_failed"]


def test_a_switch_already_off_answers_the_row(world: World) -> None:
    """The person asked, so the row answers."""
    digest = world.digest()
    world.switch(accepts_uploads=False)

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.client.injected == [] and world.pair().upload_issue == "conditions_changed"


# ---------------------------------------------------------------------------
# The answers
# ---------------------------------------------------------------------------


def test_a_refusal_removes_the_entry_and_keeps_the_words(world: World) -> None:
    """The pair holds ``publish_failed`` and what the tracker wrote."""
    world.publisher.answer = Refused("duplicate content")

    assert world.publish() == "refused"

    assert world.entries() == set() and _deleted_with_files(world) == [] and world.files_are_there()
    pair = world.pair()
    assert (pair.state, pair.reason, pair.tracker_reason, pair.via) == (
        "error",
        "publish_failed",
        "duplicate content",
        "upload",
    )
    assert world.row().state == "refused"
    assert [event.reason for event in world.rejected()] == ["publish_failed"]


@pytest.mark.parametrize(
    ("answer", "issue"), [(RulesUnread("options unread"), "rules_unread"), (NotSent("refused connection"), None)]
)
def test_nothing_left_is_a_refusal_with_no_words(world: World, answer: NotSent, issue: str | None) -> None:
    """``RulesUnread`` says why."""
    world.publisher.answer = answer

    assert world.publish() == "refused"

    pair = world.pair()
    assert (pair.reason, pair.upload_issue, pair.tracker_reason) == ("publish_failed", issue, None)
    assert world.entries() == set() and world.row().state == "refused"


@pytest.mark.parametrize("answer", [Unanswered("timeout"), ValueError("a bug in the publisher")])
def test_an_unanswered_one_is_never_sent_again(world: World, answer: Exception) -> None:
    """Neither the next pass nor the next gesture calls anything; the entry still shares."""
    world.publisher.answer = answer

    assert world.publish() == "unanswered"
    world.service().settle_publications()
    assert world.publish() == "nothing"

    assert len(world.publisher.sent) == 1
    built = world.built_hash()
    assert world.entries() == {built} and world.client.item(built).state == "uploading"
    assert world.row().state == "unanswered"
    pair = world.pair()
    assert (pair.state, pair.reason, pair.tracker_reason, pair.attempt_hash) == ("error", "publish_failed", None, None)


def test_an_earlier_publication_is_not_sent_twice(world: World) -> None:
    """``sent`` and active: said, nothing sent."""
    world.publish()

    assert world.publish() == "nothing"

    assert len(world.publisher.sent) == 1 and world.pair().state == "active"


def test_a_publication_cut_since_is_already_there(world: World) -> None:
    """Online, its entry gone: it is not built again and not sent again."""
    world.publish()
    world.client.delete(world.built_hash())
    world.store.cross_seed_pairs.stop(_SOURCE, _TARGET, "removed", 1.0)

    assert world.publish() == "refused"

    assert len(world.publisher.sent) == 1
    assert world.pair().upload_issue == "already_there" and world.row().state == "sent"


# ---------------------------------------------------------------------------
# The tracker's own torrent
# ---------------------------------------------------------------------------


def test_another_hash_in_the_answer_is_taken_in_place_of_ours(world: World) -> None:
    """The site's torrent is injected, ours removed without its files."""
    theirs = world.torrent(source="SITE")
    world.publisher.site_torrent = theirs
    world.publisher.answer = Published(site_id="7", info_hash=_bencode_info_hash(theirs).upper())

    assert world.publish() == "published"

    assert world.entries() == {_bencode_info_hash(theirs)}
    assert _deleted_with_files(world) == []
    assert world.pair().entry_hash == _bencode_info_hash(theirs)
    assert world.row().site_hash == _bencode_info_hash(theirs)


def test_a_rewritten_torrent_whose_hash_the_answer_did_not_give_is_recorded(world: World) -> None:
    """The hash is read from the site's torrent."""
    theirs = world.torrent(source="SITE")
    world.publisher.site_torrent = theirs

    assert world.publish() == "published"

    assert world.row().site_hash == _bencode_info_hash(theirs)
    assert world.entries() == {_bencode_info_hash(theirs)}


@pytest.mark.parametrize("wrong", [RuntimeError("download failed"), b"not a torrent", "other_files"])
def test_a_site_torrent_that_cannot_be_taken_is_resumed_without_sending(world: World, wrong: Any) -> None:
    """``inject_failed``; the next gesture goes on from there, never from the sending."""
    theirs = world.torrent(source="SITE")
    world.publisher.answer = Published(site_id="7", info_hash=_bencode_info_hash(theirs))
    if wrong == "other_files":
        wrong = build_torrent(_RELEASE, [("other.mkv", 1)], _PIECE, b"\0" * 20, _PASSKEY_URL, "SITE")
    world.publisher.site_torrent = wrong

    assert world.publish() == "unfinished"
    assert world.pair().reason == "inject_failed" and world.row().state == "sent"
    assert world.entries() == {world.built_hash()}

    world.publisher.site_torrent = theirs
    assert world.publish() == "published"

    assert len(world.publisher.sent) == 1
    assert world.entries() == {_bencode_info_hash(theirs)} and world.pair().state == "active"


# ---------------------------------------------------------------------------
# The process dies (§ 2.9)
# ---------------------------------------------------------------------------


def _die(*args: Any, **kwargs: Any) -> Any:
    """Die."""
    raise Killed


def test_killed_while_hashing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """``creation_failed``, ``interrupted``; nothing was sent."""
    monkeypatch.setattr(publication_module, "hash_pieces", _die)
    with pytest.raises(Killed):
        world.publish()

    world.service().settle_publications()

    assert world.publisher.sent == [] and world.entries() == set()
    pair = world.pair()
    assert (pair.state, pair.reason, pair.upload_issue) == ("error", "creation_failed", "interrupted")
    assert world.row().state == "refused"


def test_killed_once_injected(world: World) -> None:
    """The same, and the entry removed without its files; K6's pass does not finish it."""
    world.client.on_announce = _die
    with pytest.raises(Killed):
        world.publish()
    built = world.built_hash()
    assert world.entries() == {built}

    # K6's recovery hands the attempt over: it would call an unpublished torrent a success.
    world.cross_seed().check(_SOURCE, trackers=[], by_hand=True)
    assert (world.pair().attempt_hash, world.pair().state) == (built, "noMatch")

    world.client.on_announce = None
    world.service().settle_publications()

    assert world.publisher.sent == [] and world.entries() == set() and _deleted_with_files(world) == []
    assert (world.pair().upload_issue, world.row().state) == ("interrupted", "refused")
    assert world.files_are_there()


def test_killed_while_sending(world: World) -> None:
    """``unanswered``, kept, never sent again."""
    world.publisher.answer = Killed()
    with pytest.raises(Killed):
        world.publish()

    world.service().settle_publications()
    world.service().settle_publications()
    world.publisher.answer = Published()
    assert world.publish() == "nothing"

    assert len(world.publisher.sent) == 1
    assert world.row().state == "unanswered" and world.entries() == {world.built_hash()}
    assert (world.pair().reason, world.pair().attempt_hash) == ("publish_failed", None)


def test_killed_before_the_pair_is_active(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Finished by the next pass: obligation, tags, ``active``, event."""
    with monkeypatch.context() as patched:
        patched.setattr(world.store.seed, "add", _die)
        with pytest.raises(Killed):
            world.publish()
    assert (world.row().state, world.pair().state) == ("sent", "noMatch")

    world.service().settle_publications()

    built = world.built_hash()
    assert len(world.publisher.sent) == 1
    assert (world.pair().state, world.pair().via, world.pair().entry_hash) == ("active", "upload", built)
    assert world.store.seed.find_active_by_hash(built) is not None
    assert [type(event) for event in world.events] == [CrossSeedInjected]


def test_killed_before_the_refused_entry_is_removed(world: World) -> None:
    """Removed without its files; the pair gets its reason."""
    world.publisher.answer = Refused("duplicate")
    world.client.on_delete = _die
    with pytest.raises(Killed):
        world.publish()
    assert world.row().state == "refused" and world.entries() == {world.built_hash()}

    world.client.on_delete = None
    world.service().settle_publications()

    assert world.entries() == set() and _deleted_with_files(world) == [] and len(world.publisher.sent) == 1
    assert (world.pair().state, world.pair().reason) == ("error", "publish_failed")


def test_a_removal_the_client_refuses_is_done_before_the_next_publication(world: World) -> None:
    """``prepare`` forgets the hash: the entry goes first."""
    world.publisher.answer = Refused("duplicate")

    def refuse(info_hash: str) -> None:
        raise RuntimeError("client away")

    world.client.on_delete = refuse
    assert world.publish() == "refused"
    assert world.publish() == "nothing"
    assert world.row().info_hash == world.built_hash()

    world.client.on_delete = None
    world.publisher.answer = Published()
    assert world.publish() == "published"
    assert len(world.publisher.sent) == 2 and world.entries() == {world.built_hash()}


def test_a_live_publication_is_left_alone_by_a_settlement(world: World) -> None:
    """Only what no living process holds is settled."""
    other = world.service()
    world.client.on_announce = other.settle_publications

    assert world.publish() == "published"

    assert _deleted_with_files(world) == [] and world.client.deleted == []


# ---------------------------------------------------------------------------
# The follow-up (O-3)
# ---------------------------------------------------------------------------


def _listed(world: World, info_hash: str) -> None:
    """Make the search list that hash."""
    found = _candidate_result(provider=_TARGET, title=_RELEASE, info_hash=info_hash)
    world.tracker.seed_results([found])


def test_a_follow_that_finds_the_hash_marks_it_listed(world: World) -> None:
    """It sends nothing."""
    world.publish()
    _listed(world, world.built_hash())

    world.service().follow(_SOURCE, _TARGET)

    assert world.row().state == "listed" and len(world.publisher.sent) == 1


def test_a_follow_finishes_an_unanswered_one_it_finds(world: World) -> None:
    """Found: finished without asking the operator."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    _listed(world, world.built_hash())

    world.service().follow(_SOURCE, _TARGET)

    assert (world.row().state, world.pair().state, world.pair().via) == ("listed", "active", "upload")
    assert len(world.publisher.sent) == 1


def test_a_follow_that_finds_nothing_proves_nothing(world: World) -> None:
    """The row waits, and the question is dated."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()

    world.service().follow(_SOURCE, _TARGET)

    assert world.row().state == "unanswered" and world.row().followed_at == world.wall.now


@pytest.mark.parametrize("stopped", ["engine", "too_old"])
def test_a_follow_asks_nothing(world: World, stopped: str) -> None:
    """With the engine off, and after thirty days."""
    world.publish()
    _listed(world, world.built_hash())
    if stopped == "engine":
        world.config = world.config.model_copy(
            update={"cross_seed": world.config.cross_seed.model_copy(update={"enabled": False})}
        )
    else:
        world.wall.now += 31 * 86_400

    world.service().follow(_SOURCE, _TARGET)

    assert world.row().state == "sent" and world.row().followed_at is None


def test_a_tracker_that_does_not_answer_a_follow_changes_nothing_and_waits_a_day(world: World) -> None:
    """The question was asked: the row and the pair stand, and it is not due again before tomorrow."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    before = (world.row().state, world.pair())
    world.registry.seed_errored({_TARGET})

    world.service().follow(_SOURCE, _TARGET)

    assert (world.row().state, world.pair()) == before
    assert world.store.publications.waiting(world.wall.now - 86_400) == []


def test_a_follow_of_a_tracker_that_cannot_be_asked_waits_a_day(world: World) -> None:
    """Left undated it would be chosen at every pass, before the tracker's other publications."""
    world.publish()
    quota = world.store.cross_seed.daily_searches_remaining(250)
    world.registry = FakeRegistry({}, [_ORIGIN_TRACKER])

    world.service().follow(_SOURCE, _TARGET)

    assert world.row().followed_at == world.wall.now and world.row().state == "sent"
    assert world.store.cross_seed.daily_searches_remaining(250) == quota


def test_a_follow_never_asks_the_publisher(world: World) -> None:
    """Found, finished: nothing is sent, saved nor fetched."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    _listed(world, world.built_hash())
    world.publisher.site_torrent = AssertionError("the follow-up asked the publisher")

    world.service().follow(_SOURCE, _TARGET)

    assert world.row().state == "listed" and len(world.publisher.sent) == 1


def test_a_follow_that_names_no_origin_does_nothing(world: World) -> None:
    """The hourly job's settlement and list reads name none."""
    world.publish()
    quota = world.store.cross_seed.daily_searches_remaining(250)

    world.service().follow("", _TARGET)

    assert world.store.cross_seed.daily_searches_remaining(250) == quota and world.row().followed_at is None


# ---------------------------------------------------------------------------
# The files of an open publication are kept
# ---------------------------------------------------------------------------


def _held(info_hash: str) -> TorrentItem:
    """The completed torrent *info_hash*, as ingest hands it to the seed checker."""
    return TorrentItem(hash=info_hash, name=_RELEASE, size_bytes=1, progress=1.0, state="pausedUP")


def test_the_files_of_an_unanswered_publication_are_owed(world: World) -> None:
    """Ingest copies them even with the origin paused."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    world.client.set_state(_SOURCE, "pausedUP")
    authority = DeleteAuthority(world.store, event_bus=world.bus)

    assert authority.obligation_state(_held(_SOURCE)) is ObligationState.OWED


def test_a_sent_publication_owes_nothing_by_itself(world: World, store: ConcreteAcquireStore) -> None:
    """Only the open states keep the files."""
    store.publications.prepare(_SOURCE, _TARGET, title=_RELEASE, sheet_digest="d", asked_by="a", at=1.0)
    store.publications.answered_refused(_SOURCE, _TARGET, 2.0)

    assert DeleteAuthority(store, event_bus=world.bus).obligation_state(_held(_SOURCE)) is not ObligationState.OWED


# ---------------------------------------------------------------------------
# The gates and waits not covered above
# ---------------------------------------------------------------------------


def test_an_announce_that_never_comes_does_not_stop_it(world: World) -> None:
    """A minute at most: the tracker judges."""
    digest = world.digest()
    world.client.announced = lambda info_hash: False  # type: ignore[method-assign]
    started = world.wall.now

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "published"

    assert 60 <= world.wall.now - started < 70


def test_a_tracker_without_a_publisher_is_said(world: World) -> None:
    """And nothing else happens."""
    digest = world.digest()
    service = world.service()
    service._publishers = {}

    assert service.publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.pair().upload_issue == "tracker_unsupported" and world.client.injected == []


def test_an_origin_of_that_very_tracker_is_already_there(world: World) -> None:
    """It came from there."""
    digest = world.digest()
    world.client._completed = [replace(world.origin, tags=[_TARGET])]

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.publisher.sent == [] and world.pair().upload_issue == "already_there"


def test_a_pair_excluded_while_it_was_sent_is_cut(world: World) -> None:
    """The operator's exclusion holds: the entry goes, without its files."""
    send = world.publisher.send

    def excluding(publication: Publication) -> Published:
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)
        return send(publication)

    world.publisher.send = excluding  # type: ignore[method-assign]

    assert world.publish() == "nothing"

    assert world.entries() == set() and _deleted_with_files(world) == []
    assert (world.pair().state, world.row().state) == ("stopped", "sent")


def test_an_obligation_that_cannot_be_written_leaves_the_seeder(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Published: it is seeded, and a new gesture finishes it."""

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("disk full")

    with monkeypatch.context() as patched:
        patched.setattr(world.store.seed, "add", refuse)
        assert world.publish() == "unfinished"
    assert world.pair().reason == "obligation_write_failed" and world.entries() == {world.built_hash()}

    assert world.publish() == "published"
    assert len(world.publisher.sent) == 1 and world.pair().state == "active"


# ---------------------------------------------------------------------------
# A hash that is not ours is never touched
# ---------------------------------------------------------------------------


def _held_by_somebody(world: World, **values: Any) -> str:
    """Put the tracker's torrent in the client before the publication, and make the answer name it."""
    theirs = world.torrent(source="SITE")
    held = _bencode_info_hash(theirs)
    world.client.seed_item(replace(world.origin, hash=held, state="pausedUP", tags=["somebody"], **values))
    world.publisher.answer = Published(site_id="7", info_hash=held)
    world.publisher.site_torrent = theirs
    return held


def _while_sending(world: World, change: Callable[[], None]) -> None:
    """Run *change* while the request is out."""
    send = world.publisher.send

    def sending(publication: Publication) -> Published:
        change()
        return send(publication)

    world.publisher.send = sending  # type: ignore[method-assign]


def _untouched(world: World, info_hash: str) -> bool:
    """Whether somebody's entry was neither removed, resumed nor tagged."""
    entry = world.client.item(info_hash)
    return (
        entry is not None
        and entry.tags == ["somebody"]
        and info_hash not in world.client.resumed
        and info_hash not in world.client.tags_added
    )


@pytest.mark.parametrize("excluded", [True, False])
def test_an_entry_the_site_names_that_was_already_there_is_never_touched(world: World, excluded: bool) -> None:
    """The answer names a hash: that does not make the entry ours, and no claim is ever put on it."""
    held = _held_by_somebody(world)
    claimed: list[str] = []
    claim = world.store.cross_seed_pairs.begin_attempt

    def claiming(source: str, tracker: str, info_hash: str, at: float) -> bool:
        claimed.append(info_hash)
        return claim(source, tracker, info_hash, at)

    world.store.cross_seed_pairs.begin_attempt = claiming  # type: ignore[method-assign]
    if excluded:
        _while_sending(world, lambda: world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET))

    result = world.publish()
    world.service().settle_publications()

    assert result == ("nothing" if excluded else "unfinished")
    assert held not in claimed
    assert _untouched(world, held)
    assert world.row().state == "sent"
    if not excluded:
        assert world.pair().reason == "inject_failed" and world.built_hash() in world.entries()


def _scoped(world: World, download_root: Path | None = None) -> None:
    """Make the client a shared one, this instance owning one category."""
    scope = TorrentScope(category="tm-preprod", download_root=download_root or world.save_path)
    torrent = TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry(scope=scope)})
    world.config = world.config.model_copy(update={"torrent": torrent})
    world.origin = replace(world.origin, category="tm-preprod", tags=[_ORIGIN_TRACKER, "tm-preprod"])
    world.client._completed = [world.origin]


def test_a_scoped_instance_leaves_another_categorys_torrent_alone(world: World) -> None:
    """The tracker's torrent held in another instance's category is not adopted."""
    _scoped(world)
    held = _held_by_somebody(world, category="prod")

    assert world.publish() == "unfinished"

    assert _untouched(world, held) and world.pair().reason == "inject_failed"


# ---------------------------------------------------------------------------
# The answer that confirms our hash, our replaced entry, the follow that dies
# ---------------------------------------------------------------------------


def test_an_answer_that_confirms_our_hash_asks_for_no_torrent(world: World) -> None:
    """Step 12 is for another hash than ours only."""
    asked: list[Published] = []

    def download(published: Published) -> bytes:
        asked.append(published)
        raise RuntimeError("a waiting torrent cannot be downloaded")

    world.publisher.fetch = download  # type: ignore[method-assign]
    world.publisher.answer = Published(site_id="7", info_hash=world.built_hash().upper())

    assert world.publish() == "published"

    assert asked == [] and world.pair().state == "active"


def test_an_answer_that_confirms_our_hash_asks_for_none_while_ours_is_checked(world: World) -> None:
    """Our own entry, checked again by the client, is still the torrent the tracker took."""
    asked: list[Published] = []
    world.publisher.fetch = lambda published: asked.append(published)  # type: ignore[assignment,method-assign,return-value]
    built = world.built_hash()
    world.publisher.answer = Published(site_id="7", info_hash=built)
    _while_sending(world, lambda: world.client.change(built, progress=0.5, state="checkingUP"))

    assert world.publish() == "unfinished"

    assert asked == [] and world.pair().reason == "inject_failed"


def test_our_replaced_entry_the_client_would_not_remove_goes_later(world: World) -> None:
    """The pair is not finished while ours is still there: nothing would name it afterwards."""
    theirs = world.torrent(source="SITE")
    world.publisher.site_torrent = theirs
    world.publisher.answer = Published(site_id="7", info_hash=_bencode_info_hash(theirs))

    def refuse(info_hash: str) -> None:
        raise RuntimeError("client away")

    world.client.on_delete = refuse
    assert world.publish() == "unfinished"
    assert world.pair().state != "active" and world.store.seed.find_active_by_hash(_bencode_info_hash(theirs))

    world.client.on_delete = None
    world.service().settle_publications()

    assert world.entries() == {_bencode_info_hash(theirs)}
    assert (world.pair().state, world.pair().entry_hash) == ("active", _bencode_info_hash(theirs))
    assert len(world.publisher.sent) == 1


@pytest.mark.parametrize("death", [Killed(), RuntimeError("client away")])
def test_a_follow_that_dies_is_finished_by_the_next_pass(
    world: World, monkeypatch: pytest.MonkeyPatch, death: BaseException
) -> None:
    """``sent`` without a running pair is never left to nobody."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    _listed(world, world.built_hash())

    def die(hashes: set[str]) -> list[TorrentItem]:
        raise death

    service = world.service()
    with monkeypatch.context() as patched:
        patched.setattr(world.client, "get_by_hashes", die)
        with pytest.raises(type(death)):
            service.follow(_SOURCE, _TARGET)
    assert world.row().state == "sent"

    world.service().settle_publications()

    assert (world.pair().state, world.pair().via) == ("active", "upload")
    assert world.store.seed.find_active_by_hash(world.built_hash()) is not None


def test_a_follow_killed_as_it_writes_the_answer_is_finished(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The claim is taken before the state leaves ``unanswered``."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    _listed(world, world.built_hash())
    answered = world.store.publications.answered_sent

    def writing_then_dying(*args: Any, **kwargs: Any) -> bool:
        answered(*args, **kwargs)
        raise Killed

    service = world.service()
    with monkeypatch.context() as patched:
        patched.setattr(world.store.publications, "answered_sent", writing_then_dying)
        with pytest.raises(Killed):
            service.follow(_SOURCE, _TARGET)

    world.service().settle_publications()

    assert (world.row().state, world.pair().state) == ("sent", "active")


# ---------------------------------------------------------------------------
# A pair found while the publication was prepared
# ---------------------------------------------------------------------------


def _found_meanwhile(world: World) -> None:
    """K6's pass, outside this service, finds the release and makes the pair active."""
    world.listed_on_tracker(world.torrent(source="OTHER"))
    world.cross_seed().check(_SOURCE, trackers=[_TARGET], by_hand=True)
    assert world.pair().state == "active"


def test_a_pair_found_during_the_hashing_stops_the_publication(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Publishing what is already there is never done; the running pair is left as it is."""
    digest = world.digest()
    built = world.built_hash()
    _during_hashing(monkeypatch, lambda: _found_meanwhile(world))

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.publisher.sent == [] and len(world.entries()) == 1 and built not in world.client.injected_hashes
    assert (world.pair().state, world.pair().via) == ("active", "search")
    assert world.row().state == "refused"


def test_a_pair_made_active_at_the_claim_stops_the_publication(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A claim does not refuse a running pair: the last reading does, and the pair keeps its own entry."""
    digest = world.digest()
    pairs = world.store.cross_seed_pairs
    claim = pairs.begin_attempt

    def claiming(*args: Any) -> bool:
        pairs.write_outcome(_SOURCE, _TARGET, state="active", at=1.0, via="search", entry_hash="b" * 40)
        return claim(*args)

    monkeypatch.setattr(pairs, "begin_attempt", claiming)

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    pair = world.pair()
    assert world.publisher.sent == [] and world.entries() == set()
    assert (pair.state, pair.entry_hash, pair.attempt_hash) == ("active", "b" * 40, None)


# ---------------------------------------------------------------------------
# The files kept, and the name searched
# ---------------------------------------------------------------------------


def test_the_files_of_a_published_torrent_without_a_running_pair_are_owed(world: World) -> None:
    """It is out: a paused origin's files are still copied, never moved."""
    world.publisher.site_torrent = RuntimeError("download failed")
    theirs = _bencode_info_hash(world.torrent(source="SITE"))
    world.publisher.answer = Published(site_id="7", info_hash=theirs)
    assert world.publish() == "unfinished"
    authority = DeleteAuthority(world.store, event_bus=world.bus)

    assert world.row().state == "sent"
    assert authority.obligation_state(_held(_SOURCE)) is ObligationState.OWED


def test_the_search_is_of_the_releases_own_name(world: World) -> None:
    """The client's display name may be anything: « not there » under it proves nothing."""
    asked: list[str] = []
    search = world.registry.search_candidates

    def recording(query: str, *args: Any, **kwargs: Any) -> Any:
        asked.append(query)
        return search(query, *args, **kwargs)

    world.registry.search_candidates = recording  # type: ignore[method-assign]

    assert world.publish() == "published"

    assert world.origin.name != _RELEASE and asked == [_RELEASE]


# ---------------------------------------------------------------------------
# Every gate, at the last reading (step 8, after the entry shares)
# ---------------------------------------------------------------------------


def _engine_off(world: World) -> None:
    """Turn the engine off."""
    world.config = world.config.model_copy(
        update={"cross_seed": world.config.cross_seed.model_copy(update={"enabled": False})}
    )


_CLOSING: dict[str, Callable[[World], object]] = {
    "engine": _engine_off,
    "accepts_uploads": lambda w: w.switch(accepts_uploads=False),
    "tracker_off": lambda w: w.switch(enabled=False),
    "cross_seed_off": lambda w: w.switch(cross_seed=False),
    "title_excluded": lambda w: w.store.cross_seed_pairs.exclude_title([f"hash:{_SOURCE}"]),
    "not_answering": lambda w: w.registry._trackers.pop(_TARGET),
    "incomplete": lambda w: w.client.change(_SOURCE, progress=0.5),
    "left_alone": lambda w: w.client.change(_SOURCE, tags=[_ORIGIN_TRACKER, SEED_PURE]),
    "our_entry_gone": lambda w: [w.client.drop(one) for one in w.entries()],
}


@pytest.mark.parametrize("closed", list(_CLOSING))
def test_a_gate_closed_during_the_announce_sends_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, closed: str
) -> None:
    """The last reading comes after the entry shares, and the sending is not even claimed."""
    claimed: list[str] = []
    monkeypatch.setattr(world.store.publications, "claim_sending", lambda *args: claimed.append("claimed"))
    world.client.on_announce = lambda: _CLOSING[closed](world)  # type: ignore[assignment,return-value]

    assert world.publish() == "refused"

    assert world.publisher.sent == [] and claimed == []
    assert world.pair().upload_issue == "conditions_changed" and world.entries() == set()


def test_a_scoped_origin_moved_to_another_category_sends_nothing(world: World) -> None:
    """It is another instance's now."""
    _scoped(world)
    world.client.on_announce = lambda: world.client.change(_SOURCE, category="prod")

    assert world.publish() == "refused"

    assert world.publisher.sent == [] and world.pair().upload_issue == "conditions_changed"


def test_a_scoped_removal_leaves_another_categorys_entry(world: World) -> None:
    """Our hash moved to another instance's category is not removed."""
    _scoped(world)
    built = world.built_hash()
    world.publisher.answer = Refused("duplicate")
    _while_sending(world, lambda: world.client.change(built, category="prod"))

    assert world.publish() == "refused"

    assert world.client.deleted == [] and built in world.entries()


def _production(world: World) -> None:
    """Make the client a shared one, this instance being production."""
    entry = TorrentClientEntry(production_scope=ProductionScope(sandbox_categories=("tm-preprod", "tm-dev")))
    torrent = TorrentConfig(active="qbittorrent", clients={"qbittorrent": entry})
    world.config = world.config.model_copy(update={"torrent": torrent})
    world.origin = replace(world.origin, tags=[_ORIGIN_TRACKER, "tm-prod"])
    world.client._completed = [world.origin]


@pytest.mark.parametrize(
    ("shape", "taken_by"), [(_scoped, "prod"), (_production, "tm-preprod")], ids=["sandbox", "production"]
)
@pytest.mark.parametrize(
    ("answer", "result"), [(Unanswered("timeout"), "unanswered"), (Published(), "unfinished")], ids=["lost", "taken"]
)
def test_our_entry_another_instance_took_is_neither_resumed_nor_tagged(
    world: World, shape: Callable[[World], None], taken_by: str, answer: Any, result: str
) -> None:
    """Our hash is another instance's by the time the answer comes: it is left to it."""
    shape(world)
    built = world.built_hash()
    world.publisher.answer = answer
    _while_sending(world, lambda: world.client.change(built, category=taken_by))

    assert world.publish() == result
    world.service().settle_publications()

    assert world.client.resumed == [built]  # the first seeding, before it moved
    assert (world.client.tags_added, world.client.deleted) == ({}, [])


def test_a_scoped_instance_adds_nothing_outside_its_root(world: World, tmp_path: Path) -> None:
    """The save path decides where the data lands."""
    _scoped(world, download_root=tmp_path / "elsewhere")

    assert world.publish() == "refused"

    assert world.client.injected == [] and world.pair().reason == "inject_failed"


def test_an_entry_whose_check_fails_is_never_sent(world: World) -> None:
    """The check is what says the files are the torrent's."""
    world.client.fails_check = {world.built_hash()}

    assert world.publish() == "refused"

    assert world.publisher.sent == [] and world.entries() == set()
    assert world.pair().reason == "recheck_failed"


def test_an_entry_that_cannot_start_is_never_sent(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A tracker that asks for seeds gets none from it."""

    def refuse(info_hash: str) -> None:
        raise RuntimeError("client away")

    digest = world.digest()
    monkeypatch.setattr(world.client, "resume", refuse)

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.publisher.sent == [] and world.pair().reason == "inject_failed"


def test_a_sheet_with_an_issue_is_never_sent(world: World) -> None:
    """What the tracker's rules refuse is said, not sent."""
    world.publisher.check = lambda publication, read_rules=True: ("banned_team",)  # type: ignore[method-assign]

    assert world.publish() == "refused"

    assert world.publisher.sent == [] and world.client.injected == []
    assert world.pair().upload_issue == "banned_team"


def test_a_torrent_too_large_for_the_tracker_is_never_sent(world: World) -> None:
    """The tracker's own limit."""
    world.publisher.rules = replace(world.publisher.rules, max_torrent_bytes=10)

    assert world.publish() == "refused"

    assert world.publisher.sent == [] and world.pair().upload_issue == "file_too_large"


def test_a_sending_another_process_claimed_is_left_to_it(world: World) -> None:
    """Step 9 false: nothing is sent."""
    world.client.on_announce = lambda: world.store.publications.claim_sending(_SOURCE, _TARGET, 1.0)  # type: ignore[assignment,return-value]

    assert world.publish() == "nothing"

    assert world.publisher.sent == []


def test_a_hash_added_by_another_at_the_claim_is_never_touched(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Looked up again once the claim is taken."""
    built = world.built_hash()
    digest = world.digest()
    pairs = world.store.cross_seed_pairs
    claim = pairs.begin_attempt

    def claiming(*args: Any) -> bool:
        world.client.seed_item(replace(world.origin, hash=built))
        return claim(*args)

    monkeypatch.setattr(pairs, "begin_attempt", claiming)

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.client.injected == [] and world.client.deleted == [] and world.publisher.sent == []


def test_another_processs_attempt_is_not_overwritten(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The pair it claims is left to it."""
    digest = world.digest()
    _during_hashing(monkeypatch, lambda: world.store.cross_seed_pairs.begin_attempt(_SOURCE, _TARGET, "c" * 40, 1.0))

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "refused"

    assert world.publisher.sent == [] and world.pair().attempt_hash == "c" * 40
    assert world.pair().reason is None


# ---------------------------------------------------------------------------
# After the sending
# ---------------------------------------------------------------------------


def test_an_exclusion_made_while_sending_asks_for_no_torrent(world: World) -> None:
    """Read before anything more is done."""
    asked: list[Published] = []
    world.publisher.fetch = lambda published: asked.append(published)  # type: ignore[assignment,method-assign,return-value]
    _while_sending(world, lambda: world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET))

    assert world.publish() == "nothing"

    assert asked == [] and world.pair().state == "stopped"
    assert world.store.seed.find_active_by_hash(world.built_hash()) is None


def test_an_exclusion_made_while_the_entry_is_finished_cuts_it(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read again before the pair may be active."""
    digest = world.digest()
    add = world.store.seed.add

    def excluding(obligation: Any) -> Any:
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)
        return add(obligation)

    monkeypatch.setattr(world.store.seed, "add", excluding)

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "nothing"

    assert world.pair().state == "stopped" and world.entries() == set()


def test_a_switch_off_while_the_entry_is_finished_cuts_it(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The tracker's switch is read before the pair may be active, as the engine reads it."""
    digest = world.digest()
    add = world.store.seed.add

    def switching(obligation: Any) -> Any:
        world.switch(cross_seed=False)
        return add(obligation)

    monkeypatch.setattr(world.store.seed, "add", switching)

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "nothing"

    assert (world.pair().state, world.pair().stop_cause) == ("stopped", "switch") and world.entries() == set()


@pytest.mark.parametrize("closed", ["engine", "excluded", "switch"])
def test_a_gesture_that_may_not_go_on_finishes_nothing(world: World, closed: str) -> None:
    """The publication is online; the pair says why nothing was done."""
    theirs = world.torrent(source="SITE")
    world.publisher.answer = Published(site_id="7", info_hash=_bencode_info_hash(theirs))
    world.publisher.site_torrent = RuntimeError("download failed")
    world.publish()
    world.publisher.site_torrent = theirs
    if closed == "engine":
        _engine_off(world)
    elif closed == "switch":
        world.switch(cross_seed=False)
    else:
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)

    assert world.publish() == "unfinished"

    assert world.pair().upload_issue == "conditions_changed" and world.entries() == {world.built_hash()}


@pytest.mark.parametrize("wrong", ["other_files", "another_hash", "check_fails"])
def test_a_site_torrent_that_does_not_hold_is_not_kept(world: World, wrong: str) -> None:
    """Its files, its hash and the client's check must each hold."""
    theirs = world.torrent(source="SITE")
    if wrong == "other_files":
        theirs = build_torrent(_RELEASE, [("other.mkv", 1)], _PIECE, b"\0" * 20, _PASSKEY_URL, "SITE")
    elif wrong == "another_hash":
        world.publisher.answer = Published(site_id="7", info_hash="d" * 40)
    else:
        world.client.fails_check = {_bencode_info_hash(theirs)}
    world.publisher.site_torrent = theirs

    assert world.publish() == "unfinished"

    assert world.pair().reason == "inject_failed" and world.entries() == {world.built_hash()}


def test_a_follow_with_the_quota_spent_asks_nothing(world: World) -> None:
    """One unit per question."""
    world.publish()
    _listed(world, world.built_hash())
    world.config = world.config.model_copy(
        update={"cross_seed": world.config.cross_seed.model_copy(update={"max_searches_per_day": 1})}
    )

    world.service().follow(_SOURCE, _TARGET)

    assert world.row().state == "sent" and world.row().followed_at is None


def test_a_publication_nothing_ever_locked_is_not_settled(world: World, store: ConcreteAcquireStore) -> None:
    """A settlement takes only what it can prove abandoned."""
    store.publications.prepare(_SOURCE, _TARGET, title=_RELEASE, sheet_digest="d", asked_by="a", at=1.0)

    world.service().settle_publications()

    assert world.row().state == "prepared" and world.pair() is None


# ---------------------------------------------------------------------------
# What a correction keeps true on its less travelled paths
# ---------------------------------------------------------------------------


def _rewritten(world: World) -> str:
    """Make the tracker rewrite the torrent, and return its hash."""
    theirs = world.torrent(source="SITE")
    world.publisher.site_torrent = theirs
    world.publisher.answer = Published(site_id="7", info_hash=_bencode_info_hash(theirs))
    return _bencode_info_hash(theirs)


def _refusing_removal(info_hash: str) -> None:
    """A client that removes nothing."""
    raise RuntimeError("client away")


def test_a_release_with_no_name_is_never_searched(world: World) -> None:
    """The client's display name is not it."""
    asked: list[str] = []
    world.registry.search_candidates = lambda query, *args, **kwargs: asked.append(query)  # type: ignore[assignment,method-assign,return-value]
    world.client.seed_files(_SOURCE, [("one.mkv", 10), ("two.mkv", 10)])

    assert world.publish() == "refused"

    assert asked == [] and world.pair().upload_issue == "kind_unsupported"


def test_an_obligation_not_written_for_the_sites_torrent_is_finished_later(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The torrent added here stays claimed, so the next pass knows it is ours."""
    theirs = _rewritten(world)
    digest = world.digest()

    def refuse(obligation: Any) -> Any:
        raise RuntimeError("disk full")

    with monkeypatch.context() as patched:
        patched.setattr(world.store.seed, "add", refuse)
        assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "unfinished"
    assert world.pair().reason == "obligation_write_failed"

    world.service().settle_publications()

    assert world.entries() == {theirs}
    assert (world.pair().state, world.pair().entry_hash) == ("active", theirs)


def test_a_sites_torrent_that_does_not_hold_and_would_not_go_is_removed_later(world: World) -> None:
    """It is claimed until it is gone."""
    theirs = _rewritten(world)
    built = world.built_hash()
    world.client.fails_check = {theirs}
    world.client.on_delete = _refusing_removal

    assert world.publish() == "unfinished"
    assert world.pair().attempt_hash == theirs and world.pair().reason is None

    world.client.on_delete = None
    world.service().settle_publications()

    assert world.entries() == {built} and world.pair().reason == "inject_failed"


def test_an_exclusion_takes_back_both_entries_a_pass_left(world: World) -> None:
    """Ours is still beside the tracker's torrent: nothing of either stays."""
    _rewritten(world)
    world.client.on_delete = _refusing_removal
    assert world.publish() == "unfinished"

    world.client.on_delete = None
    world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)
    world.service().settle_publications()

    assert world.entries() == set() and world.pair().state == "stopped"


def test_another_attempt_on_the_pair_keeps_the_sites_torrent_out(world: World) -> None:
    """Its claim is not replaced."""
    theirs = _rewritten(world)
    site = world.publisher.site_torrent
    world.publisher.site_torrent = RuntimeError("download failed")
    assert world.publish() == "unfinished"
    assert world.store.cross_seed_pairs.begin_attempt(_SOURCE, _TARGET, "c" * 40, 1.0)
    world.publisher.site_torrent = site

    assert world.publish() == "unfinished"

    assert theirs not in world.client.injected_hashes and world.pair().attempt_hash == "c" * 40


def test_a_site_hash_added_by_another_at_the_claim_is_never_touched(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Looked up again once the claim has moved."""
    theirs = _rewritten(world)
    digest = world.digest()
    pairs = world.store.cross_seed_pairs
    claim = pairs.begin_attempt

    def claiming(source: str, tracker: str, info_hash: str, at: float) -> bool:
        if info_hash == theirs:
            world.client.seed_item(replace(world.origin, hash=theirs, state="pausedUP", tags=["somebody"]))
        return claim(source, tracker, info_hash, at)

    monkeypatch.setattr(pairs, "begin_attempt", claiming)

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "unfinished"

    assert _untouched(world, theirs) and world.pair().attempt_hash is None


def test_a_claimed_site_torrent_moved_to_another_category_is_not_taken(world: World) -> None:
    """It is another instance's now."""
    _scoped(world)
    theirs = _rewritten(world)
    world.client.on_delete = _refusing_removal
    assert world.publish() == "unfinished"

    world.client.on_delete = None
    world.client.change(theirs, category="prod")
    world.publisher.site_torrent = RuntimeError("download failed")
    world.service().settle_publications()

    assert world.pair().state != "active" and world.pair().reason == "inject_failed"


@pytest.mark.parametrize("closed", ["running", "excluded", "switch"])
def test_a_follow_claims_nothing_on_a_pair_that_is_not_to_be_finished(world: World, closed: str) -> None:
    """A running pair keeps its entry alone, and an exclusion or a switch off met late withdraws nothing."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    _listed(world, world.built_hash())
    if closed == "running":
        world.store.cross_seed_pairs.write_outcome(
            _SOURCE, _TARGET, state="active", at=1.0, via="search", entry_hash="b" * 40
        )
    elif closed == "switch":
        world.switch(cross_seed=False)
    else:
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)

    world.service().follow(_SOURCE, _TARGET)

    assert world.pair().attempt_hash is None
    if closed == "running":
        assert (world.pair().via, world.pair().entry_hash) == ("search", "b" * 40)
    assert world.built_hash() in world.entries() and world.client.deleted == []


def _switch_off(world: World) -> None:
    """Turn the target's cross-seed switch off."""
    providers = dict(world.config.tracker.providers)
    providers[_TARGET] = providers[_TARGET].model_copy(update={"cross_seed": False})
    tracker = world.config.tracker.model_copy(update={"providers": providers})
    world.config = world.config.model_copy(update={"tracker": tracker})


def _unanswered_then_stopped(world: World, what: str) -> None:
    """Publish with no answer, then exclude the pair or its title, or turn the tracker's switch off."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    if what == "switch":
        _switch_off(world)
    elif what == "title":
        world.store.cross_seed_pairs.exclude_title([f"hash:{_SOURCE}"])
    else:
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)


def _said_there(world: World, way: str) -> None:
    """Learn it is on the tracker: by the daily search, or by the person's answer."""
    if way == "follow":
        _listed(world, world.built_hash())
        world.service().follow(_SOURCE, _TARGET)
    else:
        world.service().settle_unanswered(_SOURCE, _TARGET, published=True)


def _owed(world: World) -> list[str]:
    """Return the entries a seed obligation is open for."""
    return [one.info_hash for one in world.store.seed.list_unreleased()]


@pytest.mark.parametrize("way", ["follow", "settle"])
@pytest.mark.parametrize("what", ["pair", "title", "switch"])
def test_a_stopped_publication_found_on_the_tracker_is_owed(world: World, what: str, way: str) -> None:
    """The entry keeps sharing under its obligation; nothing is claimed nor withdrawn."""
    _unanswered_then_stopped(world, what)

    _said_there(world, way)

    assert _owed(world) == [world.built_hash()]
    assert world.pair().attempt_hash is None and world.pair().state != "active"
    assert world.built_hash() in world.entries() and world.client.deleted == []


@pytest.mark.parametrize("way", ["follow", "settle"])
def test_killed_once_an_excluded_publication_is_known_there(
    world: World, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    """No claim names it, so no later pass would find it: the obligation is written before the answer."""
    _unanswered_then_stopped(world, "pair")
    write = world.store.publications.answered_sent

    def writing_then_dying(*args: Any, **kwargs: Any) -> Any:
        write(*args, **kwargs)
        raise Killed

    monkeypatch.setattr(world.store.publications, "answered_sent", writing_then_dying)

    with pytest.raises(Killed):
        _said_there(world, way)

    assert _owed(world) == [world.built_hash()]


@pytest.mark.parametrize("way", ["follow", "settle"])
def test_an_excluded_publication_whose_obligation_fails_waits_to_be_said_again(
    world: World, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    """The row stays unanswered rather than lose the obligation for good."""
    _unanswered_then_stopped(world, "pair")

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("disk full")

    with monkeypatch.context() as patched:
        patched.setattr(world.store.seed, "add", refuse)
        _said_there(world, way)

    assert (world.row().state, _owed(world)) == ("unanswered", [])
    assert world.built_hash() in world.entries()

    _said_there(world, way)

    assert _owed(world) == [world.built_hash()]


def test_an_excluded_publication_whose_settlement_was_interrupted_is_owed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The claim an unfinished settlement left is not one an exclusion takes back."""

    def die(*_args: Any) -> None:
        raise Killed

    world.publisher.answer = Unanswered("timeout")
    with monkeypatch.context() as patched:
        patched.setattr(PublicationService, "_unanswered", die)
        with pytest.raises(Killed):
            world.publish()
    world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)

    _said_there(world, "settle")

    assert _owed(world) == [world.built_hash()]
    assert world.pair().attempt_hash is None
    assert world.built_hash() in world.entries() and world.client.deleted == []


def test_an_excluded_publication_whose_entry_is_held_waits_to_be_said_again(world: World) -> None:
    """Another pass holds the entry: nothing is recorded nor owed over its head."""
    _unanswered_then_stopped(world, "pair")

    with AttemptLocks(world.store.db_path) as locks:
        assert locks.take(world.built_hash())
        result = world.service().settle_unanswered(_SOURCE, _TARGET, published=True)

    assert (result, world.row().state, _owed(world)) == ("unfinished", "unanswered", [])


# ---------------------------------------------------------------------------
# The claim on the tracker's torrent goes only once that entry is seen gone
# ---------------------------------------------------------------------------


def _counting_downloads(world: World) -> list[Published]:
    """Count what is asked of the tracker's own torrent."""
    asked: list[Published] = []
    download = world.publisher.fetch

    def counting(published: Published) -> bytes:
        asked.append(published)
        return download(published)

    world.publisher.fetch = counting  # type: ignore[method-assign]
    return asked


def _killed_during_the_site_check(world: World, monkeypatch: pytest.MonkeyPatch) -> str:
    """Publish a rewritten torrent and die while the client checks it."""
    theirs = _rewritten(world)
    inject = world.client.inject

    def dying(data: bytes, **kwargs: Any) -> str:
        added = inject(data, **kwargs)
        if added == theirs:
            world.client.change(added, progress=0.4, state="checkingUP")
            raise Killed
        return added

    digest = world.digest()
    with monkeypatch.context() as patched:
        patched.setattr(world.client, "inject", dying)
        with pytest.raises(Killed):
            world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication")
    return theirs


def test_a_site_torrent_already_added_is_checked_not_downloaded_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its files were compared before it was claimed: a tracker that is away changes nothing."""
    theirs = _killed_during_the_site_check(world, monkeypatch)
    world.publisher.site_torrent = RuntimeError("tracker away")
    asked = _counting_downloads(world)
    lookup = world.client.get_by_hashes

    def checking_once(hashes: set[str]) -> list[TorrentItem]:
        found = lookup(hashes)
        if theirs in hashes:
            world.client.change(theirs, progress=1.0, state="pausedUP")
        return found

    monkeypatch.setattr(world.client, "get_by_hashes", checking_once)

    world.service().settle_publications()

    assert asked == [] and world.entries() == {theirs}
    assert (world.pair().state, world.pair().entry_hash) == ("active", theirs)


def test_a_site_torrent_already_added_whose_check_fails_is_removed_then_taken_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removed first, then forgotten: a gesture downloads and adds it again."""
    theirs = _killed_during_the_site_check(world, monkeypatch)
    built = world.built_hash()
    world.client.change(theirs, progress=0.4, state="pausedDL")

    world.service().settle_publications()
    assert world.entries() == {built} and world.pair().attempt_hash is None

    world.publish()

    assert (world.pair().state, world.pair().entry_hash) == ("active", theirs)


@pytest.mark.parametrize("removable", [True, False])
def test_a_site_torrent_accepted_by_a_client_that_still_raises_is_not_left(
    world: World, monkeypatch: pytest.MonkeyPatch, removable: bool
) -> None:
    """The add's answer was lost: the entry goes, or stays claimed until it can."""
    theirs = _rewritten(world)
    inject = world.client.inject

    def losing(data: bytes, **kwargs: Any) -> str:
        added = inject(data, **kwargs)
        if added == theirs:
            raise ApiError(provider="qbittorrent", http_status=0, message="timeout")
        return added

    digest = world.digest()
    built = world.built_hash()
    if not removable:
        world.client.on_delete = _refusing_removal
    with monkeypatch.context() as patched:
        patched.setattr(world.client, "inject", losing)
        assert world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication") == "unfinished"

    if removable:
        assert world.entries() == {built} and world.pair().reason == "inject_failed"
        world.publish()
    else:
        assert world.pair().attempt_hash == theirs and world.pair().reason is None
        world.client.on_delete = None
        world.service().settle_publications()

    assert (world.pair().state, world.pair().entry_hash) == ("active", theirs)
    assert world.entries() == {theirs} and len(world.publisher.sent) == 1


@pytest.mark.parametrize("closed", ["engine", "excluded"])
def test_a_gesture_that_may_not_go_on_keeps_an_open_claim(world: World, closed: str) -> None:
    """What the claim still names is dealt with by the next pass."""
    theirs = _rewritten(world)
    world.client.on_delete = _refusing_removal
    assert world.publish() == "unfinished"
    if closed == "engine":
        _engine_off(world)
    else:
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)

    assert world.publish() == "unfinished"
    assert world.pair().attempt_hash == theirs

    world.client.on_delete = None
    world.service().settle_publications()

    if closed == "engine":
        assert world.entries() == {theirs} and world.pair().state == "active"
    else:
        assert world.entries() == set() and world.pair().state == "stopped"


def test_a_gesture_keeps_the_claim_of_an_entry_an_exclusion_could_not_remove(world: World) -> None:
    """The same of our own entry."""
    built = world.built_hash()
    world.client.on_delete = _refusing_removal
    _while_sending(world, lambda: world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET))
    assert world.publish() == "nothing"

    assert world.publish() == "unfinished"
    assert world.pair().attempt_hash == built

    world.client.on_delete = None
    world.service().settle_publications()

    assert world.entries() == set() and world.pair().state == "stopped"


def test_a_claimed_site_torrent_in_another_category_stays_claimed(world: World) -> None:
    """It is still in the client: nothing is asked or waited for, and brought back it is finished."""
    _scoped(world)
    theirs = _rewritten(world)
    world.client.on_delete = _refusing_removal
    assert world.publish() == "unfinished"
    world.client.on_delete = None
    world.client.change(theirs, category="prod")
    world.publisher.site_torrent = RuntimeError("download failed")
    asked = _counting_downloads(world)

    world.service().settle_publications()
    assert asked == [] and world.pair().reason == "inject_failed" and world.pair().attempt_hash == theirs

    world.client.change(theirs, category="tm-preprod")
    world.service().settle_publications()

    assert (world.pair().state, world.pair().entry_hash) == ("active", theirs)


def test_a_failure_on_a_running_pair_keeps_the_claim_of_a_present_site_torrent(
    world: World, store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running pair is left as it is, and so is the claim."""
    theirs = _rewritten(world)
    world.client.on_delete = _refusing_removal
    assert world.publish() == "unfinished"
    store._ensure_open().execute(
        "UPDATE cross_seed_pair SET state = 'active', entry_hash = ? WHERE source_hash = ?", ("b" * 40, _SOURCE)
    )
    monkeypatch.setattr(CrossSeedInjection, "owe", lambda *args: False)
    world.service().settle_publications()

    pair = world.pair()
    assert (pair.state, pair.entry_hash, pair.attempt_hash) == ("active", "b" * 40, theirs)


def _killed_at_the_failure_write(world: World, monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]) -> None:
    """Run *action*, dying as it writes a pair's failure."""
    pairs = world.store.cross_seed_pairs
    write = pairs.write_outcome

    def dying(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("reason") == "inject_failed":
            raise Killed
        return write(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(pairs, "write_outcome", dying)
        with pytest.raises(Killed):
            action()


def test_a_claim_that_cannot_move_is_not_lost_before_the_pair_is_written(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another pair claims the tracker's hash: ours stays claimed until the failure is written."""
    theirs = _rewritten(world)
    built = world.built_hash()
    digest = world.digest()
    _while_sending(world, lambda: world.store.cross_seed_pairs.begin_attempt("f" * 40, _TARGET, theirs, 1.0))

    _killed_at_the_failure_write(
        world, monkeypatch, lambda: world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication")
    )
    assert world.pair().attempt_hash == built

    world.service().settle_publications()

    assert (world.pair().reason, world.pair().attempt_hash) == ("inject_failed", None)


def test_a_claim_taken_back_from_another_s_hash_goes_with_the_pairs_write(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One commit: never a ``sent`` publication with neither claim nor failure."""
    theirs = _rewritten(world)
    digest = world.digest()
    pairs = world.store.cross_seed_pairs
    claim = pairs.begin_attempt

    def claiming(source: str, tracker: str, info_hash: str, at: float) -> bool:
        if info_hash == theirs:
            world.client.seed_item(replace(world.origin, hash=theirs, state="pausedUP", tags=["somebody"]))
        return claim(source, tracker, info_hash, at)

    monkeypatch.setattr(pairs, "begin_attempt", claiming)

    _killed_at_the_failure_write(
        world, monkeypatch, lambda: world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication")
    )

    assert world.pair().attempt_hash == theirs


def test_a_follow_that_finds_our_hash_asks_for_no_torrent(world: World) -> None:
    """The tracker's list has just confirmed ours."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    _listed(world, world.built_hash())
    world.publisher.site_torrent = RuntimeError("no id to download")
    asked = _counting_downloads(world)

    world.service().follow(_SOURCE, _TARGET)

    assert asked == [] and (world.row().state, world.pair().state) == ("listed", "active")


def test_a_gesture_that_dies_while_it_finishes_is_finished_by_the_next_pass(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Our entry is claimed for as long as the gesture works on it."""
    world.publisher.answer = Published(site_id="7", info_hash=None)
    world.publisher.site_torrent = RuntimeError("download failed")
    assert world.publish() == "unfinished"
    world.publisher.site_torrent = NotImplementedError("no rewrite")

    def die(obligation: Any) -> Any:
        raise Killed

    digest = world.digest()
    with monkeypatch.context() as patched:
        patched.setattr(world.store.seed, "add", die)
        with pytest.raises(Killed):
            world.service().publish(_SOURCE, _TARGET, digest, "account-1", act="publication")

    world.service().settle_publications()

    assert world.pair().state == "active" and len(world.publisher.sent) == 1


def _left_in_another_category(world: World) -> str:
    """Leave the tracker's torrent claimed by a pass that did not end, then moved to another instance's category.

    Returns:
        The hash of the tracker's torrent.
    """
    _scoped(world)
    theirs = _rewritten(world)
    world.client.on_delete = _refusing_removal
    assert world.publish() == "unfinished"
    world.client.on_delete = None
    world.client.change(theirs, category="prod")
    return theirs


@pytest.mark.parametrize("settled_between", [True, False])
def test_an_exclusion_leaves_a_claimed_entry_of_another_category(world: World, settled_between: bool) -> None:
    """The torrent is another instance's now: an exclusion made here never removes it."""
    theirs = _left_in_another_category(world)
    if settled_between:
        world.service().settle_publications()
    world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)

    world.service().settle_publications()

    assert world.client.item(theirs) is not None and world.pair().attempt_hash == theirs
    assert world.client.item(world.built_hash()) is None  # ours is still this instance's to take back


def test_a_failure_and_the_claim_it_takes_again_are_one_write(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A death between the two never leaves the tracker's torrent unclaimed."""
    theirs = _left_in_another_category(world)

    def die(*args: Any) -> Any:
        raise Killed

    with monkeypatch.context() as patched:
        patched.setattr(world.store.cross_seed_pairs, "begin_attempt", die)
        with pytest.raises(Killed):
            world.service().settle_publications()

    assert world.pair().attempt_hash == theirs
