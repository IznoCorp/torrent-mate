"""``SameIdFolders``: a provider id several library folders hold, settled by the operator, one act at a time.

An id names one medium (§ 8), yet two folders may carry it: the same medium twice, or two media one of which was
identified wrongly. Nothing here chooses. :meth:`SameIdFolders.read` lays the folders side by side with what tells
them apart; the operator then says which of the two it is:

* « same medium, keep this one » (:meth:`SameIdFolders.keep`): the other folders are deleted through the ordinary
  deletion (its folder locks, the writer read, the seed obligations, the sandbox guard, the journal, the index, Plex),
  all of them or none;
* « this one is another medium » (:meth:`SameIdFolders.reidentify`): the folder's identity awaits a decision, whose
  choice scrapes it in place. No file is deleted.

BOTH ACTS CARRY THE STATE THEY WERE DECIDED ON (``seen``): a fingerprint of the folders, of every file in them, of what
the page says of each video (picture, codec, sound, subtitles, duration) and of whether each folder names another
medium.
Folders that changed since refuse the act, before the locks and again under them: a confirmation covers what was
shown, never what came after.

A folder whose NFO names another medium is never deleted (:mod:`~personalscraper.app.library.deleting`), and never kept
in place of another: the two are no copies of each other, whatever the index says until it is refreshed.

A folder that cannot be read whole, or whose videos on disk are not the index's, is never deleted nor kept in place
of another: what is there is not what the screen would say.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import authorise, requires
from personalscraper.app.accounts.rights import Right, holds
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppInternalError,
    AppNotFound,
    AppUnavailable,
    RefusalCode,
)
from personalscraper.app.library.copies import (
    FileFacts,
    FolderContent,
    indexed_videos,
    is_video,
    read_folder,
    translate,
)
from personalscraper.app.library.deleting import (
    LIBRARY_FOLDER_WAIT_S,
    LibraryDeletion,
    _copy_folder,
    _CopyPlan,
    _Decided,
    _DeletionPlan,
    _folder_identity,
)
from personalscraper.app.library.deletion import KeptReason, MediaDeletion, PlexOutcome
from personalscraper.app.library.identity import Provider
from personalscraper.app.library.kept_video import unproved
from personalscraper.app.library.listing import open_reader
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.identity import ItemId, MediaRef
from personalscraper.indexer.duplicates import DuplicateGroup, IndexCopy
from personalscraper.indexer.folder_identity import names_another_medium
from personalscraper.indexer.library_view import LibraryIndex, LibraryReader, parse_ids
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year

if TYPE_CHECKING:
    from personalscraper.api.tracker import RankingConfig
    from personalscraper.app.tunnels.decisions import Reopened

log = get_logger("app.library.same_id")

__all__ = ["FolderBlock", "SameIdFolder", "SameIdFolders", "SameIdMedium"]


class FolderBlock(StrEnum):
    """Why a folder cannot be acted on: neither deleted, nor kept in place of the others."""

    DISK_UNREACHABLE = "disk_unreachable"
    """Its disk is not mounted."""
    UNREADABLE = "unreadable"
    """It does not resolve inside its disk, or cannot be read whole."""
    FILES_DIFFER = "files_differ"
    """Its videos on disk are not the ones the index holds: a scan must read it first."""
    SHARED = "shared"
    """Another library entry holds files in it."""


@dataclass(frozen=True)
class SameIdFolder:
    """One folder of a medium several folders hold.

    Attributes:
        id: What names it in an act: ``<disk>:<category>/<media folder>``.
        disk: Its disk.
        folder: ``<category>/<media folder>``.
        videos: Its video files.
        size_bytes: What they weigh together.
        resolutions: The resolutions among them, the most files first; empty when none was read.
        codecs: The video codecs among them, likewise.
        audio_languages: The languages their audio tracks name.
        audio_unnamed: Whether an audio track of theirs names no language.
        subtitle_languages: The languages of their subtitles that are named.
        episodes: The episodes they hold, ``S01E02``, in order; none for a film.
        other_files: The files beside its videos a deletion would lose and no scrape would write again.
        block: Why it cannot be acted on, ``None`` when it can.
        kept: Why a deletion would keep it now (a seeding owed, the sandbox's guard), ``None`` when it would go.
        owed_until: On a seeding owed, when it is met, epoch seconds; ``None`` when unknown.
        tracker: On seeding rules that are not written, the tracker.
    """

    id: str
    disk: str
    folder: str
    videos: int
    size_bytes: int
    resolutions: tuple[str, ...]
    codecs: tuple[str, ...]
    audio_languages: tuple[str, ...]
    audio_unnamed: bool
    subtitle_languages: tuple[str, ...]
    episodes: tuple[str, ...]
    other_files: int
    block: FolderBlock | None = None
    kept: KeptReason | None = None
    owed_until: int | None = None
    tracker: str | None = None


@dataclass(frozen=True)
class GoingFolders:
    """What keeping one folder of a medium deletes.

    Attributes:
        title: The medium.
        paths: The folders that go, in every spelling a dispatch may lock them by.
    """

    title: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class SameIdMedium:
    """A provider id several folders, or several library entries, hold.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``.
        provider_id: The id.
        kind: ``"movie"`` or ``"show"``.
        title: The title of its first entry that holds files.
        empty_entries: Its library entries that hold no file: keeping a folder removes them.
        folders: Its folders.
        seen: The fingerprint of the folders and their videos, which an act gives back.
    """

    provider: str
    provider_id: str
    kind: str
    title: str
    empty_entries: int
    folders: tuple[SameIdFolder, ...]
    seen: str


@dataclass(frozen=True)
class _Held:
    """One folder as the acts need it.

    Attributes:
        item_id: The library entry holding its files.
        copy: Its index copy.
        target: ``(mount point, folder)`` resolved, ``None`` when it does not resolve.
        content: What it holds on disk, ``None`` when it cannot be read.
        block: Why it cannot be acted on.
        another: Its NFO, read with the rest, names another medium than its entry: it is never deleted.
    """

    item_id: int
    copy: IndexCopy
    target: tuple[Path, Path] | None
    content: FolderContent | None
    block: FolderBlock | None
    another: bool = False

    @property
    def id(self) -> str:
        """What names it in an act.

        Returns:
            ``<disk>:<category>/<media folder>``.
        """
        return f"{self.copy.disk_label}:{self.copy.folder}"


def _ref(group: DuplicateGroup) -> MediaRef:
    """A group's id as a reference.

    Args:
        group: The group.

    Returns:
        The reference.
    """
    if group.provider == Provider.TVDB.value:
        return MediaRef(tvdb_id=int(group.provider_id))
    return MediaRef(tmdb_id=int(group.provider_id))


def _ids(group: DuplicateGroup, item_id: int) -> dict[str, int | str]:
    """The provider ids an entry of a group holds.

    Args:
        group: The group.
        item_id: The entry.

    Returns:
        Its ids, by provider.
    """
    return parse_ids(next((row.external_ids_json for row in group.rows if row.item_id == item_id), None))


def _block(reader: LibraryReader, group: DuplicateGroup, item_id: int, copy: IndexCopy) -> _Held:
    """Read one folder, why it cannot be acted on, and whether its NFO names another medium.

    Args:
        reader: The open index.
        group: The group.
        item_id: The entry holding it.
        copy: Its index copy.

    Returns:
        The folder.
    """
    if not copy.mounted:
        return _Held(item_id, copy, None, None, FolderBlock.DISK_UNREACHABLE)
    target = _copy_folder(copy)
    content = read_folder(target[1]) if target is not None else None
    if target is None or content is None:
        return _Held(item_id, copy, target, content, FolderBlock.UNREADABLE)
    another = names_another_medium(target[1], group.kind, _ids(group, item_id))
    holders = reader.folder_holders({f"{copy.disk_id}:{copy.folder}"})
    if any(held - {ItemId(item_id)} for held in holders.values()):
        return _Held(item_id, copy, target, content, FolderBlock.SHARED, another)
    differs = content.videos != indexed_videos(copy) or not content.videos
    return _Held(item_id, copy, target, content, FolderBlock.FILES_DIFFER if differs else None, another)


def _said(one: FileFacts) -> str:
    """What the page says of one video, as one line. Its score and whether it must be read again are no part of it."""
    return json.dumps(
        [
            one.name,
            one.episode,
            one.resolution,
            one.codec,
            one.audio,
            sorted(one.audio_languages),
            one.audio_unnamed,
            sorted(one.subtitle_languages),
            None if one.duration_ms is None else one.duration_ms // 1000,
            one.size_bytes,
        ]
    )


def _fingerprint(group: DuplicateGroup, held: Sequence[_Held], files: Mapping[str, Sequence[FileFacts]]) -> str:
    """Name the state of a medium's folders, as the page showed it.

    Which there are, every file of each, what is said of each video, and which are another medium.

    Args:
        group: The group.
        held: Its folders.
        files: Each folder's videos, translated.

    Returns:
        The digest.
    """
    state = {
        "entries": sorted(row.item_id for row in group.rows),
        "folders": sorted(
            [
                one.id,
                one.item_id,
                one.block or "",
                one.another,
                sorted(indexed_videos(one.copy).items()),
                sorted(_said(file) for file in files[one.id]),
                sorted(_episodes(one.copy, files[one.id])) if group.kind == "show" else [],
                sorted([name, *facts] for name, facts in one.content.files.items()) if one.content is not None else [],
            ]
            for one in held
        ),
    }
    return hashlib.sha256(json.dumps(state, ensure_ascii=True).encode()).hexdigest()[:32]


def _title_of(group: DuplicateGroup) -> str:
    """The title a group is shown under.

    Args:
        group: The group.

    Returns:
        The title of its first entry that holds files.
    """
    return next((row.title for row in group.rows if row.live_files), group.rows[0].title)


def _most_first(values: Sequence[str | None]) -> tuple[str, ...]:
    """The distinct values, the most frequent first, then by name.

    Args:
        values: The values, ``None`` where one was not read.

    Returns:
        The values read.
    """
    known = [value for value in values if value is not None]
    return tuple(sorted(set(known), key=lambda value: (-known.count(value), value)))


def _episodes(copy: IndexCopy, files: Sequence[FileFacts]) -> set[tuple[int, int]]:
    """The episodes a folder's videos hold: by their names' spans, else by the index.

    Args:
        copy: The folder's index copy.
        files: Its videos, translated.

    Returns:
        ``{(season, episode)}``.
    """
    spans = {one.name: one.episode for one in files}
    found: set[tuple[int, int]] = set()
    for file in copy.files:
        if file.name not in spans:
            continue
        span = spans[file.name]
        if span is not None:
            season, first, last = span
            found.update((season, number) for number in range(first, last + 1))
        elif file.season is not None and file.episode is not None:
            found.add((file.season, file.episode))
    return found


class SameIdFolders:
    """Reads the provider ids several folders hold, and carries out what the operator says of them."""

    def __init__(
        self,
        *,
        index: LibraryIndex,
        deletion: LibraryDeletion,
        ranking: RankingConfig,
        identify: Callable[[Actor, Path, str, str, int | None, tuple[str, str]], Reopened],
    ) -> None:
        """Hold what the reads and the acts go through; nothing is opened yet.

        Args:
            index: ``library.db``, read-only.
            deletion: The library's deletion, which every folder deleted here goes through, and whose authority
                judges each.
            ranking: The acquisition ranking, which the index's facts are translated against.
            identify: Opens the decision a folder's identity awaits: the actor, the folder, its kind, the title and
                the year to search, and the identity it does not have.
        """
        self._index = index
        self._deletion = deletion
        self._ranking = ranking
        self._identify = identify

    @requires("readLibraryDuplicates")
    def read(self, actor: Actor) -> tuple[SameIdMedium, ...]:
        """Every provider id several folders or several entries hold, its folders side by side.

        A group whose entries hold no file at all has no folder to choose: it is left out.

        Args:
            actor: Who asks; authorised by ``@requires``.

        Returns:
            The media, by kind then id.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        del actor  # authorised by ``@requires``
        with open_reader(self._index) as reader:
            groups = [(group, self._held(reader, group)) for group in reader.duplicate_groups()]
        return tuple(self._medium(group, held) for group, held in groups if held)

    @requires("keepLibraryFolder")
    def keep(
        self,
        actor: Actor,
        provider: str,
        provider_id: str,
        kind: str,
        *,
        keep: str,
        seen: str,
        wait_s: float = LIBRARY_FOLDER_WAIT_S,
    ) -> MediaDeletion:
        """« Same medium, keep this one »: delete every other folder of a medium, and its other entries.

        A video changed since its streams were read is read again, its headers only, before the state seen is compared
        under the locks: what it holds now, and not what the page said, is what must match.

        ALL OR NOTHING: a folder that still owes its seeding, or that the sandbox's guard refuses, keeps them all.
        So does a kept folder one of whose videos is not proved on the disk just before the others would go
        (``app/library/kept_video.py``): the act is refused ``library.kept_video_unsound``, its ``params.file``
        the video's name.

        Args:
            actor: Who decides; authorised by ``@requires``.
            provider: The medium's provider.
            provider_id: Its id there.
            kind: ``"movie"`` or ``"show"``.
            keep: The folder that stays (:attr:`SameIdFolder.id`).
            seen: The fingerprint the operator decided on.
            wait_s: How long it waits for a folder a dispatch holds, before ``library.locked``.

        Returns:
            What was done over the folders deleted; ``kept_reason`` says why when they were kept.

        Raises:
            AppNotFound: ``media.not_found`` when no such id is held twice any more.
            AppBadRequest: ``request.invalid`` naming ``keep`` when it names no folder of the medium.
            AppConflict: ``library.folders_changed`` when the folders are not the ones seen;
                ``library.folder_unreadable`` when one of them cannot be acted on; ``library.kept_video_unsound``;
                ``library.locked`` while a run or a dispatch writes there. Nothing is deleted.
            AppUnavailable: ``library.obligations_unreadable``, ``library.unavailable``. Nothing is deleted.
            AppInternalError: ``internal`` when no deletion authority is wired.
        """
        permit = self._deletion.permit
        if permit is None:
            log.error("app.library.delete_without_permit")
            raise AppInternalError("No deletion authority is wired.", code=RefusalCode.INTERNAL)
        group, held = self._as_seen(provider, provider_id, kind, seen)
        kept = self._named(held, keep, "keep")
        if any(one.block is not None for one in held):
            raise self._unreadable(group)
        # Every folder's videos changed since they were read are read again, as the copies a command compares are: the
        # state seen is compared with what they hold now, and one that holds something else refuses the act.
        self._deletion._read_stale([(one.copy, file) for one in held for file in one.copy.files if is_video(file.name)])
        assert kept.copy.mount_path is not None  # it can be acted on
        stays_held = tuple(Path(kept.copy.mount_path) / spelling for spelling in kept.copy.spellings)
        if kept.target is not None:
            stays_held += (kept.target[1],)
        plans = [replace(plan, also_held=stays_held) for plan in self._plans(group, held, kept)]
        with ExitStack() as locks:
            self._deletion._hold(locks, plans, wait_s=wait_s)
            # THE FOLDERS ARE HELD NOW: what was filed into them, or a NFO that no longer says the same, while the
            # locks were awaited refuses the act.
            _group, held_now = self._as_seen(provider, provider_id, kind, seen)
            if kept.another:
                # What stays is another medium: the others are no copies of it, and may be the only ones of theirs.
                log.warning("app.library.same_id_kept_is_another", provider=provider, kept=keep)
                return MediaDeletion(
                    ref=_ref(group),
                    folders_deleted=0,
                    folders_vetoed=0,
                    folders_failed=0,
                    folders_unreachable=0,
                    rows_removed=0,
                    plex=PlexOutcome.NOT_NEEDED,
                    folders_of_another=(kept.copy.folder,),
                )
            decided = _Decided.read(permit, plans)
            if any(plan.targets for plan in plans):
                self._prove(self._named(held_now, keep, "keep"))
            stays = (kept.copy.disk_label, str(Path(kept.copy.mount_path) / kept.copy.spellings[0]))
            done = self._deletion._delete_together(actor, plans, decided, kept=stays)
        log.info(
            "app.library.same_id_kept_one",
            provider=provider,
            kept=keep,
            folders_deleted=done.folders_deleted,
            reason=done.kept_reason,
            account_id=actor.account_id,
        )
        return done

    def _prove(self, kept: _Held) -> None:
        """Refuse the act unless every video of the folder that stays is proved on the disk now.

        Args:
            kept: That folder, as read under the locks.

        Raises:
            AppConflict: ``library.kept_video_unsound``.
        """
        assert kept.target is not None  # it can be acted on
        for one in kept.copy.files:
            if is_video(one.name) and (doubt := unproved(kept.target[1] / one.name, one)) is not None:
                log.warning("app.library.same_id_kept_unproved", kept=kept.id, file=one.name, reason=doubt.value)
                raise AppConflict(
                    "A video of the folder kept is not proved sound.",
                    code=RefusalCode.LIBRARY_KEPT_VIDEO_UNSOUND,
                    params={"file": one.name},
                )

    def proves_several(self, provider: str, provider_id: str, kind: str, *, keep: str, seen: str) -> bool:
        """Whether keeping a folder proves more than one video: too long a reading for a request.

        Args:
            provider: The medium's provider.
            provider_id: Its id there.
            kind: ``"movie"`` or ``"show"``.
            keep: The folder that stays.
            seen: The fingerprint the operator decided on.

        Returns:
            Whether it does; never for a folder kept as another medium, which is not read.

        Raises:
            AppNotFound: ``media.not_found``.
            AppBadRequest: ``request.invalid`` naming ``keep``.
            AppConflict: ``library.folders_changed``; ``library.folder_unreadable`` when a folder cannot be acted
                on, said at once as ``keep`` says it.
            AppUnavailable: ``library.unavailable``.
        """
        group, held = self._as_seen(provider, provider_id, kind, seen)
        kept = self._named(held, keep, "keep")
        if any(one.block is not None for one in held):
            raise self._unreadable(group)
        return not kept.another and sum(is_video(one.name) for one in kept.copy.files) > 1

    def going(self, provider: str, provider_id: str, kind: str, *, keep: str, seen: str) -> GoingFolders:
        """What keeping one folder deletes, for an act that waits its turn.

        Args:
            provider: The medium's provider.
            provider_id: Its id there.
            kind: ``"movie"`` or ``"show"``.
            keep: The folder that stays.
            seen: The fingerprint the operator decided on.

        Returns:
            The title and the folders that would go.

        Raises:
            AppNotFound: ``media.not_found``.
            AppBadRequest: ``request.invalid`` naming ``keep``.
            AppConflict: ``library.folders_changed``.
            AppUnavailable: ``library.unavailable``.
        """
        group, held = self._as_seen(provider, provider_id, kind, seen)
        plans = self._plans(group, held, self._named(held, keep, "keep"))
        paths = dict.fromkeys(
            str(folder) for plan in plans for folder in (*(one for _root, one in plan.targets), *plan.spelled)
        )
        return GoingFolders(title=_title_of(group), paths=tuple(paths))

    @requires("reidentifyLibraryFolder")
    def reidentify(
        self, actor: Actor, provider: str, provider_id: str, kind: str, *, folder: str, seen: str
    ) -> Reopened:
        """« This one is another medium »: the folder's identity awaits a decision; no file is touched yet.

        ONLY WHO CAN FINISH IT STARTS IT: the act ends the folder's tunnels and leaves a decision waiting. Beside
        ``pipeline.control``, which settles that decision, it asks ``library.delete``, which reads these folders,
        and ``acquisition.see.others``, without which a library folder's decision is not in the account's list.

        Args:
            actor: Who decides; authorised by ``@requires`` and for the two rights above.
            provider: The medium's provider.
            provider_id: Its id there, which the folder does not have.
            kind: ``"movie"`` or ``"show"``.
            folder: The folder (:attr:`SameIdFolder.id`).
            seen: The fingerprint the operator decided on.

        Returns:
            The decision that waits, its folder and how many candidates it offers.

        Raises:
            AppNotFound: ``media.not_found`` when no such id is held twice any more.
            AppBadRequest: ``request.invalid`` naming ``folder`` when it names no folder of the medium.
            AppConflict: ``library.folders_changed``; ``library.folder_unreadable`` when the folder cannot be acted
                on; ``decision.started`` when a tunnel is filing into it.
            AppForbidden: ``right.missing`` or ``instance.forbidden_write``, naming the right.
            AppUnavailable: ``library.unavailable``.
        """
        for right in (Right.LIBRARY_DELETE, Right.ACQUISITION_SEE_OTHERS):
            authorise(actor, holds(right))
        group, held = self._as_seen(provider, provider_id, kind, seen)
        chosen = self._named(held, folder, "folder")
        if chosen.block is not None or chosen.target is None:
            raise self._unreadable(group)
        mount = chosen.copy.mount_path
        assert mount is not None  # its folder resolved
        # THE PATH AS THE INDEX SPELLS IT: a dispatch names the folder by it, and so must its tunnel.
        path = Path(mount) / chosen.copy.spellings[0]
        title, year = parse_title_year(path.name)
        return self._identify(actor, path, kind, title, year, (provider, provider_id))

    def _held(self, reader: LibraryReader, group: DuplicateGroup) -> list[_Held]:
        """Read every folder of a group.

        Args:
            reader: The open index.
            group: The group.

        Returns:
            Its folders, by entry then disk; one that two entries share is read once.
        """
        found: dict[str, _Held] = {}
        for row in group.rows:
            for copy in reader.item_copies(ItemId(row.item_id)):
                one = _block(reader, group, row.item_id, copy)
                found.setdefault(one.id, one)
        # Two spellings or two mounts of one directory are one folder: deleting « the other » would delete it.
        identities = [_folder_identity(one.target[1]) for one in found.values() if one.target is not None]
        if len(set(identities)) != len(identities):
            return [replace(one, block=one.block or FolderBlock.SHARED) for one in found.values()]
        return list(found.values())

    def _as_seen(self, provider: str, provider_id: str, kind: str, seen: str) -> tuple[DuplicateGroup, list[_Held]]:
        """Read a medium's folders again, and refuse the ones that are not what the operator saw.

        Args:
            provider: The medium's provider.
            provider_id: Its id there.
            kind: ``"movie"`` or ``"show"``.
            seen: The fingerprint decided on.

        Returns:
            The group and its folders.

        Raises:
            AppNotFound: ``media.not_found``.
            AppConflict: ``library.folders_changed``.
            AppUnavailable: ``library.unavailable``.
        """
        with open_reader(self._index) as reader:
            named = (kind, provider, provider_id)
            group = next(
                (one for one in reader.duplicate_groups() if (one.kind, one.provider, one.provider_id) == named), None
            )
            if group is None:
                raise AppNotFound(
                    "This id is not held twice.",
                    code=RefusalCode.MEDIA_NOT_FOUND,
                    params={"provider": provider, "providerId": provider_id},
                )
            held = self._held(reader, group)
        files = {one.id: translate(one.copy, one.content, self._ranking, group.kind) for one in held}
        if _fingerprint(group, held, files) != seen:
            raise AppConflict("The folders changed since they were shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)
        return group, held

    @staticmethod
    def _named(held: Sequence[_Held], name: str, field: str) -> _Held:
        """The folder an act names.

        Args:
            held: The medium's folders.
            name: The name given.
            field: The request's field, for the refusal.

        Returns:
            The folder.

        Raises:
            AppBadRequest: ``request.invalid`` naming *field*.
        """
        found = next((one for one in held if one.id == name), None)
        if found is None:
            raise AppBadRequest(
                "No folder of this medium has that name.",
                code=RefusalCode.REQUEST_INVALID,
                params={"fields": [field]},
            )
        return found

    @staticmethod
    def _unreadable(group: DuplicateGroup) -> AppConflict:
        """The refusal of an act on folders that cannot be read whole.

        Args:
            group: The group.

        Returns:
            The refusal.
        """
        return AppConflict(
            f"A folder of {group.provider} {group.provider_id} cannot be acted on.",
            code=RefusalCode.LIBRARY_FOLDER_UNREADABLE,
        )

    def _plans(self, group: DuplicateGroup, held: Sequence[_Held], kept: _Held) -> list[_DeletionPlan]:
        """What keeping one folder deletes: its entry's other folders, and every other entry whole.

        A folder that names another medium is among no plan's targets, only named: it was shown as staying.

        Args:
            group: The group.
            held: Its folders, each one that can be acted on.
            kept: The folder that stays.

        Returns:
            The plans, the kept entry's first.
        """
        ref = _ref(group)
        plans: list[_DeletionPlan] = []
        for row in sorted(group.rows, key=lambda row: row.item_id != kept.item_id):
            others = [one for one in held if one.item_id == row.item_id and one is not kept]
            going = [one for one in others if not one.another]
            of_another = tuple(one.copy.folder for one in others if one.another)
            targets = tuple(one.target for one in going if one.target is not None)
            spelled = tuple(
                Path(one.copy.mount_path) / spelling
                for one in going
                if one.copy.mount_path is not None
                for spelling in one.copy.spellings
            )
            named = tuple(one.copy.folder for one in going)
            item_id = ItemId(row.item_id)
            ids = _ids(group, row.item_id)
            if row.item_id != kept.item_id:
                plans.append(
                    _DeletionPlan(
                        ref,
                        item_id,
                        targets,
                        0,
                        0,
                        spelled=spelled,
                        named=named,
                        kind=group.kind,
                        ids=ids,
                        of_another=of_another,
                    )
                )
            elif others:
                assert kept.copy.mount_path is not None  # it can be acted on
                plans.append(
                    _CopyPlan(
                        ref=ref,
                        item_id=item_id,
                        targets=targets,
                        unresolved=0,
                        unreachable=0,
                        spelled=spelled,
                        named=named,
                        files={
                            one.target[1]: {file.file_id: file.name for file in one.copy.files}
                            for one in going
                            if one.target is not None
                        },
                        kept_disk=kept.copy.disk_label,
                        kept_folder=Path(kept.copy.mount_path) / kept.copy.spellings[0],
                        origin="web",
                        kind=group.kind,
                        ids=ids,
                        of_another=of_another,
                    )
                )
        return plans

    def _medium(self, group: DuplicateGroup, held: Sequence[_Held]) -> SameIdMedium:
        """Lay a medium's folders side by side.

        Args:
            group: The group.
            held: Its folders.

        Returns:
            The medium.
        """
        files = {one.id: translate(one.copy, one.content, self._ranking, group.kind) for one in held}
        episodes = {one.id: _episodes(one.copy, files[one.id]) if group.kind == "show" else set() for one in held}
        folders: list[SameIdFolder] = []
        for one in held:
            facts = files[one.id]
            shown = SameIdFolder(
                id=one.id,
                disk=one.copy.disk_label,
                folder=one.copy.folder,
                videos=len(facts),
                size_bytes=sum(fact.size_bytes for fact in facts),
                resolutions=_most_first([fact.resolution for fact in facts]),
                codecs=_most_first([fact.codec for fact in facts]),
                audio_languages=tuple(sorted(set().union(*(fact.audio_languages for fact in facts)))),
                audio_unnamed=any(fact.audio_unnamed for fact in facts),
                subtitle_languages=tuple(sorted(set().union(*(fact.subtitle_languages for fact in facts)) - {"?"})),
                episodes=tuple(f"S{season:02d}E{number:02d}" for season, number in sorted(episodes[one.id])),
                other_files=len(one.content.others) if one.content is not None else 0,
                block=one.block,
            )
            folders.append(shown if one.block is not None else self._judged(group, one, shown))
        return SameIdMedium(
            provider=group.provider,
            provider_id=group.provider_id,
            kind=group.kind,
            title=_title_of(group),
            empty_entries=sum(1 for row in group.rows if not row.live_files),
            folders=tuple(folders),
            seen=_fingerprint(group, held, files),
        )

    def _judged(self, group: DuplicateGroup, one: _Held, shown: SameIdFolder) -> SameIdFolder:
        """Say whether a deletion would take a folder now, by the seed obligations and the sandbox's guard.

        Args:
            group: The group.
            one: The folder.
            shown: What the screen says of it.

        Returns:
            The folder with its verdict.
        """
        if self._deletion.permit is None or one.target is None:
            return replace(shown, kept=KeptReason.FAILED)
        if one.another:
            return replace(shown, kept=KeptReason.ANOTHER_MEDIUM)
        plan = _DeletionPlan(
            _ref(group), ItemId(one.item_id), (one.target,), 0, 0, kind=group.kind, ids=_ids(group, one.item_id)
        )
        refused, unjudged = self._deletion._judged_in_sandbox(plan, Provider(group.provider))
        if refused or unjudged:
            return replace(shown, kept=KeptReason.OUTSIDE_SANDBOX if refused else KeptReason.FAILED)
        directory = one.target[1]
        try:
            decided = _Decided.read(self._deletion.permit, [plan])
        except AppUnavailable:
            # What it owes cannot be read: said as unknown, and the deletion refuses it as such.
            return replace(shown, kept=KeptReason.SEED_STATE_UNRECORDED)
        if decided.may_delete(directory) == ALLOW:
            return shown
        judged = MediaDeletion(
            ref=plan.ref,
            folders_deleted=0,
            folders_vetoed=1,
            folders_failed=0,
            folders_unreachable=0,
            rows_removed=0,
            plex=PlexOutcome.NOT_NEEDED,
            owed_until=decided.owed_until(directory),
            rules_unwritten_tracker=decided.rules_unwritten_tracker(directory),
            state_unrecorded=decided.state_unrecorded(directory),
            filing_unknown=decided.filing_unknown(directory),
        )
        reason = judged.kept_reason
        return replace(
            shown,
            kept=reason,
            owed_until=judged.owed_until if reason is KeptReason.SEED_OWED else None,
            tracker=judged.rules_unwritten_tracker if reason is KeptReason.SEED_RULES_UNWRITTEN else None,
        )
