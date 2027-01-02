"""K7 P10 — the upload's gestures: the sheet, the ask, the person's word, the draft deleted (DESIGN § 2.11).

The world of :mod:`tests.acquire.test_publication` (a fake client, tracker and publisher over a real
``acquire.db`` and real files of a few hundred KiB) and the real run queue over a tmp ``app.db``. Each
call of the service opens its own store on the file, as the composition does; the world's reads what
it left. No request leaves for any tracker.
"""

from __future__ import annotations

import builtins
import io
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire._cross_seed_injection import AttemptLocks
from personalscraper.acquire._piece_hash import hash_pieces
from personalscraper.acquire.events import CrossSeedDraftChanged
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.api.tracker._publish import Unanswered
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppBadRequest, AppForbidden, AppRefusal, AppUnavailable, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import CrossSeedAct, CrossSeedJob, Lane, RunTrigger
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.app.trackers.publication import UploadService
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.indexer.library_view import IndexUnavailable
from tests.acquire.test_publication import (
    _RELEASE,
    _SOURCE,
    _TARGET,
    Medium,
    Publisher,
    Streams,
    World,
    _switch_off,
)
from tests.acquire.test_publication_draft import Keeper
from tests.unit.app.trackers.read_fixtures import NoTunnels


def _actor(*rights: Right) -> Actor:
    """Build an account holding *rights* and nothing else.

    Args:
        rights: The rights of its role.

    Returns:
        The actor.
    """
    return Actor(
        account_id=AccountId("account-1"),
        name="account",
        role_id=RoleId("role-1"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(rights),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )


_UPLOADER = _actor(Right.TRACKERS_UPLOAD)


class _Publisher(Publisher):
    """The world's publisher, which also names its categories."""

    def category_words(self, category: str) -> str:
        """Return the category in the tracker's words."""
        return f"{category} words"


class _Keeper(Keeper):
    """The drafts' keeper, which also names its categories."""

    def category_words(self, category: str) -> str:
        """Return the category in the tracker's words."""
        return f"{category} words"


class Gestures:
    """The service over one world, and the queue it asks."""

    def __init__(self, world: World, tmp_path: Path) -> None:
        """Wire the service as the composition does.

        Args:
            world: The origin and everything a publication reaches.
            tmp_path: Where ``app.db`` sits.
        """
        self.world = world
        self.app = AppStore(tmp_path / "app.db")
        self.runs = RunService(store=self.app, data_dir=tmp_path)
        self.client: Any = world.client
        self.medium: Any = Medium()
        self.borrowed = 0
        self.service = UploadService(
            session=self._session,
            open_store=lambda: build_acquire_store(AcquireConfig(db_path=world.store.db_path)),
            event_bus=world.bus,
            title_ids=AcquireTitleIds,
            pairs=PairsRead(NoTunnels(), self.asked),
            switches=lambda: world.config,
            runs=self.runs,
            asked=self.asked,
            medium=lambda store: self.medium,
            streams=Streams,
            publishers=lambda bus: {_TARGET: world.publisher},
        )

    def _session(self) -> Any:
        """Lend the client, counting the borrowings."""
        self.borrowed += 1
        return nullcontext(self.client)

    def asked(self) -> list[CrossSeedJob]:
        """Return what the cross-seed lane holds."""
        runs = self.app.runs
        return [request.cross_seed_job for request in (*runs.running(Lane.CROSS_SEED), *runs.queued(Lane.CROSS_SEED))]

    def upload(self, *, act: str | None = "publication", sheet: str | None = None, actor: Actor = _UPLOADER) -> Any:
        """Ask for the act on the target, with the digest of the sheet as it is."""
        return self.service.upload(actor, _SOURCE, _TARGET, sheet=sheet or self.world.digest(), act=act)

    def refusal(self, call: Callable[[], Any]) -> tuple[int, RefusalCode | None]:
        """Return the status and code a call is refused with."""
        with pytest.raises(AppRefusal) as refused:
            call()
        return refused.value.status, refused.value.code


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
    made = World(tmp_path, store)
    made.publisher = _Publisher(made)
    made.bus.subscribe(CrossSeedDraftChanged, made.events.append)
    return made


@pytest.fixture
def gestures(world: World, tmp_path: Path) -> Gestures:
    """Yield the service over the world."""
    return Gestures(world, tmp_path)


def _unanswered(world: World) -> None:
    """Publish and get no answer: the entry shares, the publication may be online."""
    world.publisher.answer = Unanswered("no answer")
    assert world.publish() == "unanswered"
    world.publisher.answer = Unanswered("never asked again")


def _drafted(world: World) -> Keeper:
    """Make the target keep drafts and save one."""
    keeper = _Keeper(world)
    world.publisher = keeper
    assert world.service().publish(_SOURCE, _TARGET, world.digest(), "account-1", act="draft") == "drafted"
    return keeper


def _missing(world: World) -> Keeper:
    """Save a draft, then let it leave the tracker's list."""
    keeper = _drafted(world)
    keeper.kept.clear()
    world.service().follow_drafts(_TARGET)
    assert world.row().state == "draft_missing"
    return keeper


# ---------------------------------------------------------------------------
# The right
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "gesture",
    [
        lambda service, actor: service.sheet(actor, _SOURCE, _TARGET),
        lambda service, actor: service.upload(actor, _SOURCE, _TARGET, sheet="d", act="publication"),
        lambda service, actor: service.settle(actor, _SOURCE, _TARGET, published=True),
        lambda service, actor: service.discard(actor, _SOURCE, _TARGET),
    ],
    ids=["sheet", "upload", "settle", "discard"],
)
def test_the_control_right_alone_is_refused_before_anything_is_read(
    gestures: Gestures, gesture: Callable[[UploadService, Actor], Any]
) -> None:
    """``trackers.control`` is not ``trackers.upload``: 403, the client never borrowed, nothing queued."""
    with pytest.raises(AppForbidden) as refused:
        gesture(gestures.service, _actor(Right.TRACKERS_CONTROL, Right.TRACKERS_VIEW))

    assert refused.value.code is RefusalCode.RIGHT_MISSING
    assert gestures.borrowed == 0
    assert gestures.asked() == []


