"""One publication, in order (K7 DESIGN § 2.5, § 2.6, § 2.9 and § 2.13).

A publication is one torrent made from an origin's files and sent to one tracker. One line of this
module sends it (:meth:`PublicationService._sending`), once at most, behind
:meth:`~personalscraper.acquire._publication_store._PublicationSubStore.claim_sending`: everything
before it can be undone, nothing after it can.

Asked as a draft, the same steps end in :meth:`PublicationService._saving` instead, which never sends a
publication: the tracker keeps it, public to no one, its entry shared from the start. The pair then has
no match and keeps its claim while the draft lives; only the person's own gesture deletes a draft, and
the tracker's list is what says whether it is still there.

Every pass on a pair holds an OS lock named after it (the attempts' own,
:class:`~personalscraper.acquire._cross_seed_injection.AttemptLocks`), so that only what a dead process
left is settled. The pair's ``attempt_hash`` says an entry of this publication is still to be dealt
with, and is what says this publication added it: a hash the tracker merely named is never removed,
resumed nor tagged without it. Once the tracker's torrent is added here, that claim is dropped only
when the client no longer holds the entry. Every removal is without files, and only of a hash this
publication added.
"""

from __future__ import annotations

import time as _time_module
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Protocol, cast

from personalscraper.acquire._cross_seed_quota import take_search_turn
from personalscraper.acquire._cross_seed_support import _media_type_for
from personalscraper.acquire._piece_hash import hash_pieces
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.events import CrossSeedDraftChanged, CrossSeedInjected, CrossSeedRejected
from personalscraper.acquire.publication_sheet import (
    IDENTITY_ISSUES,
    as_draft,
    build_sheet,
    draft_issues,
    release_layout,
)
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import (
    _bencode_info_hash,
    lookup_scoped,
    parse_torrent_layout,
    scoped,
    triage_skip_reason,
)
from personalscraper.api.torrent._contracts import (
    AnnounceReader,
    TorrentController,
    TorrentInjector,
    TorrentLister,
    TorrentStateInspector,
)
from personalscraper.api.torrent._create import build_torrent, piece_length_for
from personalscraper.api.tracker._publish import DraftKeeper, HashAsker, NotSent, Published, Refused, RulesUnread
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._cross_seed_injection import CrossSeedInjection
    from personalscraper.acquire.cross_seed import CrossSeedService
    from personalscraper.acquire.domain import (
        CrossSeedPublication,
        CrossSeedPublicationAct,
        CrossSeedReason,
        CrossSeedStopCause,
        CrossSeedUploadIssue,
    )
    from personalscraper.acquire.publication_sheet import FileStreams, PublicationSheet, SheetMedium, SheetMediumReader
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.acquire.title_ids import TitleIds
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.tracker._publish import Draft, Publication, TorrentPublisher
    from personalscraper.api.tracker._registry import TrackerRegistry
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

__all__ = ["FOLLOW_WINDOW_S", "DiscardResult", "PublicationClient", "PublicationResult", "PublicationService"]

log = get_logger("acquire.publication")

#: What a pass on a publication ended in. ``published``: the pair is active ``via: upload``. ``found``:
#: the search found it, nothing was published. ``refused``: nothing was sent, or the tracker did not take
#: it. ``unanswered``: it may be online. ``unfinished``: the tracker took it and the entry is not
#: finished; a new gesture goes on. ``waiting``: the day's search quota is spent. ``nothing``: nothing
#: to do, or another process has it. ``drafted``: the tracker keeps it as a draft. ``draft_missing``:
#: it may, and its list could not be read. ``deleted``: the person said their draft is gone.
PublicationResult = Literal[
    "published",
    "found",
    "refused",
    "unanswered",
    "unfinished",
    "waiting",
    "nothing",
    "drafted",
    "draft_missing",
    "deleted",
]
#: What a deletion of a draft ended in. ``deleted``: it is gone. ``no_draft``: the pair has none that
#: may be deleted, there being no draft or no identifier its saving recorded.
#: ``missing``: the tracker does not have it, and the person is asked. ``busy``: the pair is being worked
#: on. ``tracker_unavailable`` and ``client_unavailable``: refused or silent, nothing changed.
DiscardResult = Literal["deleted", "no_draft", "missing", "busy", "tracker_unavailable", "client_unavailable"]

#: How long a tracker that asks for seeds is given to answer the first announce.
_ANNOUNCE_WAIT_S: Final = 60
_ANNOUNCE_POLL_S: Final = 2
#: How long a publication the tracker has yet to list is asked about.
FOLLOW_WINDOW_S: Final = 30 * 86_400
#: The states of a publication the tracker keeps as a draft, or may.
_DRAFT_STATES: Final = ("draft", "draft_missing")
#: The rejections of a candidate that was never read: it may be the very torrent about to be made.
_UNREAD: Final = frozenset({"fetch_failed", "magnet_not_supported", "parse_failed"})


class PublicationClient(
    TorrentLister, TorrentInjector, TorrentController, TorrentStateInspector, AnnounceReader, Protocol
):
    """What a publication asks of the torrent client."""


class _Stop(Exception):
    """What ends a publication before its sending."""

    def __init__(self, reason: CrossSeedReason = "creation_failed", issue: CrossSeedUploadIssue | None = None) -> None:
        """Keep what the pair is told.

        Args:
            reason: The pair's reason.
            issue: Why TorrentMate sent nothing.
        """
        super().__init__(reason, issue)
        self.reason: CrossSeedReason = reason
        self.issue: CrossSeedUploadIssue | None = issue


class _Later(Exception):
    """An entry the client would not remove: the claim stays and the next pass goes on from there."""


class _Taken(Exception):
    """Another pair claims the hash: the claim is not moved."""


def _lock_name(source: str, tracker: str) -> str:
    """Name the lock of one pair's publication, apart from the attempts' hashes."""
    return f"publication.{source}.{tracker}"


def _listed(publication: CrossSeedPublication, drafts: Sequence[Draft]) -> Draft | None:
    """Return a publication's draft in its tracker's list: by its id, by its title when none is known.

    A draft corrected on the site keeps its id and not its text, so the title is never read once the
    id is known. A draft found by its title says only that one of that title is there: the person may
    have made it, so its id is not taken for the publication's. Only the saving records one.
    """
    if publication.draft_id is not None:
        return next((one for one in drafts if one.id == publication.draft_id), None)
    return next((one for one in drafts if one.title == publication.title), None)


def _torrent_layout(files: Sequence[tuple[str, int]]) -> tuple[str, list[tuple[str, int]], bool]:
    """Read the client's file list as a torrent holds it.

    Args:
        files: The client's ``(path, size)`` list.

    Returns:
        ``(name, files under it, folder)``: the root folder and what is under it, else the one file,
        named by its own entry and never by the client's display name.

    Raises:
        _Stop: Several files with no common folder name no torrent.
    """
    parts = [path.split("/", 1) for path, _size in files]
    if parts and all(len(split) == 2 for split in parts) and len({split[0] for split in parts}) == 1:
        return parts[0][0], [(split[1], size) for split, (_path, size) in zip(parts, files, strict=True)], True
    if len(files) == 1:
        return files[0][0], list(files), False
    raise _Stop()


