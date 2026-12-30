"""The check of a journey's own files before their filing: the questions it asks, and what each answer does.

:class:`AudioCheck` runs inside the verification and the dispatch (:mod:`personalscraper.app.tunnels.kernels`), under
the medium's folder lock. It reads the journey's own videos (:mod:`~personalscraper.app.tunnels.real_audio`), keeps on
the journey what they hold, and refuses the rung when the audio asked is certainly absent from a release TorrentMate
grabbed. One added by hand is said, never held back: a person chose it. A VIDEO THAT IS BROKEN — empty, unreadable, cut
short — is asked about first, and of a release added by hand too: nobody chose that.

« Keep » lets the files through. « Look for another » does three things, in this order: the request goes back to the
search with this release excluded, the files go to the staging's quarantine, journaled, and the journey ends (a season
pack goes on with its other episodes, only the wrong ones being asked again). « File the others » is that act for the
broken episodes of a pack of which no other release can be looked for: added by hand, for one. Then the search «
Chercher maintenant » asks is asked, by the same service, in the name of the account that answered; what it was
answered, a run or a refusal, is kept with the answer. NO SEARCH STARTS WITHOUT THAT ANSWER.

THE TORRENT IS NOT TOUCHED: neither removed from the client nor its seeding obligation written. The staging holds a copy
of its files; the quarantine deletes nothing a torrent needs, and what goes from the client is the deletion authority's
to say.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.tunnels.blocks import RungOwned, RungRefused
from personalscraper.app.tunnels.model import Tunnel
from personalscraper.app.tunnels.real_audio import (
    QUESTIONS,
    AudioAnswer,
    NoOther,
    SearchAsked,
    StreamReader,
    VideoRead,
    answer_given,
    is_show,
    keep_search,
    own_videos,
    place_back,
    question_asked,
    read_streams,
    read_videos,
    search_owed,
    tracks_said,
    unplace,
    was_asked,
    with_companions,
)
from personalscraper.app.tunnels.staged_contents import journeys_on
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReasonCode

if TYPE_CHECKING:
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.acquire.store import AcquireStore
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus

__all__ = ["AskSearch", "AudioCheck", "JourneysOnPath"]

log = get_logger("app.tunnels.audio_check")

#: Asks the search of a follow in an account's name: the account, then the ``followed_series`` row. Answers its
#: run's uid; raises :class:`AppRefusal` when it is refused.
type AskSearch = Callable[[str, int], str]

#: What the run's row names as the check that refused, and what its log says of it.
_CHECKS = {
    StepReasonCode.VERIFY_VIDEO_BROKEN: ("video_broken", "a video is empty, unreadable or cut short"),
    StepReasonCode.VERIFY_AUDIO_MISSING: ("audio_missing", "the audio asked is not in the files"),
}


@runtime_checkable
class JourneysOnPath(Protocol):
    """What names the journeys of a staged folder."""

    def on_staging_path(self, staging_path: str) -> list[Tunnel]:
        """List them, newest first.

        Args:
            staging_path: The folder.

        Returns:
            Them.
        """
        ...


@dataclass(frozen=True)
class AudioCheck:
    """The check, over what the kernels hold.

    Attributes:
        config: Loaded configuration.
        store: The acquisition store; ``None`` without one, and then no request is known: nothing is held back.
        journeys: What names the journeys of a folder; anything else knows the journey alone.
        destruction: The destructive journal; without it nothing is set aside.
        event_bus: Where a season's return to its episodes is announced.
        ask_search: What asks the search once another release is to be looked for; without it none is asked, and the
            answer says so.
        reader: What reads a file's tracks.
    """

    config: Config
    store: AcquireStore | None
    journeys: object
    destruction: DestructionPort | None
    event_bus: EventBus
    ask_search: AskSearch | None = None
    reader: StreamReader = read_streams

    def judge(self, tunnel: Tunnel, folder: Path, *, code: RunErrorCode = RunErrorCode.VERIFY_BLOCKED) -> None:
        """Read a journey's videos, keep what they hold on the journey, and stop on one broken or without its audio.

        Args:
            tunnel: The journey, its medium not filed yet.
            folder: Its staged folder.
            code: The refusal's code: the verification's, or the dispatch's.

        Raises:
            RungRefused: A video is broken, or a release TorrentMate grabbed holds none of the audio asked, and nobody
                answered yet; such a file may be this release's or another's; or « look for another » could not be
                done, nothing being filed then.
            RungOwned: Another release is asked for, and the files are set aside: the journey is over.
        """
        if tunnel.filed:
            return
        if is_show(folder) and was_asked(tunnel):
            place_back(tunnel, folder)
        on_folder = self._on(folder)
        own = own_videos(tunnel, folder, on_folder)
        read, unsure = self._read(tunnel, folder, own.sure), self._read(tunnel, folder, own.doubtful)
        tunnel.tracks_read = tracks_said(tunnel, folder, (*read, *unsure), self._accepted(tunnel))
        for question in QUESTIONS:
            answer = answer_given(tunnel, question)
            if not self._asks(tunnel, question) or answer is AudioAnswer.KEEP:
                continue
            doubtful = [one for one in unsure if one.asked_by(question)]
            if doubtful:
                # Set aside, it might be another release's; filed, this one's: neither is done without a person.
                raise self._question(question, tunnel, folder, doubtful, code, NoOther.SHARED)
            wrong = [one for one in read if one.asked_by(question)]
            if answer is AudioAnswer.LEAVE and self._others(question, tunnel, folder, read, wrong):
                read = self._left_out(tunnel, folder, read, wrong, on_folder)
            elif answer is AudioAnswer.REPLACE:
                if not read and not unsure and not own.orphans:
                    # Cut short once every file had gone: what is left to do is the end of the journey.
                    self._ask_again(tunnel, None)
                    self._search(tunnel)
                    raise RungOwned(f"another release is asked for: the files of {folder.name} are set aside")
                read = self._replaced(question, tunnel, folder, read, wrong, on_folder, code)
            elif wrong:
                others = self._others(question, tunnel, folder, read, wrong)
                raise self._question(
                    question, tunnel, folder, wrong, code, self._no_other(tunnel, read, wrong), others=others
                )

    def _others(
        self,
        question: StepReasonCode,
        tunnel: Tunnel,
        folder: Path,
        read: Sequence[VideoRead],
        wrong: Sequence[VideoRead],
    ) -> int:
        """How many whole episodes of a pack an answer files without its broken ones.

        Args:
            question: What is asked.
            tunnel: The journey.
            folder: Its staged folder.
            read: Its videos.
            wrong: Those it is about.

        Returns:
            How many; none where another release would be asked for the whole pack, or of a question of audio.
        """
        if question is not StepReasonCode.VERIFY_VIDEO_BROKEN or not wrong or not is_show(folder):
            return 0
        whole_again = self._no_other(tunnel, read, wrong) is None
        parted = self._numbers(self._wanted(tunnel), read, wrong) is not None
        return len(read) - len(wrong) if parted or not whole_again else 0

    def _left_out(
        self,
        tunnel: Tunnel,
        folder: Path,
        read: tuple[VideoRead, ...],
        wrong: Sequence[VideoRead],
        on_folder: Sequence[Tunnel],
    ) -> tuple[VideoRead, ...]:
        """Set the broken episodes of a pack aside, and leave the others to be filed.

        An episode still awaited goes back to the search by itself, this release excluded.

        Args:
            tunnel: The journey.
            folder: Its staged folder.
            read: Its videos.
            wrong: Those broken.
            on_folder: Every journey that names the folder.

        Returns:
            The videos left to file.

        Raises:
            RungRefused: The journal does not answer: nothing more moved.
        """
        from personalscraper.acquire.domain import OPEN_WANTED_STATUSES  # noqa: PLC0415 — the engine loads lazily

        wanted = self._wanted(tunnel)
        if wanted is not None and wanted.status in OPEN_WANTED_STATUSES and wanted.season is not None and self.store:
            marks, season = self.store.set_aside, wanted.season
            numbers = self._numbers(wanted, read, wrong) or set()
            awaited = {one for one in numbers if not marks.holds(wanted.followed_id, season, one)}
            if awaited:
                self._ask_again(tunnel, awaited)
        self._aside_or_refuse(tunnel, folder, [one.below for one in wrong], on_folder)
        read = tuple(one for one in read if one not in wrong)
        tunnel.tracks_read = tracks_said(tunnel, folder, read, self._accepted(tunnel))
        return read

    def _aside_or_refuse(
        self, tunnel: Tunnel, folder: Path, going: Sequence[Path], on_folder: Sequence[Tunnel]
    ) -> bool:
        """Move videos into the quarantine; refuse the rung when the journal does not answer.

        Args:
            tunnel: The journey.
            folder: Its staged folder.
            going: The videos, by path below it.
            on_folder: Every journey that names the folder.

        Returns:
            Whether the folder went whole.

        Raises:
            RungRefused: The journal does not answer.
        """
        from personalscraper.process import JournalUnreachable  # noqa: PLC0415 — the engine loads lazily

        if self.destruction is None or not self.destruction.reachable():
            raise RungRefused("the deletion journal is unavailable: nothing was set aside")
        try:
            return self._set_aside(tunnel, folder, going, on_folder, self.destruction)
        except JournalUnreachable as exc:
            raise RungRefused("the deletion journal is unavailable: some files are not set aside yet") from exc

    def _replaced(
        self,
        question: StepReasonCode,
        tunnel: Tunnel,
        folder: Path,
        read: tuple[VideoRead, ...],
        wrong: Sequence[VideoRead],
        on_folder: Sequence[Tunnel],
        code: RunErrorCode,
    ) -> tuple[VideoRead, ...]:
        """Do what « look for another » asks of the wrong videos of a release, and ask the search.

        Args:
            question: What was answered.
            tunnel: The journey.
            folder: Its staged folder.
            read: Its videos.
            wrong: Those to replace; none when an act cut short had set them aside already.
            on_folder: Every journey that names the folder.
            code: The refusal's code.

        Returns:
            The videos left to file.

        Raises:
            RungRefused: As :meth:`_replace`.
            RungOwned: Nothing of the release is left to file.
        """
        if wrong:
            self._replace(question, tunnel, folder, read, wrong, on_folder, code)
            read = tuple(one for one in read if one not in wrong)
            tunnel.tracks_read = tracks_said(tunnel, folder, read, self._accepted(tunnel))
        if wrong or self._parted(tunnel):
            self._search(tunnel)
        return read

    def _asks(self, tunnel: Tunnel, question: StepReasonCode) -> bool:
        """Whether a question may be asked of a journey: its audio is one only where a request named one.

        Args:
            tunnel: The journey.
            question: The question.

        Returns:
            Whether it may.
        """
        if question is StepReasonCode.VERIFY_VIDEO_BROKEN:
            return True
        return tunnel.wanted_id is not None and self.store is not None

    def _question(
        self,
        question: StepReasonCode,
        tunnel: Tunnel,
        folder: Path,
        wrong: Sequence[VideoRead],
        code: RunErrorCode,
        no_other: NoOther | None,
        *,
        others: int = 0,
    ) -> RungRefused:
        """The refusal that asks a person what to do of files that are broken, or without the audio asked.

        Args:
            question: What is asked.
            tunnel: The journey, its files read.
            folder: Its staged folder.
            wrong: The videos it is about.
            code: The refusal's code.
            no_other: Why no other release can be looked for; ``None`` when one can.
            others: How many whole episodes an answer files without those.

        Returns:
            It.
        """
        check, said = _CHECKS[question]
        return RungRefused(
            f"{said}: {', '.join(str(one.below) for one in wrong)}",
            code=code,
            params={"status": "blocked", "checks": check},
            step_reason=question_asked(question, tunnel, folder, wrong, no_other=no_other, others=others),
        )

    def part_others(self, tunnel: Tunnel, folder: Path) -> None:
        """Keep out of a filing the episodes of other journeys that wait, or will wait, on an answer.

        Whichever journey reaches the dispatch files the whole show: another's wrong episode would be filed with it. A
        release of which one episode is wrong waits whole: it is one journey, and one question.

        Args:
            tunnel: The journey that files.
            folder: The show's staged folder.

        Raises:
            RungRefused: An episode that is broken or without the audio asked may be another journey's or this one's: it
                is neither moved nor filed before a person says so.
            OSError: An episode could not be put apart: nothing may be filed.
        """
        if not is_show(folder):
            return
        on_folder = self._on(folder)
        for other in journeys_on(on_folder):
            if other.id == tunnel.id:
                continue
            asked = [
                one for one in QUESTIONS if self._asks(other, one) and answer_given(other, one) is not AudioAnswer.KEEP
            ]
            if not asked:
                continue
            own = own_videos(other, folder, on_folder)
            read, unsure = self._read(other, folder, own.sure), self._read(other, folder, own.doubtful)
            for question in asked:
                wrong = [one for one in unsure if one.asked_by(question)]
                if wrong and answer_given(tunnel, question) is not AudioAnswer.KEEP:
                    tunnel.tracks_read = tracks_said(tunnel, folder, wrong, self._accepted(other))
                    blocked = RunErrorCode.VERIFY_BLOCKED_AT_DISPATCH
                    raise self._question(question, tunnel, folder, wrong, blocked, NoOther.SHARED)
            if any(one.asked_by(question) for one in read for question in asked):
                unplace(other, folder, [one.below for one in read])

    def _on(self, folder: Path) -> list[Tunnel]:
        """The journeys that name a folder.

        Args:
            folder: The folder.

        Returns:
            Them, newest first; none when nothing records them.
        """
        return self.journeys.on_staging_path(str(folder)) if isinstance(self.journeys, JourneysOnPath) else []

    def _read(self, tunnel: Tunnel, folder: Path, videos: Sequence[Path]) -> tuple[VideoRead, ...]:
        """Read videos against the audio a journey's request accepts.

        Args:
            tunnel: The journey.
            folder: Its staged folder.
            videos: The videos, by path below it.

        Returns:
            Their readings.
        """
        return read_videos(folder, videos, self._accepted(tunnel), self.reader) if videos else ()

    def _wanted(self, tunnel: Tunnel) -> WantedItem | None:
        """The request a journey answers.

        Args:
            tunnel: The journey.

        Returns:
            It; ``None`` for a release added by hand, or a request gone since.
        """
        if self.store is None or tunnel.wanted_id is None:
            return None
        return self.store.wanted.get(tunnel.wanted_id)

    def _accepted(self, tunnel: Tunnel) -> frozenset[str]:
        """The audio a journey's request accepts, read as its search reads it.

        Args:
            tunnel: The journey.

        Returns:
            The tiers its profile or its request names, else the configuration's.
        """
        from personalscraper.acquire.service import resolve_effective_profile  # noqa: PLC0415 — loads the lobe

        wanted = self._wanted(tunnel)
        named: frozenset[str] = frozenset()
        if wanted is not None and self.store is not None:
            named = frozenset(resolve_effective_profile(self.store, wanted).required_audio)
        return named or frozenset(self.config.acquire.accepted_audio)

    def _numbers(
        self, wanted: WantedItem | None, read: Sequence[VideoRead], wrong: Sequence[VideoRead]
    ) -> set[int] | None:
        """The episodes to ask one by one in place of a release partly wrong.

        Args:
            wanted: The request.
            read: The release's videos.
            wrong: Those to replace.

        Returns:
            Their numbers, no video whose episode nothing says among them; ``None`` when the whole request is asked
            again: every video is wrong, or the request is no season's, which nothing asks in parts.
        """
        from personalscraper.verify.unplaced import episodes_at  # noqa: PLC0415 — the engine loads lazily

        if len(wrong) == len(read) or wanted is None or wanted.kind != "season":
            return None
        return {number for one in wrong for season, number in episodes_at(one.below) if season == wanted.season}

    def _no_other(self, tunnel: Tunnel, read: Sequence[VideoRead], wrong: Sequence[VideoRead]) -> NoOther | None:
        """Why no other release can be looked for, every reason asked before anything is written.

        Args:
            tunnel: The journey.
            read: Its videos.
            wrong: Those to replace.

        Returns:
            The reason; ``None`` when one can.
        """
        from personalscraper.acquire.domain import OPEN_WANTED_STATUSES  # noqa: PLC0415 — idem
        from personalscraper.verify.unplaced import episodes_at  # noqa: PLC0415 — idem

        wanted, release = self._wanted(tunnel), tunnel.info_hash
        if wanted is None or release is None or self.store is None or self.destruction is None:
            return NoOther.CLOSED
        numbers = self._numbers(wanted, read, wrong)
        if numbers and self._asked_already(wanted, release, numbers):
            return None  # by an act cut short before its files had all gone
        if wanted.status not in OPEN_WANTED_STATUSES:
            return NoOther.CLOSED
        if numbers is None:
            return None
        if any({season for season, _ in episodes_at(one.below)} != {wanted.season} for one in wrong):
            return NoOther.UNNUMBERED
        marks, follow, season = self.store.set_aside, wanted.followed_id, wanted.season
        assert season is not None  # a season's request names it
        return NoOther.GIVEN_UP if any(marks.holds(follow, season, one) for one in numbers) else None

    def _asked_already(self, season: WantedItem, release: str, numbers: set[int]) -> bool:
        """Whether every episode is asked by itself already, without a release.

        Args:
            season: The season's request.
            release: The release.
            numbers: The episodes.

        Returns:
            Whether each is.
        """
        assert self.store is not None
        rows = self.store.wanted
        return numbers <= {
            one.episode
            for one in rows.list_for_followed(season.followed_id, kind="episode")
            if one.season == season.season and one.id is not None and release.lower() in rows.list_tried_hashes(one.id)
        }

    def _replace(
        self,
        question: StepReasonCode,
        tunnel: Tunnel,
        folder: Path,
        read: Sequence[VideoRead],
        wrong: Sequence[VideoRead],
        on_folder: Sequence[Tunnel],
        code: RunErrorCode,
    ) -> None:
        """Ask the request again without this release, then set its files aside.

        THE REQUEST FIRST: cut short between the two, the files are still there and the act is done again; the other way
        round, nothing would ever be looked for.

        Args:
            question: What was answered.
            tunnel: The journey.
            folder: Its staged folder.
            read: Its videos.
            wrong: Those it is about.
            on_folder: Every journey that names the folder.
            code: The refusal's code.

        Raises:
            RungRefused: No other release can be looked for (the question is asked again, and says why), or the journal
                does not answer: nothing moved.
            RungOwned: Nothing of the release is left to file.
        """
        # Asked again under the lock: what was offered may have changed since the question.
        no_other = self._no_other(tunnel, read, wrong)
        if no_other is not None:
            raise self._question(question, tunnel, folder, wrong, code, no_other)
        if self.destruction is None or not self.destruction.reachable():
            raise RungRefused("the deletion journal is unavailable: nothing was set aside")
        numbers = self._numbers(self._wanted(tunnel), read, wrong)
        self._ask_again(tunnel, numbers)
        going = [one.below for one in (read if numbers is None else wrong)]
        whole = self._aside_or_refuse(tunnel, folder, going, on_folder)
        self._forget(tunnel, folder, whole=whole, all_of_it=numbers is None)
        if numbers is None:
            self._search(tunnel)
            raise RungOwned(f"another release is asked for: the files of {folder.name} are set aside")

    def _ask_again(self, tunnel: Tunnel, episodes: set[int] | None) -> None:
        """Put a request back to the search, this release excluded, in one transaction.

        DONE TWICE, IT CHANGES NOTHING MORE: an act cut short is done again, and the search may have grabbed another
        release meanwhile. That one is left as it is.

        Args:
            tunnel: The journey, of which another release can be looked for.
            episodes: The episodes of a season pack to ask one by one; ``None`` asks the whole request again.

        Raises:
            RungRefused: The episodes could not all be asked: nothing was written.
        """
        from personalscraper.acquire.domain import OPEN_WANTED_STATUSES  # noqa: PLC0415 — idem
        from personalscraper.acquire.events import SeasonFellBackToEpisodes  # noqa: PLC0415 — idem
        from personalscraper.acquire.service import fall_back_to_episodes  # noqa: PLC0415 — idem
        from personalscraper.core.event_bus import EventBus  # noqa: PLC0415 — idem

        release, store, now = tunnel.info_hash, self.store, int(time.time())
        if release is None or store is None:
            return
        announced: list[SeasonFellBackToEpisodes] = []
        # Announced once it is written: a transaction undone announces nothing.
        held = EventBus()
        held.subscribe(SeasonFellBackToEpisodes, announced.append)
        with store.transaction():
            wanted = self._wanted(tunnel)
            if wanted is None or wanted.id is None:
                return
            if episodes is None:
                if (wanted.grabbed_hash or "").lower() == release.lower():
                    store.wanted.requeue_for_reswitch(wanted.id, release, now)
                else:
                    store.wanted.append_tried_hash(wanted.id, release)
            elif not self._asked_already(wanted, release, episodes):
                fall_back_to_episodes(store, wanted, now=now, event_bus=held, episodes=episodes)
                for number in episodes:
                    row = store.wanted.find(
                        followed_id=wanted.followed_id,
                        kind="episode",
                        season=wanted.season,
                        episode=number,
                        statuses=tuple(sorted(OPEN_WANTED_STATUSES)),
                    )
                    if row is None or row.id is None:
                        raise RungRefused(f"episode {number} of the season could not be asked by itself")
                    store.wanted.append_tried_hash(row.id, release)
        for event in announced:
            self.event_bus.emit(event)

    def _parted(self, tunnel: Tunnel) -> bool:
        """Whether episodes of a season's release are asked one by one without it already.

        It tells an act cut short between its files and its search from an answer that had nothing to set aside.

        Args:
            tunnel: The journey.

        Returns:
            Whether one is.
        """
        wanted = self._wanted(tunnel)
        if wanted is None or wanted.kind != "season" or tunnel.info_hash is None or self.store is None:
            return False
        rows, release = self.store.wanted, tunnel.info_hash.lower()
        return any(
            one.season == wanted.season and one.id is not None and release in rows.list_tried_hashes(one.id)
            for one in rows.list_for_followed(wanted.followed_id, kind="episode")
        )

    def _search(self, tunnel: Tunnel) -> None:
        """Ask the search of the request put back, once, and keep what it was answered.

        THE FILES ARE SET ASIDE ALREADY: a search that does not start stops nothing here. It is said, with its cause.

        Args:
            tunnel: The journey, its files set aside.
        """
        account = search_owed(tunnel)
        wanted = self._wanted(tunnel)
        if account is None or wanted is None or wanted.followed_id is None:
            return
        try:
            if self.ask_search is None:
                raise RuntimeError("nothing asks a search here")
            asked = SearchAsked(self.ask_search(account, wanted.followed_id), None)
        except AppRefusal as refusal:
            log.info("tunnel.search_refused", tunnel_id=tunnel.id, code=refusal.code)
            asked = SearchAsked(None, (refusal.code or RefusalCode.INTERNAL).value)
        except Exception:
            log.exception("tunnel.search_not_asked", tunnel_id=tunnel.id)
            asked = SearchAsked(None, RefusalCode.INTERNAL.value)
        keep_search(tunnel, asked)

    def _set_aside(
        self,
        tunnel: Tunnel,
        folder: Path,
        videos: Sequence[Path],
        on_folder: Sequence[Tunnel],
        journal: DestructionPort,
    ) -> bool:
        """Move a release's files into the staging's quarantine, each move journaled before and after it.

        Args:
            tunnel: The journey.
            folder: Its staged folder: moved whole when nothing else is in it.
            videos: The videos that go, by path below it, with the files that bear their name.
            on_folder: Every journey that names the folder.
            journal: The destructive journal.

        Returns:
            Whether the folder went whole.

        Raises:
            SandboxGuardError: In a sandbox, a path is outside its roots: nothing moved.
            JournalUnreachable: The journal stopped answering: what is not moved yet stays.
            OSError: A file could not be moved; what moved is in the quarantine, each with its line, and the journey
                stops: the act done again takes the rest.
        """
        from personalscraper.app.tunnels.read_model import staging_media_id  # noqa: PLC0415 — it reads this package
        from personalscraper.app.tunnels.staging import QUARANTINE_DIR  # noqa: PLC0415 — idem
        from personalscraper.conf.sandbox_guard import assert_all_within_sandbox  # noqa: PLC0415
        from personalscraper.indexer.destructive_journal import DISCARD_DETAIL, OP_DELETE  # noqa: PLC0415
        from personalscraper.process import journaled  # noqa: PLC0415
        from personalscraper.verify.unplaced import episode_videos  # noqa: PLC0415

        root = Path(self.config.paths.staging_dir)
        name = staging_media_id(str(folder), root)
        target, suffix = root / QUARANTINE_DIR / name, 1
        while target.exists():
            target, suffix = root / QUARANTINE_DIR / f"{name}_{suffix}", suffix + 1
        assert_all_within_sandbox(self.config, folder, target)

        def put(source: Path, place: Path) -> None:
            """Move one thing into the quarantine between its two lines.

            Args:
                source: It.
                place: Where it goes; its folders are made.
            """
            place.parent.mkdir(parents=True, exist_ok=True)
            # The actor and the words of « Abandonner »: the quarantine's page reads where an entry came from off them.
            detail = f"{DISCARD_DETAIL}{source.name} -> {place}"
            journaled(
                journal, op=OP_DELETE, path=source, actor="web", detail=detail, act=lambda: os.rename(source, place)
            )

        alone = all(one.id == tunnel.id for one in journeys_on(on_folder))
        whole = alone and set(episode_videos(folder)) <= set(videos)
        if whole:
            put(folder, target)
        else:
            for one in [file for video in videos for file in with_companions(folder, video)]:
                put(folder / one, target / one)
        log.info("tunnel.release_set_aside", tunnel_id=tunnel.id, folder=str(folder), to=str(target), whole=whole)
        return whole

    def _forget(self, tunnel: Tunnel, folder: Path, *, whole: bool, all_of_it: bool) -> None:
        """Take the release out of the staged folder in its provenance: no later filing there is taken for its own.

        Args:
            tunnel: The journey.
            folder: The folder its files left.
            whole: The folder went whole.
            all_of_it: Every video of the release went; a pack partly set aside is still filed from there.
        """
        if self.store is None or tunnel.info_hash is None:
            return
        if whole:
            self.store.provenance.close_path(str(folder))
        elif all_of_it:
            self.store.provenance.close_release(tunnel.info_hash)
