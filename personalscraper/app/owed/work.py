"""One pass over what the library's media miss: find it, try what is due, keep the dates.

It also gives a filed film, or a season, whose poster Plex cannot find by its name one it can
(:mod:`~personalscraper.scraper.found_poster`), and an episode the image Plex does not show
(:mod:`~personalscraper.app.owed.episode_images`).

A pass never works beside a filing, a correction or a deletion of the same folder: it holds the folder's tunnel lock
and its library lock during a try, and makes none while a writer of the library runs. A source that refuses this
machine closes its lane for every medium and no try is spent.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Final

from personalscraper.app.library.listing import resolve_media_folder
from personalscraper.app.owed.episode_images import EpisodeImages
from personalscraper.app.owed.events import OwedTried
from personalscraper.app.owed.model import (
    DAY_S,
    HOUR_S,
    NEW_FOR_S,
    TAKEN_EARLY_S,
    Attempt,
    Cause,
    Outcome,
    OwedContext,
    OwedKind,
    OwedMedium,
    first_try,
    medium_keys,
)
from personalscraper.app.store.owed_repository import ClosedLane, OwedRepository, OwedRow
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.image_file import PlaceKept
from personalscraper.core.sqlite import SqliteLockError
from personalscraper.indexer.library_view import MEDIA_FOLDER_DEPTH, IndexItem, LibraryIndex, LibraryReader
from personalscraper.lock import (
    FolderBusy,
    acquire_tunnel_lock,
    library_folder_lock,
    release_tunnel_lock,
    tunnel_locks_dir_for,
)
from personalscraper.logger import get_logger
from personalscraper.owed import PLEX_ITSELF, POSTER_REFUSED, POSTER_UNTOLD
from personalscraper.scraper.found_poster import (
    gave_season_poster,
    give_found_poster,
    give_found_season_posters,
    misses_poster,
)
from personalscraper.written_files import media_named_by

__all__ = ["OwedWork"]

log = get_logger("app.owed")

#: How often the whole library is looked at; what was just filed is looked at by every pass.
_LOOK_EVERY_S: Final = DAY_S
#: How long what a filing noted waits for its medium, or for the episodes it noted, to be in the library.
_FILED_WITHIN_S: Final = 7 * DAY_S
#: How long a refused lane stays closed, by the refusals in a row.
_LANE_WAITS_S: Final = (HOUR_S, 3 * HOUR_S, 6 * HOUR_S, 12 * HOUR_S, DAY_S)
#: No try starts later in a pass, so that a pass ends before the next one's time.
_PASS_S: Final = 30 * 60.0
#: The name the daily look at the films' posters is remembered under, beside those of the kinds.
_POSTER_NAMES: Final = "poster_names"
#: How many posters a pass names for Plex, and the wait after each: Plex reads the film again, and asks its own sources.
_POSTERS_A_PASS: Final = 20
_POSTER_PAUSE_S: Final = 5.0
#: How long Plex is left before it is told again of a poster it did not take the word of; the last one for good.
_UNTOLD_WAITS_S: Final = (HOUR_S, 3 * HOUR_S, 12 * HOUR_S, DAY_S)

_Media = Mapping[str, IndexItem]


def _disk_of(folder: Path) -> Path:
    """The disk a medium's folder is on.

    Args:
        folder: It.

    Returns:
        The disk's root: the folder's name is the category's and its own.
    """
    return folder.parents[MEDIA_FOLDER_DEPTH - 1]


def _names_another(medium: OwedMedium) -> bool:
    """Whether a folder was corrected into another medium since the index read it: its own sheet says whose it is.

    Args:
        medium: The medium the index gives it to.

    Returns:
        Whether it was.
    """
    named = media_named_by(medium.folder)
    return bool(named) and named.isdisjoint(medium.keys)


class OwedWork:
    """The pass, over the store and the index of one environment."""

    def __init__(
        self,
        *,
        owed: OwedRepository,
        index: LibraryIndex,
        kinds: Sequence[OwedKind],
        context: OwedContext,
        writer_runs: Callable[[], bool],
        told_plex: Callable[[Path], bool],
        episode_images: EpisodeImages | None = None,
        plex_answers: Callable[[], bool] = lambda: True,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Hold what a pass uses; nothing is read yet.

        Args:
            owed: What is owed.
            index: The library.
            kinds: The kinds known.
            context: What a try may use.
            writer_runs: Whether a writer of the library runs now.
            told_plex: Tells Plex that a folder changed, and says whether it took it.
            episode_images: Gives the episodes their image in Plex; ``None`` where there is no Plex.
            plex_answers: Whether there is a Plex, and it can be told now.
            clock: The epoch clock.
            sleep: Waits between two tries.
        """
        config = context.config
        self._owed = owed
        self._index = index
        self._kinds = tuple(kind for kind in kinds if kind.enabled(config))
        self._context = context
        self._config = config
        self._data_dir = Path(config.paths.data_dir)
        self._writer_runs = writer_runs
        self._told_plex = told_plex
        self._episode_images = episode_images
        self._plex_answers = plex_answers
        self._clock = clock
        self._sleep = sleep
        self._started = 0.0

    def run(self) -> dict[str, int]:
        """Make one pass.

        Returns:
            How many things were found missing, tried, obtained, and are still owed; of how many films Plex was
            told that it can read their poster, when it was, and for how many episodes it now shows the folder's
            image, or did not keep it.

        Raises:
            IndexUnavailable: The library's index cannot be read.
        """
        started = self._started = self._clock()
        tally: Counter[str] = Counter(found=0, tried=0, obtained=0)
        with self._index.reader() as reader:
            media: dict[str, IndexItem] = {}
            for item in reader.live_items():
                for key in medium_keys(item.kind, dict(item.ids)):
                    media.setdefault(key, item)
            self._drop_the_gone(media, reader)
            if told := self._show_posters(reader, media):
                tally["posters_for_plex"] = told
            if self._episode_images is not None and self._plex_answers():
                shows = {item.item_id: item for item in media.values() if item.kind == "show"}
                tally.update(self._episode_images.run(shows.values(), partial(self._filed, reader), self._held_for))
            for kind in self._kinds:
                tally["found"] += self._look(kind, reader, media)
            for kind in self._kinds:
                self._try_due(kind, reader, media, started, tally)
        kinds = {kind.id.value for kind in self._kinds}
        tally["still_owed"] = sum(row.kind in kinds and row.next_try is not None for row in self._owed.rows())
        log.info("owed.pass_done", **tally)
        return dict(tally)

    # ------------------------------------------------------------------ what is missing

    def _drop_the_gone(self, media: _Media, reader: LibraryReader) -> None:
        """Forget what is owed to a medium the library holds no more: deleted, or corrected into another.

        An index that lists nothing proves nothing. What a filing just noted waits for its medium, unless the medium
        left the index since: what it was owed goes with it.

        Args:
            media: The library's media.
            reader: The open index.
        """
        if not media:
            return
        gone = [row for row in self._owed.rows() if row.medium not in media and row.medium != PLEX_ITSELF]
        if not gone:
            return
        filed_since = self._clock() - _FILED_WITHIN_S
        left: dict[str, float] = {}
        for kind, ids, at in reader.items_removed():
            for key in medium_keys("show" if kind == "show" else "movie", dict(ids)):
                left[key] = max(at, left.get(key, 0.0))
        for row in gone:
            if row.since < filed_since or left.get(row.medium, -1.0) >= row.since:
                self._owed.forget(row.medium, row.kind)
                log.info("owed.medium_gone", medium=row.medium, kind=row.kind)

    def _look(self, kind: OwedKind, reader: LibraryReader, media: _Media) -> int:
        """Find the media that miss something, and forget what is there now.

        Args:
            kind: What.
            reader: The open index.
            media: The library's media.

        Returns:
            How many were found.
        """
        if kind.lacks is None:
            return 0
        now = self._clock()
        looked = self._owed.looked_at(kind.id)
        whole = looked is None or now - looked >= _LOOK_EVERY_S
        owed = {row.medium: row for row in self._owed.rows() if row.kind == kind.id}
        found = 0
        for item in {item.item_id: item for item in media.values()}.values():
            if not whole and item.known_since < now - _LOOK_EVERY_S:
                continue
            medium = self._filed(reader, item)
            if medium is None:
                continue
            lacks = kind.lacks(self._config, medium)
            rows = [owed[key] for key in medium.keys if key in owed]
            if lacks is False:
                for row in rows:
                    self._owed.forget(row.medium, row.kind)
            elif lacks and not rows:
                backlog = now - item.known_since > NEW_FOR_S
                self._owed.save(
                    OwedRow(medium.keys[0], kind.id, now, backlog=backlog, next_try=first_try(item.known_since, now))
                )
                found += 1
        if whole:
            self._owed.looked(kind.id, now)
        return found

    def _show_posters(self, reader: LibraryReader, media: _Media) -> int:
        """Give the films and the seasons whose poster Plex cannot find one it can, a few a pass, and tell Plex of each.

        THE WORD TO PLEX IS OWED BEFORE THE POSTER IS WRITTEN: the folder shows nothing missing any more after it, and
        Plex may go away, or the process stop, before it is told. It is owed until Plex takes it.

        Args:
            reader: The open index.
            media: The library's media.

        Returns:
            How many Plex was told of.
        """
        if not self._plex_answers():
            log.info("owed.posters_wait_for_plex")
            return 0
        room = _POSTERS_A_PASS - len(self._untold())
        if room > 0:
            self._name_posters(reader, media, room)
        told = 0
        for row in self._untold()[:_POSTERS_A_PASS]:
            item = media.get(row.medium)
            medium = self._filed(reader, item) if item is not None else None
            if medium is None:
                continue
            try:
                show = medium.item.kind == "show"
                # A show may miss one season's still, and have another's to tell of.
                if misses_poster(medium.folder, show=show) and not (show and gave_season_poster(medium.folder)):
                    # The disk refused it after the word was owed, or a person took it away.
                    self._owed.forget(row.medium, row.kind)
                    continue
            except OSError as exc:
                log.warning("owed.poster_unread", folder=medium.folder.name, error=str(exc))
                continue
            if self._told_plex(medium.folder):
                self._owed.forget(row.medium, row.kind)
                told += 1
                self._sleep(_POSTER_PAUSE_S)
                continue
            wait = _UNTOLD_WAITS_S[min(row.attempts, len(_UNTOLD_WAITS_S) - 1)]
            now = self._clock()
            self._owed.save(
                replace(
                    row,
                    attempts=row.attempts + 1,
                    last_try=now,
                    next_try=self._started + wait,
                    failing_since=row.failing_since or now,
                )
            )
            log.warning("owed.poster_untold", folder=medium.folder.name, attempts=row.attempts + 1)
        return told

    def _untold(self) -> list[OwedRow]:
        """The media whose poster Plex is to be told of now.

        Returns:
            Their rows, the one that waited longest first.
        """
        due = self._clock() + TAKEN_EARLY_S
        return [
            row
            for row in self._owed.rows()
            if row.kind == POSTER_UNTOLD and row.next_try is not None and row.next_try <= due
        ]

    def _name_posters(self, reader: LibraryReader, media: _Media, most: int) -> None:
        """Write the posters Plex can find, what it is told of them being owed first.

        Every medium is looked at once a day, one just filed by every pass; a look cut short goes on at the next one.

        Args:
            reader: The open index.
            media: The library's media.
            most: How many are written.
        """
        now = self._clock()
        looked = self._owed.looked_at(_POSTER_NAMES)
        whole = looked is None or now - looked >= _LOOK_EVERY_S
        named, ended = 0, True
        # Said once: a disk that refuses a poster does so at each look.
        refused = {row.medium for row in self._owed.rows() if row.kind == POSTER_REFUSED}
        for item in {item.item_id: item for item in media.values()}.values():
            if not whole and item.known_since < now - _LOOK_EVERY_S:
                continue
            medium = self._filed(reader, item)
            if medium is None:
                continue
            if named >= most:
                ended = False
                break
            try:
                named += self._name_poster(medium, refused)
            except FolderBusy:
                # One corrected since into another medium waits for the index, not for this pass.
                ended = ended and _names_another(medium)
        if whole and ended:
            self._owed.looked(_POSTER_NAMES, now)

    def _name_poster(self, medium: OwedMedium, refused: Collection[str]) -> bool:
        """Write the posters of one medium under the names Plex finds.

        Args:
            medium: The medium.
            refused: The media whose disk refused theirs at an earlier look, which was said then.

        Returns:
            Whether one was written: Plex is owed the word of it, and of nothing else.

        Raises:
            FolderBusy: As :meth:`_held_for` does.
        """
        key, before = medium.keys[0], list[OwedRow | None]()
        give = give_found_season_posters if medium.item.kind == "show" else give_found_poster
        written = False
        try:
            assert_all_within_sandbox(self._config, medium.folder)
            written = bool(give(medium.folder, holding=partial(self._owing_the_word, medium, before)))
        except (OSError, PlaceKept, SandboxGuardError) as exc:
            if key not in refused:
                self._owed.save(OwedRow(key, POSTER_REFUSED, self._clock(), detail=str(exc)))
                log.warning("owed.poster_not_named", folder=medium.folder.name, error=str(exc))
        else:
            if key in refused:
                self._owed.forget(key, POSTER_REFUSED)
        if before and not written:
            self._take_the_word_back(medium, before[0])
        return written

    def _take_the_word_back(self, medium: OwedMedium, before: OwedRow | None) -> None:
        """Owe Plex nothing of a poster that was not written, but what it was owed already.

        Args:
            medium: The medium, its word owed before the write.
            before: The word it was owed until then.
        """
        if before is None:
            self._owed.forget(medium.keys[0], POSTER_UNTOLD)
        else:
            self._owed.save(before)

    @contextmanager
    def _owing_the_word(self, medium: OwedMedium, before: list[OwedRow | None]) -> Iterator[None]:
        """Hold a medium's folder for its poster, Plex being owed the word of it from before it is written.

        Args:
            medium: The medium.
            before: Receives the word it was owed already, or ``None``.

        Yields:
            Nothing.

        Raises:
            FolderBusy: As :meth:`_held_for` does.
        """
        with self._held_for(medium):
            now = self._clock()
            rows = self._owed.rows([medium.keys[0]])
            before.append(next((row for row in rows if row.kind == POSTER_UNTOLD), None))
            self._owed.save(OwedRow(medium.keys[0], POSTER_UNTOLD, now, next_try=now))
            yield

    def _filed(self, reader: LibraryReader, item: IndexItem) -> OwedMedium | None:
        """Where a medium is filed.

        Args:
            reader: The open index.
            item: Its row.

        Returns:
            It; ``None`` when no folder of it can be reached.
        """
        for mount_path, name in reader.mounted_media_folders(item.item_id):
            if resolve_media_folder(mount_path, name) is not None:
                # The path as the index spells it: the locks and Plex know the folder by it.
                return OwedMedium(medium_keys(item.kind, dict(item.ids)), item, Path(mount_path) / name)
        return None

    # ------------------------------------------------------------------ the tries

    def _try_due(
        self, kind: OwedKind, reader: LibraryReader, media: _Media, started: float, tally: Counter[str]
    ) -> None:
        """Try what is due of one kind: a few, spaced, the media just filed first.

        Args:
            kind: What.
            reader: The open index.
            media: The library's media.
            started: When the pass started.
            tally: The pass's figures.
        """
        made = of_backlog = tried = 0
        full: set[Path] = set()
        for row in self._in_turn(kind):
            if made >= kind.per_run or self._clock() - started > _PASS_S:
                return
            if row.backlog and of_backlog >= kind.backlog_per_run:
                continue
            medium = self._due(kind, row, reader, media, full)
            if medium is None:
                continue
            if tried:
                self._sleep(kind.pause_s)
            attempt = self._try(kind, medium)
            log.info("owed.tried", medium=row.medium, kind=row.kind, outcome=attempt.outcome, detail=attempt.detail)
            if self._given_up(row, attempt) or attempt.outcome is Outcome.BUSY:
                continue
            tried += 1
            if attempt.outcome is not Outcome.BLOCKED:
                # One its own disk refuses gives its place to the next.
                made += 1
                of_backlog += row.backlog
            elif attempt.disk_full:
                full.add(_disk_of(medium.folder))
            tally["tried"] += 1
            tally["obtained"] += attempt.outcome is Outcome.OBTAINED
            self._settle(kind, row, attempt)
            # A sheet left open says what is there now, or when it is asked for again.
            self._context.event_bus.emit(
                OwedTried(medium=row.medium, kind=kind.id.value, outcome=attempt.outcome.value)
            )
            if attempt.outcome is Outcome.REFUSED:
                return

    def _given_up(self, row: OwedRow, attempt: Attempt) -> bool:
        """Forget what is owed to files that were never filed.

        Args:
            row: What is owed.
            attempt: What a try gave.

        Returns:
            Whether it was: a filing is waited for no longer than this.
        """
        if not attempt.unfiled or self._clock() - row.since <= _FILED_WITHIN_S:
            return False
        self._owed.forget(row.medium, row.kind)
        return True

    def _due(
        self, kind: OwedKind, row: OwedRow, reader: LibraryReader, media: _Media, full: Collection[Path]
    ) -> OwedMedium | None:
        """The medium of a row whose time has come.

        Args:
            kind: What is tried.
            row: The row, of any kind.
            reader: The open index.
            media: The library's media.
            full: The disks that had no room in this pass.

        Returns:
            It, going on where its last try stopped; ``None`` when it is of another kind, not due, on a full disk, or
            its folder cannot be reached.
        """
        if row.kind != kind.id or row.next_try is None or row.next_try - TAKEN_EARLY_S > self._clock():
            return None
        item = media.get(row.medium)
        medium = self._filed(reader, item) if item is not None else None
        if medium is None or _disk_of(medium.folder) in full:
            return None
        return replace(medium, progress=row.progress)

    def _in_turn(self, kind: OwedKind) -> list[OwedRow]:
        """What is owed, in the order it is tried.

        Args:
            kind: What is tried.

        Returns:
            Every row, the media just filed first; none while the kind's source refuses. After a refusal, the media that
            met it come last: one that its source always refuses (an age limit reads as a bot check) never keeps the
            lane closed for the others.
        """
        lane = self._owed.lanes().get(kind.lane)
        if lane is not None and lane.closed_until > self._clock():
            log.info("owed.lane_closed", lane=kind.lane, until=lane.closed_until)
            return []
        rows = self._owed.rows()
        if lane is not None:
            since = lane.refused_since
            rows.sort(key=lambda row: row.last_try if row.last_try and row.last_try >= since else 0.0)
        return rows

    def _try(self, kind: OwedKind, medium: OwedMedium) -> Attempt:
        """Try one thing, the medium's folder held, or held by the kind itself for each of its writes.

        Args:
            kind: What.
            medium: The medium.

        Returns:
            What it gave; an error of the kind's own is a failed try, never the end of the pass.
        """
        if not kind.holds_folder:
            # Nothing is asked of a provider for a folder a filing is at work on.
            try:
                with self._held_for(medium):
                    pass
            except FolderBusy as exc:
                return Attempt(Outcome.BUSY, str(exc))
        with self._holding(medium.folder) if kind.holds_folder else nullcontext(True) as held:
            if not held:
                return Attempt(Outcome.BUSY, "the folder is in use")
            if _names_another(medium):
                return Attempt(Outcome.BUSY, "the folder names another medium")
            # One medium's error must not stop the others.
            try:
                if kind.lacks is not None and kind.lacks(self._config, medium) is False:
                    return Attempt(Outcome.OBTAINED)
                attempt = kind.obtain(replace(self._context, holding=lambda: self._held_for(medium)), medium)
            except Exception as exc:
                log.warning("owed.try_failed", medium=medium.keys[0], kind=kind.id, exc_info=True)
                return Attempt(Outcome.FAILED, f"{type(exc).__name__}: {exc}")
        if attempt.outcome is Outcome.OBTAINED or attempt.came:
            self._told_plex(medium.folder)
        return attempt

    @contextmanager
    def _held_for(self, medium: OwedMedium) -> Iterator[None]:
        """Hold a medium's folder for one write, without waiting for it.

        Args:
            medium: The medium.

        Yields:
            Nothing: the folder is held, and still the medium's.

        Raises:
            FolderBusy: Another work holds it, it went away, or it names another medium now.
        """
        with self._holding(medium.folder) as held:
            if not held:
                raise FolderBusy("the folder is in use")
            if not medium.folder.is_dir():
                # Deleted since: a write would make it again.
                raise FolderBusy("the folder is not there")
            if _names_another(medium):
                raise FolderBusy("the folder names another medium")
            yield

    @contextmanager
    def _holding(self, folder: Path) -> Iterator[bool]:
        """Hold a folder of the library, without waiting for it.

        Args:
            folder: It.

        Yields:
            Whether it is held; ``False`` when a filing, a correction, a deletion or a writer of the library is at work.
        """
        claim = acquire_tunnel_lock(folder, self._writer_runs, tunnel_locks_dir_for(self._data_dir))
        if claim is None:
            yield False
            return
        try:
            lock = library_folder_lock(folder, self._data_dir, timeout=0)
            try:
                lock.__enter__()
            except SqliteLockError:
                yield False
                return
            try:
                yield True
            finally:
                lock.__exit__(None, None, None)
        finally:
            release_tunnel_lock(claim)

    def _settle(self, kind: OwedKind, row: OwedRow, attempt: Attempt) -> None:
        """Keep what a try gave, and the date of the next one, counted from the start of the pass.

        Counted from the end of the try, each wait would drift past the minute of the pass meant for it.

        Args:
            kind: What was tried.
            row: Its row before the try.
            attempt: What it gave.
        """
        now = self._clock()
        outcome = attempt.outcome
        if outcome is Outcome.REFUSED:
            self._owed.save(replace(row, last_try=now))
            self._close(kind.lane, attempt)
            return
        if outcome is Outcome.MORE:
            self._owed.open_lane(kind.lane)
            self._owed.save(replace(row, last_try=now, next_try=now, progress=attempt.progress))
            return
        if outcome in (Outcome.UNANSWERED, Outcome.BLOCKED):
            # No try is spent, but the medium waits: past a day the health check says so.
            self._owed.save(
                replace(
                    row,
                    cause=Cause.UNANSWERED if outcome is Outcome.UNANSWERED else Cause.BLOCKED,
                    detail=attempt.detail,
                    last_try=now,
                    next_try=self._started + HOUR_S,
                    failing_since=row.failing_since or now,
                    progress=attempt.progress,
                )
            )
            return
        self._owed.open_lane(kind.lane)
        if outcome is Outcome.OBTAINED:
            self._owed.forget(row.medium, row.kind)
            return
        nothing = outcome is Outcome.NOTHING
        cause = {Outcome.NOTHING: Cause.NONE_FOUND, Outcome.ASKED: Cause.ASKED}.get(outcome, Cause.FAILED)
        waits = (kind.none_found if nothing else kind.retries)(self._config)
        # A trailer that existed nowhere and now fails, or the other way round, begins that ladder anew.
        attempts = 1 if (row.cause == Cause.NONE_FOUND) != nothing and row.cause is not None else row.attempts + 1
        self._owed.save(
            replace(
                row,
                cause=cause,
                detail=attempt.detail,
                attempts=attempts,
                last_try=now,
                next_try=self._started + waits[attempts - 1] if attempts <= len(waits) else None,
                failing_since=None if nothing else row.failing_since or now,
                # Of a failed try too, the kinds that need it to try again keep it.
                progress=attempt.progress,
            )
        )

    def _close(self, name: str, attempt: Attempt) -> None:
        """Close a lane: longer at each refusal in a row, and at least as long as its source says.

        Its own wait ends early enough for the pass it is meant for, which starts a few seconds sooner or later than
        this one; what the source says is kept to the second.

        Args:
            name: The lane.
            attempt: The refusal.
        """
        before = self._owed.lanes().get(name)
        refusals = before.refusals + 1 if before is not None else 1
        wait = _LANE_WAITS_S[min(refusals, len(_LANE_WAITS_S)) - 1]
        until = max(self._started + wait - TAKEN_EARLY_S, attempt.until or 0.0)
        since = before.refused_since if before is not None else self._started
        self._owed.close_lane(ClosedLane(name, since, refusals, until, attempt.detail))
        log.warning("owed.lane_refused", lane=name, refusals=refusals, until=until, detail=attempt.detail)
