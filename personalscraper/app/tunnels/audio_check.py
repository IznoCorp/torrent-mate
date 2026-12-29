"""The check of a journey's real audio before its filing: the question it asks, and what the answer does.

:class:`AudioCheck` runs inside the verification and the dispatch (:mod:`personalscraper.app.tunnels.kernels`), under
the medium's folder lock. It reads the journey's own videos (:mod:`~personalscraper.app.tunnels.real_audio`), keeps on
the journey what they hold, and refuses the rung when the audio asked is certainly absent from a release TorrentMate
grabbed. One added by hand is said, never held back: a person chose it.

« Keep » lets the files through. « Look for another » does three things, in this order: the request goes back to the
search with this release excluded, the files go to the staging's quarantine, journaled, and the journey ends (a season
pack goes on with its other episodes, only the wrong ones being asked again). NO SEARCH STARTS WITHOUT THAT ANSWER.

THE TORRENT IS NOT TOUCHED: neither removed from the client nor its seeding obligation written. The staging holds a copy
of its files; the quarantine deletes nothing a torrent needs, and what goes from the client is the deletion authority's
to say.
"""

from __future__ import annotations

import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from personalscraper.app.tunnels.blocks import RungOwned, RungRefused
from personalscraper.app.tunnels.model import AudioVerdict, Tunnel
from personalscraper.app.tunnels.real_audio import (
    AudioAnswer,
    StreamReader,
    VideoRead,
    answer_given,
    audio_reason,
    is_show,
    own_videos,
    place_back,
    read_streams,
    read_videos,
    tracks_said,
    unplace,
    with_companions,
)
from personalscraper.app.tunnels.staged_contents import journeys_on
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.acquire.store import AcquireStore
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus

__all__ = ["AudioCheck", "JourneysOnPath"]

log = get_logger("app.tunnels.audio_check")

