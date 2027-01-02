"""The engine's rung kernels: each rung of a tunnel, run by the engine's step on its one medium (K4b DESIGN § 2.7).

:func:`open_engine_kernels` opens the per-step boundary the CLI steps run in (the boot-wired torrent
client, the provider registry, the acquire lobe, the event bus streamed to the web UI's live feed)
and yields the kernel of every rung over it, closing the boundary after. The Plex rung's
(:class:`~personalscraper.app.tunnels.plex.PlexMatchRung`) is there only with a ``PLEX_TOKEN``: without
one there is no server to check, and the tunnel is done at its filing. Each other kernel
is the one-medium cut of its batch step — ``ingest_one``, ``sort_one``, ``clean_item``,
``scrape_item``, ``cleanup_item``, ``run_enforce(item=)``, ``verify_one``, the trailers step on the
one medium, ``dispatch_one`` under the destination disk's lock — and returns where the medium is
after it.

A step that ran and did not pass raises :class:`RungRefused`, which the runner turns into the
``step_error`` block. One that did not pass for an external cause raises :class:`RungBlocked`, its
cause classified (P9, DESIGN § 2.5): an ingest deferral (the ratio under the tracker's own floor,
else the global one — O-15 A; the content's volume absent; the staging full), the torrent client
not answering, every metadata provider of the scrape's chain unreachable, a dispatch with no disk
that has the room (``library_full``). A scrape that files a decision blocks on it (``identity_pending``,
lifted by the decision's resolve), and one whose folder an operator's decision resolved scrapes it with
the identity chosen (DESIGN § 2.10). Handed the records of what is in place, the dispatch files by
the last chosen wins (DESIGN § 2.8): the rule bound to the tunnel's release is handed to the
engine's dispatch, each unit it filed is recorded with the tunnel's choice date, and a medium a
later choice outranks raises :class:`~personalscraper.app.tunnels.steps.RungSuperseded`. The engine
is reached only here: the rung runner (:mod:`personalscraper.app.tunnels.steps`) sees the kernels as
a port.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field, replace
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, NoReturn, Protocol, cast, runtime_checkable

from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest
from personalscraper.app.library.lacks import still_lacking
from personalscraper.app.tunnels.audio_check import AskSearch, AudioCheck
from personalscraper.app.tunnels.blocks import (
    RungBlocked,
    RungFolderLost,
    RungNoMedium,
    RungOwned,
    RungRefused,
    RungVanished,
    RungWithout,
    deferral_block,
    volume_of,
)
from personalscraper.app.tunnels.corrected_index import owe_corrected, refresh_corrected
from personalscraper.app.tunnels.disk_waits import copied_on, library_away, library_wait
from personalscraper.app.tunnels.events import StagingChanged
from personalscraper.app.tunnels.filed_torrents import FiledTorrentsRecorder
from personalscraper.app.tunnels.first_folder import sheet_awaited
from personalscraper.app.tunnels.folder_mark import (
    bears,
    find_marked,
    find_marked_in,
    find_moved,
    interrupted_marks,
)
from personalscraper.app.tunnels.model import (
    ENDED_STATES,
    BlockDetails,
    BlockReason,
    ClosureReason,
    EpisodeOwner,
    FiledRelease,
    FiledReleases,
    FilingPrecedence,
    FilingUnit,
    ReleasePrecedence,
    Rung,
    Tunnel,
    TunnelId,
    TunnelKind,
    UnjudgedRelease,
)
from personalscraper.app.tunnels.remarks import add_remarks, keep_remarks, keep_trailer_remark
from personalscraper.app.tunnels.renames import (
    Following,
    JourneysOnFolder,
    follow_part,
    follow_rename,
    mark_before_rename,
)
from personalscraper.app.tunnels.staged_contents import (
    brought_to,
    journeys_on,
    left_by_filing,
    on_its_folder,
    surely_filed,
)
from personalscraper.app.tunnels.steps import RungSuperseded, RungWaiting, SheetAwaited
from personalscraper.app.tunnels.typed_year import (
    MISSING_YEAR,
    PARAM_MISSING,
    former_years,
    last_year_typed,
    typed_year,
)
from personalscraper.app.tunnels.video_owners import placed_by, videos_brought
from personalscraper.conf.plex_scope import library_settings
from personalscraper.core import AUTH_HTTP_STATUSES
from personalscraper.core.folder_renames import following_renames, rename_folder
from personalscraper.core.ownership import OWNERSHIP_UNKNOWN
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.core.sqlite import is_mounted
from personalscraper.episode_names import covered_episodes
from personalscraper.former_files import FormerAside, FormerOrder
from personalscraper.ingest.outcome import DeferralReason, OutcomeKind
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import PROBLEM_CODES, ReasonParam, StepReason, StepReasonCode
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.api.metadata.registry import AttemptOutcome, ProviderExhaustedEvent, ProviderRegistry
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.app.tunnels.decisions import DecisionRecords, OperatorChoice
    from personalscraper.app.tunnels.steps import RungKernel, RungKernels
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.decision_port import DecisionPort
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.provenance_port import StagingProvenanceWriter
    from personalscraper.dispatch._types import DispatchResult
    from personalscraper.ingest.ingest import IngestContext
    from personalscraper.ingest.outcome import IngestOutcome
    from personalscraper.models import SortResult
    from personalscraper.pipeline_steps import DispatchAuthorityKW
    from personalscraper.scraper.scraper import ScrapeResult
    from personalscraper.verify.verifier import VerifyResult

__all__ = [
    "EngineKernels",
    "FilingRecords",
    "RungBlocked",
    "RungOwned",
    "RungRefused",
    "RungVanished",
    "open_engine_kernels",
]

log = get_logger("app.tunnels.kernels")

#: How long a correction waits for an act that holds the folder or what is kept apart of it, before it stands back.
CORRECTION_WAIT_S: Final = 30.0


#: The dispatch actions that filed the medium.
_FILED: Final = frozenset({"moved", "replaced", "merged"})

#: The dispatch action of a medium a later choice outranks (DESIGN § 2.8).
_SUPERSEDED: Final = "superseded"

#: The verify statuses a medium is dispatched on.
_DISPATCHABLE: Final = frozenset({"valid", "fixed"})

#: What the clean says of an archive it keeps.
_ARCHIVE_KEPT: Final = frozenset(
    {
        StepReasonCode.CLEAN_EXTRACT_FAILED,
        StepReasonCode.CLEAN_EXTRACT_INCOMPLETE,
        StepReasonCode.CLEAN_EXTRACT_RENAMED,
        StepReasonCode.CLEAN_EXTRACT_PARTLY,
        StepReasonCode.CLEAN_EXTRACT_NO_VIDEO,
    }
)

#: How many archives a card names.
_NAMED_AT_MOST: Final = 3

#: The check an episode the scrape did not place fails, whatever its show's other episodes pass.
_UNPLACED: Final = "season_structure"

#: The reason a refused dispatch's sentence names when the dispatch gave none, so the words never read « None ».
_NO_REASON: Final = "unspecified"

#: The triage's skip reasons (``triage_skip_reason``) an ingest returns, by the closure each ends its tunnel on.
_TRIAGE_CLOSURES: Final = {
    "seed_only": ClosureReason.KEPT_FOR_SEEDING,
    "seed_pure": ClosureReason.KEPT_FOR_SEEDING,
    "ratio": ClosureReason.KEPT_FOR_SEEDING,
    "not_own": ClosureReason.NOT_OWN,
}


class FilingRecords(FiledReleases, Protocol):
    """The records of what is in place, read by the filing precedence and written per filed unit."""

    def record_filed(self, release: FiledRelease) -> None:
        """Record the release a tunnel filed for a unit, in place of the one recorded before.

        Args:
            release: The record.
        """
        ...


@runtime_checkable
class FolderTunnels(Protocol):
    """Where the tunnels that share a staged folder are read (``TunnelRepository``)."""

    def on_staging_path(self, staging_path: str) -> list[Tunnel]:
        """Read every tunnel opened on a staged folder.

        Args:
            staging_path: The folder.

        Returns:
            The tunnels, newest first.
        """
        ...


@runtime_checkable
class TunnelsById(Protocol):
    """Where a tunnel is read by its id (``TunnelRepository``)."""

    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read a tunnel.

        Args:
            tunnel_id: Its id.

        Returns:
            The tunnel, ``None`` when there is none.
        """
        ...


#: Why the ingest skips a torrent it brought in already.
_ALREADY_INGESTED: Final = "already_ingested"


@runtime_checkable
class ListedTunnels(Protocol):
    """Where every tunnel is read (``TunnelRepository``)."""

    def listed(self) -> list[Tunnel]:
        """Read every tunnel.

        Returns:
            Them.
        """
        ...


@dataclass(frozen=True)
class _TrailerCandidate:
    """The one medium the trailers step is restricted to, in the shape its ``verified`` list reads.

    Attributes:
        path: The medium folder.
        status: A status the step keeps.
    """

    path: Path
    status: str = "success"