def test_the_queue_takes_a_publication_from_the_upload_right_alone(gestures: Gestures) -> None:
    """The two rights are independent: ``trackers.control`` is not needed to queue a publication."""
    queued = gestures.upload()

    assert queued.tracker == _TARGET
    (job,) = gestures.asked()
    assert (job.info_hash, job.tracker, job.act, job.by_hand) == (_SOURCE, _TARGET, CrossSeedAct.UPLOAD, True)
    assert (job.sheet_digest, job.asked_by) == (gestures.world.digest(), "account-1")


def test_the_publication_queue_takes_no_search(gestures: Gestures) -> None:
    """The upload right opens the publications of the lane, not its searches."""
    with pytest.raises(ValueError, match="search"):
        gestures.runs.ask_publication(_UPLOADER, CrossSeedJob(_SOURCE, _TARGET, True), trigger=RunTrigger.WEB)

    assert gestures.asked() == []


def test_a_draft_is_queued_as_a_draft(gestures: Gestures) -> None:
    """The act asked is the act of the job."""
    gestures.world.publisher = _Keeper(gestures.world)

    gestures.upload(act="draft")

    (job,) = gestures.asked()
    assert job.act is CrossSeedAct.DRAFT


# ---------------------------------------------------------------------------
# The sheet
# ---------------------------------------------------------------------------


def test_the_sheet_says_what_would_be_sent_under_the_workers_digest(gestures: Gestures) -> None:
    """Every field of the contract's ``PublicationSheet``; the digest is the one the worker builds again."""
    sheet = gestures.service.sheet(_UPLOADER, _SOURCE.upper(), _TARGET)

    assert (sheet.tracker, sheet.title, sheet.digest) == (_TARGET, _RELEASE, gestures.world.digest())
    assert (sheet.category, sheet.language, sheet.quality) == ("movies words", "MULTI", "WEB-DL 1080p")
    assert sheet.nfo == "release notes\n"
    assert sheet.mediainfo == "General\n"
    assert sheet.description
    assert [(file.name, file.size) for file in sheet.files] == gestures.world.files
    assert sheet.total_size == sum(size for _name, size in gestures.world.files)
    assert (sheet.issues, sheet.drafts, sheet.draft_issues) == ((), False, ())


