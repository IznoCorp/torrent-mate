"""The upload's gestures: read the sheet, ask a publication or a draft, settle it, delete a draft.

(K7 DESIGN § 2.11 and § 2.13.) Every one asks ``trackers.upload``, its own right. Nothing here sends
anything to a tracker: an ask only queues the cross-seed lane's request, the sheet reads at most the
tracker's options, and the only call that changes anything there is the deletion of a draft the
person asked for. The sheet is drawn as the worker draws it again, by the same medium reader, header
reader and publishers, so that their digests are equal.

The download client is a process-wide session held while borrowed: the sheet is built, and the
tracker's options read, after it is given back.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Any, cast

from personalscraper.acquire.cross_seed import CrossSeedService as CrossSeedEngine
from personalscraper.acquire.cross_seed_reach import trackers_for_release
from personalscraper.acquire.publication_sheet import build_sheet, draft_issues
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS, TorrentInjector, triage_skip_reason
from personalscraper.api.tracker import CategoryNamer, DraftKeeper
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppBadRequest, AppConflict, AppInternalError, AppUnavailable, RefusalCode
from personalscraper.app.supervisor.cross_seed_execution import publishers_of
from personalscraper.app.supervisor.model import CrossSeedAct, CrossSeedJob, RunTrigger
from personalscraper.app.trackers.entries import own_entries
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.app.trackers.pairs import switched_trackers
from personalscraper.app.trackers.removal import DownloadNotFound, client_unavailable
from personalscraper.indexer.library_view import IndexUnavailable
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.domain import CrossSeedUploadIssue
    from personalscraper.acquire.publication import PublicationClient, PublicationService
    from personalscraper.acquire.publication_sheet import FileStreams, PublicationSheet, SheetMediumReader
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.acquire.title_ids import TitleIds
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentTagger
    from personalscraper.api.tracker._publish import TorrentPublisher
    from personalscraper.api.tracker._registry import TrackerRegistry
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.app.trackers.pairs import PairsRead, TorrentCrossSeed
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

__all__ = ["DraftDiscarded", "UploadFile", "UploadQueued", "UploadService", "UploadSettled", "UploadSheet"]

log = get_logger("app.trackers.publication")

#: What an ask may say it is; there is no default.
_ACTS: Mapping[str, CrossSeedAct] = {"publication": CrossSeedAct.UPLOAD, "draft": CrossSeedAct.DRAFT}
#: The states of a pair a publication or a draft may be asked on.
_UPLOADABLE: frozenset[str] = frozenset({"noMatch", "error", "notSearched"})


@dataclass(frozen=True)
class UploadFile:
    """One file a publication would share.

    Attributes:
        name: Its path inside the torrent.
        size: Bytes.
    """

    name: str
    size: int


@dataclass(frozen=True)
class UploadSheet:
    """The contract's ``PublicationSheet``: what a publication would send but the ``.torrent``.

    Attributes:
        tracker: Where it would be published.
        digest: A hash of the whole sheet, sent back with the ask.
        title: The release's own name.
        category: The tracker's category in its words, ``None`` when unknown.
        language: The language declared, ``None`` when unknown.
        quality: The source and definition declared, ``None`` when unknown.
        nfo: The information file's text.
        mediainfo: MediaInfo's text report of the main video, ``None`` when there is none.
        description: The description, in the tracker's language.
        files: The files it would share.
        total_size: Their bytes together.
        issues: What keeps TorrentMate from sending it.
        drafts: Whether this tracker keeps drafts and TorrentMate can write them.
        draft_issues: What stops a draft.
    """

    tracker: str
    digest: str
    title: str
    category: str | None
    language: str | None
    quality: str | None
    nfo: str | None
    mediainfo: str | None
    description: str | None
    files: tuple[UploadFile, ...]
    total_size: int
    issues: tuple[CrossSeedUploadIssue, ...]
    drafts: bool
    draft_issues: tuple[CrossSeedUploadIssue, ...]


@dataclass(frozen=True)
class UploadQueued:
    """An ask in the lane's queue.

    Attributes:
        tracker: Where the torrent will be published.
    """

    tracker: str


@dataclass(frozen=True)
class UploadSettled:
    """The person's word, written.

    Attributes:
        tracker: The pair's tracker.
        published: What was recorded.
    """

    tracker: str
    published: bool


@dataclass(frozen=True)
class DraftDiscarded:
    """A draft deleted from its tracker.

    Attributes:
        tracker: The pair's tracker.
    """

    tracker: str


class UploadService:
    """``readCrossSeedUpload``, ``uploadCrossSeed``, ``settleCrossSeedUpload``, ``discardCrossSeedDraft``."""

    def __init__(
        self,
        *,
        session: Callable[[], AbstractContextManager[object | None]],
        open_store: Callable[[], ConcreteAcquireStore],
        event_bus: EventBus,
        title_ids: Callable[[ConcreteAcquireStore], TitleIds],
        pairs: PairsRead,
        switches: Callable[[], Config],
        runs: RunService,
        asked: Callable[[], Sequence[CrossSeedJob]],
        medium: Callable[[ConcreteAcquireStore], SheetMediumReader],
        streams: Callable[[], FileStreams],
        publishers: Callable[[EventBus], Mapping[str, TorrentPublisher]] = publishers_of,
    ) -> None:
        """Wire the gestures.

        Args:
            session: Borrows the download client; it yields ``None`` when none is configured.
            open_store: Opens ``acquire.db`` for one gesture; the store is closed after it.
            event_bus: The bus the gestures' events are emitted on.
            title_ids: What names a torrent's title, over the gesture's open store.
            pairs: The one reading of the pairs, which an ask is judged on.
            switches: The configuration with its switches as the files say them now.
            runs: The run queue a publication is asked in.
            asked: What the cross-seed lane still holds, running and queued.
            medium: Names an origin's medium over the gesture's open store.
            streams: Builds what reads a file's headers.
            publishers: Builds a publisher per tracker TorrentMate can publish on.
        """
        self._session = session
        self._open_store = open_store
        self._event_bus = event_bus
        self._title_ids = title_ids
        self._pairs = pairs
        self._switches = switches
        self._runs = runs
        self._asked = asked
        self._medium = medium
        self._build_streams = streams
        self._build_publishers = publishers
        # Two asks of one pair at the same instant: the second reads the first in the queue.
        self._asking = threading.Lock()

    @cached_property
    def _publishers(self) -> Mapping[str, TorrentPublisher]:
        """The publishers, built at the first gesture and kept, so that their rate limits hold."""
        return self._build_publishers(self._event_bus)

    @cached_property
    def _streams(self) -> FileStreams:
        """The headers' reader, built at the first gesture: building it needs ``libmediainfo``."""
        return self._build_streams()

    @requires("readCrossSeedUpload")
    def sheet(self, actor: Actor, info_hash: str, tracker: str) -> UploadSheet:
        """Read what publishing one origin on one tracker would send, whatever the switches say.

        The client, the stores and the files' headers are read; nothing is hashed or sent, and the
        tracker is asked its options at most.

        Args:
            actor: Who asks; needs ``trackers.upload``.
            info_hash: The origin's hash, in any letter case.
            tracker: Where it would be published.

        Returns:
            The sheet, its digest and its issues.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppBadRequest: ``request.invalid``, a tracker neither configured nor holding a pair of it.
            AppUnavailable: ``download.client_unavailable``, or ``library.unavailable``.
        """
        config = self._switches()
        source = info_hash.lower()
        with closing(self._open_store()) as store:
            with self._client() as client:
                item, _read = self._origin(config, client, store, source, tracker)
                files = client.list_files(source)
            publisher = self._publishers.get(tracker)
            sheet = self._build(store, item, files, publisher)
        publication = sheet.publication
        issues = set(sheet.issues)
        category = None
        if isinstance(publisher, CategoryNamer) and "category_unknown" not in issues:
            category = publisher.category_words(publication.category)
        quality = " ".join(part for part in (publication.source, publication.resolution) if part)
        return UploadSheet(
            tracker=tracker,
            digest=sheet.digest,
            title=publication.title,
            category=category,
            language=None if "language_unknown" in issues else publication.language or None,
            quality=None if "quality_unknown" in issues else quality or None,
            nfo=_text(publication.nfo),
            mediainfo=publication.mediainfo or None,
            description=publication.description or None,
            files=tuple(UploadFile(name=name, size=size) for name, size in files),
            total_size=sheet.total_size,
            issues=sheet.issues,
            drafts=isinstance(publisher, DraftKeeper),
            draft_issues=draft_issues(sheet.issues),
        )

    @requires("uploadCrossSeed")
    def upload(self, actor: Actor, info_hash: str, tracker: str, *, sheet: str, act: str | None) -> UploadQueued:
        """Queue a publication, or a draft, of one origin on one tracker.

        Args:
            actor: Who asks; needs ``trackers.upload``.
            info_hash: The origin's hash, in any letter case.
            tracker: Where it is published.
            sheet: The digest of the sheet the person read.
            act: ``publication`` or ``draft``; a request that does not say is refused, never published.

        Returns:
            The queued ask.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppBadRequest: ``request.invalid``, no act, or a tracker nothing names.
            AppConflict: ``cross_seed.duplicate``, ``.engine_off``, ``.draft_exists``, ``.unanswered``,
                ``.already_published``, ``.not_uploadable`` or ``.sheet_changed``. Nothing is then queued.
            AppUnavailable: ``download.client_unavailable``, or ``library.unavailable``.
        """
        asked_act = _ACTS.get(act or "")
        if asked_act is None:
            raise AppBadRequest("The request names no act.", code=RefusalCode.REQUEST_INVALID)
        config = self._switches()
        source = info_hash.lower()
        with closing(self._open_store()) as store:
            with self._client() as client:
                item, read = self._origin(config, client, store, source, tracker)
                files = client.list_files(source)
                seeding = client.is_seeding(item)
            with self._asking:
                if any(
                    job.info_hash == source and job.tracker == tracker and job.act in _ACTS.values()
                    for job in self._asked()
                ):
                    raise AppConflict("That upload already waits or runs.", code=RefusalCode.CROSS_SEED_DUPLICATE)
                if not config.cross_seed.enabled:
                    raise AppConflict("The cross-seed engine is off.", code=RefusalCode.CROSS_SEED_ENGINE_OFF)
                _refuse_published(store, source, tracker)
                publisher = self._publishers.get(tracker)
                keeps = asked_act is not CrossSeedAct.DRAFT or isinstance(publisher, DraftKeeper)
                if not (keeps and seeding and self._open(config, store, item, read, tracker)):
                    raise AppConflict("Nothing may be published there.", code=RefusalCode.CROSS_SEED_NOT_UPLOADABLE)
                if self._build(store, item, files, publisher).digest != sheet:
                    raise AppConflict("The sheet changed.", code=RefusalCode.CROSS_SEED_SHEET_CHANGED)
                job = CrossSeedJob(source, tracker, True, asked_act, sheet_digest=sheet, asked_by=actor.account_id)
                self._runs.ask_publication(actor, job, trigger=RunTrigger.WEB)
        log.info("app.trackers.publication.asked", info_hash=source, tracker=tracker, act=act, actor=actor.account_id)
        return UploadQueued(tracker=tracker)

    @requires("settleCrossSeedUpload")
    def settle(self, actor: Actor, info_hash: str, tracker: str, *, published: bool) -> UploadSettled:
        """Take the person's word about an unanswered publication, or a draft; nothing is sent.

        Args:
            actor: Who says it; needs ``trackers.upload``.
            info_hash: The origin's hash, in any letter case.
            tracker: The pair's tracker.
            published: It is on the tracker's site.

        Returns:
            What was recorded.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppBadRequest: ``request.invalid``, a tracker nothing names.
            AppConflict: ``cross_seed.not_uploadable``, no publication of the pair waits for that word, or
                the pair is being worked on.
            AppInternalError: ``internal``, the word could not be recorded: the publication still waits for it.
            AppUnavailable: ``download.client_unavailable``.
        """
        config = self._switches()
        source = info_hash.lower()
        waits_none = AppConflict("Nothing waits for that word.", code=RefusalCode.CROSS_SEED_NOT_UPLOADABLE)
        with closing(self._open_store()) as store, self._client() as client:
            self._origin(config, client, store, source, tracker)
            before = store.publications.get(source, tracker)
            state = None if before is None else before.state
            # A draft still listed can only have been published: deleting it is ``discard``'s.
            if state not in ("unanswered", "draft", "draft_missing") or (state == "draft" and not published):
                raise waits_none
            engine = self._engine(config, client, store)
            take = engine.settle_unanswered if state == "unanswered" else engine.settle
            result = take(source, tracker, published=published)
            after = store.publications.get(source, tracker)
            if after is not None and after.state == state:
                if result == "unfinished":
                    raise AppInternalError("The word could not be recorded.", code=RefusalCode.INTERNAL)
                raise waits_none
        log.info(
            "app.trackers.publication.settled",
            info_hash=source,
            tracker=tracker,
            published=published,
            actor=actor.account_id,
        )
        return UploadSettled(tracker=tracker, published=published)

    @requires("discardCrossSeedDraft")
    def discard(self, actor: Actor, info_hash: str, tracker: str) -> DraftDiscarded:
        """Delete a draft TorrentMate sent, now, and take its entry back without its files.

        Allowed with the engine or a switch off: it only undoes.

        Args:
            actor: Who asks; needs ``trackers.upload``.
            info_hash: The origin's hash, in any letter case.
            tracker: The draft's tracker.

        Returns:
            The deletion.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppBadRequest: ``request.invalid``, a tracker nothing names.
            AppConflict: ``cross_seed.no_draft``, ``.draft_missing`` or ``.duplicate``.
            AppUnavailable: ``cross_seed.tracker_unavailable`` or ``download.client_unavailable``.
        """
        config = self._switches()
        source = info_hash.lower()
        with closing(self._open_store()) as store:
            with self._client() as client:
                self._origin(config, client, store, source, tracker)
            # GIVEN BACK while the tracker is asked: every page reads the one client, and would wait for its two answers.
            borrowed = cast("PublicationClient", _BorrowedPerCall(self._client))
            result = self._engine(config, borrowed, store).discard(source, tracker)
        if result == "no_draft":
            raise AppConflict("That pair holds no draft.", code=RefusalCode.CROSS_SEED_NO_DRAFT)
        if result == "missing":
            raise AppConflict("The tracker does not have that draft.", code=RefusalCode.CROSS_SEED_DRAFT_MISSING)
        if result == "busy":
            raise AppConflict("The pair is being worked on.", code=RefusalCode.CROSS_SEED_DUPLICATE)
        if result == "tracker_unavailable":
            raise AppUnavailable(
                "The tracker refused or did not answer.", code=RefusalCode.CROSS_SEED_TRACKER_UNAVAILABLE
            )
        if result == "client_unavailable":
            raise client_unavailable()
        log.info("app.trackers.publication.discarded", info_hash=source, tracker=tracker, actor=actor.account_id)
        return DraftDiscarded(tracker=tracker)

    @contextmanager
    def _client(self) -> Iterator[PublicationClient]:
        """Borrow the download client.

        Yields:
            The client.

        Raises:
            AppUnavailable: ``download.client_unavailable``, none able to publish is configured, or it
                fails, here or in the block.
        """
        try:
            with self._session() as client:
                if not isinstance(client, TorrentInjector):
                    raise client_unavailable()
                # The client that can inject is the one that can publish.
                yield cast("PublicationClient", client)
        except TORRENT_LISTING_ERRORS as exc:
            # The type only: a connection error's text carries the client's URL.
            log.warning("app.trackers.publication.client_unavailable", error=type(exc).__name__)
            raise client_unavailable() from None

    def _origin(
        self, config: Config, client: PublicationClient, store: ConcreteAcquireStore, source: str, tracker: str
    ) -> tuple[TorrentItem, TorrentCrossSeed]:
        """Find the origin a gesture is asked on, with its pairs.

        Args:
            config: The configuration, its switches as they are now.
            client: The download client.
            store: The open acquire store.
            source: The origin's lower-case hash.
            tracker: The tracker the gesture names.

        Returns:
            The origin's entry and its pairs.

        Raises:
            DownloadNotFound: ``download.not_found``, no origin of this instance holds that hash.
            AppBadRequest: ``request.invalid``, a tracker neither configured nor holding a pair of it.
        """
        item = next(iter(own_entries(client.get_by_hashes({source}), config.torrent)), None)
        if item is None:
            raise DownloadNotFound(source)
        # A cross-seed's own entry is no origin: the pairs' read lists none for it.
        read = self._pairs.read(config, store, [item]).get(source)
        if read is None:
            raise DownloadNotFound(source)
        if tracker not in config.tracker.providers and all(pair.tracker != tracker for pair in read.pairs):
            raise AppBadRequest("No tracker carries that name.", code=RefusalCode.REQUEST_INVALID)
        return item, read

    def _open(
        self,
        config: Config,
        store: ConcreteAcquireStore,
        item: TorrentItem,
        read: TorrentCrossSeed,
        tracker: str,
    ) -> bool:
        """Say whether the pair, the origin, the tracker and its switches let an ask be queued.

        Args:
            config: The configuration, its switches as they are now.
            store: The open acquire store.
            item: The origin's entry.
            read: Its pairs, as they read.
            tracker: The tracker asked.

        Returns:
            ``True`` when the pair has no match, is in error or not yet searched, is neither excluded nor
            held by a hand search, the
            origin is complete and this instance's to work on, and the tracker is on, takes the medium,
            answers and has both its switches on.
        """
        pair = next((one for one in read.pairs if one.tracker == tracker), None)
        provider = config.tracker.providers.get(tracker)
        health = store.tracker_health.get(tracker)
        return (
            pair is not None
            and pair.state in _UPLOADABLE
            and not pair.excluded
            and not pair.searching
            and item.progress >= 1.0
            and bool(item.save_path)
            and triage_skip_reason(item, config.torrent.active_scope()) is None
            and provider is not None
            and provider.accepts_uploads
            and (health is None or health.disabled_reason is None)
            and tracker in switched_trackers(config, EntryTracker(config).of(item))
            and tracker in trackers_for_release(config.tracker, item.name)
        )

    def _build(
        self,
        store: ConcreteAcquireStore,
        item: TorrentItem,
        files: Sequence[tuple[str, int]],
        publisher: TorrentPublisher | None,
    ) -> PublicationSheet:
        """Build the sheet as the worker builds it again.

        Raises:
            AppUnavailable: ``library.unavailable``, the library that names the medium cannot be read.
        """
        try:
            return build_sheet(item, self._medium(store), files, self._streams, publisher)
        except IndexUnavailable as exc:
            log.warning("app.trackers.publication.library_unavailable", error=type(exc).__name__)
            raise AppUnavailable("The library index cannot be read.", code=RefusalCode.LIBRARY_UNAVAILABLE) from None

    def _engine(self, config: Config, client: PublicationClient, store: ConcreteAcquireStore) -> PublicationService:
        """Compose the publication engine over one gesture's client and store, with no search.

        A word taken and a draft deleted search nothing, so the engine is given no tracker to search.

        Args:
            config: The configuration, its switches as they are now.
            client: The borrowed client.
            store: The open acquire store.

        Returns:
            The engine.
        """
        engine = CrossSeedEngine(
            registry=cast("TrackerRegistry", None),
            lister=client,
            injector=client,
            controller=client,
            tagger=cast("TorrentTagger", client),
            store=store,
            config=config,
            event_bus=self._event_bus,
        )
        engine.use_title_ids(self._title_ids(store))
        engine.use_switches(self._switches)
        return engine.publication_service(
            publishers=lambda _bus: self._publishers,
            medium=self._medium,
            streams=self._streams,
            read_config=self._switches,
        )