#: What the run's row names as the check that refused.
_CHECK = "audio_missing"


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
        reader: What reads a file's tracks.
    """

    config: Config
    store: AcquireStore | None
    journeys: object
    destruction: DestructionPort | None
    event_bus: EventBus
    reader: StreamReader = read_streams

    def judge(self, tunnel: Tunnel, folder: Path, *, code: RunErrorCode = RunErrorCode.VERIFY_BLOCKED) -> None:
        """Read what a journey's videos hold, keep it on the journey, and stop on audio certainly absent.

        Args:
            tunnel: The journey, its medium not filed yet.
            folder: Its staged folder.
            code: The refusal's code: the verification's, or the dispatch's.

        Raises:
            RungRefused: A release TorrentMate grabbed holds none of the audio asked, and nobody answered yet; or
                « look for another » could not be done, nothing being filed then.
            RungOwned: Another release is asked for, and the files are set aside: the journey is over.
        """
        if tunnel.filed:
            return
        answer = answer_given(tunnel)
        if answer is not None and is_show(folder):
            place_back(tunnel, folder)
        on_folder = self._on(folder)
        read = self._read(tunnel, folder, on_folder)
        tunnel.tracks_read = tracks_said(tunnel, folder, read, self._accepted(tunnel))
        wrong = [one for one in read if one.verdict is AudioVerdict.ABSENT]
        if not wrong or tunnel.wanted_id is None or self.store is None:
            return
        if answer is AudioAnswer.KEEP:
            return
        if answer is AudioAnswer.REPLACE:
            self._replace(tunnel, folder, read, wrong, on_folder, code)
            rest = [one for one in read if one not in wrong]
            tunnel.tracks_read = tracks_said(tunnel, folder, rest, self._accepted(tunnel))
            return
        raise self._question(tunnel, folder, code, may_replace=self._request_open(tunnel))

    def _question(self, tunnel: Tunnel, folder: Path, code: RunErrorCode, *, may_replace: bool) -> RungRefused:
        """The refusal that asks a person what to do of a release without the audio asked.

        Args:
            tunnel: The journey, its files read.
            folder: Its staged folder.
            code: The refusal's code.
            may_replace: Whether another release can be looked for.

        Returns:
            It.
        """
        assert tunnel.tracks_read is not None  # a wrong video was read
        held = ", ".join(tunnel.tracks_read.found)
        return RungRefused(
            f"the audio asked is not in the files, which hold: {held}",
            code=code,
            params={"status": "blocked", "checks": _CHECK},
            step_reason=audio_reason(tunnel, folder, tunnel.tracks_read, may_replace=may_replace),
        )

    def part_others(self, tunnel: Tunnel, folder: Path) -> None:
        """Keep out of a filing the episodes of other journeys that wait, or will wait, on an answer.

        Whichever journey reaches the dispatch files the whole show: another's wrong episode would be filed with it. A
        release of which one episode is wrong waits whole: it is one journey, and one question.

        Args:
            tunnel: The journey that files.
            folder: The show's staged folder.

        Raises:
            OSError: An episode could not be put apart: nothing may be filed.
        """
        if self.store is None or not is_show(folder):
            return
        on_folder = self._on(folder)
        for other in journeys_on(on_folder):
            if other.id == tunnel.id or other.wanted_id is None or answer_given(other) is AudioAnswer.KEEP:
                continue
            read = self._read(other, folder, on_folder)
            if any(one.verdict is AudioVerdict.ABSENT for one in read):
                unplace(other, folder, [one.below for one in read])

    def _on(self, folder: Path) -> list[Tunnel]:
        """The journeys that name a folder.

        Args:
            folder: The folder.

        Returns:
            Them, newest first; none when nothing records them.
        """
        return self.journeys.on_staging_path(str(folder)) if isinstance(self.journeys, JourneysOnPath) else []

    def _read(self, tunnel: Tunnel, folder: Path, on_folder: Sequence[Tunnel]) -> tuple[VideoRead, ...]:
        """Read a journey's own videos.

        Args:
            tunnel: The journey.
            folder: Its staged folder.
            on_folder: Every journey that names it.

        Returns:
            Their readings.
        """
        return read_videos(folder, own_videos(tunnel, folder, on_folder), self._accepted(tunnel), self.reader)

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
        from personalscraper.acquire._pass_gates import resolve_effective_profile  # noqa: PLC0415 — loads the lobe

        wanted = self._wanted(tunnel)
        named: frozenset[str] = frozenset()
        if wanted is not None and self.store is not None:
            named = frozenset(resolve_effective_profile(self.store, wanted).required_audio)
        return named or frozenset(self.config.acquire.accepted_audio)

    def _request_open(self, tunnel: Tunnel) -> bool:
        """Whether another release can be looked for: the request is open, and the files can be set aside with a trace.

        Args:
            tunnel: The journey.

        Returns:
            Whether it can.
        """
        from personalscraper.acquire.domain import OPEN_WANTED_STATUSES  # noqa: PLC0415 — idem

        wanted = self._wanted(tunnel)
        return (
            wanted is not None
            and wanted.status in OPEN_WANTED_STATUSES
            and tunnel.info_hash is not None
            and self.destruction is not None
        )

    def _replace(
        self,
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
            tunnel: The journey.
            folder: Its staged folder.
            read: Its videos.
            wrong: Those without the audio asked.
            on_folder: Every journey that names the folder.
            code: The refusal's code.

        Raises:
            RungRefused: The request is closed (the question is asked again without that choice), or the journal does
                not answer: nothing moved.
            RungOwned: Nothing of the release is left to file.
        """
        from personalscraper.verify.unplaced import episodes_at  # noqa: PLC0415 — the engine loads lazily

        wanted = self._wanted(tunnel)
        # Only a season's request can be asked again episode by episode: any other release goes whole.
        all_of_it = len(wrong) == len(read) or wanted is None or wanted.kind != "season"
        going = [one.below for one in (read if all_of_it else wrong)]
        if self.destruction is None or not self.destruction.reachable():
            raise RungRefused("the deletion journal is unavailable: nothing was set aside")
        numbers = {number for video in going for _season, number in episodes_at(video)}
        if not self._ask_again(tunnel, None if all_of_it else numbers):
            raise self._question(tunnel, folder, code, may_replace=False)
        whole = self._set_aside(tunnel, folder, going, on_folder, self.destruction)
        self._forget(tunnel, folder, whole=whole, all_of_it=all_of_it)
        if all_of_it:
            raise RungOwned(f"another release is asked for: the files of {folder.name} are set aside")

    def _ask_again(self, tunnel: Tunnel, episodes: set[int] | None) -> bool:
        """Put a request back to the search, this release excluded.

        Args:
            tunnel: The journey.
            episodes: The episodes of a season pack to ask one by one; ``None`` asks the whole request again.

        Returns:
            Whether it is asked, by this call or by one cut short before it.
        """
        from personalscraper.acquire._season_fallback import fall_back_to_episodes  # noqa: PLC0415 — idem
        from personalscraper.acquire.domain import OPEN_WANTED_STATUSES  # noqa: PLC0415 — idem

        wanted, release, now = self._wanted(tunnel), tunnel.info_hash, int(time.time())
        if wanted is None or wanted.id is None or release is None or self.store is None:
            return False
        rows = self.store.wanted
        if episodes is None:
            if rows.requeue_for_reswitch(wanted.id, release, now):
                return True
            return wanted.status in OPEN_WANTED_STATUSES and release.lower() in rows.list_tried_hashes(wanted.id)
        fall_back_to_episodes(self.store, wanted, now=now, event_bus=self.event_bus, episodes=episodes)
        for number in episodes:
            row = rows.find(
                followed_id=wanted.followed_id,
                kind="episode",
                season=wanted.season,
                episode=number,
                statuses=tuple(sorted(OPEN_WANTED_STATUSES)),
            )
            if row is None or row.id is None:
                return False
            rows.append_tried_hash(row.id, release)
        return bool(episodes)

    def _set_aside(
        self,
        tunnel: Tunnel,
        folder: Path,
        videos: Sequence[Path],
        on_folder: Sequence[Tunnel],
        journal: DestructionPort,
    ) -> bool:
        """Move a release's files into the staging's quarantine, journaled as « Abandonner » is.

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
            OSError: A file could not be moved; what moved is in the quarantine, and the journey stops.
        """
        from personalscraper.app.tunnels.read_model import staging_media_id  # noqa: PLC0415 — it reads this package
        from personalscraper.app.tunnels.staging import QUARANTINE_DIR  # noqa: PLC0415 — idem
        from personalscraper.conf.sandbox_guard import assert_all_within_sandbox  # noqa: PLC0415
        from personalscraper.indexer.destructive_journal import DISCARD_DETAIL, OP_DELETE  # noqa: PLC0415
        from personalscraper.verify.unplaced import episode_videos  # noqa: PLC0415

        root = Path(self.config.paths.staging_dir)
        name = staging_media_id(str(folder), root)
        target, suffix = root / QUARANTINE_DIR / name, 1
        while target.exists():
            target, suffix = root / QUARANTINE_DIR / f"{name}_{suffix}", suffix + 1
        assert_all_within_sandbox(self.config, folder, target)
        alone = all(one.id == tunnel.id for one in journeys_on(on_folder))
        whole = alone and set(episode_videos(folder)) <= set(videos)
        if whole:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(folder, target)
        else:
            for one in [file for video in videos for file in with_companions(folder, video)]:
                (target / one).parent.mkdir(parents=True, exist_ok=True)
                os.rename(folder / one, target / one)
        origin = folder / videos[0] if len(videos) == 1 and not whole else folder
        # The actor and the words of « Abandonner »: the quarantine's page reads where an entry came from off this line.
        journal.record(op=OP_DELETE, path=str(origin), actor="web", detail=f"{DISCARD_DETAIL}{origin.name} -> {target}")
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
