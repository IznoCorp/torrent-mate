"""What a library folder is said to be: any medium filed, or a folder no id names, corrected from its sheet or its row.

A medium the pipeline filed has a decision, which « Corriger » settles again. One filed by an earlier version, or put
there by hand, has none: its sheet told the person to correct its identification and offered no way to. The act here
starts from the FOLDER, whatever was recorded for it.

* :meth:`FolderIdentities.read` shows, before any choice, what the folder is, what it may be, and the files the
  correction would move out of it by name. It writes nothing.
* :meth:`FolderIdentities.correct` opens and settles the decision in one go: nothing waits for the person after it.

REFUSED BEFORE ANYTHING MOVES, and said: a run at work, a folder held, a disk that is not there, files that are not
those shown, an id another folder of the library holds. A name another folder holds is only known once the provider
is read: the scrape refuses it first of all (``library_folder_taken``), the folder as it was.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppForbidden,
    AppNotFound,
    AppRefusal,
    AppUnavailable,
    RefusalCode,
)
from personalscraper.app.library.identity import Provider
from personalscraper.app.library.listing import holders_of, open_reader
from personalscraper.conf.ids import NON_VIDEO_CATEGORY_IDS, TV_CATEGORY_IDS
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.identity import ItemId, MediaRef
from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import is_mounted
from personalscraper.former_files import FormerFile, FormerPart
from personalscraper.indexer.library_view import LibraryIndex, LibraryReader
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year
from personalscraper.written_files import media_named_by

if TYPE_CHECKING:
    from personalscraper.app.supervisor.ids import RunUid
    from personalscraper.app.tunnels.decisions import DecisionService
    from personalscraper.scraper.decision_candidate import DecisionCandidate

__all__ = [
    "Corrected",
    "FolderIdentities",
    "FolderShown",
    "FolderStanding",
    "FormerPart",
    "IdentityShown",
    "IdentityTarget",
]

log = get_logger("app.library.folder_identity")


class FolderStanding(StrEnum):
    """Why a folder cannot be corrected now."""

    #: Its disk is not mounted.
    DISK_AWAY = "disk_away"
    #: It is not on its disk any more, or cannot be read whole.
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class IdentityTarget:
    """What a correction is asked of: one of the three.

    Attributes:
        medium: The medium a sheet names, with its kind (``movie`` or ``show``): every folder that holds it.
        folder: A library folder, as the index spells it.
        decision: A filed medium's decision.
    """

    medium: tuple[MediaRef, str] | None = None
    folder: str | None = None
    decision: str | None = None


@dataclass(frozen=True, slots=True)
class FolderShown:
    """One folder a correction renames and writes in.

    Attributes:
        path: It, as the index spells it.
        disk: Its disk.
        files: What the correction would move out of it.
        standing: Why it cannot be corrected now; ``None`` when it can.
        state: What its choice is judged against; empty when it was not read.
    """

    path: Path
    disk: str
    files: tuple[FormerFile, ...]
    standing: FolderStanding | None
    state: str


@dataclass(frozen=True, slots=True)
class IdentityShown:
    """What is shown before a choice.

    Attributes:
        kind: ``movie`` or ``show``.
        title: The title its folder's name gives.
        year: Its year, when the name holds one.
        folders: The folders.
        seen: The state of the whole, which the choice gives back.
        candidates: What the providers offer for that title; empty when they were not asked, or offer none.
        current: The medium the folders' own sheets name, as ``(provider, id)``, whoever chose it; empty when none does.
        answered: Whether the providers answered; ``False`` when they were asked and could not be heard.
    """

    kind: str
    title: str
    year: int | None
    folders: tuple[FolderShown, ...]
    seen: str
    candidates: tuple[DecisionCandidate, ...]
    current: tuple[tuple[str, int], ...] = ()
    answered: bool = True


class Corrected(NamedTuple):
    """What a correction came to.

    Attributes:
        corrected: How many folders are being corrected.
        folders: Of how many shown: fewer are when something began to work on one meanwhile, which is as it was.
        asked: The requests that scrape them, in their turn.
    """

    corrected: int
    folders: int
    asked: tuple[RunUid, ...]


def _seen(folders: tuple[FolderShown, ...]) -> str:
    """Name the state of some folders.

    Args:
        folders: The folders.

    Returns:
        Its digest.
    """
    said = hashlib.sha256()
    for one in sorted(folders, key=lambda each: str(each.path)):
        said.update(f"{one.path}\0{one.standing or ''}\0{one.state}\n".encode("utf-8", "surrogateescape"))
    return said.hexdigest()[:32]


def _named_by_sheets(folders: tuple[FolderShown, ...]) -> tuple[tuple[str, int], ...]:
    """Read the medium some folders are filed as: what their own sheets name.

    Args:
        folders: The folders; one that cannot be read now names nothing.

    Returns:
        Its ids at the providers a choice is made among, each once.
    """
    named: set[tuple[str, int]] = set()
    for one in folders:
        if one.standing is not None:
            continue
        for key in media_named_by(one.path):
            _kind, provider, held = key.split(":", 2)
            if provider in ("tmdb", "tvdb") and held.isdigit():
                named.add((provider, int(held)))
    return tuple(sorted(named))


class FolderIdentities:
    """Shows what a library folder is, and corrects it."""

    def __init__(
        self,
        *,
        config: Config,
        index: LibraryIndex,
        decisions: DecisionService,
        mounted: Callable[[Path], bool] = is_mounted,
    ) -> None:
        """Hold what it reads and acts through; nothing is opened yet.

        Args:
            config: The disks, the categories and the sandbox's roots.
            index: ``library.db``, read-only.
            decisions: The decisions, which a correction settles.
            mounted: Whether a disk is there.
        """
        self._config = config
        self._index = index
        self._decisions = decisions
        self._mounted = mounted

    @requires("readFolderIdentity")
    def read(self, actor: Actor, target: IdentityTarget, *, search: bool) -> IdentityShown:
        """Read what a correction starts from; nothing is written, opened or moved.

        Args:
            actor: Who reads.
            target: What is to be corrected.
            search: Whether the providers are searched under the folder's title.

        Returns:
            It.

        Raises:
            AppBadRequest: ``request.invalid`` when the target names nothing, or a folder that is no medium's.
            AppNotFound: ``media.not_found`` when the library holds no folder of it.
            AppConflict: ``decision.medium_gone`` when the decision's medium is not in the library.
            AppUnavailable: ``library.unavailable``.
        """
        del actor  # authorised by ``@requires``
        kind, folders = self._shown(target)
        title, year = parse_title_year(folders[0].path.name)
        found = self._decisions.candidates_for(_media_kind(kind), title, year) if search else []
        return IdentityShown(
            kind,
            title,
            year,
            folders,
            _seen(folders),
            tuple(found or ()),
            current=_named_by_sheets(folders),
            answered=found is not None,
        )

    @requires("correctFolderIdentity")
    def correct(
        self,
        actor: Actor,
        target: IdentityTarget,
        provider: str,
        provider_id: int,
        *,
        via: str,
        title: str | None,
        seen: str,
    ) -> Corrected:
        """Say what the folders are: each one's decision opened and settled at once, its scrape asked.

        Args:
            actor: Who says it.
            target: What is corrected.
            provider: The provider of the medium chosen (a film is TMDB's).
            provider_id: Its id there.
            via: ``pick`` (a candidate offered) or ``search_override`` (found by hand).
            title: Its title, as it was shown.
            seen: The state shown (:attr:`IdentityShown.seen`).

        Returns:
            How many folders are being corrected, of how many shown, and what scrapes them.

        Raises:
            AppBadRequest: ``request.invalid``.
            AppNotFound: ``media.not_found``.
            AppConflict: ``decision.started`` while a journey works on one; ``library.folders_changed`` when they are
                not what was shown; ``library.folder_unreadable``; ``library.id_elsewhere`` when another folder holds
                the medium chosen; ``decision.medium_gone``. Nothing moved.
            AppForbidden: ``media.outside_sandbox``, ``right.missing`` or ``instance.forbidden_write``.
            AppUnavailable: ``library.disk_away`` or ``library.unavailable``.
        """
        kind, folders = self._shown(target)
        if provider not in (Provider.TMDB.value, Provider.TVDB.value) or (kind == "movie" and provider != "tmdb"):
            raise AppBadRequest("No such medium can be chosen.", code=RefusalCode.REQUEST_INVALID)
        away = next((one for one in folders if one.standing is FolderStanding.DISK_AWAY), None)
        if away is not None:
            raise AppUnavailable("A disk is not there.", code=RefusalCode.LIBRARY_DISK_AWAY, params={"disk": away.disk})
        if any(one.standing is not None for one in folders):
            raise AppConflict("A folder cannot be read whole.", code=RefusalCode.LIBRARY_FOLDER_UNREADABLE)
        if _seen(folders) != seen:
            raise AppConflict("The files changed since they were shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)
        self._refuse_held(folders)
        self._refuse_elsewhere(folders, kind, provider, provider_id)
        asked: list[RunUid] = []
        done = 0
        for one in folders:
            try:
                answer = self._decisions.identify(
                    actor, one.path, _media_kind(kind), provider, provider_id, via=via, title=title, seen=one.state
                )
            except AppRefusal as exc:
                if done == 0:
                    raise
                log.warning("app.library.folder_identity_refused", folder=str(one.path), code=exc.code)
                break
            if answer is not None:
                asked.append(answer.uid)
            done += 1
        log.info(
            "app.library.folder_identity_corrected",
            folders=done,
            provider=provider,
            files=sum(len(one.files) for one in folders),
            account_id=actor.account_id,
        )
        return Corrected(done, len(folders), tuple(asked))

    def _shown(self, target: IdentityTarget) -> tuple[str, tuple[FolderShown, ...]]:
        """Find the folders of a target, and read each.

        Args:
            target: The target.

        Returns:
            Their kind, and them.

        Raises:
            AppBadRequest: ``request.invalid``.
            AppNotFound: ``media.not_found``.
            AppConflict: ``decision.medium_gone``.
            AppUnavailable: ``library.unavailable``.
        """
        if target.decision is not None:
            folder, media_kind = self._decisions.filed_place(target.decision)
            kind, paths = "movie" if media_kind == "movie" else "show", [folder]
        elif target.folder is not None:
            paths = [Path(target.folder)]
            kind = self._kind_of(paths[0])
        elif target.medium is not None:
            kind = target.medium[1]
            paths = self._folders_of(*target.medium)
        else:
            raise AppBadRequest("Nothing is named.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["folder"]})
        return kind, tuple(self._read(one, kind) for one in paths)

    def _kind_of(self, folder: Path) -> str:
        """Say whether a folder is a film's or a show's, by the category it is filed under.

        Args:
            folder: The folder, as a client sent it.

        Returns:
            ``movie`` or ``show``.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``folder`` when it is not a media folder of a library disk.
        """
        for disk in self._config.disks:
            if folder.parent.parent != disk.path or folder.name in ("", ".", ".."):
                continue
            for category, held in self._config.categories.items():
                if category not in NON_VIDEO_CATEGORY_IDS and fold_text(held.folder_name) == fold_text(
                    folder.parent.name
                ):
                    return "show" if category in TV_CATEGORY_IDS else "movie"
        raise AppBadRequest(
            "No medium of the library has that folder.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["folder"]}
        )

    def _folders_of(self, ref: MediaRef, kind: str) -> list[Path]:
        """The folders the library holds a medium in.

        Args:
            ref: Its id.
            kind: ``movie`` or ``show``.

        Returns:
            Them, as the index spells them.

        Raises:
            AppNotFound: ``media.not_found``.
            AppUnavailable: ``library.unavailable``.
        """
        with open_reader(self._index) as reader:
            found = self._held_by(reader, ref, kind)
        if not found:
            raise AppNotFound("The library holds no folder of it.", code=RefusalCode.MEDIA_NOT_FOUND)
        return list(found)

    @staticmethod
    def _held_by(reader: LibraryReader, ref: MediaRef, kind: str) -> Mapping[Path, str]:
        """The folders of the entries that hold an id.

        Args:
            reader: The open index.
            ref: The id.
            kind: ``movie`` or ``show``.

        Returns:
            Each folder, with its entry's title.
        """
        return {
            Path(copy.mount_path) / copy.spellings[0]: item.title
            for item in holders_of(reader, ref, "show" if kind == "show" else "movie")
            for copy in reader.item_copies(ItemId(item.item_id))
            if copy.mount_path is not None
        }

    def _read(self, folder: Path, kind: str) -> FolderShown:
        """Read one folder.

        Args:
            folder: The folder.
            kind: ``movie`` or ``show``.

        Returns:
            It, or why it cannot be corrected now.
        """
        disk = next((one for one in self._config.disks if folder.is_relative_to(one.path)), None)
        if disk is None or not self._mounted(disk.path):
            named = folder.parent.parent.name if disk is None else disk.id
            return FolderShown(folder, named, (), FolderStanding.DISK_AWAY, "")
        try:
            listing = self._decisions.former_files(folder, _media_kind(kind))
        except AppConflict:  # logged there
            return FolderShown(folder, disk.id, (), FolderStanding.UNREADABLE, "")
        return FolderShown(folder, disk.id, listing.files, None, listing.state)

    def _refuse_held(self, folders: tuple[FolderShown, ...]) -> None:
        """Refuse a correction of folders a journey works on, or that another environment holds.

        NOTHING ELSE AT WORK REFUSES IT (DOIT-4): the choice is recorded, and its journey takes its turn behind a run,
        a filing or a deletion, which the lane's admission and the folders' locks see to.

        Args:
            folders: The folders.

        Raises:
            AppConflict: ``decision.started``.
            AppForbidden: ``media.outside_sandbox``.
        """
        paths = [one.path for one in folders]
        try:
            assert_all_within_sandbox(self._config, *paths)
        except SandboxGuardError as exc:
            raise AppForbidden(
                "The folder lies outside this environment.", code=RefusalCode.MEDIA_OUTSIDE_SANDBOX
            ) from exc
        if any(self._decisions.runs_on(one) for one in paths):
            raise AppConflict("A journey works on the folder.", code=RefusalCode.DECISION_STARTED)

    def _refuse_elsewhere(self, folders: tuple[FolderShown, ...], kind: str, provider: str, provider_id: int) -> None:
        """Refuse a medium another folder of the library holds: the correction would make two of it.

        Args:
            folders: The folders corrected.
            kind: ``movie`` or ``show``.
            provider: The provider of the medium chosen.
            provider_id: Its id there.

        Raises:
            AppConflict: ``library.id_elsewhere``, naming the medium and the folder.
            AppUnavailable: ``library.unavailable``.
        """
        ref = MediaRef(tvdb_id=provider_id) if provider == Provider.TVDB.value else MediaRef(tmdb_id=provider_id)
        own = {fold_text(str(one.path)) for one in folders}
        with open_reader(self._index) as reader:
            held = self._held_by(reader, ref, kind)
        other = next(((path, title) for path, title in held.items() if fold_text(str(path)) not in own), None)
        if other is not None:
            raise AppConflict(
                "Another folder of the library holds this medium.",
                code=RefusalCode.LIBRARY_ID_ELSEWHERE,
                params={"title": other[1], "folder": other[0].name},
            )


def _media_kind(kind: str) -> str:
    """A kind as the decisions spell it.

    Args:
        kind: ``movie`` or ``show``.

    Returns:
        ``movie`` or ``tvshow``.
    """
    return "movie" if kind == "movie" else "tvshow"