@dataclass(frozen=True)
class _PlacedKernel:
    """A rung's kernel with the placement it can tell before it moves anything (a ``PlacedKernel``).

    Attributes:
        run: The kernel.
        place: Says, moving nothing, which media folder the kernel will put the medium in.
        confined: Runs the kernel, moving the medium into the folder given only.
    """

    run: RungKernel
    place: Callable[[Tunnel, Path | None], Path | None]
    confined: Callable[[Tunnel, Path | None, Path], Path | None]

    def __call__(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Run the kernel.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            What the kernel returns.
        """
        return self.run(tunnel, medium)

    def placement(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Say where the kernel will put the medium.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            The media folder, or ``None`` when it cannot say.
        """
        return self.place(tunnel, medium)

    def run_into(self, tunnel: Tunnel, medium: Path | None, folder: Path) -> Path | None:
        """Run the kernel, moving the medium into *folder* only.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.
            folder: The media folder held.

        Returns:
            What the kernel returns.
        """
        return self.confined(tunnel, medium, folder)


@dataclass(frozen=True)
class EngineKernels:
    """The engine's services a tunnel's rungs run over, and one kernel per rung.

    Attributes:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: The boundary's bus, every step's events on it.
        registry: The provider registry (scrape, trailers).
        torrent_client: The boot-wired torrent client; ``None`` when none is configured.
        acquire: The acquire lobe (provenance, delete authority, ownership); ``None`` without one.
        filings: The records of what is in place (the tunnel store); ``None`` files every medium as
            the batch does, recording nothing.
        mounted: Whether a volume is mounted (``is_mounted``): a content missing on an absent
            volume waits for it, on a present one it is gone.
        decisions: The decision queue's writer, given by the composition root (k9 P17a); ``None``
            files and settles no decision.
        destruction: The destructive journal, given by the composition root; ``None`` records
            nothing.
        ask_search: What asks the search of a request whose release a person set aside; ``None`` asks none.
    """

    config: Config
    settings: Settings
    event_bus: EventBus
    registry: ProviderRegistry
    torrent_client: QBitClient | None
    acquire: AcquireContext | None
    filings: FilingRecords | None = None
    mounted: Callable[[str], bool] = field(default=is_mounted)
    decisions: DecisionPort | None = None
    destruction: DestructionPort | None = None
    ask_search: AskSearch | None = None

    @property
    def _provenance(self) -> StagingProvenanceWriter | None:
        """The acquire store's advisory provenance writer, when there is one."""
        return getattr(getattr(self.acquire, "store", None), "provenance", None)

    @property
    def _audio(self) -> AudioCheck:
        """The check of what the received files hold against the audio asked."""
        store = getattr(self.acquire, "store", None)
        return AudioCheck(
            self.config, store, self.filings, self.destruction, self.event_bus, self.ask_search, self._replacing
        )

    def _replacing(self, folder: Path) -> frozenset[Path]:
        """The videos of a staged folder its filing would put in the place of library ones, by path below it."""
        from personalscraper.dispatch.run import replacing_library_videos  # noqa: PLC0415 — the engine loads lazily

        return replacing_library_videos(folder, self.settings, self.config, event_bus=self.event_bus)

    def by_rung(self) -> dict[Rung, RungKernel]:
        """The kernel of each rung the engine runs.

        Returns:
            Every rung's kernel; the Plex rung's only with a ``PLEX_TOKEN`` that ``web.plex_sign_in_only``
            does not keep to the sign-in, else the runner passes that rung by.
        """
        kernels: dict[Rung, RungKernel] = {
            Rung.INGEST: self.ingest,
            Rung.SORT: _PlacedKernel(self.sort, self.sort_placement, self.sort_into),
            Rung.CLEAN: self.clean,
            Rung.SCRAPE: self.scrape,
            Rung.CLEANUP: self.cleanup,
            Rung.ENFORCE: self.enforce,
            Rung.VERIFY: self.verify,
            Rung.TRAILERS: self.trailers,
            Rung.DISPATCH: self.dispatch,
        }
        # The match rung writes into the Plex server: ``web.plex_sign_in_only`` leaves it no token.
        plex = library_settings(self.config, self.settings)
        if plex.plex_token:
            from personalscraper.api.plex import PlexClient  # noqa: PLC0415
            from personalscraper.app.tunnels.plex import PlexMatchRung  # noqa: PLC0415

            kernels[Rung.PLEX] = PlexMatchRung(
                PlexClient(plex.plex_url, plex.plex_token), filed_into=getattr(self.filings, "filed_into", None)
            )
        return kernels

    def _staged(self, tunnel: Tunnel, medium: Path | None) -> Path:
        """The medium a rung past the ingest runs on, found on the disk.

        A staging folder that left the disk (removed or moved by hand, the staging purged) fails the
        engine's step with a bare ``No such file or directory`` that blocks the tunnel ``step_error``
        again at each « Relancer ». The tunnel model has two words for it, the ingest's own: the folder's
        volume not mounted is the ``content_missing`` block, which the lift watch resumes at the remount;
        the volume there, nothing brings the folder back, and the tunnel closes ``files_absent``. A
        filed tunnel's library folder is checked the same way (K-9): « Corriger » on a disk that is
        not mounted would otherwise recreate the folder under the mount point.

        A folder missing since a step was cut short is looked for beside its name first: the step may have renamed it
        and been killed before any record followed. Proved by the disk to be the same one, its records are moved and
        the rung runs on it; not found, the tunnel says so and is never closed on files it cannot say are gone.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is, if known.

        Returns:
            The medium.

        Raises:
            RungRefused: The tunnel has no medium in the staging yet.
            RungFolderLost: The folder left its name when a step was cut short, and none there is proved to be it.
            PlacementChanged: It was joined to another folder then: the journey stands on that one now. Or another act
                holds the library folder: nothing moved, and the journey waits.
            RungBlocked: ``content_missing``: the folder's volume is not mounted.
            RungVanished: ``files_absent``: the folder is gone from a volume that is there.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415
        from personalscraper.scraper.rename_service import name_back  # noqa: PLC0415 — with the scrape

        folder = _required(medium)
        if folder.exists():
            self._take_in_cut_sorts(tunnel, folder)
            return folder
        volume = volume_of(str(folder))
        if volume is not None and not self.mounted(volume):
            raise RungBlocked(
                BlockReason.CONTENT_MISSING,
                {"path": str(folder), "volume": volume},
                f"the medium's volume is not mounted: {volume}",
            )
        # Killed between the two halves of a case-only rename: no record moved, the name alone comes back.
        with self._library_held(tunnel, folder):
            if folder.parent.is_dir() and name_back(folder):
                return folder
        if tunnel.filed and tunnel.folder_mark is not None:
            return self._cut_short(tunnel, folder, tunnel.folder_mark)
        marks = [] if tunnel.filed else self._marks(tunnel, folder)
        if not marks:
            raise RungVanished(ClosureReason.FILES_ABSENT, f"the medium's folder is gone: {folder}")
        found = find_marked(folder, marks)
        if found is None:
            raise RungFolderLost(folder)
        log.info("tunnel.renamed_folder_found", tunnel_id=tunnel.id, folder=str(folder), found=str(found))
        self._renamed(tunnel, folder, found)
        if not any(bears(found, mark) for mark in marks):
            # JOINED TO ANOTHER FOLDER, whose lock this execution does not hold: the next one takes it first.
            raise PlacementChanged(found)
        return found

    def _take_in_cut_sorts(self, tunnel: Tunnel, folder: Path) -> None:
        """Say where they are on the journeys whose sort was cut once it had moved their medium into this folder.

        Asked before a step works on a show's folder: it may put such an episode in its season's folder or file it, and
        nothing would then say where it is, neither for its journey nor for its seeding obligation.

        Args:
            tunnel: The tunnel whose step begins, the folder's lock held.
            folder: Its folder.

        Raises:
            PlacementChanged: One of them is being run right now: this step waits for it.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged, tunnel_lock_key  # noqa: PLC0415
        from personalscraper.conf.staging import find_ingest_dir, staging_path  # noqa: PLC0415
        from personalscraper.lock import (  # noqa: PLC0415
            acquire_tunnel_lock,
            release_tunnel_lock,
            tunnel_locks_dir_for,
        )

        journeys = self._journeys
        if tunnel.filed or journeys is None or not isinstance(self.filings, ListedTunnels) or not folder.is_dir():
            return
        ingest_dir, listed = staging_path(self.config, find_ingest_dir(self.config)), self.filings.listed

        def cut_in_folder() -> dict[TunnelId, tuple[Tunnel, Path]]:
            """Read the journeys cut at their sort whose medium is in the folder, each with where it is."""
            found: dict[TunnelId, tuple[Tunnel, Path]] = {}
            for one in listed():
                if one.id != tunnel.id and self._cut_at_sort(one, ingest_dir) and one.folder_mark is not None:
                    place = find_marked_in(folder, one.folder_mark)
                    if place is not None:
                        found[one.id] = (one, place)
            return found

        for cut in cut_in_folder():
            lock = acquire_tunnel_lock(
                tunnel_lock_key(cut), lambda: False, tunnel_locks_dir_for(self.config.paths.data_dir)
            )
            if lock is None:
                raise PlacementChanged(folder)
            try:
                one, place = cut_in_folder().get(cut, (None, folder))  # read again: its own run may have said it
                if one is not None and one.staging_path is not None:
                    self._sorted_into(one, Path(one.staging_path), place, folder)
                    one.staging_path, one.folder_mark = str(folder), None
                    journeys.save(one)
            finally:
                release_tunnel_lock(lock)

    @staticmethod
    def _cut_at_sort(tunnel: Tunnel, ingest_dir: Path) -> bool:
        """Say whether a sort of this tunnel was cut once its medium had left the ingest directory.

        Args:
            tunnel: The tunnel, which keeps the mark its sort wrote before the move.
            ingest_dir: The ingest directory.

        Returns:
            Whether it was.
        """
        if not tunnel.carries_staged_folder or tunnel.folder_mark is None or tunnel.staging_path is None:
            return False
        former = Path(tunnel.staging_path)
        return former.parent == ingest_dir and not os.path.lexists(former)

    def _sorted_into(self, tunnel: Tunnel, former: Path, place: Path, root: Path) -> None:
        """Tell a tunnel and the records what its sort, cut short, had not said.

        Args:
            tunnel: The tunnel; the caller saves it.
            former: Where its medium was, in the ingest directory.
            place: Where the medium is.
            root: The media folder it is in.
        """
        from personalscraper.sorter.run import follow_sorted  # noqa: PLC0415

        log.warning("tunnel.cut_sort_found", tunnel_id=tunnel.id, folder=str(former), found=str(place))
        _learn_sorted(tunnel, _carried_by(place))
        tunnel.brought_files = videos_brought(place)
        follow_sorted(former, root, self.config, provenance=self._provenance)

    def _cut_short(self, tunnel: Tunnel, folder: Path, mark: str) -> Path:
        """Find a library folder a correction had renamed when the process was killed, and name it as its sheet does.

        The library lists a film by the sheet bearing its folder's name. While the folder's own sheet is not the new
        medium's, the folder takes its former name back, with its seeding records, and the correction starts again as
        if it had never begun. Once it is, the folder keeps its name and the records follow it.

        HELD BY BOTH ITS NAMES, as the correction holds it: a deletion of either would go under the rename. What the
        disk said of it before is read again then.

        Args:
            tunnel: The correction.
            folder: The folder, by the name it had: nothing is there.
            mark: What proves it on the disk.

        Returns:
            Where the medium is now.

        Raises:
            RungFolderLost: No folder beside that name is proved to be it: nothing is renamed.
            PlacementChanged: Another act holds it, or changed it meanwhile: nothing is renamed, and the journey waits.
            OSError: The rename failed, or what is recorded of the folder could not follow: it keeps its name.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415
        from personalscraper.scraper.rename_service import rename_filed  # noqa: PLC0415 — with the scrape
        from personalscraper.scraper.run import filed_records  # noqa: PLC0415 — idem
        from personalscraper.written_files import media_named_by  # noqa: PLC0415 — idem

        found = find_marked(folder, [mark])
        if found is None or not bears(found, mark):
            raise RungFolderLost(folder)
        with self._library_held(tunnel, folder, found):
            if folder.exists() or find_marked(folder, [mark]) != found:
                raise PlacementChanged(folder)
            named = media_named_by(found)
            if not self._is_corrected(tunnel, folder, named):
                rename_filed(found, folder, filed_records(self.config, getattr(self.acquire, "store", None)))
                log.info(
                    "tunnel.corrected_folder_named_back", tunnel_id=tunnel.id, folder=str(folder), found=str(found)
                )
                return folder
            # The new sheet is written once the seeding records have followed the folder.
            self._follow(folder, found)
            tunnel.staging_path = tunnel.filed_path = str(found)
        media_type = "tvshow" if any(one.startswith("tvshow:") for one in named) else "movie"
        refresh_corrected(self.config, folder, found, media_type, event_bus=self.event_bus, registry=self.registry)
        log.info("tunnel.corrected_folder_followed", tunnel_id=tunnel.id, folder=str(folder), found=str(found))
        return found

    def _is_corrected(self, tunnel: Tunnel, folder: Path, named: Collection[str]) -> bool:
        """Whether a folder's own sheet names the medium a correction chose, no longer the one it had.

        THE IDENTITY SAYS IT, never the sheet's name: two films of one title and two years have a sheet of one name.

        Args:
            tunnel: The correction, which carries the medium the folder was filed as.
            folder: The folder by the name it had, which its decision is on.
            named: What the sheet names (``written_files.media_named_by``); empty without a sheet of its own.

        Returns:
            Whether it does.
        """
        ids = dict(one.split(":", 2)[1:] for one in named)
        provider, _, held = (tunnel.media_key or "").partition(":")
        if held and provider in ids:
            return ids[provider] != held
        chosen, _left = self._answer(folder)
        return chosen is not None and ids.get(chosen.provider) == str(chosen.provider_id)

    def _marks(self, tunnel: Tunnel, folder: Path) -> list[str]:
        """What would prove a folder that left its name when a step was cut short, whichever of its journeys ran it.

        Args:
            tunnel: The tunnel.
            folder: The folder, by the last name known.

        Returns:
            The marks; none when every step over that folder ended.
        """
        sharing: list[Tunnel] = []
        if isinstance(self.filings, FolderTunnels):
            sharing = self.filings.on_staging_path(str(folder))
        return interrupted_marks([tunnel, *sharing])

    def ingest(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Ingest the tunnel's own torrent into the staging.

        Args:
            tunnel: The tunnel; its ``info_hash`` names the torrent.
            medium: Where the medium is, when an earlier execution put it there.

        Returns:
            Where the content landed (or the staged copy found); ``None`` for a folder dropped by
            hand, or a torrent already ingested by an execution that left its medium in place.

        Raises:
            RungBlocked: The client does not answer (``client_unreachable``), or the ingest was
                deferred on a cause that can lift (its ratio, its content's absent volume, the
                staging's room).
            RungVanished: The torrent left the client (``torrent_removed``), its files left a
                volume still mounted (``files_absent``), or the triage leaves it alone for good: kept for
                seeding only (``kept_for_seeding``) or no longer this instance's (``not_own``).
            RungOwned: The torrent left the client and the library owns the medium.
            RungRefused: No client, the torrent not completed in the client, or its ingest
                deferred on no such cause, skipped or failed (a failure names the ingest's own reason).
            SandboxGuardError: In a sandbox, the ingest directory is outside its marked, mounted
                roots; nothing is created. A no-op in prod.
        """
        from personalscraper.api.torrent import TorrentClientError, scoped  # noqa: PLC0415
        from personalscraper.conf.sandbox_guard import assert_within_sandbox  # noqa: PLC0415
        from personalscraper.conf.staging import find_ingest_dir, staging_path  # noqa: PLC0415
        from personalscraper.ingest.ingest import (  # noqa: PLC0415
            IngestContext,
            filed_reader,
            ingest_one,
        )
        from personalscraper.ingest.tracker import IngestTracker  # noqa: PLC0415

        if tunnel.info_hash is None:
            return None
        if self.torrent_client is None:
            raise RungRefused(
                "no torrent client configured",
                code=RunErrorCode.NO_TORRENT_CLIENT,
                step_reason=StepReason(StepReasonCode.INGEST_NO_TORRENT_CLIENT),
            )
        scope = self.config.torrent.active_scope()
        try:
            completed = self.torrent_client.get_completed()
        except TorrentClientError as exc:
            raise self._client_unreachable(exc) from exc
        torrent = next((t for t in scoped(completed, scope) if t.hash == tunnel.info_hash), None)
        ingest_dir = staging_path(self.config, find_ingest_dir(self.config))
        assert_within_sandbox(self.config, ingest_dir)
        ingest_dir.mkdir(parents=True, exist_ok=True)
        context = IngestContext(
            config=self.config,
            client=self.torrent_client,
            tracker=IngestTracker(self.config.paths.data_dir / "ingested_torrents.json"),
            event_bus=self.event_bus,
            scope=scope,
            ingest_dir=ingest_dir,
            staging_dir=self.config.paths.staging_dir,
            seed_checker=getattr(self.acquire, "delete_authority", None),
            provenance=self._provenance,
            filed_at=filed_reader(self._provenance),
            # No min_ratio: the ingest waits on the global ``ingest.min_ratio`` alone (rows 826, 832).
        )
        try:
            outcome = None if torrent is None else ingest_one(torrent, context)
            landed = medium or _landed(tunnel.info_hash, torrent, outcome, context)
        except TorrentClientError as exc:
            raise self._client_unreachable(exc) from exc
        if outcome is None:
            return (None if medium else landed) or self._not_completed(self.torrent_client, tunnel)
        triaged = _TRIAGE_CLOSURES.get(str(outcome.reason)) if outcome.kind is OutcomeKind.SKIPPED else None
        if triaged is not None:
            # The triage leaves this torrent alone for good (kept for seeding, or no longer this instance's):
            # nothing will ever pass the ingest, so the tunnel closes on why instead of blocking on a step error.
            raise RungVanished(triaged, f"ingest skipped by the triage: {outcome.reason}")
        dest = outcome.dest if outcome.kind in (OutcomeKind.TRANSFERRED, OutcomeKind.SKIPPED) else None
        if outcome.reason == _ALREADY_INGESTED:
            dest = landed
        if dest is not None:
            return None if dest is medium else dest
        if outcome.kind is OutcomeKind.DEFERRED:
            self._raise_deferral(outcome)
        raise RungRefused(
            f"ingest {outcome.kind}: {outcome.reason}",
            code=RunErrorCode.INGEST_REFUSED,
            params={"kind": str(outcome.kind), "reason": str(outcome.reason or outcome.kind)},
            step_reason=_ingest_step_reason(outcome, context.tally.report.reasons),
        )

    def _not_completed(self, client: QBitClient, tunnel: Tunnel) -> NoReturn:
        """End or refuse an ingest whose torrent the client does not list as completed.

        Args:
            client: The torrent client.
            tunnel: The tunnel; its ``info_hash`` names the torrent.

        Raises:
            RungOwned: The torrent is gone and the library owns the medium.
            RungVanished: The torrent is gone.
            RungBlocked: The client does not answer.
            RungWaiting: The torrent is gone and what the library owns could not be read.
            RungRefused: The client holds the torrent, not completed.
        """
        self._raise_removed(client, tunnel)
        raise RungRefused(
            f"torrent {tunnel.info_hash} is not completed in the client",
            code=RunErrorCode.TORRENT_NOT_COMPLETED,
            params={"hash": str(tunnel.info_hash)},
            step_reason=StepReason(StepReasonCode.INGEST_TORRENT_NOT_COMPLETED),
        )

    def _client_unreachable(self, error: Exception) -> RungBlocked:
        """The block of a torrent client that did not answer, or refused the sign-in.

        Args:
            error: What the client raised.

        Returns:
            The ``client_unreachable`` block, naming the active client.
        """
        from personalscraper.api.torrent import TorrentAuthError  # noqa: PLC0415

        details: BlockDetails = {"client": self.config.torrent.active}
        if isinstance(error, TorrentAuthError):
            # It answers, and refuses the engine: said so, or the person looks for a client that is not down. A 403
            # is its ban of the engine's address, which ends on its own and says nothing of the stored password.
            details["client_refusal"] = "banned" if error.http_status == _ADDRESS_BANNED else "login"
        return RungBlocked(BlockReason.CLIENT_UNREACHABLE, details, f"client unreachable: {error}")

    def _raise_removed(self, client: QBitClient, tunnel: Tunnel) -> None:
        """Close on a torrent the client holds nowhere, whatever its category: it was removed.

        A medium the library owns by its provider ids ends the tunnel ``done`` instead, with no
        closure (DESIGN § 2.6), whichever of the acquisition's sweeps closed its wanted row first.

        Args:
            client: The torrent client.
            tunnel: The tunnel; its ``info_hash`` names the torrent.

        Raises:
            RungOwned: The torrent is gone and the library owns the medium.
            RungVanished: ``torrent_removed``.
            RungBlocked: The client does not answer (``client_unreachable``).
            RungWaiting: The torrent is gone and the library could not say whether it owns the medium
                (``ownership_unknown``): the tunnel stays as it is.
        """
        from personalscraper.api.torrent import TorrentClientError  # noqa: PLC0415

        info_hash = tunnel.info_hash
        try:
            held = client.get_by_hashes({info_hash} if info_hash is not None else set())
        except TorrentClientError as exc:
            raise self._client_unreachable(exc) from exc
        if any(item.hash == info_hash for item in held):
            return
        owned = self._owned(tunnel)
        if owned is None:
            # The library could not say whether it owns the medium: the tunnel waits as it is.
            raise RungWaiting(f"{OWNERSHIP_UNKNOWN}: torrent {info_hash} is gone and ownership is unknown")
        if owned:
            raise RungOwned(f"torrent {info_hash} is gone and the library owns its medium")
        raise RungVanished(
            ClosureReason.TORRENT_REMOVED, f"torrent {info_hash} is not completed in the client: it was removed"
        )

    def _owned(self, tunnel: Tunnel) -> bool | None:
        """Whether the library owns the medium of the tunnel's acquisition, by its provider ids.

        Args:
            tunnel: The tunnel.

        Returns:
            :func:`~personalscraper.app.tunnels.closures.library_owns` over the acquire lobe: ``None``
            when the library could not say.
        """
        from personalscraper.app.tunnels.closures import library_owns  # noqa: PLC0415

        return library_owns(self.acquire, tunnel)

    def _raise_deferral(self, outcome: IngestOutcome) -> None:
        """Raise the block an ingest deferral waits on, or the closure of content gone for good.

        Args:
            outcome: The deferred outcome.

        Raises:
            RungBlocked: The deferral's block (:func:`~personalscraper.app.tunnels.blocks.deferral_block`).
            RungVanished: ``files_absent``: the content is missing from a volume still mounted, or from
                the system disk.
        """
        block = deferral_block(outcome.reason, outcome.details, mounted=self.mounted)
        if block is not None:
            raise block
        if outcome.reason == DeferralReason.CONTENT_MISSING:
            raise RungVanished(ClosureReason.FILES_ABSENT, f"ingest deferred: {outcome.reason}, its volume present")

    def sort(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Sort the medium out of the ingest directory into its category.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            Its media folder under its category; ``None`` for a medium not in the ingest directory
            (dropped in its category by hand, or found already staged).

        Raises:
            RungRefused: No medium, or its sort failed.
        """
        return self._sort(tunnel, medium, None)

    def sort_into(self, tunnel: Tunnel, medium: Path | None, folder: Path) -> Path | None:
        """Sort the medium into *folder* only: a real destination elsewhere moves nothing.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.
            folder: The media folder whose lock the execution holds.

        Returns:
            *folder*, the medium in it; ``None`` for a medium not in the ingest directory.

        Raises:
            PlacementChanged: The sorter's strategy now files the medium into another folder.
            RungRefused: No medium, or its sort failed.
        """
        return self._sort(tunnel, medium, folder)

    def _sort(self, tunnel: Tunnel, medium: Path | None, folder: Path | None) -> Path | None:
        """Sort the medium out of the ingest directory, into *folder* only when one is given.

        What the medium carries is read from the names of its files before they move, and told to the
        tunnel once they have: the media folder it lands in may be shared with other releases, and
        its own filing is the only other time its episodes are known (DESIGN § 2.8).

        Args:
            tunnel: The tunnel, which learns what its release carries.
            medium: Where the medium is.
            folder: The only media folder the move may file into; ``None`` for any.

        Returns:
            Its media folder under its category; ``None`` for a medium not in the ingest directory.

        Raises:
            PlacementChanged: *folder* given, and the real destination's media folder is another.
            RungRefused: No medium, or its sort failed.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415
        from personalscraper.conf.staging import find_ingest_dir, staging_path  # noqa: PLC0415
        from personalscraper.sorter.run import media_root_for, sort_one  # noqa: PLC0415
        from personalscraper.sorter.sorter import DESTINATION_REFUSED  # noqa: PLC0415

        sorted_to = self._sorted_away(tunnel, medium)
        if medium is not None and sorted_to is not None:
            root = media_root_for(sorted_to, self.config.paths.staging_dir)
            if root != folder:
                raise PlacementChanged(root)  # its lock is taken first
            self._sorted_into(tunnel, medium, sorted_to, root)
            return root
        medium = self._staged(tunnel, medium)
        if medium.parent != staging_path(self.config, find_ingest_dir(self.config)):
            return None
        staging_dir = self.config.paths.staging_dir

        def admit(destination: Path) -> bool:
            """Whether the real move files into the folder held.

            Args:
                destination: Where the sorter is about to move the medium.

            Returns:
                True when its media folder is *folder* (or no folder is held).
            """
            return folder is None or media_root_for(destination, staging_dir) == folder

        carried, videos = _carried_by(medium), videos_brought(medium)
        # Kept before anything moves: killed after the move, the next execution finds the medium by it.
        mark_before_rename(tunnel, medium, journeys=self._journeys)
        result = sort_one(
            medium,
            self.config,
            event_bus=self.event_bus,
            provenance=self._provenance,
            admit=admit,
            destruction=self.destruction,
        )
        if result.status == "skipped" and result.message == DESTINATION_REFUSED:
            raise PlacementChanged(media_root_for(result.destination, staging_dir))
        if result.status != "moved":
            detail = result.message or result.source.name
            raise RungRefused(
                f"sort {result.status}: {detail}",
                code=RunErrorCode.SORT_REFUSED,
                params={"status": result.status, "detail": detail},
                step_reason=_sort_reason(result),
            )
        _learn_sorted(tunnel, carried)
        tunnel.brought_files = videos
        return media_root_for(result.destination, staging_dir)

    def _sorted_away(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Find where a sort cut short had moved the medium, by what the disk knows it by.

        Args:
            tunnel: The tunnel, which keeps the mark its sort wrote before the move.
            medium: Where it was: the ingest directory.

        Returns:
            The medium, in its category or in its show's folder there; ``None`` when it is still at its place, no sort
            of it was cut short, or nothing there is proven to be it.
        """
        from personalscraper.conf.staging import find_ingest_dir, staging_path  # noqa: PLC0415

        ingest_dir = staging_path(self.config, find_ingest_dir(self.config))
        if tunnel.filed or tunnel.folder_mark is None or medium is None or medium.parent != ingest_dir:
            return None
        if os.path.lexists(medium):
            return None
        categories = [staging_path(self.config, entry) for entry in self.config.staging_dirs]
        return find_moved([one for one in categories if one != ingest_dir], tunnel.folder_mark)

    def sort_placement(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Say which media folder the sort will file the medium into, moving nothing (the sorter's dry run).

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            Its media folder under its category; ``None`` for a medium the sort will not move (none,
            or not in the ingest directory) or one it would skip or fail.
        """
        from personalscraper.conf.staging import find_ingest_dir, staging_path  # noqa: PLC0415
        from personalscraper.sorter.cleaner import NameCleaner  # noqa: PLC0415
        from personalscraper.sorter.run import (  # noqa: PLC0415
            media_root_for,
            provenance_other_work,
            provenance_type_hint,
        )
        from personalscraper.sorter.sorter import Sorter  # noqa: PLC0415

        if medium is None or medium.parent != staging_path(self.config, find_ingest_dir(self.config)):
            return None
        staging_dir = self.config.paths.staging_dir
        sorted_to = self._sorted_away(tunnel, medium)
        if sorted_to is not None:
            return media_root_for(sorted_to, staging_dir)
        # The plan types the medium as the real sort does: by the kind its grab recorded first.
        provenance = self._provenance
        known_type = provenance_type_hint(provenance)(medium) if provenance is not None else None
        other_work = None if provenance is None else provenance_other_work(provenance)
        planned = Sorter(config=self.config, cleaner=NameCleaner(), dry_run=True, other_work=other_work).sort_item(
            medium, staging_dir, known_type=known_type
        )
        if planned.status != "dry-run":
            return None
        return media_root_for(planned.destination, staging_dir)

    def _staged_medium(self, tunnel: Tunnel, medium: Path | None) -> Path:
        """The medium a rung past the sort works on: a film's or a show's, or the rung touches nothing.

        THE SORT PUTS ANYTHING IN ITS DIRECTORY, a game or a book as well: what is not in a film or a show directory
        is never cleaned, renamed nor scraped. A filed medium is in the library, not here.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is, if known.

        Returns:
            The medium.

        Raises:
            RungNoMedium: It is neither: a person is told, and says what it is.
            RungOwned: A book, an album or an application no request waits on is in its place, with nothing in it
                that may be a film: the journey is over.
        """
        from personalscraper.conf.staging import (  # noqa: PLC0415
            find_by_file_type,
            folder_name,
            folder_names_of,
            is_staged_medium,
        )
        from personalscraper.core.media_types import FileType  # noqa: PLC0415
        from personalscraper.sorter.file_type import may_hold_a_film  # noqa: PLC0415

        path = self._staged(tunnel, medium)
        if tunnel.filed or is_staged_medium(self.config, path):
            return path
        filed_as_is = {
            name
            for kind in (FileType.EBOOK, FileType.AUDIO, FileType.APP)
            for name in folder_names_of(self.config, kind)
        }
        if tunnel.wanted_id is None and path.parent.name in filed_as_is and not may_hold_a_film(path):
            raise RungOwned(f"{path.name} is in its place, {path.parent.name}: there is no medium to file")
        raise RungNoMedium(
            path,
            movies=folder_name(find_by_file_type(self.config, FileType.MOVIE)),
            shows=folder_name(find_by_file_type(self.config, FileType.TVSHOW)),
        )

    def clean(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Clean the medium's folder: its archives extracted, its samples stripped, its name re-cleaned.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            The folder after a reclean renamed it.

        Raises:
            RungRefused: No medium, neither a film nor a show (:class:`RungNoMedium`), its clean failed, or archives
                are left: relaunched, the tunnel extracts them again.
            RungOwned: A book, an album or an application, in its place already.
        """
        from personalscraper.core.destruction_port import require_destruction  # noqa: PLC0415
        from personalscraper.process.run import clean_item  # noqa: PLC0415

        folder = self._staged_medium(tunnel, medium)
        with following_renames(self._following(tunnel, self._renamed)):
            cleaned = clean_item(
                folder, self.config, event_bus=self.event_bus, journal=require_destruction(self.destruction)
            )
        if cleaned.report.error_count:
            problems = _problems(cleaned.report.reasons) or cleaned.folder.name
            raise RungRefused(
                f"clean failed: {problems}", code=RunErrorCode.CLEAN_FAILED, params={"problems": problems}
            )
        if (left := _archives_reason(cleaned.folder, cleaned.report.reasons)) is not None:
            problems = left.code.value
            raise RungRefused(
                f"clean failed: {problems}",
                code=RunErrorCode.CLEAN_FAILED,
                params={"problems": problems},
                step_reason=left,
            )
        return cleaned.folder

    def scrape(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Scrape the medium, its decision written when it needs one, and name the tunnel's medium.

        The folder's decision rules the scrape (DESIGN § 2.10): resolved by an operator, the folder is
        scraped with the identity chosen (``scrape_item_forced``), never matched again; else it is
        matched, unless a person sent it to arbitration by hand (``identity_pending`` at once), and a match
        the scrape cannot settle alone files its decision and blocks the tunnel
        ``identity_pending``, which the decision's resolve lifts. A clean match is recorded as a
        decision the engine settled (ruling O-3 A: on the tunnel path only). A filed medium's
        correction (ruling O-11 A) scrapes its library folder in place, with the identity chosen only,
        and keeps the folder it renamed as the one filed.

        A scrape that passes sets ``tunnel.media_key`` from the NFO it left (:func:`_media_key`),
        the same for a decision settled before this run, and moves the folder's decision with the
        folder it renamed; the runner saves the tunnel with the rung. A scrape that does not pass
        leaves the tunnel as it was. What a passing scrape could not put in place is kept on the tunnel (``lacks``).

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            The folder after the scrape renamed it.

        Raises:
            PlacementChanged: Another journey works on the staged folder the medium joins; nothing moved.
            SheetAwaited: Another journey is still to write the sheet of that folder; nothing moved.
            RungBlocked: The scrape failed with every provider of a chain unreachable
                (``provider_unreachable``, the first of them named), or the medium awaits a decision
                (``identity_pending``, by hand).
            RungRefused: No medium, neither a film nor a show, a filed medium whose new name another library
                folder holds (``library_folder_taken``), or its scrape failed otherwise (``provider_key_refused``
                when every provider of a chain refused its key, the first of them named; ``question_unwritten`` when the
                decision it needs could not be written, tried again).
            RungOwned: A person asked for another release than a film's too short one: its files are set aside.
        """
        from personalscraper.api.metadata.registry import ProviderExhaustedEvent  # noqa: PLC0415
        from personalscraper.scraper.run import is_enqueued  # noqa: PLC0415

        folder = self._staged_medium(tunnel, medium)
        self._audio.finish_too_short(tunnel, folder)
        chosen, left = self._answer(folder)
        if tunnel.filed and chosen is None:
            raise RungBlocked(BlockReason.IDENTITY_PENDING, {}, "the filed medium awaits its decision")
        # The scraper turns an exhausted chain into a failed result: the registry's event, on the
        # boundary's bus, still says whether every provider of it failed to answer.
        exhausted: list[ProviderExhaustedEvent] = []
        if tunnel.filed:
            # Its rename tells no listener: what proves the folder is kept before the scrape begins.
            mark_before_rename(tunnel, folder, journeys=self._journeys)
        token = self.event_bus.subscribe(ProviderExhaustedEvent, exhausted.append)
        try:
            with self._telling_when_broken(tunnel, folder):
                result = self._scraped(tunnel, folder, chosen, left)
        finally:
            self.event_bus.unsubscribe(token)
        if result.folder_taken is not None:
            self._told_as_it_is(tunnel, folder)
            raise RungRefused(
                f"scrape failed: {result.error}",
                code=RunErrorCode.LIBRARY_FOLDER_TAKEN,
                params={"folder": result.folder_taken},
                step_reason=StepReason(StepReasonCode.SCRAPE_LIBRARY_FOLDER_TAKEN, {"folder": result.folder_taken}),
            )
        if tunnel.filed and result.action == "skipped_no_category":
            # Nothing was written: passed, it would say the film is the one chosen.
            result.action, result.error = "error", "no category of the library fits the medium chosen"
        if result.action == "error":
            self._wait_for_the_sheet(tunnel, folder, result)
            self._refused(tunnel, folder, result, exhausted)
        if result.question_unwritten:
            # Waiting for an answer to a question nobody sees would be for ever: a relaunch asks it again.
            raise RungRefused(
                "scrape failed: the question of its identity could not be written",
                code=RunErrorCode.QUESTION_UNWRITTEN,
                step_reason=StepReason(StepReasonCode.SCRAPE_QUESTION_UNWRITTEN),
            )
        if is_enqueued(result):
            raise RungBlocked(
                BlockReason.IDENTITY_PENDING,
                {"trigger": result.decision_trigger},
                f"scrape awaits a decision: {result.decision_trigger}",
            )
        if chosen is None:
            self._record_engine_match(folder, result)
        self._follow(folder, result.media_path)
        if tunnel.filed:
            tunnel.filed_path = str(result.media_path)
            refresh_corrected(
                self.config,
                folder,
                result.media_path,
                result.media_type,
                event_bus=self.event_bus,
                registry=self.registry,
            )
        tunnel.media_key = self._keyed(result)
        self._record_chosen(tunnel, chosen, result)
        keep_remarks(self.config.paths.data_dir, tunnel.id, result.media_path.name, result.reasons)
        tunnel.lacks = tuple(
            StepReason(one.code, {"name": result.media_path.name, **one.params})
            for one in result.reasons
            if "part" in one.params  # what names no image nor sheet is a remark, said beside
        )
        return result.media_path

    def _wait_for_the_sheet(self, tunnel: Tunnel, folder: Path, result: ScrapeResult) -> None:
        """Wait, asking nobody, when the staged folder the medium was refused to join is still to have its sheet.

        Args:
            tunnel: The tunnel.
            folder: Its folder.
            result: What the scrape answered.

        Raises:
            SheetAwaited: It is; nothing moved.
        """
        refusal = result.refusal
        if refusal is None or refusal.code is not StepReasonCode.SCRAPE_MERGE_IDENTITY_UNVERIFIED:
            return
        first = folder.with_name(str(refusal.params["newName"]))
        if self._journeys is not None and sheet_awaited(first, tunnel, self._journeys):
            raise SheetAwaited(first)

    def _told_as_it_is(self, tunnel: Tunnel, folder: Path, *, at_once: bool = True) -> None:
        """Tell the index the medium a filed folder now is, when a correction stopped once its new sheet was written.

        THE SHEET SAYS IT, never how the correction ended: the pass before may have been killed past it. A folder that
        kept its name was told to nobody, and the library went on listing the former medium. It never raises: the
        correction is already refused for its own reason.

        Args:
            tunnel: The tunnel; a staged medium's is not in the index.
            folder: The folder, by the name it had; one that left it is told where its new name is taken up.
            at_once: ``False`` for a worker being stopped: it is written down, and the supervisor tells it.
        """
        from personalscraper.written_files import media_named_by  # noqa: PLC0415 — idem

        if not tunnel.filed:
            return
        try:
            mark = tunnel.folder_mark
            place = folder if folder.is_dir() or mark is None else find_marked(folder, [mark])
            if place is None or (at_once and place != folder):
                return
            named = media_named_by(place)
            if not named or not self._is_corrected(tunnel, folder, named):
                return
            kind = "tvshow" if any(one.startswith("tvshow:") for one in named) else "movie"
            if at_once:
                refresh_corrected(self.config, folder, place, kind, event_bus=self.event_bus, registry=self.registry)
            else:
                owe_corrected(self.config, folder, place, kind)
        except Exception:  # the relaunch tells it
            log.warning("tunnel.corrected_folder_not_told", folder=str(folder), exc_info=True)

    @contextmanager
    def _telling_when_broken(self, tunnel: Tunnel, folder: Path) -> Iterator[None]:
        """Leave a filed folder as the library lists it when what nothing foresaw breaks its correction off.

        One that left its name is settled as the next pass would, which only a person may ask: it takes the name of
        its own sheet, the index told, or its former one back. What broke it off is raised, never a failure of this.

        Args:
            tunnel: The tunnel.
            folder: The folder, by the name it had.

        Yields:
            Nothing: the scrape runs.

        Raises:
            PlacementChanged: Another act holds the folder: nothing moved, and nothing is told.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415

        try:
            yield
        except PlacementChanged:
            raise
        except Exception:
            mark = tunnel.folder_mark if tunnel.filed else None
            if mark is None or folder.exists() or not folder.parent.is_dir():
                self._told_as_it_is(tunnel, folder)
                raise
            try:
                self._cut_short(tunnel, folder, mark)
            except Exception:  # the next pass tries again
                log.warning("tunnel.broken_correction_not_settled", folder=str(folder), exc_info=True)
            raise
        except BaseException:  # the worker is being stopped: no time to tell it
            self._told_as_it_is(tunnel, folder, at_once=False)
            raise

    def _keyed(self, result: ScrapeResult) -> str | None:
        """Name the medium just scraped by its own sheet.

        Args:
            result: The scrape's result.

        Returns:
            Its key, as :func:`_media_key` answers it; ``None`` too for a folder gone from a disk that is there:
            nothing is left to name, and the next step closes the journey over its absent files.

        Raises:
            RungBlocked: ``content_missing``: its disk left under the scrape. The journey waits for it, and reads
                the sheet at the remount.
            RungRefused: The sheet is there and cannot be read.
        """
        try:
            return _media_key(result.media_type, result.media_path)
        except (RungRefused, FileNotFoundError) as exc:
            volume = volume_of(str(result.media_path))
            if volume is None or self.mounted(volume):
                if isinstance(exc, RungRefused):
                    raise
                log.warning("tunnel.folder_gone_after_scrape", folder=str(result.media_path))
                return None
            raise RungBlocked(
                BlockReason.CONTENT_MISSING,
                {"path": str(result.media_path), "volume": volume},
                f"the medium's volume is not mounted: {volume}",
            ) from exc

    def _refused(
        self, tunnel: Tunnel, folder: Path, result: ScrapeResult, exhausted: list[ProviderExhaustedEvent]
    ) -> NoReturn:
        """Say why a scrape failed, its folder's records on the name it left it.

        Args:
            tunnel: The tunnel.
            folder: The folder before the scrape.
            result: What the scrape answered.
            exhausted: The providers' chains that ran out during it.

        Raises:
            RungBlocked: A chain's providers were unreachable or answered an error of their own, those that did
                answer holding nothing.
            RungRefused: It failed otherwise.
            RungOwned: The film is too short, and a person asked for another release: its files are set aside.
        """
        self._told_as_it_is(tunnel, folder)
        self._follow(folder, result.media_path)
        if tunnel.filed and result.media_path != folder:
            # IT KEEPS ITS NEW NAME: its new sheet is written, or its former name was taken. On the former path,
            # a relaunch would find no folder and close the journey over a correction half made.
            tunnel.filed_path = tunnel.staging_path = str(result.media_path)
            refresh_corrected(
                self.config,
                folder,
                result.media_path,
                result.media_type,
                event_bus=self.event_bus,
                registry=self.registry,
            )
        unanswered = next((event for event in exhausted if _waited_for(event) is not None), None)
        errors = 0 if unanswered is None else _errors_in_a_row(tunnel, unanswered)
        if unanswered is not None and errors <= _MAX_ERRORS_IN_A_ROW:
            waited: BlockDetails = {"provider": _waited_for(unanswered)}
            if errors:
                waited[_ERROR_ANSWERS] = errors
            raise RungBlocked(BlockReason.PROVIDER_UNREACHABLE, waited, f"scrape failed: {result.error}")
        refused = next(
            (event for event in exhausted if event.attempted and all(map(_key_refused, event.attempted))),
            None,
        )
        if refused is not None:
            # A REFUSED KEY IS SAID BY ITS CODE ([947]): the provider's own text is English and names
            # nothing a reader can act on. It is no block: no probe lifts it, only a new key does.
            raise RungRefused(
                f"scrape failed: {result.error}",
                code=RunErrorCode.PROVIDER_KEY_REFUSED,
                params={"provider": str(refused.attempted[0].provider)},
                step_reason=StepReason(
                    StepReasonCode.SCRAPE_KEY_REFUSED, {"provider": str(refused.attempted[0].provider)}
                ),
            )
        refusal = result.refusal or _coded_refusal(result)
        if refusal is not None and result.media_type == "movie":
            refusal = self._audio.too_short(tunnel, result.media_path, refusal)
        raise RungRefused(
            f"scrape failed: {result.error}",
            code=RunErrorCode.SCRAPE_FAILED,
            params={"error": str(result.error)},
            step_reason=refusal,
        )

    def _answer(self, folder: Path) -> tuple[OperatorChoice | None, bool]:
        """Read what a person said of a folder's identity.

        Args:
            folder: The folder.

        Returns:
            The identity they chose, if any; and whether they left the folder as it is. Left so, a folder is climbed
            by no pass: a person took it up again, or a new release was sorted into it. The scrape then asks its
            question afresh, or its journey would wait on a decision no one sees.

        Raises:
            RungBlocked: They sent it to arbitration and no one chose yet. A clean match would settle it with the
                very identity they doubt.
        """
        records = self._decisions()
        if records is None:
            return None, False
        row = records.of_folder(folder)
        if row is not None and row.awaits_a_person:
            raise RungBlocked(BlockReason.IDENTITY_PENDING, {"trigger": row.trigger}, "sent to arbitration by hand")
        return records.operator_choice(folder), row is not None and row.status == "dismissed"

    def _former_done(self, decision_id: int) -> None:
        """Forget what a choice had moved out of its folder, now it is done; a failure is logged.

        Left, it moves nothing again: the kept place says it is whole.

        Args:
            decision_id: The decision.
        """
        from personalscraper.scraper.decision_writer import DecisionWriteError, DecisionWriter  # noqa: PLC0415

        db_path = self._app_db()
        try:
            if db_path is not None:
                DecisionWriter(db_path).former_done(decision_id)
        except DecisionWriteError as exc:
            log.warning("tunnel.former_not_forgotten", decision_id=decision_id, error=str(exc))
        self.event_bus.emit(StagingChanged(media_id=str(decision_id)))  # « Maintenance » lists what is kept

    def _record_chosen(self, tunnel: Tunnel, chosen: OperatorChoice | None, result: ScrapeResult) -> None:
        """Say on the provenance of a staged folder's torrents which medium a person said it holds.

        A filed medium's choice forgets what it had moved out of its folder, now done.

        Args:
            tunnel: The tunnel; a filed medium's torrents keep what was recorded at its filing.
            chosen: What a person chose, or ``None`` when no one did.
            result: The scrape's result.
        """
        if chosen is not None and chosen.former is not None:
            self._former_done(chosen.decision_id)
        if chosen is None or tunnel.filed:
            return
        from personalscraper.dispatch import record_folder_medium  # noqa: PLC0415

        provenance = self._provenance
        if provenance is not None:
            record_folder_medium(provenance, result.media_type, result.media_path, chosen.provider, chosen.provider_id)

    def _scraped(self, tunnel: Tunnel, folder: Path, chosen: OperatorChoice | None, left: bool) -> ScrapeResult:
        """Scrape the folder, what is recorded of it following each rename at once.

        Its decision follows once the scrape ended: what the scrape settles is recorded on the folder it began on.

        Args:
            tunnel: The tunnel.
            folder: The folder.
            chosen: The identity an operator chose for it, if any.
            left: Whether a person left it as it is: its question is asked again.

        Returns:
            The scrape's result.
        """
        from personalscraper.core.destruction_port import require_destruction  # noqa: PLC0415
        from personalscraper.scraper.run import (  # noqa: PLC0415
            open_scrape_context,
            scrape_item,
            scrape_item_forced,
        )

        with (
            following_renames(self._following(tunnel, self._records_renamed)),
            open_scrape_context(
                self.settings,
                self.config,
                event_bus=self.event_bus,
                registry=self.registry,
                journal=require_destruction(self.destruction),
                decisions=self.decisions,
            ) as context,
        ):
            context.scraper.typed_year = self._typed_on(tunnel, folder)
            if chosen is not None:
                former = self._former(tunnel, folder, chosen)
                with (
                    self._correcting(tunnel, folder, former),
                    self._entering_staged(folder) as context.scraper.enter_staged,
                ):
                    context.scraper.former = former
                    return scrape_item_forced(folder, chosen.media_kind, chosen.provider, chosen.provider_id, context)
            context.reopens = left
            with self._entering_staged(folder) as context.scraper.enter_staged:
                return scrape_item(folder, context)

    def _former(self, tunnel: Tunnel, folder: Path, chosen: OperatorChoice) -> FormerAside | None:
        """What moves out of a filed medium's folder the files its operator confirmed, before the new ones come.

        WHERE NO FILE WAS SHOWN, one keeps apart the sheet a person put since: the new one bears its name.

        Args:
            tunnel: The tunnel.
            folder: The folder.
            chosen: The identity chosen, and the files confirmed with it.

        Returns:
            It; ``None`` when the medium chosen is the one the folder's sheet names, whose files these are.

        Raises:
            RungRefused: The folder is on none of the library's disks: nothing moved.
        """
        from personalscraper.core.destruction_port import require_destruction  # noqa: PLC0415

        if not tunnel.filed:
            return None
        order = chosen.former
        if order is None:
            from personalscraper.written_files import media_named_by  # noqa: PLC0415 — idem

            named = media_named_by(folder)
            if f"{chosen.media_kind}:{chosen.provider}:{chosen.provider_id}" in named:
                return None
            order = FormerOrder.unasked(chosen.decision_id, named)
        disk = next((one.path for one in self.config.disks if folder.is_relative_to(one.path)), None)
        if disk is None:
            raise RungRefused(
                f"scrape failed: {folder} is on no disk of the library",
                code=RunErrorCode.SCRAPE_FAILED,
                params={"error": "the folder is on no disk of the library"},
            )
        journal = require_destruction(self.destruction)
        return FormerAside(
            order,
            title=folder.name,
            disk=disk,
            kind=chosen.media_kind,
            written=WrittenFiles(Path(self.config.app_db_path)),
            journal=journal,
            decision=chosen.decision_id,
        )

    @contextmanager
    def _library_held(self, tunnel: Tunnel, *folders: Path) -> Iterator[None]:
        """Hold a filed medium's folder, by each name it may have, against the library's other acts.

        The journey holds the folder's own tunnel lock already, which comes first
        (:mod:`personalscraper.former_files`).

        Args:
            tunnel: The tunnel.
            folders: The names, the one the journey knows first.

        Yields:
            Nothing: they are held; a staged medium holds none.

        Raises:
            PlacementChanged: Another act still holds one of them: nothing moved, and the journey waits.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415
        from personalscraper.core.sqlite import SqliteLockError  # noqa: PLC0415
        from personalscraper.lock import library_folders_lock  # noqa: PLC0415

        with ExitStack() as held:
            if tunnel.filed:
                try:
                    held.enter_context(
                        library_folders_lock(folders, self.config.paths.data_dir, timeout=CORRECTION_WAIT_S)
                    )
                except SqliteLockError as exc:
                    raise PlacementChanged(folders[0]) from exc
            yield

    @contextmanager
    def _correcting(self, tunnel: Tunnel, folder: Path, former: FormerAside | None) -> Iterator[None]:
        """Hold a filed medium's folder and what is kept apart of it while the scrape corrects it.

        The journey holds the folder's own tunnel lock already, which the library's deletion does not read: it takes
        the library's. The order of the three is :mod:`personalscraper.former_files`'s.

        Args:
            tunnel: The tunnel.
            folder: The folder.
            former: What moves its former files out, if anything does.

        Yields:
            Nothing: they are held; a staged medium holds none.

        Raises:
            PlacementChanged: Another act still holds one of them: nothing moved, and the journey waits.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415
        from personalscraper.core.sqlite import SqliteLockError  # noqa: PLC0415
        from personalscraper.former_files import place_held  # noqa: PLC0415
        from personalscraper.lock import library_folder_lock  # noqa: PLC0415

        if not tunnel.filed:
            yield
            return
        data_dir = self.config.paths.data_dir
        with ExitStack() as held:
            try:
                held.enter_context(library_folder_lock(folder, data_dir, timeout=CORRECTION_WAIT_S))
                if former is not None:
                    held.enter_context(place_held(former.place, data_dir, timeout=CORRECTION_WAIT_S))
            except SqliteLockError as exc:
                raise PlacementChanged(folder) from exc
            yield

    @contextmanager
    def _entering_staged(self, scraped: Path) -> Iterator[Callable[[Path], None]]:
        """Let a scrape join another staged folder, held as the rungs hold theirs until the scrape has ended.

        Args:
            scraped: The folder scraped, which this journey holds already.

        Yields:
            What takes a folder's lock, and raises :class:`PlacementChanged` when another journey works on it: nothing
            moved, and the journey waits for that folder.
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415
        from personalscraper.lock import (  # noqa: PLC0415
            acquire_tunnel_lock,
            release_tunnel_lock,
            tunnel_lock_file,
            tunnel_locks_dir_for,
        )

        held: list[Path] = []

        def enter(folder: Path) -> None:
            """Hold a staged folder.

            Args:
                folder: It.

            Raises:
                PlacementChanged: Another journey works on it.
            """
            locks = tunnel_locks_dir_for(self.config.paths.data_dir)
            if tunnel_lock_file(folder, locks) == tunnel_lock_file(scraped, locks):
                return
            # No writer to ask about: none starts while this journey runs.
            lock = acquire_tunnel_lock(folder, lambda: False, locks)
            if lock is None:
                raise PlacementChanged(folder)
            held.append(lock)

        try:
            yield enter
        finally:
            for lock in held:
                release_tunnel_lock(lock)

    def _decisions(self) -> DecisionRecords | None:
        """The decisions of ``app.db``, which the scrape reads.

        Returns:
            Them; ``None`` when ``app.db`` does not exist.
        """
        from personalscraper.app.tunnels.decisions import DecisionRecords  # noqa: PLC0415 — the service loads here

        db_path = self._app_db()
        return DecisionRecords(db_path) if db_path is not None else None

    def _app_db(self) -> Path | None:
        """``app.db``, where the decisions are read and written.

        Returns:
            Its path; ``None`` when it does not exist (this lookup creates none).
        """
        db_path = self.config.app_db_path
        return db_path if db_path.exists() else None

    def _record_engine_match(self, folder: Path, result: ScrapeResult) -> None:
        """Record the scrape's clean match as a decision the engine settled (ruling O-3 A).

        Only a match the scrape made now (:func:`~personalscraper.scraper.run.record_engine_decision`);
        nothing without a library index.

        Args:
            folder: The folder as it was scraped (the decisions' key, a pending one settled).
            result: The scrape's result.
        """
        from personalscraper.scraper.run import record_engine_decision  # noqa: PLC0415 — the engine loads here

        if self.decisions is not None and self._app_db() is not None:
            record_engine_decision(folder, result, self.decisions)

    @staticmethod
    def _typed_on(tunnel: Tunnel, folder: Path) -> int | None:
        """The year a person typed that a folder's name may carry: no source gave it, so no search relies on it.

        Args:
            tunnel: The tunnel.
            folder: The film's folder.

        Returns:
            The one its name carries, corrected since or not; else the last typed.
        """
        carried = (one for one in former_years(tunnel) if folder.name.endswith(f"({one})"))
        return next(carried, last_year_typed(tunnel))

    def _following(self, tunnel: Tunnel, renamed: Callable[[Tunnel, Path, Path], None]) -> Following:
        """Listen to the renames of a rung.

        Args:
            tunnel: The tunnel.
            renamed: What a rename moves.

        Returns:
            The listener; a merge that left something behind is recorded, and moves nothing.
        """

        def parted(old: Path, new: Path) -> None:
            """Record the folder that took a part of the medium's.

            Args:
                old: The folder, still there.
                new: The folder that took the rest.
            """
            if not tunnel.filed:
                follow_part(old, new, provenance=self._provenance)

        def renaming(old: Path) -> None:
            """Keep what proves the folder, before it leaves its name.

            Args:
                old: The folder.
            """
            mark_before_rename(tunnel, old, journeys=self._journeys)

        return Following(partial(renamed, tunnel), parted, renaming)

    @property
    def _journeys(self) -> JourneysOnFolder | None:
        """Where the journeys on a staged folder are read and saved, when this kernel set has them.

        Returns:
            It, or ``None``.
        """
        return self.filings if isinstance(self.filings, JourneysOnFolder) else None

    def _records_renamed(self, tunnel: Tunnel, folder: Path, renamed: Path) -> None:
        """Take what is recorded of a staged folder along with its rename, at once: what fails later finds it.

        The journeys on the folder, this one included, and the provenance of its torrents
        (:func:`~personalscraper.app.tunnels.renames.follow_rename`). Left on the former name, the next relaunch
        would find no folder and close the journey over a medium still in the staging, and the filing would point
        no seeding obligation at the library. A filed medium's folder is the library's, whose rename takes its own
        records along.

        Args:
            tunnel: The tunnel.
            folder: The folder before.
            renamed: The folder after.
        """
        if tunnel.filed:
            return
        follow_rename(
            folder,
            renamed,
            journeys=self._journeys,
            provenance=self._provenance,
        )
        tunnel.staging_path, tunnel.folder_mark = str(renamed), None

    def _renamed(self, tunnel: Tunnel, folder: Path, renamed: Path) -> None:
        """Take a staged folder's records and its decision along with its rename.

        Args:
            tunnel: The tunnel.
            folder: The folder before.
            renamed: The folder after.
        """
        if tunnel.filed:
            return
        self._records_renamed(tunnel, folder, renamed)
        self._follow(folder, renamed)

    def _follow(self, folder: Path, renamed: Path) -> None:
        """Move the folder's decision with the folder its scrape renamed.

        Args:
            folder: The folder before the scrape.
            renamed: The folder after it.
        """
        if self.decisions is not None and self._app_db() is not None and renamed != folder:
            self.decisions.follow(folder, renamed)

    def cleanup(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Remove the empty directories under the medium's folder.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            ``None``: the folder stays where it is.
        """
        from personalscraper.core.destruction_port import require_destruction  # noqa: PLC0415
        from personalscraper.process.run import cleanup_item  # noqa: PLC0415

        cleanup_item(
            self._staged(tunnel, medium),
            config=self.config,
            event_bus=self.event_bus,
            journal=require_destruction(self.destruction),
        )
        return None

    def enforce(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Enforce the medium's structure: names sanitized below its folder, structure and coherence.

        The folder's own name is left alone (``run_enforce(item=)``): the scrape gave it its
        canonical name, and the medium keeps the path the next rungs read.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            ``None``: the folder stays where it is.

        Raises:
            RungRefused: No medium, or the enforce failed on it.
        """
        from personalscraper.enforce.run import run_enforce  # noqa: PLC0415

        item = self._staged(tunnel, medium)
        report = run_enforce(
            self.settings, self.config, event_bus=self.event_bus, item=item, destruction=self.destruction
        )
        if report.error_count:
            problems = _problems(report.reasons) or str(report.error_count)
            raise RungRefused(
                f"enforce failed: {problems}",
                code=RunErrorCode.ENFORCE_FAILED,
                params={"problems": problems},
                step_reason=next((one for one in report.reasons if one.code in PROBLEM_CODES), None),
            )
        return None

    def verify(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Verify the medium, fixing what can be fixed.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        A year typed on its card is written first into a film's sheet that says none: the naming fix reads it there.
        A fix that renames the folder takes its tunnel and its decision along at once (:meth:`_renamed`): what refuses
        the medium after, or breaks, finds them on the new name.

        Returns:
            The folder after a fix renamed it.

        Raises:
            RungRefused: No medium, or it is blocked; or it lacks the audio asked, which a person answers.
            RungOwned: A person asked for another release: its files are set aside.
        """
        from personalscraper.verify.film_year import lacks_only_its_year  # noqa: PLC0415
        from personalscraper.verify.run import verify_one  # noqa: PLC0415

        staged = self._staged(tunnel, medium)
        self._audio.judge(tunnel, staged)
        folder = self._dated(tunnel, staged)
        with following_renames(self._following(tunnel, self._renamed)):
            result = verify_one(folder, self.settings, self.config, event_bus=self.event_bus)
        if result.status not in _DISPATCHABLE:
            checks = "; ".join(result.error_codes)
            raise RungRefused(
                f"verify {result.status}: {checks}",
                code=RunErrorCode.VERIFY_BLOCKED,
                params={"status": result.status, "checks": checks},
                step_reason=_verify_reason(
                    result.media_path,
                    result.error_codes,
                    asks_year=_SHEET_CHECK in result.error_codes and lacks_only_its_year(result.media_path),
                ),
            )
        if result.media_type == "tvshow" and self._own_left(tunnel, result.media_path):
            raise RungRefused(
                f"verify blocked: {_UNPLACED}",
                code=RunErrorCode.VERIFY_BLOCKED,
                params={"status": "blocked", "checks": _UNPLACED},
                step_reason=_verify_reason(result.media_path, (_UNPLACED,)),
            )
        return result.media_path

    def _dated(self, tunnel: Tunnel, folder: Path) -> Path:
        """Date a film by the year typed on its card, and rename a folder that carries one typed wrong.

        The naming fix leaves alone a folder that carries a year, whichever it is. Done again, it changes nothing.

        Args:
            tunnel: The tunnel.
            folder: The film's folder.

        Returns:
            The folder, renamed when its year was corrected.

        Raises:
            RungRefused: Another folder bears the right name: the two are not merged.
        """
        from personalscraper.naming_patterns import PATTERNS  # noqa: PLC0415
        from personalscraper.verify.checks.nfo import movie_nfo_of  # noqa: PLC0415
        from personalscraper.verify.film_year import date_film, dated_name, film_year  # noqa: PLC0415

        year, former = typed_year(tunnel), former_years(tunnel)
        if year is None:
            return folder
        # STILL THE APPLICATION'S SHEET once dated, or corrected into another film the folder would keep it.
        with WrittenFiles(self._app_db()).rewriting(movie_nfo_of(folder, PATTERNS)):
            date_film(folder, year, instead_of=former)
        named = folder.with_name(dated_name(folder, year, former))
        if named == folder or film_year(folder) != str(year):
            return folder
        if named.exists():
            raise RungRefused(
                f"verify blocked: {_NAMING_CHECK}",
                code=RunErrorCode.VERIFY_BLOCKED,
                params={"status": "blocked", "checks": _NAMING_CHECK},
                step_reason=_verify_reason(folder, (_NAMING_CHECK,)),
            )
        with following_renames(self._following(tunnel, self._renamed)):
            rename_folder(folder, named)
        return named

    def _own_left(self, tunnel: Tunnel, folder: Path) -> bool:
        """Whether the show verifies by another release's episodes, this tunnel's own being left unplaced.

        Args:
            tunnel: The tunnel.
            folder: The folder, as the tunnels name it.

        Returns:
            Whether it does (:func:`left_by_filing`).
        """
        sharing: list[Tunnel] = []
        if isinstance(self.filings, FolderTunnels):
            sharing = self.filings.on_staging_path(str(folder))
        return left_by_filing(tunnel, folder, sharing)

    def trailers(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Fetch the medium's trailer, the trailers step restricted to it; never blocks.

        An existing trailer is one obtained; a step the settings turn off fetches nothing and misses nothing.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            ``None``: the folder stays where it is.

        Raises:
            RungWithout: No trailer came: the tunnel climbs on, and its journey says so.
        """
        from personalscraper.trailers.step import run_trailers  # noqa: PLC0415

        report = run_trailers(
            self.config,
            self.config.paths.staging_dir,
            [_TrailerCandidate(self._staged(tunnel, medium))],
            event_bus=self.event_bus,
            registry=self.registry,
        )
        obtained = sum(report.counts.get(name, 0) for name in ("downloaded", "already_present"))
        without = report.status == "error" or (any(report.counts.values()) and not obtained)
        keep_trailer_remark(self.config.paths.data_dir, tunnel.id, report.reasons if without else ())
        if without:
            raise RungWithout("no trailer came")
        return None

    def dispatch(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """File the medium (:meth:`_file`), its progress kept where the screens read it.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            ``None``: the staging path stays the tunnel's last.

        Raises:
            RungBlocked: No disk it may file on has the room (``library_full``).
            RungRefused: No medium, it no longer verifies, or the dispatch skipped or failed it.
            RungSuperseded: A release chosen later holds the medium's place: nothing was filed.
        """
        from personalscraper.app.store.filing_board import AppFilingBoard  # noqa: PLC0415 — the engine loads lazily
        from personalscraper.core.video_length import each_length_read_once  # noqa: PLC0415 — idem
        from personalscraper.dispatch.copy_hold import files_copied  # noqa: PLC0415 — idem
        from personalscraper.dispatch.filing_progress import reporting_filings  # noqa: PLC0415 — idem

        staged = {} if medium is None else files_copied(medium)
        # What is judged here and what the filing judges next go by one reading of each length.
        with reporting_filings(AppFilingBoard(self.config.app_db_path, tunnel.id)), each_length_read_once():
            filed = self._file(tunnel, medium)
        self._drop_cut_copies({} if medium is None else {r: f for r, f in staged.items() if not (medium / r).exists()})
        return filed

    def _drop_cut_copies(self, filed: dict[str, list[int]]) -> None:
        """Remove what the copies cut short left on the disks, of the media that are filed now.

        Those of the journeys filed before are judged too: the disk that held one may have been away then. Never
        raises: the medium is filed.

        Args:
            filed: The files this filing took out of the staging, as they were there.
        """
        from personalscraper.dispatch.begun_copies import (  # noqa: PLC0415 — idem
            drop_ended_records,
            drop_filed_copies,
            videos_of,
        )

        gone = videos_of(filed)

        def all_filed(videos: frozenset[str]) -> bool:
            """Say whether this filing or an earlier one filed each of these videos."""
            missing = set(videos - gone)
            if missing and isinstance(self.filings, ListedTunnels):
                for one in self.filings.listed():
                    if one.filed_path is not None and not missing.isdisjoint(one.brought_files):
                        missing -= _still_filed(Path(one.filed_path), one.brought_files)
            return not missing

        try:
            drop_filed_copies(self.config, all_filed, self.destruction)
            drop_ended_records(self.config)
        except Exception as exc:
            log.warning("tunnel.cut_copies_unread", error=str(exc), exc_info=True)

    def _file(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """File the medium on its disk, under the disk's dispatch lock, then what the batch runs after.

        The medium is verified again, without fixes, for its category: a dispatch files only what
        verifies at the moment it files, and a tunnel resumed at this rung has no earlier result.
        After the filing: the records of what it placed, the post-dispatch maintenance and the
        reconcile of the acquisition it closes, as the batch's dispatch step runs them. The medium
        is filed, so the rung has passed whatever they raise: what fails is owed and tried again
        (:mod:`.filed_index`).

        The media folder it filed into is kept on the tunnel (``filed_path``), which the Plex check
        reads. The runner saves it as soon as the filing is complete: a tunnel stopped in what runs
        after never runs this rung again.

        With the records of what is in place, and a tunnel that knows its medium and its choice
        date, the last chosen wins (DESIGN § 2.8): the dispatch is handed the rule bound to the
        tunnel's release, and each unit it filed — the film, or each episode — is recorded.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            ``None``: the staging path stays the tunnel's last.

        Raises:
            RungBlocked: No disk it may file on has the room (``library_full``).
            RungRefused: No medium, it no longer verifies, or the dispatch skipped or failed it.
            RungSuperseded: A release chosen later holds the medium's place: nothing was filed.
        """
        from personalscraper.app.tunnels.filed_index import owing_filings, settle_filing  # noqa: PLC0415
        from personalscraper.app.tunnels.film_ending import FilmJourneys  # noqa: PLC0415
        from personalscraper.dispatch.commit_record import filing_for_journey  # noqa: PLC0415
        from personalscraper.dispatch.filing_signal import announce_filed, announce_filing_complete  # noqa: PLC0415
        from personalscraper.dispatch.run import dispatch_one  # noqa: PLC0415
        from personalscraper.subscribers.dispatch_reconcile import (  # noqa: PLC0415
            build_post_dispatch_reconcile_subscriber,
        )

        cut = self._cut_filing(tunnel, medium)
        verified = cut or self._verified_to_file(tunnel, medium)
        precedence = self._precedence_for(tunnel, verified.media_type)
        journeys = FilmJourneys(self.config.app_db_path)
        reconcile = build_post_dispatch_reconcile_subscriber(
            self.event_bus,
            self.acquire,
            on_their_way=journeys.on_their_way,
            carried_torrents=journeys.torrents_on_their_way,
        )
        try:
            with owing_filings(self.config), filing_for_journey(tunnel.id):
                result = dispatch_one(
                    verified,
                    self.settings,
                    self.config,
                    event_bus=self.event_bus,
                    disk_lock=True,
                    precedence=precedence,
                    destruction=self.destruction,
                    # What was cut asked its leave and recorded its seeding before it moved anything.
                    **({} if cut is not None else self._dispatch_authority(tunnel, verified)),
                )
                if result.action == _SUPERSEDED and result.winner is not None:
                    raise RungSuperseded(result.winner)
                if result.action not in _FILED:
                    self._raise_client_unread(result)
                    waits = library_wait(self.config, tunnel, verified.media_path, result, verified.category)
                    if waits is not None:
                        raise waits
                    self._refuse_unfinished(tunnel, result, again=cut is not None)
                    _raise_lack_of_room(result, verified.category)
                    params = {"action": result.action, "reason": result.reason or _NO_REASON}
                    # A SANDBOX'S GUARD REFUSED THE DESTINATION (row 718): marked beside the raw reason, so the
                    # run page says it plainly; the reason itself stays the log's.
                    if (
                        result.step_reason is not None
                        and result.step_reason.code is StepReasonCode.DISPATCH_DESTINATION_REFUSED
                    ):
                        params["refusal"] = "outside_sandbox"
                    # THE STEP'S OWN REASON travels with the refusal (row 949): the page words it, not the raw line.
                    # A skip that gave none says the batch's own « filing failed ».
                    said = result.step_reason or StepReason(
                        StepReasonCode.DISPATCH_FAILED, {"name": verified.media_path.name}
                    )
                    raise RungRefused(
                        f"dispatch {result.action}: {result.reason}",
                        code=RunErrorCode.DISPATCH_REFUSED,
                        params=params,
                        step_reason=said,
                    )
                if result.destination is not None:
                    # The dispatch's template announced it already; said again for whatever filed without it, and
                    # so that a folder the runner could not save then is saved before what follows.
                    announce_filing_complete(result.destination)
                    tunnel.filed_path = str(result.destination)  # without a runner to save it at the signal
                    # The library may hold what the scrape did not find: its folder says what is lacking now.
                    tunnel.lacks = still_lacking(tunnel.lacks, result.destination)
                add_remarks(self.config.paths.data_dir, tunnel.id, result.remarks())
                # Filed (and recorded, under the disk lock): the rung has passed. What runs after is logged
                # when it raises, never a block. No kill interrupts it either: the moves announce it at their
                # commit, and this says it again for whatever filed without one of them.
                announce_filed()
                settle_filing(
                    self.config,
                    [result],
                    event_bus=self.event_bus,
                    registry=self.registry,
                    reconcile=reconcile.settle if reconcile is not None else None,
                )
        except Exception as exc:
            raise self._after_placed(tunnel, verified, exc, again=cut is not None) from exc
        finally:
            if reconcile is not None:
                reconcile.close()
        return None

    def _raise_client_unread(self, result: DispatchResult) -> None:
        """Block on the torrent client for a filing that waits to know what it seeds, while it does not answer.

        Args:
            result: The dispatch's result, not filed.

        Raises:
            RungBlocked: ``client_unreachable``. A client that answers, and does not know the torrent, is a
                person's to look at.
        """
        from personalscraper.api.torrent import TorrentClientError  # noqa: PLC0415

        said = result.step_reason.code if result.step_reason is not None else None
        if said is not StepReasonCode.DISPATCH_SEED_CLIENT_UNREAD or self.torrent_client is None:
            return
        try:
            self.torrent_client.get_all_hashes()
        except TorrentClientError as exc:
            raise self._client_unreachable(exc) from exc

    def _cut_filing(self, tunnel: Tunnel, medium: Path | None) -> VerifyResult | None:
        """The medium of a tunnel whose dispatch was cut once its files were in the library.

        Asked before the staged folder is read: it may be gone, and the tunnel would close on files that are filed.

        Args:
            tunnel: The tunnel.
            medium: Where the medium was.

        Returns:
            It, as it was verified when it was filed: the dispatch says it filed and copies nothing. ``None`` when it is
            still to file.

        Raises:
            RungBlocked: The disk it was filed onto is not mounted (``content_missing``).
            PlacementChanged: Another worker has it, or its disk answers errors: nothing moved, and the journey waits.
        """
        from personalscraper.dispatch.commit_record import CutFilingWaits, cut_filing_of  # noqa: PLC0415 — idem
        from personalscraper.verify.verifier import VerifyResult as Verified  # noqa: PLC0415 — idem

        data_dir = self.config.paths.data_dir
        if medium is None or not isinstance(data_dir, Path):
            return None
        try:
            cut = cut_filing_of(data_dir, medium, tunnel.id, partial(self._precedence_for, tunnel))
        except CutFilingWaits as exc:
            raise self._cut_filing_waits(exc.folder) from exc
        if cut is None:
            return None
        log.warning("tunnel.cut_filing_found", tunnel_id=tunnel.id, folder=str(cut.dest))
        return Verified(
            media_path=medium,
            media_type=cut.media_type,
            category=cut.facts["category"],
            status="valid",
        )

    def _refuse_unfinished(self, tunnel: Tunnel, result: DispatchResult, *, again: bool) -> None:
        """Have a tunnel whose filing was cut wait for what will finish it: its own next execution.

        A disk that is away was said before, by :func:`.disk_waits.library_wait`.

        Args:
            tunnel: The tunnel, inside its dispatch.
            result: What the dispatch filed nothing with.
            again: Whether this execution already took up a filing cut short.

        Raises:
            CutFilingWaits: The disk refused a rename and its undoing, and answers again: the record finishes it.
        """
        from personalscraper.dispatch.commit_record import CutFilingWaits, is_to_take_up  # noqa: PLC0415

        if result.destination is None:
            return
        if not again and is_to_take_up(self.config.paths.data_dir, tunnel.id):
            raise CutFilingWaits(result.destination)

    def _after_placed(self, tunnel: Tunnel, verified: VerifyResult, raised: Exception, *, again: bool) -> Exception:
        """What a dispatch that raised ends its rung with: a medium placed in the library is filed, never blocked.

        Args:
            tunnel: The tunnel, inside its dispatch.
            verified: The medium it filed.
            raised: What the dispatch raised.
            again: Whether this execution already took up a filing cut short: what raises twice is a person's to see.

        Returns:
            What to raise: *raised*; or, the folder saved or the record of the filing there, the execution's end with
            the tunnel queued again, whose next execution goes on from it.
        """
        from personalscraper.app.tunnels.steps import RungSuperseded  # noqa: PLC0415
        from personalscraper.dispatch.commit_record import CutFilingWaits, is_to_take_up  # noqa: PLC0415

        if isinstance(raised, CutFilingWaits):
            return self._cut_filing_waits(raised.folder)
        if isinstance(raised, (RungRefused, RungSuperseded)):
            return raised
        if not tunnel.filed and (again or not is_to_take_up(self.config.paths.data_dir, tunnel.id)):
            return raised
        log.error("tunnel.filing_to_take_up", tunnel_id=tunnel.id, exc_info=raised)
        return self._cut_filing_waits(verified.media_path)

    def _cut_filing_waits(self, folder: Path) -> Exception:
        """What a tunnel stops on when its cut filing cannot be brought to its end yet.

        Args:
            folder: The library folder it was filed into.

        Returns:
            The execution's end, the tunnel queued again: it is never closed while the record of its filing is there.

        Raises:
            RungBlocked: Its disk is absent, or takes no write (``content_missing``).
        """
        from personalscraper.app.tunnels.steps import PlacementChanged  # noqa: PLC0415

        away = library_away(self.config, folder, self.mounted)
        if away is not None:
            raise away
        return PlacementChanged(folder)

    def _verified_to_file(self, tunnel: Tunnel, medium: Path | None) -> VerifyResult:
        """Verify again the staged medium a dispatch is about to file.

        Args:
            tunnel: The tunnel.
            medium: Where the medium is.

        Returns:
            Its verify result.

        Raises:
            RungRefused: No medium, or it no longer verifies.
        """
        from personalscraper.verify.run import verify_one  # noqa: PLC0415

        staged = self._staged(tunnel, medium)
        self._audio.judge(tunnel, staged, code=RunErrorCode.VERIFY_BLOCKED_AT_DISPATCH)
        self._audio.part_others(tunnel, staged)
        verified = verify_one(staged, self.settings, self.config, fix=False, event_bus=self.event_bus)
        if verified.status not in _DISPATCHABLE:
            checks = "; ".join(verified.error_codes)
            raise RungRefused(
                f"verify {verified.status} at dispatch: {checks}",
                code=RunErrorCode.VERIFY_BLOCKED_AT_DISPATCH,
                params={"status": verified.status, "checks": checks},
                step_reason=_verify_reason(verified.media_path, verified.error_codes),
            )
        if verified.media_type == "tvshow" and self._own_left(tunnel, verified.media_path):
            raise RungRefused(
                f"verify blocked at dispatch: {_UNPLACED}",
                code=RunErrorCode.VERIFY_BLOCKED_AT_DISPATCH,
                params={"status": "blocked", "checks": _UNPLACED},
                step_reason=_verify_reason(verified.media_path, (_UNPLACED,)),
            )
        return verified

    def _dispatch_authority(self, tunnel: Tunnel, verified: VerifyResult) -> DispatchAuthorityKW:
        """The deletion permit and the recorder of a filing, the recorder told the torrents the journeys file.

        Args:
            tunnel: The tunnel that files.
            verified: Its medium, as verified for the filing.

        Returns:
            What the dispatch is handed; nothing without an acquisition store.
        """
        from personalscraper.pipeline_steps import resolve_dispatch_authority  # noqa: PLC0415

        authority = resolve_dispatch_authority(self)
        if "recorder" in authority:
            told = FiledTorrentsRecorder(authority["recorder"], *self._torrents_filed(tunnel, verified))
            return {**authority, "recorder": told}
        return authority

    def _torrents_filed(self, tunnel: Tunnel, verified: VerifyResult) -> tuple[frozenset[str], frozenset[str]]:
        """The torrents a filing takes into the library, as the journeys on the folder know them.

        A torrent added by hand has no provenance: its journey alone says which folder its files are in, and its
        seeding obligation would name no library folder. The releases the filing leaves in the staging are none of
        them, nor one it is not known to take: they are answered apart, by their hash.

        Args:
            tunnel: The tunnel that files; its own release is filed, or its rung is refused before.
            verified: Its medium, as verified for the filing.

        Returns:
            The lower-case info hashes it takes, and those it leaves or is not known to take.
        """
        folder = verified.media_path
        on_folder: list[Tunnel] = []
        if isinstance(self.filings, FolderTunnels):
            on_folder = self.filings.on_staging_path(str(folder))
        others = [other for other in journeys_on(on_folder) if other.id != tunnel.id]
        staying = [
            other for other in others if verified.media_type == "tvshow" and not surely_filed(other, folder, on_folder)
        ]
        filed = [tunnel, *(other for other in others if on_its_folder(other) and other not in staying)]
        taken, left = (
            frozenset(one.info_hash.lower() for one in some if one.info_hash is not None) for some in (filed, staying)
        )
        return taken, left - taken

    def _precedence_for(self, tunnel: Tunnel, media_type: str) -> ReleasePrecedence | UnjudgedRelease | None:
        """The last chosen wins, bound to the tunnel's release, when it can be judged.

        The rule records the tunnel's filing when the dispatch hands it the result, still under
        the disk's lock.

        Args:
            tunnel: The tunnel.
            media_type: The medium's type, as the verify read it.

        Returns:
            The bound rule; for a show whose tunnel's medium or choice date is not known, what its releases
            brought alone (it files as the batch does); ``None`` without the records, and for such a film.
        """
        brought_by: dict[str, frozenset[tuple[int, int]]] = {}
        # A filing that was cut may have removed its staged folder already: the release names say what was brought.
        there = tunnel.staging_path is not None and Path(tunnel.staging_path).is_dir()
        if there and media_type != "movie" and isinstance(self.filings, FolderTunnels):
            assert tunnel.staging_path is not None
            on_folder = self.filings.on_staging_path(tunnel.staging_path)
            brought_by = brought_to(Path(tunnel.staging_path), on_folder)
        if self.filings is None or tunnel.media_key is None or tunnel.chosen_at is None:
            return UnjudgedRelease(brought_by) if brought_by else None
        bound = FilingPrecedence(self.filings).for_release(tunnel.media_key, tunnel.chosen_at)
        brought, otherwise = self._owners_in_folder(tunnel) if media_type != "movie" else ({}, None)
        bound = replace(bound, brought=brought, otherwise=otherwise, brought_by=brought_by)
        return replace(bound, on_filed=partial(self._record_filed_soft, tunnel, bound, media_type))

    def _owners_in_folder(self, tunnel: Tunnel) -> tuple[dict[tuple[int, int], EpisodeOwner], EpisodeOwner]:
        """Name who owns each episode of the folder the tunnel files, when other tunnels share it.

        Two tunnels share a show folder when the sort files two releases of one show into it (DESIGN §
        2.3): whichever reaches the dispatch files the whole folder. A journey a person left on the
        folder (« Laisser tel quel ») shares it too: its files are filed with the rest, each judged at
        its own choice date. An episode belongs to the tunnel on the folder whose release name covers
        it, or else whose sort read it from its files (``carried``: a season pack, a name without
        ``SxxExx``), the last chosen when several do. An episode no one covers belongs to the oldest of
        the filing tunnel and the tunnels that cover none (sorted before the sort learned what a pack
        carries): the safe side, which never replaces a newer copy in place.

        Args:
            tunnel: The tunnel that files; its choice date is known.

        Returns:
            Each episode a name covers with its owner, and the owner of every other episode; the
            filing tunnel's own when the records cannot say who shares the folder.
        """
        assert tunnel.chosen_at is not None  # a precedence is only bound for a dated tunnel
        own = EpisodeOwner(tunnel, tunnel.chosen_at)
        if not isinstance(self.filings, FolderTunnels) or tunnel.staging_path is None:
            return {}, own
        open_here = self.filings.on_staging_path(tunnel.staging_path)
        there = Path(tunnel.staging_path).is_dir()  # gone once a filing that was cut had begun to remove it
        sharing = {
            other.id: other for other in open_here if other.state not in ENDED_STATES or other.holds_set_aside
        } | {tunnel.id: tunnel}
        brought: dict[tuple[int, int], EpisodeOwner] = {}
        candidates = [own]
        for other in sharing.values():
            if other.chosen_at is None:
                continue
            if other is not tunnel and there and left_by_filing(other, Path(tunnel.staging_path), open_here):
                continue  # its files stay in the staging: it brought none of the episodes filed
            covered = covered_episodes(other.release_name or "") or other.carried
            if not covered and other is not tunnel:
                candidates.append(EpisodeOwner(other, other.chosen_at))
            for key in covered:
                if key not in brought or brought[key].chosen_at < other.chosen_at:
                    brought[key] = EpisodeOwner(other, other.chosen_at)
        # The file itself says whose it is, where its journey kept what the disk knows it by.
        placed = placed_by(Path(tunnel.staging_path), list(sharing.values())) if there else {}
        for key, one in placed.items():
            if one.chosen_at is not None:
                brought[key] = EpisodeOwner(one, one.chosen_at)
        return brought, min(candidates, key=lambda candidate: candidate.chosen_at)

    def _record_filed_soft(
        self, tunnel: Tunnel, precedence: ReleasePrecedence, media_type: str, result: object
    ) -> None:
        """Record the tunnel's filing, logged and never raised when it fails.

        Args:
            tunnel: The tunnel.
            precedence: The rule its dispatch was handed.
            media_type: The medium's type, as the verify read it.
            result: The filed dispatch's result.
        """
        try:
            self._record_filing(tunnel, precedence, media_type, cast("DispatchResult", result))
        except Exception:  # the medium is filed: an unrecorded unit reads « older than anything »
            log.error("tunnel.filed_record_failed", tunnel_id=tunnel.id, exc_info=True)

    def _record_filing(
        self, tunnel: Tunnel, precedence: ReleasePrecedence, media_type: str, result: DispatchResult
    ) -> None:
        """Record the release the tunnel filed for each unit it placed (ruling O-2 A).

        Args:
            tunnel: The tunnel.
            precedence: The rule its dispatch was handed (its medium and choice date).
            media_type: The medium's type, as the verify read it.
            result: The dispatch's result.
        """
        assert self.filings is not None  # a precedence is only bound over the records
        if media_type == "movie":
            units = [FilingUnit(precedence.media_key)]
        else:
            units = [FilingUnit(precedence.media_key, season, episode) for season, episode in result.episodes_filed]
        filed_at = int(time.time())
        for unit in units:
            # An episode another tunnel's release owns is recorded with that release (the folder is shared).
            owner = precedence.owner_of(unit.season, unit.episode) or EpisodeOwner(tunnel, precedence.chosen_at)
            release_name = owner.tunnel.release_name or result.source.name
            self.filings.record_filed(
                FiledRelease(unit, owner.tunnel.id, owner.tunnel.info_hash, release_name, owner.chosen_at, filed_at)
            )
        _learn_carried(tunnel, media_type, result)
        log.info("tunnel.filed_recorded", tunnel_id=tunnel.id, units=len(units), kept_newer=list(result.kept_newer))


def _learn_carried(tunnel: Tunnel, media_type: str, result: DispatchResult) -> None:
    """Tell the tunnel what its release carried, from what its filing placed and left (DESIGN § 2.2).

    A tunnel that was sorted knows it already (:func:`_learn_sorted`); one found past its sort, or a
    direct add the arrival read no name of, knows it from the filing: the episodes it filed plus
    those it left to a later choice. What the tunnel already holds is kept.

    Args:
        tunnel: The tunnel, which the climb saves once the rung has passed.
        media_type: The medium's type, as the verify read it.
        result: The dispatch's result.
    """
    if media_type == "movie":
        tunnel.kind = tunnel.kind or TunnelKind.MOVIE
        return
    _learn_kind(tunnel, {*result.episodes_filed, *result.kept_newer})


def _landed(
    info_hash: str, torrent: TorrentItem | None, outcome: IngestOutcome | None, context: IngestContext
) -> Path | None:
    """Prove again where a release recorded as ingested is, for a journey killed before it kept the place.

    Args:
        info_hash: The torrent.
        torrent: It, as the client lists it; ``None`` when it left the client.
        outcome: What its ingest answered; ``None`` when it was not asked.
        context: The ingest's context.

    Returns:
        The place; ``None`` when it is not proven, or when the ingest answered something else.
    """
    from personalscraper.ingest.ingest import landed_before  # noqa: PLC0415 — the engine loads lazily

    if outcome is not None and outcome.reason != _ALREADY_INGESTED:
        return None
    return landed_before(info_hash, torrent, context)


def _learn_sorted(tunnel: Tunnel, carried: tuple[tuple[int, int], ...]) -> None:
    """Tell the tunnel the episodes its medium carried when it was sorted, kept on it (DESIGN § 2.8).

    Args:
        tunnel: The tunnel, which the climb saves once the rung has passed.
        carried: The ``(season, episode)`` pairs the file names of its medium cover; none for a film.
    """
    if not carried:
        return
    tunnel.carried = carried
    _learn_kind(tunnel, set(carried))


def _learn_kind(tunnel: Tunnel, carried: set[tuple[int, int]]) -> None:
    """Set what an episodic release is, from the episodes it carries: its kind, season and episode.

    Nothing sets a tunnel's ``kind``, ``season`` and ``episode`` when it is opened (a direct add has no
    wanted row, and the arrival reads no release name). What the tunnel already holds is kept.

    Args:
        tunnel: The tunnel.
        carried: The ``(season, episode)`` pairs it carries.
    """
    seasons = {season for season, _ in carried}
    if len(seasons) != 1:  # nothing carried, or a pack over several seasons: no season to name
        return
    (season,) = seasons
    if tunnel.kind is None:
        tunnel.kind = TunnelKind.SEASON if len(carried) > 1 else TunnelKind.EPISODE
    if tunnel.season is None:
        tunnel.season = season
    if tunnel.episode is None and tunnel.kind is TunnelKind.EPISODE and len(carried) == 1:
        tunnel.episode = next(iter(carried))[1]


def _still_filed(folder: Path, brought: Iterable[str]) -> set[str]:
    """Pick the videos a filed journey brought whose very size a file of its folder in the library has.

    Args:
        folder: The folder it was filed into.
        brought: The videos, by inode, size and date (``videos_brought``).

    Returns:
        Those; none when the folder is gone or cannot be read.
    """
    try:
        sizes = {str(one.stat().st_size) for one in folder.rglob("*") if one.is_file()}
    except OSError:
        return set()
    return {video for video in brought if video.split(":")[1] in sizes}


def _carried_by(medium: Path) -> tuple[tuple[int, int], ...]:
    """Read the episodes a medium carries from the names of its files, by the ``SxxExx`` marker the filing reads.

    The bare ``NxM`` fallback is left out: at the sort the medium may be a film, whose ``1920x1080`` is no episode.

    Args:
        medium: The medium: a release folder, or a lone file.

    Returns:
        The ``(season, episode)`` pairs, sorted; none for a film, or a medium that cannot be read.
    """
    try:
        names = [medium.name] if medium.is_file() else [path.name for path in medium.rglob("*") if path.is_file()]
    except OSError:
        return ()
    return tuple(sorted({key for name in names for key in covered_episodes(name, marked_only=True)}))


#: The pauses between two reads of a sheet the disk refuses, in seconds.
_SHEET_READ_WAITS_S: Final = (1.0, 3.0)


def _media_key(media_type: str, folder: Path) -> str | None:
    """Name a scraped medium as K3 keys it (``AcquisitionKey``), from the ids of its NFO.

    The NFO, not the search match: it holds every id, so a show keys by TVDB whichever provider
    matched it, and a medium scraped before (or settled by a decision) keys the same.

    Args:
        media_type: ``"movie"`` or ``"tvshow"``, as the scrape read it.
        folder: The medium's folder, after the scrape.

    Returns:
        The key's wire form; ``None`` for a medium whose NFO names no id a key can hold.

    Raises:
        FileNotFoundError: Its folder is no longer there, which reading it again would not change.
        RungRefused: The NFO cannot be read: filed with no key, the medium would be nobody's, and another release
            of it would not be known for the same one.
    """
    from personalscraper.dispatch import read_media_ref  # noqa: PLC0415

    for wait in (*_SHEET_READ_WAITS_S, None):
        try:
            ref = read_media_ref(media_type, folder)
            break
        except FileNotFoundError:
            raise
        except OSError as exc:
            if wait is None:
                log.error("tunnel.sheet_unread", folder=str(folder), error=str(exc))
                raise RungRefused(
                    f"scrape failed: the medium's sheet cannot be read: {exc}",
                    code=RunErrorCode.SCRAPE_FAILED,
                    params={"error": str(exc)},
                ) from exc
            log.info("tunnel.sheet_read_again", folder=str(folder), wait_s=wait, error=str(exc))
            time.sleep(wait)
    if ref is None:
        return None
    wire = AcquisitionKey.of(ref, "movie" if media_type == "movie" else "show").wire
    try:
        # What the card reads parse back: a hand-written id no provider can hold names nothing.
        AcquisitionKey.parse(wire)
    except AppBadRequest:
        log.warning("tunnel.media_key_unreadable", key=wire, folder=str(folder))
        return None
    return wire


def _raise_lack_of_room(result: DispatchResult, category: str | None) -> None:
    """Raise ``library_full`` for a dispatch skipped because no disk it may file on has the room.

    Args:
        result: The dispatch's result, not filed.
        category: The medium's category.

    Raises:
        RungBlocked: The result names the room it needed (``DispatchResult.needed_gb``).
    """
    if result.needed_gb is None:
        return
    raise RungBlocked(
        BlockReason.LIBRARY_FULL,
        {
            "size_gb": result.item_size_gb,
            "needed_gb": result.needed_gb,
            "disk": result.needed_disk,
            "category": category,
            **copied_on(result.disk, result.copied_gb),
        },
        f"dispatch {result.action}: {result.reason}",
    )


#: The first of the statuses by which a server says it fails itself, and the one by which it asks to be left alone.
_SERVER_ERRORS: Final = 500
_TOO_MANY_REQUESTS: Final = 429

#: The exception of a body that is not the JSON promised: a web page, an answer cut short.
_UNREADABLE_BODY: Final = "JSONDecodeError"

#: How many scrapes in a row may meet a provider's error before the journey waits for a person, and the detail
#: counting them from a block to the next.
_MAX_ERRORS_IN_A_ROW: Final = 3
_ERROR_ANSWERS: Final = "error_answers"

#: The status by which qBittorrent answers an address it has banned, whatever it is asked.
_ADDRESS_BANNED: Final = 403


def _unanswered(outcome: AttemptOutcome) -> bool:
    """Say whether a provider's failed attempt got no answer to what was asked: a cause to wait out.

    Its circuit open, a transport failure (a refused connection, a timeout, a name not resolved), or an answer that
    says the provider itself is not working (:func:`_answered_an_error`). The lift watch's probe reads each of these
    as a provider that does not answer. Any other status (a refused key, a 404) is an answer.

    Args:
        outcome: One attempt of an exhausted chain.

    Returns:
        Whether the provider did not answer.
    """
    if outcome.reason == "circuit_open" or _answered_an_error(outcome):
        return True
    return outcome.reason == "network" and outcome.detail in _no_response_names()


def _waited_for(event: ProviderExhaustedEvent) -> str | None:
    """Name the provider a journey waits for when a chain ran out because it did not answer.

    One that answered holding nothing settles nothing while another is silent: the medium may be there.

    Args:
        event: The chain that ran out.

    Returns:
        The first that did not answer; ``None`` when none did not, or when one failed otherwise.
    """
    silent = [one for one in event.attempted if _unanswered(one)]
    empty = [one for one in event.attempted if one.reason == "empty_result"]
    return str(silent[0].provider) if silent and len(silent) + len(empty) == len(event.attempted) else None


def _answered_an_error(outcome: AttemptOutcome) -> bool:
    """Say whether a provider answered an error of its own: a 5xx, a 429, a body that cannot be read.

    Args:
        outcome: One attempt of an exhausted chain.

    Returns:
        Whether it did.
    """
    status = outcome.http_status or 0
    return outcome.detail == _UNREADABLE_BODY or status >= _SERVER_ERRORS or status == _TOO_MANY_REQUESTS


def _errors_in_a_row(tunnel: Tunnel, event: ProviderExhaustedEvent) -> int:
    """How many scrapes of this journey met a provider's error in a row, this one included.

    The probe asks another title: a provider that fails on this one alone would lift the wait for ever.

    Args:
        tunnel: The tunnel, inside its scrape.
        event: The chain that ran out.

    Returns:
        The count; 0 when no provider answered an error, which the probe tells from an outage.
    """
    if not any(map(_answered_an_error, event.attempted)):
        return 0
    last = tunnel.blocks[-1] if tunnel.blocks else None
    before = last.details.get(_ERROR_ANSWERS) if last is not None and last.rung is Rung.SCRAPE else None
    return (before if isinstance(before, int) else 0) + 1


def _key_refused(outcome: AttemptOutcome) -> bool:
    """Say whether a provider's failed attempt was a refusal of the key it was given.

    Args:
        outcome: One attempt of an exhausted chain.

    Returns:
        Whether the provider answered 401 or 403.
    """
    return outcome.reason == "network" and outcome.http_status in AUTH_HTTP_STATUSES


@cache
def _no_response_names() -> frozenset[str]:
    """The class names of the transport failures that mean no response came.

    A chain's ``network`` attempt records its exception's class name (``AttemptOutcome.detail``):
    these are the names of ``requests``' connection errors and timeouts, the builtin
    ``ConnectionError`` and ``TimeoutError``, the resolver's ``gaierror``, and of every subclass.

    Returns:
        The names.
    """
    import socket  # noqa: PLC0415

    import requests  # noqa: PLC0415

    roots: list[type[BaseException]] = [
        requests.ConnectionError,
        requests.Timeout,
        ConnectionError,
        TimeoutError,
        socket.gaierror,
    ]
    names: set[str] = set()
    while roots:
        root = roots.pop()
        names.add(root.__name__)
        roots.extend(root.__subclasses__())
    return frozenset(names)


#: The check a folder's name fails.
_NAMING_CHECK: Final = "dir_naming"

#: The check a film's sheet without its year fails.
_SHEET_CHECK: Final = "nfo_valid"


def _verify_reason(folder: Path, checks: Iterable[str], *, asks_year: bool = False) -> StepReason:
    """Name what a verification refused a medium for, as the pipeline's own step does.

    Args:
        folder: The medium's folder.
        checks: The names of the checks it fails.
        asks_year: Its film lacks a year a person can type.

    Returns:
        The reason its card and its journey say.
    """
    facts: dict[str, ReasonParam] = {"name": folder.name, "checks": list(dict.fromkeys(checks))}
    if asks_year:
        facts[PARAM_MISSING] = MISSING_YEAR
    return StepReason(StepReasonCode.VERIFY_BLOCKED, facts)


def _coded_refusal(result: ScrapeResult) -> StepReason | None:
    """Why a scrape failed, from the code it gave: its card said the step alone, and a relaunch taught nothing.

    Args:
        result: What the scrape answered, in error.

    Returns:
        The reason; ``None`` for a failure that gave no code.
    """
    if result.code is None:
        return None
    params: dict[str, ReasonParam] = {"name": result.media_path.name}
    if result.error_class is not None:
        params["errorClass"] = result.error_class
    return StepReason(result.code, params)


def _ingest_step_reason(outcome: IngestOutcome, reasons: list[StepReason]) -> StepReason | None:
    """The ingest's own reason a refusal carries beside its code, for a failure that recorded one (row 864).

    A failed ingest records why in its tally (``step.ingest.transfer_refused`` with the path refused,
    ``step.ingest.symlink_refused``, ``step.ingest.dest_collision`` with the paths that differ,
    ``step.ingest.transfer_failed``): the refusal carries it as its step reason (row 949's one storage), so the
    card and the passage word it with the reason's own sentence rather than the bare outcome.

    Args:
        outcome: What the ingest returned.
        reasons: The reasons the ingest recorded in its tally, in order.

    Returns:
        A failure's last recorded reason; ``None`` for any other outcome, or a failure that recorded none.
    """
    if outcome.kind is OutcomeKind.FAILED and reasons:
        return reasons[-1]
    return None


def _archives_reason(folder: Path, reasons: Iterable[StepReason]) -> StepReason | None:
    """Why a cleaned folder still holds archives.

    Args:
        folder: The folder.
        reasons: What the clean said.

    Returns:
        What it said of the first archive it could not remove, naming the others kept for the same cause; that
        nothing extracts them, when it said nothing; ``None`` when none is left.
    """
    from personalscraper.core.media_types import archives_in  # noqa: PLC0415

    left = archives_in(folder)
    if not left:
        return None
    said = [reason for reason in reasons if reason.code in _ARCHIVE_KEPT]
    if not said:
        return StepReason(StepReasonCode.CLEAN_ARCHIVES_LEFT, {"name": _listed(one.name for one in left)})
    first = said[0]
    alike = [one for one in said if one.code is first.code and one.params.get("cause") == first.params.get("cause")]
    together: dict[str, ReasonParam] = {
        key: _listed(str(one.params[key]) for one in alike)
        for key in ("name", "file", "files", "out")
        if key in first.params
    }
    return StepReason(first.code, {**first.params, **together})


def _listed(names: Iterable[str]) -> str:
    """Name the first few of a list, and say there are more."""
    every = list(dict.fromkeys(names))
    return ", ".join(every[:_NAMED_AT_MOST]) + (", …" if len(every) > _NAMED_AT_MOST else "")


def _sort_reason(result: SortResult) -> StepReason | None:
    """Why the sorter left a medium where it is, for the card of its journey.

    Args:
        result: What the sorter answered.

    Returns:
        The exception's class for an error, the sorter's own code for a skip; ``None`` when it gave none.
    """
    name = result.source.name
    if result.status == "error":
        return StepReason(StepReasonCode.SORT_FAILED, {"name": name, "errorClass": result.error_class or "Exception"})
    return StepReason(result.code, {"name": name}) if result.code is not None else None


def _problems(reasons: list[StepReason]) -> str:
    """Name the problems a step reported, by code, for a refusal's message.

    The message is read by a developer (the run's page, the log), never worded for the operator:
    the reasons' codes are the stable facts, where the step used to give a sentence.

    Args:
        reasons: The step report's reasons.

    Returns:
        The codes of the reasons that say a problem, in the order given, joined by ``"; "``;
        empty when none does.
    """
    return "; ".join(reason.code.value for reason in reasons if reason.code in PROBLEM_CODES)


def _required(medium: Path | None) -> Path:
    """The medium a rung past the ingest runs on.

    Args:
        medium: Where the medium is, if known.

    Returns:
        The medium.

    Raises:
        RungRefused: The tunnel has no medium in the staging yet.
    """
    if medium is None:
        raise RungRefused("the tunnel has no medium in the staging", code=RunErrorCode.NO_MEDIUM)
    return medium


@contextmanager
def open_engine_kernels(
    config: Config,
    settings: Settings,
    *,
    filings: FilingRecords | None = None,
    ask_search: AskSearch | None = None,
) -> Iterator[RungKernels]:
    """Open the engine's kernels over the CLI's per-step boundary, and close it after.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        filings: The records of what is in place, which the dispatch files by; ``None`` files as the
            batch does.
        ask_search: What asks the search of a request whose release a person set aside; ``None`` asks none.

    Yields:
        The kernel of each rung the engine runs.
    """
    from personalscraper.app.notifications.wiring import attach_push_relay  # noqa: PLC0415 — loads only for a tunnel
    from personalscraper.cli_helpers import per_step_boundary  # noqa: PLC0415 — the command layer loads only here
    from personalscraper.dispatch.commit_record import keeping_until_told, tell_untold_filings  # noqa: PLC0415 — idem

    def filed_in(tunnel_id: str) -> str | None:
        """The folder a tunnel's medium was filed into, as saved on it."""
        tunnel = filings.get(TunnelId(tunnel_id)) if isinstance(filings, TunnelsById) else None
        return None if tunnel is None else tunnel.filed_path

    with (
        # The outermost: a filing's record goes once Plex was asked and the pushes were sent, by the two below.
        keeping_until_told(filed_in if isinstance(filings, TunnelsById) else None) as raised,
        # Only the ingest needs the torrent client: a journey past it is filed while the client is down.
        per_step_boundary(
            config, settings, build_torrent_client=True, torrent_client_awaited=True, stream_events=True
        ) as app,
        # The dispatch rung's breaches are pushed to the accounts that receive them (K5).
        closing(attach_push_relay(config, settings, app.event_bus, torrent_client=app.torrent_client)),
    ):
        kernels = EngineKernels(
            config=app.config,
            settings=app.settings,
            event_bus=app.event_bus,
            registry=app.provider_registry,
            torrent_client=app.torrent_client,
            acquire=app.acquire,
            filings=filings,
            decisions=app.decisions,
            destruction=app.destruction,
            ask_search=ask_search,
        )
        log.info("tunnel.kernels_opened", torrent_client=app.torrent_client is not None)
        if isinstance(config.paths.data_dir, Path):
            tell_untold_filings(config.paths.data_dir, app.event_bus, filed_in)
        try:
            yield kernels.by_rung()
        except BaseException as exc:
            raised.append(exc)
            raise