def test_a_video_the_reader_cannot_report_leaves_no_report(gestures: Gestures, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty MediaInfo report is said absent (``None``), never an empty text drawn as one."""
    monkeypatch.setattr(Streams, "text_report", lambda _self, _path: "")

    assert gestures.service.sheet(_UPLOADER, _SOURCE, _TARGET).mediainfo is None


def test_a_tracker_that_keeps_drafts_is_said_so(gestures: Gestures) -> None:
    """``drafts``, and what stops a draft: the three fields filled in on the site stop none."""
    keeper = _Keeper(gestures.world)
    keeper.checks = ("language_unknown", "upload_key_missing")
    gestures.world.publisher = keeper

    sheet = gestures.service.sheet(_UPLOADER, _SOURCE, _TARGET)

    assert sheet.drafts is True
    assert sheet.issues == ("language_unknown", "upload_key_missing")
    assert sheet.draft_issues == ("upload_key_missing",)
    # A field in doubt is said unknown, never defaulted.
    assert (sheet.category, sheet.language, sheet.quality) == ("movies words", None, "WEB-DL 1080p")


def test_the_sheet_is_answered_whatever_the_switches_say(gestures: Gestures) -> None:
    """So that what stops a publication is read before any gesture."""
    gestures.world.switch(cross_seed=False, accepts_uploads=False)

    assert gestures.service.sheet(_UPLOADER, _SOURCE, _TARGET).title == _RELEASE


def _opens_of(name: str, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every open of a file of that name, by whatever way Python reads it.

    Args:
        name: The file's name; a descriptor-relative open passes it alone.
        monkeypatch: Restores the three ways after the test.

    Returns:
        The paths opened, filled as they are.
    """
    opened: list[str] = []

    def watching(real: Callable[..., Any]) -> Callable[..., Any]:
        def watched(path: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(path, str | bytes | os.PathLike) and os.path.basename(os.fsdecode(path)) == name:
                opened.append(os.fsdecode(path))
            return real(path, *args, **kwargs)

        return watched

    for owner, attribute in ((os, "open"), (io, "open"), (builtins, "open")):
        monkeypatch.setattr(owner, attribute, watching(getattr(owner, attribute)))
    return opened


def test_ten_readings_send_nothing_read_no_list_and_no_file_whole(
    gestures: Gestures, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The headers' reader apart, the video is never opened: nothing hashed, nothing sent, no draft listed."""
    keeper = _Keeper(gestures.world)
    gestures.world.publisher = keeper
    opened = _opens_of(f"{_RELEASE}.mkv", monkeypatch)

    for _ in range(10):
        gestures.service.sheet(_UPLOADER, _SOURCE, _TARGET)

    assert opened == []
    assert (keeper.sent, keeper.saved, keeper.deleted, keeper.listed) == ([], [], [], 0)
    assert gestures.world.client.injected == []
    assert gestures.asked() == []
    # The guard sees a reading of the whole files, so its silence above says something.
    hash_pieces(gestures.world.save_path, gestures.world.files, 16 * 1024)
    assert opened != []


def test_the_sheet_of_a_torrent_the_client_does_not_hold_is_not_found(gestures: Gestures) -> None:
    """404 ``download.not_found``."""
    assert gestures.refusal(lambda: gestures.service.sheet(_UPLOADER, "f" * 40, _TARGET)) == (
        404,
        RefusalCode.DOWNLOAD_NOT_FOUND,
    )


def test_a_silent_client_is_said(gestures: Gestures) -> None:
    """503 ``download.client_unavailable``."""

    def silent(hashes: set[str]) -> list[object]:
        raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")

    gestures.world.client.get_by_hashes = silent  # type: ignore[method-assign]

    assert gestures.refusal(lambda: gestures.service.sheet(_UPLOADER, _SOURCE, _TARGET)) == (
        503,
        RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE,
    )


def test_an_unreadable_library_is_said(gestures: Gestures) -> None:
    """503 ``library.unavailable``, and nothing queued."""

    class Unreadable:
        def medium_of(self, info_hash: str) -> None:
            raise IndexUnavailable("unreadable")

    digest = gestures.world.digest()
    gestures.medium = Unreadable()

    with pytest.raises(AppUnavailable) as refused:
        gestures.upload(sheet=digest)

    assert refused.value.code is RefusalCode.LIBRARY_UNAVAILABLE
    assert gestures.asked() == []


def test_a_tracker_nothing_names_is_refused(gestures: Gestures) -> None:
    """400 ``request.invalid``."""
    with pytest.raises(AppBadRequest) as refused:
        gestures.service.sheet(_UPLOADER, _SOURCE, "nowhere")

    assert refused.value.code is RefusalCode.REQUEST_INVALID


# ---------------------------------------------------------------------------
# uploadCrossSeed: each refusal, and nothing queued
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("act", [None, "", "publish"])
def test_a_request_that_does_not_say_its_act_is_never_published(gestures: Gestures, act: str | None) -> None:
    """400 ``request.invalid``: there is no default act."""
    assert gestures.refusal(lambda: gestures.upload(act=act)) == (400, RefusalCode.REQUEST_INVALID)
    assert gestures.asked() == []


@pytest.mark.parametrize("second", ["publication", "draft"])
def test_a_second_ask_of_the_pair_is_a_duplicate(gestures: Gestures, second: str) -> None:
    """409 ``cross_seed.duplicate``, whichever act waits: the queue merges neither, the service refuses."""
    gestures.world.publisher = _Keeper(gestures.world)
    gestures.upload()

    assert gestures.refusal(lambda: gestures.upload(act=second)) == (409, RefusalCode.CROSS_SEED_DUPLICATE)
    assert len(gestures.asked()) == 1


@pytest.mark.parametrize("searched", [_TARGET, None], ids=["the pair", "every tracker"])
@pytest.mark.parametrize("act", ["publication", "draft"])
def test_a_pair_a_hand_search_holds_is_not_uploadable(gestures: Gestures, searched: str | None, act: str) -> None:
    """409 ``cross_seed.not_uploadable``: the pair is already searching, as the interface offers nothing there."""
    gestures.world.publisher = _Keeper(gestures.world)
    gestures.runs.ask_cross_seed(
        _actor(Right.TRACKERS_CONTROL), CrossSeedJob(_SOURCE, searched, True), trigger=RunTrigger.WEB
    )

    assert gestures.refusal(lambda: gestures.upload(act=act)) == (409, RefusalCode.CROSS_SEED_NOT_UPLOADABLE)
    assert [job.act for job in gestures.asked()] == [CrossSeedAct.SEARCH]


def test_a_search_nobody_asked_by_hand_refuses_no_upload(gestures: Gestures) -> None:
    """The engine's own passes leave the pair open: the two are two requests of the lane."""
    gestures.runs.ask_cross_seed(
        _actor(Right.TRACKERS_CONTROL), CrossSeedJob(_SOURCE, _TARGET, False), trigger=RunTrigger.COMPLETION
    )

    gestures.upload()

    assert [job.act for job in gestures.asked()] == [CrossSeedAct.SEARCH, CrossSeedAct.UPLOAD]


def test_the_engine_off_queues_nothing(gestures: Gestures) -> None:
    """409 ``cross_seed.engine_off``."""
    gestures.world.config = gestures.world.config.model_copy(update={"cross_seed": CrossSeedConfig(enabled=False)})

    assert gestures.refusal(gestures.upload) == (409, RefusalCode.CROSS_SEED_ENGINE_OFF)
    assert gestures.asked() == []


def _active(world: World) -> None:
    world.store.cross_seed_pairs.write_outcome(
        _SOURCE, _TARGET, state="active", at=1.0, via="search", entry_hash="b" * 40
    )


def _stopped(world: World) -> None:
    _active(world)
    world.store.cross_seed_pairs.stop(_SOURCE, _TARGET, "removed", 2.0)


def _pair_excluded(world: World) -> None:
    world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)


def _paused(world: World) -> None:
    world.client.set_state(_SOURCE, "pausedUP")


def _incomplete(world: World) -> None:
    world.client.change(_SOURCE, progress=0.5)


def _tracker_off(world: World) -> None:
    world.switch(enabled=False)


def _cross_seed_off(world: World) -> None:
    world.switch(cross_seed=False)


def _uploads_off(world: World) -> None:
    world.switch(accepts_uploads=False)


def _tracker_down(world: World) -> None:
    world.store.tracker_health.disable(_TARGET, "unreachable", "down", 1)


@pytest.mark.parametrize(
    "closed",
    [
        _active,
        _stopped,
        _pair_excluded,
        _paused,
        _incomplete,
        _tracker_off,
        _cross_seed_off,
        _uploads_off,
        _tracker_down,
    ],
)
def test_any_other_condition_is_not_uploadable(gestures: Gestures, closed: Callable[[World], None]) -> None:
    """409 ``cross_seed.not_uploadable``: the pair, an exclusion, the origin, the tracker, a switch."""
    digest = gestures.world.digest()
    closed(gestures.world)

    assert gestures.refusal(lambda: gestures.upload(sheet=digest)) == (409, RefusalCode.CROSS_SEED_NOT_UPLOADABLE)
    assert gestures.asked() == []


def test_the_origins_own_tracker_is_not_uploadable(gestures: Gestures) -> None:
    """It holds the release already."""
    assert gestures.refusal(
        lambda: gestures.service.upload(_UPLOADER, _SOURCE, "draupnirr", sheet="d", act="publication")
    ) == (409, RefusalCode.CROSS_SEED_NOT_UPLOADABLE)


def test_a_draft_of_a_tracker_without_drafts_is_not_uploadable(gestures: Gestures) -> None:
    """409 ``cross_seed.not_uploadable``; the publication of the same pair is queued."""
    assert gestures.refusal(lambda: gestures.upload(act="draft")) == (409, RefusalCode.CROSS_SEED_NOT_UPLOADABLE)
    assert gestures.asked() == []

    gestures.upload()


@pytest.mark.parametrize("state", ["sent", "listed"])
def test_a_publication_the_tracker_took_is_not_asked_again(gestures: Gestures, state: str) -> None:
    """409 ``cross_seed.already_published``."""
    assert gestures.world.publish() == "published"
    if state == "listed":
        gestures.world.store.publications.listed(_SOURCE, _TARGET)

    assert gestures.refusal(gestures.upload) == (409, RefusalCode.CROSS_SEED_ALREADY_PUBLISHED)
    assert gestures.asked() == []


def test_a_publication_left_to_finish_is_asked_again(gestures: Gestures) -> None:
    """Taken, but its pair in error: the engine goes on from where it stopped, and sends nothing."""
    assert gestures.world.publish() == "published"
    gestures.world.store.cross_seed_pairs.write_outcome(
        _SOURCE, _TARGET, state="error", at=2.0, reason="inject_failed", via="upload"
    )

    gestures.upload()

    assert len(gestures.asked()) == 1


@pytest.mark.parametrize("act", ["publication", "draft"])
def test_an_unanswered_publication_is_settled_first(gestures: Gestures, act: str) -> None:
    """409 ``cross_seed.unanswered``."""
    _unanswered(gestures.world)

    assert gestures.refusal(lambda: gestures.upload(act=act)) == (409, RefusalCode.CROSS_SEED_UNANSWERED)
    assert gestures.asked() == []


@pytest.mark.parametrize("act", ["publication", "draft"])
@pytest.mark.parametrize("left", [_drafted, _missing])
def test_a_pair_holding_a_draft_takes_no_ask(gestures: Gestures, left: Callable[[World], Keeper], act: str) -> None:
    """409 ``cross_seed.draft_exists``, found or not, whichever act is asked."""
    left(gestures.world)

    assert gestures.refusal(lambda: gestures.upload(act=act)) == (409, RefusalCode.CROSS_SEED_DRAFT_EXISTS)
    assert gestures.asked() == []


def test_a_sheet_that_changed_is_not_sent(gestures: Gestures) -> None:
    """409 ``cross_seed.sheet_changed``."""
    assert gestures.refusal(lambda: gestures.upload(sheet="0" * 64)) == (409, RefusalCode.CROSS_SEED_SHEET_CHANGED)
    assert gestures.asked() == []


def test_an_upload_of_an_unknown_origin_or_a_silent_client_queues_nothing(gestures: Gestures) -> None:
    """404 ``download.not_found``, then 503 ``download.client_unavailable`` with no client configured."""
    assert gestures.refusal(
        lambda: gestures.service.upload(_UPLOADER, "f" * 40, _TARGET, sheet="d", act="publication")
    ) == (404, RefusalCode.DOWNLOAD_NOT_FOUND)
    gestures.client = None

    assert gestures.refusal(lambda: gestures.upload(sheet="d")) == (503, RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE)
    assert gestures.asked() == []


# ---------------------------------------------------------------------------
# settleCrossSeedUpload
# ---------------------------------------------------------------------------


def test_it_is_there_makes_the_pair_run_with_its_obligation(gestures: Gestures) -> None:
    """« Elle y est »: sent, active ``via: upload``, owed, still sharing; nothing sent again."""
    world = gestures.world
    _unanswered(world)
    built = world.built_hash()

    settled = gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=True)

    assert (settled.tracker, settled.published) == (_TARGET, True)
    pair = world.pair()
    assert (pair.state, pair.via, pair.entry_hash, pair.attempt_hash) == ("active", "upload", built, None)
    assert world.row().state == "sent"
    assert world.store.seed.find_active_by_hash(built) is not None
    assert world.client.item(built).state == "uploading"
    assert len(world.publisher.sent) == 1


def test_it_is_not_there_removes_the_entry_and_offers_the_act_again(gestures: Gestures) -> None:
    """« Elle n'y est pas »: the entry gone without its files, ``refused``, and an upload is accepted."""
    world = gestures.world
    _unanswered(world)
    built = world.built_hash()

    settled = gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=False)

    assert (settled.tracker, settled.published) == (_TARGET, False)
    assert world.row().state == "refused"
    assert world.entries() == set()
    assert (built, False) in world.client.deleted and (built, True) not in world.client.deleted
    assert world.files_are_there()
    pair = world.pair()
    assert (pair.state, pair.reason, pair.attempt_hash) == ("error", "publish_failed", None)
    gestures.upload()
    assert len(gestures.asked()) == 1


