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
from personalscraper.acquire._piece_hash import hash_pieces
from personalscraper.acquire.cross_seed import CrossSeedService
from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected
from personalscraper.acquire.publication import PublicationService
from personalscraper.acquire.publication_sheet import SheetMedium, build_sheet
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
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
from personalscraper.conf.models.api_config import TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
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
        return info_hash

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
        return self.service().publish(_SOURCE, _TARGET, self.digest(), "account-1")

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
    assert world.service().publish(_SOURCE, _TARGET, "another digest", "account-1") == "refused"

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

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1") == "refused"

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

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1") == "refused"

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

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1") == "refused"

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


# ---------------------------------------------------------------------------
# The files of an open publication are kept
# ---------------------------------------------------------------------------


def test_the_files_of_an_unanswered_publication_are_owed(world: World) -> None:
    """Ingest copies them even with the origin paused."""
    world.publisher.answer = Unanswered("timeout")
    world.publish()
    world.client.set_state(_SOURCE, "pausedUP")
    authority = DeleteAuthority(world.store, event_bus=world.bus)

    assert authority.has_active_obligation(_SOURCE) is True


def test_a_sent_publication_owes_nothing_by_itself(world: World, store: ConcreteAcquireStore) -> None:
    """Only the open states keep the files."""
    store.publications.prepare(_SOURCE, _TARGET, title=_RELEASE, sheet_digest="d", asked_by="a", at=1.0)
    store.publications.answered_refused(_SOURCE, _TARGET, 2.0)

    assert DeleteAuthority(store, event_bus=world.bus).has_active_obligation(_SOURCE) is False


# ---------------------------------------------------------------------------
# The gates and waits not covered above
# ---------------------------------------------------------------------------


def test_an_announce_that_never_comes_does_not_stop_it(world: World) -> None:
    """A minute at most: the tracker judges."""
    digest = world.digest()
    world.client.announced = lambda info_hash: False  # type: ignore[method-assign]
    started = world.wall.now

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1") == "published"

    assert 60 <= world.wall.now - started < 70


def test_a_tracker_without_a_publisher_is_said(world: World) -> None:
    """And nothing else happens."""
    digest = world.digest()
    service = world.service()
    service._publishers = {}

    assert service.publish(_SOURCE, _TARGET, digest, "account-1") == "refused"

    assert world.pair().upload_issue == "tracker_unsupported" and world.client.injected == []


def test_an_origin_of_that_very_tracker_is_already_there(world: World) -> None:
    """It came from there."""
    digest = world.digest()
    world.client._completed = [replace(world.origin, tags=[_TARGET])]

    assert world.service().publish(_SOURCE, _TARGET, digest, "account-1") == "refused"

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