class PublicationService:
    """Publishes or drafts one origin on one tracker, settles what was left, and follows what waits."""

    def __init__(
        self,
        *,
        cross_seed: CrossSeedService,
        registry: TrackerRegistry,
        client: PublicationClient,
        publishers: Mapping[str, TorrentPublisher],
        medium: SheetMediumReader,
        streams: FileStreams,
        store: ConcreteAcquireStore,
        read_config: Callable[[], Config],
        event_bus: EventBus,
        title_ids: TitleIds | None = None,
        clock: Callable[[], float] = _time_module.monotonic,
        sleep: Callable[[float], None] = _time_module.sleep,
        wall_clock: Callable[[], float] = _time_module.time,
    ) -> None:
        """Keep the dependencies.

        Args:
            cross_seed: K6's engine, which searches before a publication and holds the injection.
            registry: The trackers' search.
            client: The torrent client.
            publishers: A publisher per tracker TorrentMate can publish on.
            medium: Names the medium of an origin.
            streams: Reads a file's headers.
            store: The acquire store.
            read_config: Reads the configuration as it is now, so that a switch turned off while a
                publication waited or hashed is seen.
            event_bus: In-process event bus.
            title_ids: What names a torrent's title, for the title exclusions.
            clock: Monotonic clock of the wait for the announce.
            sleep: How that wait sleeps.
            wall_clock: Epoch clock of what is written.
        """
        self._cross_seed = cross_seed
        self._registry = registry
        self._client = client
        self._publishers = publishers
        self._medium = medium
        self._streams = streams
        self._store = store
        self._read_config = read_config
        self._event_bus = event_bus
        self._title_ids = title_ids or AcquireTitleIds(store)
        self._clock = clock
        self._sleep = sleep
        self._wall_clock = wall_clock

    # ------------------------------------------------------------------
    # The passes
    # ------------------------------------------------------------------

    def publish(
        self,
        source_hash: str,
        tracker: str,
        sheet_digest: str,
        asked_by: str,
        *,
        act: CrossSeedPublicationAct,
    ) -> PublicationResult:
        """Publish or draft an origin on a tracker, or go on with what an earlier pass left (§ 2.5).

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            sheet_digest: The digest of the sheet the person read.
            asked_by: The account that asked.
            act: ``publication``, or ``draft`` to have the tracker keep it, public to no one.

        Returns:
            What it ended in.
        """
        source = source_hash.lower()
        injection = self._cross_seed.injection()
        with injection.locks:
            if not injection.locks.take(_lock_name(source, tracker)):
                return "nothing"
            earlier = self._store.publications.get(source, tracker)
            if earlier is not None:
                # What a dead process left comes first: ``prepare`` forgets the hash of its entry.
                self._settle_one(injection, earlier)
                answer = self._earlier(injection, self._publication(source, tracker))
                if answer is not None:
                    return answer
            return self._anew(injection, source, tracker, sheet_digest, asked_by, act)

    def settle_publications(self) -> None:
        """Finish or undo what every dead process left (§ 2.9). It never sends anything."""
        injection = self._cross_seed.injection()
        publications = self._store.publications
        with injection.locks:
            for found in (*publications.open_ones(), *publications.unfinished()):
                source, tracker = found.source_hash, found.tracker
                if not injection.locks.take(_lock_name(source, tracker), left_only=True):
                    continue
                try:
                    self._settle_one(injection, self._publication(source, tracker))
                except Exception as exc:  # noqa: BLE001 — one publication never stops the pass
                    log.warning(
                        "acquire.publication.settle_failed",
                        info_hash=source,
                        tracker=tracker,
                        error=type(exc).__name__,
                    )

    def follow(self, source_hash: str, tracker: str) -> None:
        """Ask the tracker once whether it lists a publication that waits (§ 2.9, O-3, § 2.13).

        A draft that left its tracker's list waits here too: found, it was published, and is finished.

        One search of the title, one unit of the quota, and nothing is sent. Not found proves nothing: a
        waiting torrent is in no list. Nothing is asked with the engine off, nor after thirty days.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
        """
        source = source_hash.lower()
        injection = self._cross_seed.injection()
        publications = self._store.publications
        with injection.locks:
            if not injection.locks.take(_lock_name(source, tracker)):
                return
            publication = publications.get(source, tracker)
            if publication is None or publication.title is None:
                return
            if publication.state not in ("sent", "unanswered", "draft_missing"):
                return
            if publication.sent_at is None or self._wall_clock() - publication.sent_at > FOLLOW_WINDOW_S:
                return
            config = self._read_config()
            provider = config.tracker.providers.get(tracker)
            media_type = _media_type_for(publication.title)
            if not config.cross_seed.enabled or provider is None or not provider.enabled:
                return
            publisher = self._publishers.get(tracker)
            if publication.state == "unanswered" and isinstance(publisher, HashAsker):
                # The hash is a better question than a title's search, and it costs none of its quota.
                publications.followed(source, tracker, self._wall_clock())
                self._listed_by_hash(injection, publisher, source, tracker)
                return
            if tracker not in self._registry.queryable_for(str(media_type)):
                # Dated all the same: undated, it would be chosen before the tracker's others at every pass.
                publications.followed(source, tracker, self._wall_clock())
                return
            if not take_search_turn(
                self._store.cross_seed, config.cross_seed, wall_clock=self._wall_clock, sleep=self._sleep
            ):
                return
            # Dated as it is asked: a tracker that does not answer is not asked again before the next day.
            publications.followed(source, tracker, self._wall_clock())
            search = self._registry.search_candidates(publication.title, media_type, only=[tracker])
            if tracker not in search.queried_names or tracker in search.errored_names:
                return
            wanted = {publication.info_hash, publication.site_hash} - {None}
            matched = next(
                (
                    one.info_hash.lower()
                    for one in search.results
                    if one.provider == tracker and one.info_hash is not None and one.info_hash.lower() in wanted
                ),
                None,
            )
            if matched is None:
                return
            if publication.state in ("unanswered", "draft_missing"):
                if not self._secure(injection, publication):
                    return
                publications.answered_sent(source, tracker, self._wall_clock(), site_hash=matched)
                self._complete(injection, self._publication(source, tracker))
            publications.listed(source, tracker)

    # ------------------------------------------------------------------
    # The drafts: what the person did on the site, and their gestures
    # ------------------------------------------------------------------

    def follow_drafts(self, tracker: str) -> None:
        """Read a tracker's list once and say which drafts are still in it (§ 2.13).

        No search, so no unit of the quota, and the engine's switch is not read. A draft that is not
        there was published or deleted on the site, which the list cannot say: nothing is removed. An
        unread list proves nothing.

        Args:
            tracker: The tracker.
        """
        keeper = self._publishers.get(tracker)
        if not isinstance(keeper, DraftKeeper):
            return
        injection = self._cross_seed.injection()
        with injection.locks:
            # Locked before the list is read: a draft saved after it must not be looked for in it.
            held = [
                one.source_hash
                for one in self._store.publications.open_drafts(tracker)
                if injection.locks.take(_lock_name(one.source_hash, tracker))
            ]
            if not held:
                return
            drafts = self._drafts_of(keeper, tracker)
            if drafts is None:
                return
            for source in held:
                publication = self._publication(source, tracker)
                if publication.state not in _DRAFT_STATES:
                    continue
                found = _listed(publication, drafts)
                if found is None:
                    self._missing(publication)
                    continue
                self._store.publications.draft_found(source, tracker, draft_id=None)
                if publication.state == "draft_missing":
                    self._draft_changed(publication, "draft")

    def settle(self, source_hash: str, tracker: str, *, published: bool) -> PublicationResult:
        """Take the person's word about a draft they dealt with on the site (§ 2.13).

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            published: They published it; else they deleted it, which is taken only once the draft left the
                tracker's list.

        Returns:
            ``published``, ``unfinished``, ``deleted``, or ``nothing`` when there is nothing to take that
            answer.
        """
        source = source_hash.lower()
        injection = self._cross_seed.injection()
        with injection.locks:
            if not injection.locks.take(_lock_name(source, tracker)):
                return "nothing"
            publication = self._store.publications.get(source, tracker)
            if publication is None or publication.state not in _DRAFT_STATES:
                return "nothing"
            if published:
                self._store.publications.answered_sent(source, tracker, self._wall_clock())
                return self._complete(injection, self._publication(source, tracker))
            if publication.state != "draft_missing":
                return "nothing"
            self._dropped(source, tracker)
            return "deleted"

    def settle_unanswered(self, source_hash: str, tracker: str, *, published: bool) -> PublicationResult:
        """Take the person's word about a publication that had no answer (§ 2.11, O-2). Nothing is sent.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            published: It is on the tracker's site; else its entry is taken back, without its files, and
                the act is offered again.

        Returns:
            ``published``, ``unfinished`` (also when a stopped pair's entry is held or its obligation
            could not be written, the publication then still waiting for the word), ``deleted``, or
            ``nothing`` when the publication waits for no word, the pair is being worked on or runs on
            that entry, or it is excluded or switched off: its entry is then owed and left sharing.
        """
        source = source_hash.lower()
        injection = self._cross_seed.injection()
        with injection.locks:
            if not injection.locks.take(_lock_name(source, tracker)):
                return "nothing"
            publication = self._store.publications.get(source, tracker)
            if publication is None or publication.state != "unanswered":
                return "nothing"
            if not published:
                return self._not_there(injection, publication)
            if not self._secure(injection, publication):
                return "unfinished"
            self._store.publications.answered_sent(source, tracker, self._wall_clock())
            return self._complete(injection, self._publication(source, tracker))

    def discard(self, source_hash: str, tracker: str) -> DiscardResult:
        """Delete a draft TorrentMate sent, on the person's gesture, and take its entry back (§ 2.13).

        The client is asked first, then the list, then one deletion by the draft's id. It is allowed with
        the engine or a switch off: it only undoes. A draft whose id the saving never recorded is not
        deleted: by its title alone it could be one the person made, to be dealt with on the site.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.

        Returns:
            What it ended in.
        """
        source = source_hash.lower()
        injection = self._cross_seed.injection()
        with injection.locks:
            if not injection.locks.take(_lock_name(source, tracker)):
                return "busy"
            publication = self._store.publications.get(source, tracker)
            if publication is None or publication.state not in _DRAFT_STATES or publication.draft_id is None:
                return "no_draft"
            try:
                self._client.get_by_hashes({self._claimed(publication) or publication.info_hash or source})
            except Exception as exc:  # noqa: BLE001 — a client that does not answer: nothing is done
                log.warning("acquire.publication.client_unread", info_hash=source, error=type(exc).__name__)
                return "client_unavailable"
            keeper = self._publishers.get(tracker)
            if not isinstance(keeper, DraftKeeper):
                return "tracker_unavailable"
            drafts = self._drafts_of(keeper, tracker)
            if drafts is None:
                return "tracker_unavailable"
            found = _listed(publication, drafts)
            if found is not None and found.id is not None:
                try:
                    deleted = keeper.delete_draft(found.id)
                except Exception as exc:  # noqa: BLE001 — refused or silent: nothing is written
                    log.warning("acquire.publication.discard_failed", info_hash=source, error=type(exc).__name__)
                    return "tracker_unavailable"
                if deleted:
                    self._dropped(source, tracker)
                    return "deleted"
            self._missing(publication)
            return "missing"

    def _not_there(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> PublicationResult:
        """Write an unanswered publication the person did not find, and take its entry back.

        The pair keeps its failure; the act is offered again. A removal the client refuses keeps the
        claim, and the next pass does it.

        Returns:
            ``deleted``, or ``nothing`` when the entry is another's by now: the pair runs on it, a search
            having found it, or another pass holds it.
        """
        source, tracker, ours = publication.source_hash, publication.tracker, publication.info_hash
        pair = self._store.cross_seed_pairs.get(source, tracker)
        if pair is not None and pair.state == "active" and pair.entry_hash == ours:
            return "nothing"
        if ours is not None and not injection.locks.take(ours):
            return "nothing"
        self._claim(injection, publication)
        self._store.publications.answered_refused(source, tracker, self._wall_clock())
        if ours is not None and self._remove(ours) and self._claimed(publication) == ours:
            self._fail(publication, "publish_failed")
        self._rejected(publication, "publish_failed")
        return "deleted"

    # ------------------------------------------------------------------
    # Step 1: what an earlier publication of the pair leaves to do
    # ------------------------------------------------------------------

    def _earlier(self, injection: CrossSeedInjection, earlier: CrossSeedPublication) -> PublicationResult | None:
        """Answer for an earlier publication of the pair.

        Args:
            injection: The client side of the pass.
            earlier: The publication, once settled.

        Returns:
            What the gesture ends in; ``None`` when a new publication may start.
        """
        if earlier.state in ("sending", "unanswered", *_DRAFT_STATES):
            return "nothing"
        if earlier.state not in ("sent", "listed"):
            # An entry the client would not remove: its hash must not be forgotten.
            if self._claimed(earlier) is None:
                return None
            self._rejected(earlier, "creation_failed")
            return "nothing"
        pair = self._store.cross_seed_pairs.get(earlier.source_hash, earlier.tracker)
        if pair is not None and pair.state == "active":
            return "nothing"
        if self._claimed(earlier) is not None:
            return "unfinished"  # what this pass could not end is the next one's
        config = self._read_config()
        if not config.cross_seed.enabled or injection.stop_cause(earlier.source_hash, earlier.tracker, config):
            self._fail(earlier, "creation_failed", issue="conditions_changed")
            self._rejected(earlier, "creation_failed")
            return "unfinished"
        if not self._client.get_by_hashes({one for one in (earlier.info_hash, earlier.site_hash) if one}):
            self._fail(earlier, "creation_failed", issue="already_there")
            self._rejected(earlier, "creation_failed")
            return "refused"
        return self._complete(injection, earlier)

    # ------------------------------------------------------------------
    # Steps 2 to 9: everything that can be undone
    # ------------------------------------------------------------------

    def _anew(
        self,
        injection: CrossSeedInjection,
        source: str,
        tracker: str,
        sheet_digest: str,
        asked_by: str,
        act: CrossSeedPublicationAct,
    ) -> PublicationResult:
        """Prepare, send and finish a publication, or save it as a draft.

        Args:
            injection: The client side of the pass.
            source: The origin's info-hash.
            tracker: The tracker.
            sheet_digest: The digest of the sheet the person read.
            asked_by: The account that asked.
            act: What is asked.

        Returns:
            What it ended in.
        """
        publications = self._store.publications
        if not publications.prepare(
            source,
            tracker,
            title=self._title_of(source),
            sheet_digest=sheet_digest,
            asked_by=asked_by,
            at=self._wall_clock(),
            act=act,
        ):
            return "nothing"
        try:
            item = self._gates(injection, source, tracker, act)
            answer = self._search(item, tracker)
            if answer is not None:
                publications.answered_refused(source, tracker, self._wall_clock())
                return answer
            publisher = self._publishers[tracker]
            # The gates hold that a draft is asked of a keeper only.
            keeper = publisher if act == "draft" and isinstance(publisher, DraftKeeper) else None
            files = self._client.list_files(source)
            medium = self._medium_held(source)
            sheet = self._sheet(item, files, publisher, sheet_digest, act)
            content = sheet.publication
            if keeper is not None:
                content = as_draft(sheet)
                self._room_for(keeper, tracker, content.title)
            torrent, info_hash = self._build(item, tracker, files, publisher, content.title)
            self._inject(injection, item, tracker, torrent, info_hash)
            # A draft is shared from the start: the person may submit it on the site at any minute.
            if keeper is not None or publisher.rules.seeds_first:
                self._seed_first(info_hash)
            self._gates(injection, source, tracker, act, entry=info_hash)
            if self._medium_held(source) != medium:
                raise _Stop(issue="sheet_changed")  # corrected while its files were hashed and announced
            if keeper is not None:
                self._room_for(keeper, tracker, content.title)
        except _Stop as stop:
            self._stop(source, tracker, stop)
            return "refused"
        except Exception as exc:  # noqa: BLE001 — whatever stops it before the sending, the row answers
            log.warning("acquire.publication.stopped", info_hash=source, tracker=tracker, error=type(exc).__name__)
            self._stop(source, tracker, _Stop())
            return "refused"
        if not publications.claim_sending(source, tracker, self._wall_clock()):
            return "nothing"
        content = replace(content, torrent=torrent)
        if keeper is not None:
            return self._saving(keeper, content, source, tracker)
        return self._sending(injection, publisher, content, source, tracker)

    def _medium_held(self, source: str) -> SheetMedium | None:
        """Read which medium an origin is now; its poster aside, which a TMDB call may give or not.

        Args:
            source: The origin's info-hash.

        Returns:
            The medium, ``None`` when nothing identifies it.
        """
        medium = self._medium.medium_of(source)
        return None if medium is None else replace(medium, poster_url=None)

    def _title_of(self, source: str) -> str | None:
        """Return the release name of an origin, ``None`` when the client cannot list it."""
        try:
            return release_layout(self._client.list_files(source))[0] or None
        except Exception as exc:  # noqa: BLE001 — the gates answer for an origin that cannot be read
            log.warning("acquire.publication.origin_unread", info_hash=source, error=type(exc).__name__)
            return None

    def _gates(
        self,
        injection: CrossSeedInjection,
        source: str,
        tracker: str,
        act: CrossSeedPublicationAct,
        *,
        entry: str | None = None,
    ) -> TorrentItem:
        """Read everything that must hold for a publication to be sent (steps 2 and 8).

        Args:
            injection: The client side of the pass.
            source: The origin's info-hash.
            tracker: The tracker.
            act: What is asked: a draft needs a tracker that keeps them.
            entry: The entry injected for the publication, which must still be there.

        Returns:
            The origin.

        Raises:
            _Stop: A gate is closed.
        """
        publisher = self._publishers.get(tracker)
        if publisher is None or (act == "draft" and not isinstance(publisher, DraftKeeper)):
            raise _Stop(issue="tracker_unsupported")
        closed = _Stop(issue="conditions_changed")
        config = self._read_config()
        provider = config.tracker.providers.get(tracker)
        if not config.cross_seed.enabled or provider is None:
            raise closed
        if not (provider.enabled and provider.cross_seed and provider.accepts_uploads):
            raise closed
        scope = config.torrent.active_scope()
        item = next(iter(scoped(self._client.get_by_hashes({source}), scope)), None)
        if item is None or item.progress < 1.0 or not item.save_path or triage_skip_reason(item, scope) is not None:
            raise closed
        if not self._client.is_seeding(item):
            raise closed
        if EntryTracker(config).of(item) == tracker:
            raise _Stop(issue="already_there")
        if tracker not in self._registry.queryable_for(str(_media_type_for(item.name))):
            raise closed
        if self._store.cross_seed_pairs.is_excluded(source, tracker, self._title_ids.keys_of(source)):
            raise closed
        if entry is not None:
            self._not_running(source, tracker)
            if not self._client.get_by_hashes({entry}):
                raise closed
        return item

    def _not_running(self, source: str, tracker: str) -> None:
        """Refuse a pair a pass outside this service made active since the search.

        Raises:
            _Stop: The release is there already.
        """
        pair = self._store.cross_seed_pairs.get(source, tracker)
        if pair is not None and pair.state == "active":
            raise _Stop(issue="already_there")

    def _search(self, item: TorrentItem, tracker: str) -> PublicationResult | None:
        """Search this tracker first, by hand: publishing what is already there is never done (step 3).

        Args:
            item: The origin.
            tracker: The tracker.

        Returns:
            ``found``, ``waiting``, or ``None`` when the tracker answered and does not have it.

        Raises:
            _Stop: The tracker has the files, did not answer, or a candidate could not be read.
        """
        title = self._publication(item.hash, tracker).title
        if title is None:
            raise _Stop(issue="kind_unsupported")
        result = self._cross_seed.check(item.hash, trackers=[tracker], by_hand=True, release_name=title)
        if result.skip_reason == "quota_spent":
            return "waiting"
        pair = self._store.cross_seed_pairs.get(item.hash, tracker)
        if pair is not None and pair.state == "active":
            return "found"
        if result.skipped:
            raise _Stop(issue="conditions_changed")
        if tracker in result.same_files:
            raise _Stop(issue="already_there")
        if tracker not in result.searched:
            raise _Stop("fetch_failed")
        for _candidate, name, reason in result.rejected:
            if name == tracker and reason in _UNREAD:
                raise _Stop(cast("CrossSeedReason", reason))
        return None

    def _sheet(
        self,
        item: TorrentItem,
        files: Sequence[tuple[str, int]],
        publisher: TorrentPublisher,
        digest: str,
        act: CrossSeedPublicationAct,
    ) -> PublicationSheet:
        """Build the sheet again and refuse anything but the one the person read (step 4).

        A medium in doubt is said before the change it made to the sheet: it is what the person has to settle.

        Raises:
            _Stop: The sheet changed, or has an issue.
        """
        sheet = build_sheet(item, self._medium, files, self._streams, publisher)
        doubt = next((issue for issue in sheet.issues if issue in IDENTITY_ISSUES), None)
        if doubt is not None:
            raise _Stop(issue=doubt)
        if sheet.digest != digest:
            raise _Stop(issue="sheet_changed")
        issues = draft_issues(sheet.issues) if act == "draft" else sheet.issues
        if issues:
            raise _Stop(issue=issues[0])
        return sheet

    def _room_for(self, keeper: DraftKeeper, tracker: str, title: str) -> None:
        """Read the tracker's list and refuse a draft it has no room for, or already has (step 4, step 10).

        Raises:
            _Stop: A draft of that title is there, the account has its maximum, or the list is unread.
        """
        drafts = self._drafts_of(keeper, tracker)
        if drafts is None:
            raise _Stop("fetch_failed")
        if any(one.title == title for one in drafts):
            raise _Stop(issue="draft_there")
        if len(drafts) >= keeper.max_drafts:
            raise _Stop(issue="drafts_full")

    def _build(
        self,
        item: TorrentItem,
        tracker: str,
        files: Sequence[tuple[str, int]],
        publisher: TorrentPublisher,
        title: str,
    ) -> tuple[bytes, str]:
        """Read the files, build the ``.torrent`` and record its hash and the name it is sent under (step 5).

        Returns:
            The ``.torrent``, which carries the passkey, and its info-hash.

        Raises:
            _Stop: The torrent is too large, or the client already holds its hash.
        """
        rules = publisher.rules
        name, relative, folder = _torrent_layout(files)
        piece_length = piece_length_for(sum(size for _path, size in files), rules.piece_sizes)
        pieces = hash_pieces(Path(item.save_path), files, piece_length)
        torrent = build_torrent(
            name, relative, piece_length, pieces, publisher.announce_url(), rules.source_tag, folder=folder
        )
        if len(torrent) > rules.max_torrent_bytes:
            raise _Stop(issue="file_too_large")
        info_hash = _bencode_info_hash(torrent)
        # A hash the client already holds is somebody's entry: not recorded, so nothing ever removes it.
        if self._client.get_by_hashes({info_hash}):
            raise _Stop("inject_failed")
        # The tracker's naming rules may have renamed the release: its list and its search know that name.
        self._store.publications.built(item.hash, tracker, info_hash, title=title)
        return torrent, info_hash

    def _inject(
        self, injection: CrossSeedInjection, item: TorrentItem, tracker: str, torrent: bytes, info_hash: str
    ) -> None:
        """Claim, add paused and tagged, and check the entry (step 6).

        Raises:
            _Stop: With K6's reason.
        """
        self._not_running(item.hash, tracker)
        if injection.scope_refusal(item.save_path, info_hash) is not None:
            raise _Stop("inject_failed")
        pairs = self._store.cross_seed_pairs
        if not injection.locks.take(info_hash) or not pairs.begin_attempt(
            item.hash, tracker, info_hash, self._wall_clock()
        ):
            raise _Stop("inject_failed")
        # Another process may have added it between the lookup and the claim.
        if self._client.get_by_hashes({info_hash}):
            pairs.clear_attempt(item.hash, tracker)
            raise _Stop("inject_failed")
        try:
            added = injection.add_paused(torrent, item.save_path, tagged=True)
        except (ValueError, ApiError) as exc:
            raise _Stop("inject_failed") from exc
        failure = injection.verify(added)
        if failure is not None:
            raise _Stop(cast("CrossSeedReason", failure))

    def _seed_first(self, info_hash: str) -> None:
        """Share the entry and wait for its first announce: the tracker refuses a torrent nobody seeds (step 7).

        An announce that fails does not stop the publication: the tracker judges.

        Raises:
            _Stop: The client would not start the entry.
        """
        try:
            self._client.resume(info_hash)
        except Exception as exc:  # noqa: BLE001 — an entry that cannot start seeds nothing
            raise _Stop("inject_failed") from exc
        deadline = self._clock() + _ANNOUNCE_WAIT_S
        while self._clock() < deadline:
            try:
                if self._client.announced(info_hash):
                    return
            except ApiError as exc:
                log.warning("acquire.publication.announce_unread", info_hash=info_hash, error=type(exc).__name__)
            self._sleep(_ANNOUNCE_POLL_S)
        log.info("acquire.publication.not_announced", info_hash=info_hash)

    def _stop(self, source: str, tracker: str, stop: _Stop) -> None:
        """End a publication that sent nothing: entry removed, pair told, row ``refused``, event.

        Args:
            source: The origin's info-hash.
            tracker: The tracker.
            stop: What the pair is told.
        """
        publication = self._publication(source, tracker)
        claimed = self._claimed(publication)
        # A removal the client refuses keeps the claim: the next pass does it and tells the pair.
        if claimed is None or self._remove(claimed):
            self._fail(publication, stop.reason, issue=stop.issue)
        self._store.publications.answered_refused(source, tracker, self._wall_clock())
        self._rejected(publication, stop.reason)

    # ------------------------------------------------------------------
    # Steps 10 and 11: the sending and its answer
    # ------------------------------------------------------------------

    def _sending(
        self,
        injection: CrossSeedInjection,
        publisher: TorrentPublisher,
        publication: Publication,
        source: str,
        tracker: str,
    ) -> PublicationResult:
        """Send, once, and write what came back (§ 2.6).

        Args:
            injection: The client side of the pass.
            publisher: The tracker's publisher.
            publication: Everything sent, the torrent included.
            source: The origin's info-hash.
            tracker: The tracker.

        Returns:
            What it ended in.
        """
        publications = self._store.publications
        try:
            published = publisher.send(publication)
        except Refused as exc:
            return self._not_online(source, tracker, words=exc.words or None)
        except RulesUnread:  # before ``NotSent``, which it is
            return self._not_online(source, tracker, issue="rules_unread")
        except NotSent:
            return self._not_online(source, tracker)
        except Exception as exc:  # noqa: BLE001 — ``Unanswered``, or anything unforeseen: it may be online
            log.warning("acquire.publication.unanswered", info_hash=source, tracker=tracker, error=type(exc).__name__)
            publications.unanswered(source, tracker)
            self._unanswered(injection, self._publication(source, tracker))
            # A tracker that can be asked by hash is asked at once: « it is there » ends the doubt (§ 2.6).
            return self._listed_by_hash(injection, publisher, source, tracker) or "unanswered"
        publications.answered_sent(
            source, tracker, self._wall_clock(), site_id=published.site_id, site_hash=published.info_hash or None
        )
        return self._complete(injection, self._publication(source, tracker))

    def _listed_by_hash(
        self, injection: CrossSeedInjection, publisher: TorrentPublisher, source: str, tracker: str
    ) -> PublicationResult | None:
        """Ask the tracker, by hash, about an unanswered publication, and finish it when it lists it (§ 2.6).

        Nothing is sent, and the search's quota is not spent. A tracker that cannot be asked, one that does not
        list it and one that fails to say prove nothing: the publication stays ``unanswered``, its entry sharing.

        Args:
            injection: The client side of the pass.
            publisher: The tracker's publisher.
            source: The origin's info-hash.
            tracker: The tracker.

        Returns:
            What finishing it ended in; ``None`` when nothing was learned.
        """
        publication = self._publication(source, tracker)
        if not isinstance(publisher, HashAsker) or publication.state != "unanswered" or publication.info_hash is None:
            return None
        try:
            found = publisher.ask_by_hash(publication.info_hash)
        except Exception as exc:  # noqa: BLE001 — whatever it raises, it says nothing of the publication
            log.warning("acquire.publication.hash_unasked", info_hash=source, tracker=tracker, error=type(exc).__name__)
            return None
        if found is None:
            return None
        if not self._secure(injection, publication):
            return "unfinished"
        self._store.publications.answered_sent(
            source, tracker, self._wall_clock(), site_id=found.site_id, site_hash=found.info_hash or None
        )
        return self._complete(injection, self._publication(source, tracker))

    def _not_online(
        self, source: str, tracker: str, *, words: str | None = None, issue: CrossSeedUploadIssue | None = None
    ) -> PublicationResult:
        """Write a publication the tracker does not have, and remove its entry.

        Args:
            source: The origin's info-hash.
            tracker: The tracker.
            words: The tracker's own, cleaned by its publisher.
            issue: Why TorrentMate sent nothing.

        Returns:
            ``refused``.
        """
        self._store.publications.answered_refused(source, tracker, self._wall_clock())
        publication = self._publication(source, tracker)
        claimed = self._claimed(publication)
        if claimed is None or self._remove(claimed):
            self._fail(publication, "publish_failed", issue=issue, words=words)
        self._rejected(publication, "publish_failed")
        return "refused"

    def _unanswered(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> None:
        """Keep the entry sharing, since it may be online, and tell the pair.

        Args:
            injection: The client side of the pass.
            publication: The ``unanswered`` publication.
        """
        claimed = self._claimed(publication)
        if claimed is not None:
            for entry in self._own(claimed):
                injection.resume_and_tag(entry.hash, entry.save_path)
        self._fail(publication, "publish_failed")
        self._rejected(publication, "publish_failed")

    # ------------------------------------------------------------------
    # Steps 10 and 11 of a draft: the saving and its answer
    # ------------------------------------------------------------------

    def _saving(self, keeper: DraftKeeper, publication: Publication, source: str, tracker: str) -> PublicationResult:
        """Save the draft, once, and write what came back (§ 2.13).

        No answer is not a question for the person: the list is read at once, and step 4 held that no other
        draft of this title was there.

        Args:
            keeper: The tracker's drafts.
            publication: Everything kept, the torrent included.
            source: The origin's info-hash.
            tracker: The tracker.

        Returns:
            What it ended in.
        """
        try:
            draft = keeper.save_draft(publication)
        except Refused as exc:
            return self._not_online(source, tracker, words=exc.words or None)
        except RulesUnread:  # before ``NotSent``, which it is
            return self._not_online(source, tracker, issue="rules_unread")
        except NotSent:
            return self._not_online(source, tracker)
        except Exception as exc:  # noqa: BLE001 — ``Unanswered``, or anything unforeseen: it may be kept
            log.warning("acquire.publication.draft_unanswered", info_hash=source, error=type(exc).__name__)
            drafts = self._drafts_of(keeper, tracker)
            if drafts is None:
                return self._kept(source, tracker, draft_id=None, seen=False)
            found = next((one for one in drafts if one.title == publication.title), None)
            if found is None:
                return self._not_online(source, tracker)
            return self._kept(source, tracker, draft_id=found.id, seen=True)
        draft_id = draft.id
        if draft_id is None:
            drafts = self._drafts_of(keeper, tracker) or ()
            draft_id = next((one.id for one in drafts if one.title == publication.title), None)
        return self._kept(source, tracker, draft_id=draft_id, seen=True)

    def _kept(self, source: str, tracker: str, *, draft_id: str | None, seen: bool) -> PublicationResult:
        """Write a sending that left a draft, or may have: the pair has no match and keeps its claim.

        Args:
            source: The origin's info-hash.
            tracker: The tracker.
            draft_id: The tracker's identifier, when something gave it.
            seen: The tracker took it or lists it; else it is ``draft_missing``.

        Returns:
            ``drafted`` or ``draft_missing``.
        """
        publications = self._store.publications
        publication = self._publication(source, tracker)
        with self._store.transaction():
            if seen:
                publications.drafted(source, tracker, draft_id=draft_id)
            else:
                publications.draft_missing(source, tracker, self._wall_clock())
            self._no_match(publication, shared=True)
        self._draft_changed(publication, "draft" if seen else "draft_missing")
        return "drafted" if seen else "draft_missing"

    def _left_saving(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> None:
        """Settle a saving a dead process left: listed it is a draft, else it is missing, never refused.

        The person may have published it meanwhile, so the entry keeps sharing.
        """
        source, tracker = publication.source_hash, publication.tracker
        claimed = self._claimed(publication)
        if claimed is not None:
            for entry in self._own(claimed):
                injection.resume_and_tag(entry.hash, entry.save_path)
        keeper = self._publishers.get(tracker)
        drafts = self._drafts_of(keeper, tracker) if isinstance(keeper, DraftKeeper) else None
        self._kept(source, tracker, draft_id=None, seen=_listed(publication, drafts or ()) is not None)

    def _missing(self, publication: CrossSeedPublication) -> None:
        """Write that a draft is not in its tracker's list; one already missing keeps its date."""
        if self._store.publications.draft_missing(publication.source_hash, publication.tracker, self._wall_clock()):
            self._draft_changed(publication, "draft_missing")

    def _dropped(self, source: str, tracker: str) -> None:
        """Write a draft that is gone and take its entry back: both acts are possible again.

        A removal the client refuses keeps the claim, and the next pass does it.
        """
        self._store.publications.answered_refused(source, tracker, self._wall_clock())
        publication = self._publication(source, tracker)
        claimed = self._claimed(publication)
        if claimed is None or self._remove(claimed):
            self._no_match(publication, shared=False)
        self._draft_changed(publication, "deleted")

    def _no_match(self, publication: CrossSeedPublication, *, shared: bool) -> None:
        """Write a draft's pair, or a deleted draft's: no match and no failure.

        A running pair, or another's attempt, is left as it is.

        Args:
            publication: The draft.
            shared: The draft's entry stays claimed.
        """
        pairs = self._store.cross_seed_pairs
        source, tracker = publication.source_hash, publication.tracker
        claimed = self._claimed(publication)
        with self._store.transaction():
            pairs.write_outcome(source, tracker, state="noMatch", at=self._wall_clock(), keep_claim=claimed is None)
            if shared and claimed is not None:
                pairs.begin_attempt(source, tracker, claimed, self._wall_clock())

    def _draft_changed(
        self, publication: CrossSeedPublication, status: Literal["draft", "draft_missing", "deleted"]
    ) -> None:
        """Say what a draft became, so that an open page reads it."""
        self._event_bus.emit(
            CrossSeedDraftChanged(info_hash=publication.source_hash, tracker=publication.tracker, status=status)
        )

    def _drafts_of(self, keeper: DraftKeeper, tracker: str) -> tuple[Draft, ...] | None:
        """Return the tracker's list, ``None`` when it is unread: it then proves nothing."""
        try:
            return keeper.drafts()
        except Exception as exc:  # noqa: BLE001 — whatever went wrong, the list is not read
            log.warning("acquire.publication.drafts_unread", tracker=tracker, error=type(exc).__name__)
            return None

    # ------------------------------------------------------------------
    # Steps 12 and 13: the tracker has it
    # ------------------------------------------------------------------

    def _complete(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> PublicationResult:
        """Give a publication the tracker took its running pair, from step 12 on.

        Args:
            injection: The client side of the pass.
            publication: A ``sent`` or ``listed`` publication.

        Returns:
            ``published``, ``unfinished``, or ``nothing`` for a pair excluded or switched off since. A draft
            the person published is finished all the same, its pair left without match.
        """
        source, tracker = publication.source_hash, publication.tracker
        # A draft they published is online in their name: an exclusion or a switch takes nothing back from
        # it, it only keeps the pair from running.
        by_hand = publication.draft_at is not None
        cause = None if by_hand else injection.stop_cause(source, tracker, self._read_config())
        if cause is not None:
            return self._leave_stopped(injection, publication, cause)
        self._claim(injection, publication)
        try:
            entry_hash = self._site_entry(injection, publication)
        except _Later:
            return "unfinished"
        publication = self._publication(source, tracker)  # which may have learnt the tracker's hash
        entry = None if entry_hash is None else next(iter(self._own(entry_hash)), None)
        if entry is None or entry.progress < 1.0:
            self._fail(publication, "inject_failed")
            self._rejected(publication, "inject_failed")
            return "unfinished"

        owed = self._owe(injection, publication, entry)
        # Published: it must be seeded, whatever the write of its obligation said.
        injection.resume_and_tag(entry.hash, entry.save_path)
        if not owed:
            self._fail(publication, "obligation_write_failed")
            self._rejected(publication, "obligation_write_failed")
            return "unfinished"
        # Ours, replaced, goes before the pair is active: afterwards nothing would name it.
        if entry.hash != publication.info_hash and publication.info_hash is not None:
            if not self._remove(publication.info_hash):
                return "unfinished"
        cause = injection.stop_cause(source, tracker, self._read_config())
        if cause is None:
            written = self._store.cross_seed_pairs.write_outcome(
                source,
                tracker,
                state="active",
                at=self._wall_clock(),
                candidate=publication.title,
                via="upload",
                entry_hash=entry.hash,
                keep_claim=self._claimed(publication) is None,
            )
            if not written:
                return "nothing"
        elif by_hand:
            self._no_match(publication, shared=False)
        else:
            return self._leave_stopped(injection, publication, cause)
        self._event_bus.emit(
            CrossSeedInjected(
                info_hash=entry.hash,
                tracker=tracker,
                source_tracker=tracker,
                source_hash=source,
                save_path=entry.save_path,
            )
        )
        return "published"

    def _owe(self, injection: CrossSeedInjection, publication: CrossSeedPublication, entry: TorrentItem) -> bool:
        """Write the seed obligation of a published entry, on the files it shares with its origin.

        Returns:
            ``False`` when it could not be written.
        """
        source = publication.source_hash
        shared = next(iter(self._client.get_by_hashes({source})), None) or entry
        dispatched_path = str(shared.content_path) if shared.content_path else shared.save_path
        return injection.owe(entry.hash, publication.tracker, source, dispatched_path)

    def _secure(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> bool:
        """Make it safe to record that the tracker has a publication: a death afterwards loses nothing.

        A pair to be finished is claimed, so that the next pass finishes it. One that may not run, excluded
        or switched off, is not claimed: what is online keeps its entry (§ 2.13). No pass then finds it, so
        the entry is owed here, and left sharing, the pair as it is. Such a draft is finished whole all the
        same. A claim still held there is the settlement of a sending with no answer that was cut short:
        it is ended first, an exclusion taking nothing from that publication (§ 2.13).

        Args:
            injection: The client side of the pass.
            publication: A publication about to be written ``sent``.

        Returns:
            ``False`` when the entry is held or that obligation could not be written: nothing is then to be
            recorded.
        """
        if injection.stop_cause(publication.source_hash, publication.tracker, self._read_config()) is None:
            self._claim(injection, publication)
            return True
        ours = publication.info_hash
        if publication.draft_at is not None or ours is None:
            return True
        if not injection.locks.take(ours):
            return False
        if self._claimed(publication) is not None:
            self._unanswered(injection, publication)  # which releases it
        entry = next(iter(self._own(ours)), None)
        if entry is None:
            return True
        if not self._owe(injection, publication, entry):
            return False
        if entry.progress >= 1.0:
            injection.resume_and_tag(entry.hash, entry.save_path)
        return True

    def _leave_stopped(
        self, injection: CrossSeedInjection, publication: CrossSeedPublication, cause: CrossSeedStopCause
    ) -> PublicationResult:
        """Honour an exclusion or a switch off met while the publication was finished.

        K6 takes the claimed entry back.

        Returns:
            ``nothing``.
        """
        claimed, ours = self._claimed(publication), publication.info_hash
        if claimed is None:
            return "nothing"
        # Ours may still be beside the tracker's torrent added here.
        if claimed != ours and ours is not None and not self._remove(ours):
            return "nothing"
        _, moved = lookup_scoped(self._client, {claimed}, self._read_config().torrent.active_scope())
        if moved:
            return "nothing"  # another instance's now: never removed from here, its claim kept while it is there
        injection.withdraw(publication.source_hash, publication.tracker, claimed, True, cause)
        return "nothing"

    def _site_entry(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> str | None:
        """Take the tracker's own torrent in place of ours, when it rewrote it (step 12).

        Its files and piece size are compared with ours; the client's check compares its pieces with
        the files ours were read from. A torrent of that hash the client held before this publication
        claimed it is somebody's: it is never taken.

        Args:
            injection: The client side of the pass.
            publication: A publication the tracker took.

        Returns:
            The hash of the entry serving the publication, ``None`` when the site's torrent cannot be
            taken.

        Raises:
            _Later: A torrent added here is not kept and the client would not remove it.
        """
        ours, theirs = publication.info_hash, publication.site_hash
        if ours is None:
            return None
        if theirs == ours:
            return ours
        if theirs is not None and self._claimed(publication) == theirs:
            added, moved = lookup_scoped(self._client, {theirs}, self._read_config().torrent.active_scope())
            if moved:
                return None  # another instance's now: nothing to check, and it is still there
            if added:  # by a pass that did not end, its files compared before the claim moved
                return self._checked(injection, theirs)
        publisher = self._publishers.get(publication.tracker)
        data: bytes | None = None
        if publisher is not None:
            try:
                data = publisher.fetch(Published(site_id=publication.site_id, info_hash=theirs))
            except NotImplementedError:
                data = None
            except Exception as exc:  # noqa: BLE001 — a download that failed is tried again by a gesture
                log.warning("acquire.publication.fetch_failed", info_hash=ours, error=type(exc).__name__)
                return None
        if data is None:
            # No torrent of the site's own: ours is the one, unless its answer named another.
            return ours if theirs is None else None
        try:
            site = _bencode_info_hash(data)
            layout = parse_torrent_layout(data)
        except ValueError:
            return None
        if site == ours:
            return ours
        held = next(iter(self._client.get_by_hashes({ours})), None)
        if held is None or (theirs is not None and site != theirs):
            return None
        name, relative, _folder = _torrent_layout(self._client.list_files(ours))
        piece_size = self._client.properties(ours).get("piece_size")
        if (layout.name, layout.piece_length, sorted(layout.files)) != (name, piece_size, sorted(relative)):
            log.warning("acquire.publication.site_torrent_differs", info_hash=ours, site_hash=site)
            return None
        if theirs is None:
            self._store.publications.site_hashed(publication.source_hash, publication.tracker, site)
        publication = self._publication(publication.source_hash, publication.tracker)
        if self._claimed(publication) != site:
            if self._client.get_by_hashes({site}):
                return None
            if injection.scope_refusal(held.save_path, site) is not None or not injection.locks.take(site):
                return None
            # The claim moves before the add: what a dead process leaves is only ever ours.
            if not self._move_claim(publication, site):
                return None
            if self._client.get_by_hashes({site}):  # added by another between the lookup and the claim
                with self._store.transaction():
                    self._store.cross_seed_pairs.clear_attempt(publication.source_hash, publication.tracker)
                    self._fail(publication, "inject_failed")
                return None
        if not self._client.get_by_hashes({site}):
            try:
                injection.add_paused(data, held.save_path, tagged=True)
            except (ValueError, ApiError) as exc:
                log.warning("acquire.publication.site_inject_failed", info_hash=ours, error=type(exc).__name__)
                # The client may have taken it all the same.
                if not self._remove(site):
                    raise _Later from exc
                return None
        return self._checked(injection, site)

    def _checked(self, injection: CrossSeedInjection, site: str) -> str | None:
        """Have the client check the tracker's torrent added here, and remove it when it does not hold.

        Returns:
            The hash, ``None`` once the entry is removed.

        Raises:
            _Later: The client would not remove it.
        """
        if injection.verify(site) is None:
            return site
        if not self._remove(site):
            raise _Later
        return None

    def _claim(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> None:
        """Claim our entry while the publication is finished, so that a pass that dies is finished by the next.

        A running pair, or one already claimed, is left as it is.

        Args:
            injection: The client side of the pass.
            publication: A publication the tracker took, or may have.
        """
        pairs = self._store.cross_seed_pairs
        pair = pairs.get(publication.source_hash, publication.tracker)
        if pair is not None and (pair.state == "active" or pair.attempt_hash is not None):
            return
        if publication.info_hash is not None and injection.locks.take(publication.info_hash):
            pairs.begin_attempt(publication.source_hash, publication.tracker, publication.info_hash, self._wall_clock())

    def _move_claim(self, publication: CrossSeedPublication, site: str) -> bool:
        """Move the publication's claim to the tracker's hash.

        Returns:
            ``False`` when the pair is claimed by another, or another pair claims that hash.
        """
        source, tracker = publication.source_hash, publication.tracker
        pairs = self._store.cross_seed_pairs
        pair = pairs.get(source, tracker)
        if pair is not None and pair.attempt_hash is not None and self._claimed(publication) is None:
            return False
        try:
            with self._store.transaction():
                pairs.clear_attempt(source, tracker)
                if not pairs.begin_attempt(source, tracker, site, self._wall_clock()):
                    raise _Taken  # rolled back: our claim stays until the failure is written
        except _Taken:
            return False
        return True

    # ------------------------------------------------------------------
    # What a dead process left (§ 2.9)
    # ------------------------------------------------------------------

    def _settle_one(self, injection: CrossSeedInjection, publication: CrossSeedPublication) -> None:
        """Settle one publication whose lock this pass holds.

        Args:
            injection: The client side of the pass.
            publication: The publication as it is now.
        """
        source, tracker = publication.source_hash, publication.tracker
        if publication.state == "prepared":
            self._stop(source, tracker, _Stop(issue="interrupted"))
            return
        if publication.state == "sending":
            if publication.act == "draft":
                self._left_saving(injection, publication)
                return
            self._store.publications.unanswered(source, tracker)
            self._unanswered(injection, self._publication(source, tracker))
            return
        # A draft's claim is its living entry: only the list and the person's gestures move it.
        if publication.state in _DRAFT_STATES:
            return
        claimed = self._claimed(publication)
        if claimed is None:
            return
        if publication.state == "unanswered":
            self._unanswered(injection, publication)
        elif publication.state != "refused":
            self._complete(injection, publication)
        elif self._remove(claimed):
            # ``draft_at`` says a draft that is gone, which is no failure; ``sent_at`` says whether the
            # tracker refused it or nothing was ever sent.
            if publication.draft_at is not None:
                self._no_match(publication, shared=False)
            elif publication.sent_at is None:
                self._fail(publication, "creation_failed", issue="interrupted")
                self._rejected(publication, "creation_failed")
            else:
                self._fail(publication, "publish_failed")
                self._rejected(publication, "publish_failed")

    # ------------------------------------------------------------------
    # Small reads and writes
    # ------------------------------------------------------------------

    def _publication(self, source: str, tracker: str) -> CrossSeedPublication:
        """Return the publication as it is now; the caller knows there is one."""
        publication = self._store.publications.get(source, tracker)
        assert publication is not None  # noqa: S101 — a row is never deleted
        return publication

    def _claimed(self, publication: CrossSeedPublication) -> str | None:
        """Return the hash of this publication the pair still claims, ``None`` when it claims none."""
        pair = self._store.cross_seed_pairs.get(publication.source_hash, publication.tracker)
        if pair is None or pair.attempt_hash is None:
            return None
        return pair.attempt_hash if pair.attempt_hash in (publication.info_hash, publication.site_hash) else None

    def _own(self, info_hash: str) -> list[TorrentItem]:
        """Return the entry of that hash if it is this instance's: another's is never resumed nor tagged."""
        own, _foreign = lookup_scoped(self._client, {info_hash}, self._read_config().torrent.active_scope())
        return own

    def _remove(self, info_hash: str) -> bool:
        """Remove an entry of this publication, without its files.

        Args:
            info_hash: A hash the publication recorded.

        Returns:
            ``False`` when the client did not answer or would not remove it.
        """
        try:
            own, _foreign = lookup_scoped(self._client, {info_hash}, self._read_config().torrent.active_scope())
            if own:
                self._client.delete(info_hash, delete_files=False)
        except Exception as exc:  # noqa: BLE001 — the claim stays, the next pass removes it
            log.warning("acquire.publication.remove_failed", info_hash=info_hash, error=type(exc).__name__)
            return False
        return True

    def _fail(
        self,
        publication: CrossSeedPublication,
        reason: CrossSeedReason,
        *,
        issue: CrossSeedUploadIssue | None = None,
        words: str | None = None,
    ) -> None:
        """Write a pair's failure.

        It replaces the publication's own claim; a running pair, or another's attempt, is left as it is. A
        claim on the tracker's torrent stays while the client holds that entry: nothing else says it is
        ours.
        """
        pairs = self._store.cross_seed_pairs
        source, tracker = publication.source_hash, publication.tracker
        claimed = self._claimed(publication)
        kept = None
        if claimed is not None and claimed != publication.info_hash and self._client.get_by_hashes({claimed}):
            kept = claimed
        pair = pairs.get(source, tracker)
        if pair is not None and pair.state == "active":
            # Made active since the claim: our claim goes, its entry is the one that runs.
            if claimed is not None and kept is None:
                pairs.clear_attempt(source, tracker)
            return
        with self._store.transaction():
            pairs.write_outcome(
                source,
                tracker,
                state="error",
                at=self._wall_clock(),
                reason=reason,
                candidate=publication.title,
                via="upload",
                tracker_reason=words,
                upload_issue=issue,
                keep_claim=claimed is None,
            )
            if kept is not None:
                pairs.begin_attempt(source, tracker, kept, self._wall_clock())

    def _rejected(self, publication: CrossSeedPublication, reason: CrossSeedReason) -> None:
        """Say a publication's failure, so that an open page leaves « en file ».

        One the tracker took is not named: it is online, and a named failure is pushed as nothing published.
        """
        taken = publication.state in ("sent", "listed")
        self._event_bus.emit(
            CrossSeedRejected(
                info_hash=publication.info_hash or "unknown",
                tracker=publication.tracker,
                reason=reason,
                source_hash=publication.source_hash,
                publication=None if taken else publication.prepared_at,
                origin_tracker=self._origin_tracker(publication.source_hash),
            )
        )

    def _origin_tracker(self, source: str) -> str | None:
        """Return the tracker the origin runs on, ``None`` when nothing says it or the client is silent."""
        try:
            item = next(iter(self._client.get_by_hashes({source})), None)
            return None if item is None else EntryTracker(self._read_config()).of(item)
        except Exception as exc:  # noqa: BLE001 — it only aims a link: the failure is said all the same
            log.warning("acquire.publication.origin_tracker_unread", info_hash=source, error=type(exc).__name__)
            return None