def test_an_entry_the_client_would_not_remove_is_removed_by_the_next_pass(gestures: Gestures) -> None:
    """The claim stays on the pair, so the lane's next passage finishes the removal."""
    world = gestures.world
    _unanswered(world)
    built = world.built_hash()

    def refuses(info_hash: str) -> None:
        raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")

    world.client.on_delete = refuses
    gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=False)

    assert (world.row().state, world.pair().attempt_hash) == ("refused", built)
    world.client.on_delete = None
    world.service().settle_publications()
    assert world.entries() == set()
    assert world.pair().attempt_hash is None


def test_not_there_is_refused_of_a_pair_a_search_has_since_made_run(gestures: Gestures) -> None:
    """The search found the very torrent: the entry that runs is not removed."""
    world = gestures.world
    _unanswered(world)
    built = world.built_hash()
    world.store.cross_seed_pairs.write_outcome(_SOURCE, _TARGET, state="active", at=2.0, via="search", entry_hash=built)

    assert gestures.refusal(lambda: gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=False)) == (
        409,
        RefusalCode.CROSS_SEED_NOT_UPLOADABLE,
    )
    assert world.entries() == {built}
    assert world.row().state == "unanswered"


@pytest.mark.parametrize("published", [True, False])
@pytest.mark.parametrize("left", ["nothing", "refused", "sent"])
def test_settling_anything_but_what_waits_for_the_word_is_refused(
    gestures: Gestures, left: str, published: bool
) -> None:
    """409 ``cross_seed.not_uploadable``, and nothing moves."""
    world = gestures.world
    if left == "sent":
        assert world.publish() == "published"
    elif left == "refused":
        _unanswered(world)
        gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=False)
    entries = world.entries()

    assert gestures.refusal(lambda: gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=published)) == (
        409,
        RefusalCode.CROSS_SEED_NOT_UPLOADABLE,
    )
    assert world.entries() == entries