class _BorrowedPerCall:
    """The download client, borrowed for each call alone: whoever holds it asks something else in between."""

    def __init__(self, borrow: Callable[[], AbstractContextManager[PublicationClient]]) -> None:
        """Hold how it is borrowed; nothing is asked yet.

        Args:
            borrow: Borrows it; it raises when no client answers.
        """
        self._borrow = borrow

    def __getattr__(self, name: str) -> Callable[..., Any]:
        """Return one of the client's methods, which borrows it as it is called.

        Args:
            name: The method.

        Returns:
            It.
        """

        def call(*args: Any, **kwargs: Any) -> Any:
            """Borrow the client, call it, and give it back."""
            with self._borrow() as client:
                return getattr(client, name)(*args, **kwargs)

        return call


def _refuse_published(store: ConcreteAcquireStore, source: str, tracker: str) -> None:
    """Refuse a pair whose earlier publication or draft forbids another: never twice.

    Args:
        store: The open acquire store.
        source: The origin's hash.
        tracker: The tracker.

    Raises:
        AppConflict: ``cross_seed.draft_exists``, ``.unanswered`` or ``.already_published``.
    """
    publication = store.publications.get(source, tracker)
    if publication is None:
        return
    state = publication.state
    if state in ("draft", "draft_missing") or (state == "sending" and publication.act == "draft"):
        raise AppConflict("That pair already holds a draft.", code=RefusalCode.CROSS_SEED_DRAFT_EXISTS)
    # ``sending`` with nothing of it in the lane is a dead worker's: it will read as unanswered.
    if state in ("sending", "unanswered"):
        raise AppConflict("The last publication had no answer.", code=RefusalCode.CROSS_SEED_UNANSWERED)
    if state in ("sent", "listed"):
        pair = store.cross_seed_pairs.get(source, tracker)
        # A pair in error is left to finish: the engine goes on from there and sends nothing.
        if pair is None or pair.state != "error":
            raise AppConflict("That tracker already took it.", code=RefusalCode.CROSS_SEED_ALREADY_PUBLISHED)


def _text(nfo: bytes) -> str | None:
    """Read an information file's text: a release's own is often in the DOS code page."""
    if not nfo:
        return None
    try:
        return nfo.decode("utf-8")
    except UnicodeDecodeError:
        return nfo.decode("cp437")