def test_a_listed_draft_is_only_said_published(gestures: Gestures) -> None:
    """From ``draft``, « supprimé » is refused: deleting it is ``discard``'s. « Publié » finishes it."""
    _drafted(gestures.world)

    assert gestures.refusal(lambda: gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=False)) == (
        409,
        RefusalCode.CROSS_SEED_NOT_UPLOADABLE,
    )

    gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=True)

    assert (gestures.world.row().state, gestures.world.pair().state) == ("sent", "active")


@pytest.mark.parametrize(("published", "state"), [(True, "sent"), (False, "refused")])
def test_a_missing_draft_takes_either_word(gestures: Gestures, published: bool, state: str) -> None:
    """From ``draft_missing``, both."""
    _missing(gestures.world)

    gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=published)

    assert gestures.world.row().state == state


def test_settling_a_pair_being_worked_on_is_refused(gestures: Gestures) -> None:
    """The lane holds the pair: nothing is written."""
    _unanswered(gestures.world)

    with AttemptLocks(gestures.world.store.db_path) as locks:
        assert locks.take(f"publication.{_SOURCE}.{_TARGET}")
        assert gestures.refusal(lambda: gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=True)) == (
            409,
            RefusalCode.CROSS_SEED_NOT_UPLOADABLE,
        )

    assert gestures.world.row().state == "unanswered"


def test_a_word_that_cannot_be_recorded_is_a_server_failure(
    gestures: Gestures, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The publication still waits for the word: ``not_uploadable``, which says nothing does, is not answered."""
    world = gestures.world
    _unanswered(world)
    world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)

    def refuse(*_args: Any) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(type(world.store.seed), "add", refuse)

    assert gestures.refusal(lambda: gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=True)) == (
        500,
        RefusalCode.INTERNAL,
    )
    assert world.row().state == "unanswered"


# ---------------------------------------------------------------------------
# discardCrossSeedDraft
# ---------------------------------------------------------------------------


def test_a_draft_is_deleted_with_the_engine_off(gestures: Gestures) -> None:
    """It only undoes: one DELETE, the entry gone without its files, both acts offered again."""
    keeper = _drafted(gestures.world)
    gestures.world.config = gestures.world.config.model_copy(update={"cross_seed": CrossSeedConfig(enabled=False)})
    gestures.world.switch(cross_seed=False, accepts_uploads=False)

    discarded = gestures.service.discard(_UPLOADER, _SOURCE, _TARGET)

    assert discarded.tracker == _TARGET
    assert keeper.deleted == ["d1"]
    assert gestures.world.row().state == "refused"
    assert gestures.world.entries() == set()
    assert gestures.world.files_are_there()


def test_the_client_is_given_back_while_the_tracker_is_asked(
    gestures: Gestures, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kept for the tracker's two answers, every page waited for it and was told the client was silent."""
    keeper = _drafted(gestures.world)
    lent = [0]
    seen: list[int] = []

    @contextmanager
    def session() -> Iterator[Any]:
        """Lend the client, saying how many hold it."""
        lent[0] += 1
        try:
            yield gestures.client
        finally:
            lent[0] -= 1

    listed, deleted = keeper.drafts, keeper.delete_draft
    monkeypatch.setattr(gestures.service, "_session", session)
    monkeypatch.setattr(keeper, "drafts", lambda: (seen.append(lent[0]), listed())[1])
    monkeypatch.setattr(keeper, "delete_draft", lambda draft_id: (seen.append(lent[0]), deleted(draft_id))[1])

    gestures.service.discard(_UPLOADER, _SOURCE, _TARGET)

    assert seen == [0, 0]
    assert keeper.deleted == ["d1"]
    assert gestures.world.entries() == set()


def _unlisted(world: World, keeper: Keeper) -> None:
    keeper.kept.clear()


def _list_unread(world: World, keeper: Keeper) -> None:
    keeper.list_error = Unanswered("unread")


def _delete_refused(world: World, keeper: Keeper) -> None:
    keeper.delete_error = Unanswered("no answer")


def _client_silent(world: World, keeper: Keeper) -> None:
    held = world.client.get_by_hashes
    built = world.built_hash()

    def silent(hashes: set[str]) -> list[object]:
        if built in hashes:
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")
        return held(hashes)

    world.client.get_by_hashes = silent  # type: ignore[method-assign]


@pytest.mark.parametrize(
    ("broken", "status", "code"),
    [
        (_unlisted, 409, RefusalCode.CROSS_SEED_DRAFT_MISSING),
        (_list_unread, 503, RefusalCode.CROSS_SEED_TRACKER_UNAVAILABLE),
        (_delete_refused, 503, RefusalCode.CROSS_SEED_TRACKER_UNAVAILABLE),
        (_client_silent, 503, RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE),
    ],
)
def test_each_refusal_of_a_deletion_keeps_the_entry(
    gestures: Gestures, broken: Callable[[World, Keeper], None], status: int, code: RefusalCode
) -> None:
    """The entry is still there after each one."""
    keeper = _drafted(gestures.world)
    built = gestures.world.built_hash()
    broken(gestures.world, keeper)

    assert gestures.refusal(lambda: gestures.service.discard(_UPLOADER, _SOURCE, _TARGET)) == (status, code)
    assert built in gestures.world.entries()
    assert gestures.world.client.deleted == []


def test_a_deletion_of_a_pair_being_worked_on_is_a_duplicate(gestures: Gestures) -> None:
    """409 ``cross_seed.duplicate``."""
    keeper = _drafted(gestures.world)

    with AttemptLocks(gestures.world.store.db_path) as locks:
        assert locks.take(f"publication.{_SOURCE}.{_TARGET}")
        assert gestures.refusal(lambda: gestures.service.discard(_UPLOADER, _SOURCE, _TARGET)) == (
            409,
            RefusalCode.CROSS_SEED_DUPLICATE,
        )

    assert keeper.deleted == []


def test_there_is_no_draft_to_delete(gestures: Gestures) -> None:
    """409 ``cross_seed.no_draft``."""
    gestures.world.publisher = _Keeper(gestures.world)

    assert gestures.refusal(lambda: gestures.service.discard(_UPLOADER, _SOURCE, _TARGET)) == (
        409,
        RefusalCode.CROSS_SEED_NO_DRAFT,
    )


def test_a_deletion_of_an_unknown_origin_is_not_found(gestures: Gestures) -> None:
    """404 ``download.not_found``."""
    assert gestures.refusal(lambda: gestures.service.discard(_UPLOADER, "f" * 40, _TARGET)) == (
        404,
        RefusalCode.DOWNLOAD_NOT_FOUND,
    )


@pytest.mark.parametrize("excluded", [None, "pair", "title", "switch"])
def test_found_there_is_owed_whatever_was_excluded_meanwhile(gestures: Gestures, excluded: str | None) -> None:
    """The tracker has it: it is owed its seeding; an exclusion or a switch off only keeps the pair from running."""
    world = gestures.world
    _unanswered(world)
    if excluded == "pair":
        world.store.cross_seed_pairs.exclude_pair(_SOURCE, _TARGET)
    elif excluded == "title":
        world.store.cross_seed_pairs.exclude_title([f"hash:{_SOURCE}"])
    elif excluded == "switch":
        _switch_off(world)
    before = world.pair()

    gestures.service.settle(_UPLOADER, _SOURCE, _TARGET, published=True)
    world.service().settle_publications()

    built = world.built_hash()
    assert [one.info_hash for one in world.store.seed.list_unreleased()] == [built]
    assert world.entries() == {built} and world.client.item(built).state == "uploading"
    assert world.client.deleted == []
    assert world.row().state == "sent"
    pair = world.pair()
    if excluded is None:
        assert (pair.state, pair.entry_hash) == ("active", built)
    else:
        assert (pair.state, pair.reason, pair.entry_hash, pair.attempt_hash) == (
            before.state,
            before.reason,
            before.entry_hash,
            None,
        )
