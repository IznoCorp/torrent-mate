"""Several video files of one episode in one folder: which one stays.

``library-keep-best-copy --in-folder``. The copies of a medium held in several folders are ``copies.py``'s; these
lie side by side, so the choice is file by file. Two files are copies only when their names say the very same
episodes. Of the same content (size and hash) one stays, the one bearing the library's name, or the title the show's
catalogue gives. Of different content, ``copies.settle`` chooses as between two folders. Any doubt keeps them all.

Nothing here deletes: :meth:`LibraryDeletion.delete_episode_copies
<personalscraper.app.library.deleting.LibraryDeletion.delete_episode_copies>` does.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Final

from personalscraper.api.tracker import RankingConfig
from personalscraper.app.library.copies import (
    CopyReport,
    CopyVerdict,
    FileFacts,
    FolderContent,
    KeptWhole,
    companions,
    french_subtitle_among,
    is_video,
    read_folder,
    settle,
    translate,
)
from personalscraper.core.path_forms import fold_text
from personalscraper.core.video_length import Damage, damage_of
from personalscraper.core.whole_work import parts_said
from personalscraper.episode_names import episodes_read
from personalscraper.indexer.duplicates import IndexCopy, IndexFile
from personalscraper.indexer.fingerprint import oshash

#: The library's own name of an episode's file: its number, then its title.
_LIBRARY_NAME: Final = re.compile(r"^S\d+E\d+(?:-?E?\d+)* +- +(.+?)(?: \(\d\))?$", re.IGNORECASE)


class Doubt(StrEnum):
    """Why files of one episode are all kept, beside the reasons of :class:`KeptWhole`."""

    RANGES_DIFFER = "ranges_differ"
    """One covers several episodes and another does not cover the same ones."""
    NAME_UNSURE = "name_unsure"
    """A name does not say for certain which episodes it holds."""
    PARTS = "parts"
    """A name says a part of a work, and another does not say the same one."""
    TITLES_DIFFER = "titles_differ"
    """Different content under different titles: they may be two episodes."""
    TITLE_UNKNOWN = "title_unknown"
    """The same content under two titles, and nothing says which one the show gives."""
    DAMAGED = "damaged"
    """The file that would stay is damaged or cut."""
    UNREAD = "unread"
    """The file that would stay cannot be read."""


@dataclass(frozen=True)
class EpisodeVideo:
    """One video of an episode.

    Attributes:
        file_id: ``media_file.id``.
        path: The file.
        size_bytes: Its indexed size.
        verdict: What happens, or happened, to it.
        companions: The files that go with it when it goes.
    """

    file_id: int
    path: Path
    size_bytes: int
    verdict: CopyVerdict
    companions: tuple[Path, ...] = ()


@dataclass(frozen=True)
class EpisodeCopies:
    """The videos of one episode lying in one folder.

    Attributes:
        item_id: The show's index row.
        title: Its title.
        show_id: Its id at its catalogue's provider, as ``--show`` takes it.
        episode: ``"S01E02"``.
        folder: ``"<disk label>:<category>/<media folder>"``.
        files: The videos.
        reason: Why all are kept, ``None`` when one is chosen.
        detail: What the reason is about, or ``None``.
        identical: Whether every file that goes has the content of the one kept.
        root: The disk's root, ``None`` when the folder was not resolved.
        media_folder: The show's folder on that disk, ``None`` likewise.
    """

    item_id: int
    title: str
    show_id: str
    episode: str
    folder: str
    files: tuple[EpisodeVideo, ...]
    reason: str | None
    detail: str | None = None
    identical: bool = False
    root: Path | None = None
    media_folder: Path | None = None

    def kept_whole(self, reason: str, detail: str | None = None) -> EpisodeCopies:
        """The same videos, all kept.

        Args:
            reason: Why.
            detail: What about.

        Returns:
            It.
        """
        files = tuple(replace(one, verdict=CopyVerdict.KEPT) for one in self.files)
        return replace(self, files=files, reason=reason, detail=detail)


def _title_said(name: str) -> str | None:
    """The title the library's own name gives a file, folded; ``None`` for any other name."""
    found = _LIBRARY_NAME.match(PurePosixPath(name).stem)
    return None if found is None else "".join(filter(str.isalnum, fold_text(found[1])))


def _preference(name: str) -> tuple[bool, bool, int, str]:
    """Which of two names of one content is kept: the library's own, without a « (2) », the shorter."""
    stem = PurePosixPath(name).stem
    return _title_said(name) is None, stem.endswith(")"), len(stem), name


def _twin(files: Sequence[IndexFile], listed: str | None) -> IndexFile | None:
    """Of several files of one content, the one that stays; ``None`` when nothing says whose title is right."""
    titles = {title for one in files if (title := _title_said(one.name)) is not None}
    if len(titles) > 1:
        wanted = "".join(filter(str.isalnum, fold_text(listed or "")))
        files = [one for one in files if wanted and _title_said(one.name) == wanted]
    return min(files, key=lambda one: _preference(one.name), default=None)


def _choose(
    directory: Path,
    files: Sequence[IndexFile],
    facts: Mapping[str, FileFacts],
    listed: str | None,
) -> tuple[IndexFile | None, str | None, str | None, bool]:
    """Choose the video of one episode that stays.

    Args:
        directory: The media folder.
        files: Two videos or more, their names saying the same episodes, on disk as indexed.
        facts: Each one's translated facts.
        listed: The title the show's catalogue gives the episode, or ``None``.

    Returns:
        ``(file kept, None, None, all of one content)``, or ``(None, reason, detail, False)``.

    Raises:
        OSError: A file cannot be read.
    """
    contents: dict[tuple[int, str], list[IndexFile]] = {}
    for one in files:
        contents.setdefault((one.size_bytes, oshash(directory / one.name)), []).append(one)
    twins = [_twin(same, listed) for same in contents.values()]
    reps = [one for one in twins if one is not None]
    if len(reps) < len(twins):
        return None, Doubt.TITLE_UNKNOWN, None, False
    if len(reps) == 1:
        return reps[0], None, None, True
    if len({title for one in reps if (title := _title_said(one.name)) is not None}) > 1:
        return None, Doubt.TITLES_DIFFER, None, False
    reports = [CopyReport(one.name, CopyVerdict.KEPT, (facts[one.name],)) for one in reps]
    best, reason, detail = settle(reports, "show")
    return (None, reason, detail, False) if best is None else (reps[best], None, None, False)


def _judge(
    entry: EpisodeCopies,
    files: Sequence[IndexFile],
    directory: Path,
    videos: Sequence[str],
    facts: Mapping[str, FileFacts],
    listed: str | None,
) -> EpisodeCopies:
    """Judge the videos of one episode, each as read on disk a moment ago.

    Args:
        entry: Them, all kept.
        files: Their index rows, in the order of ``entry.files``.
        directory: The media folder.
        videos: Every video of the folder, as paths below it.
        facts: Each indexed video's translated facts.
        listed: The title the show's catalogue gives the episode.

    Returns:
        The entry with one video kept and the others to delete, or all kept with the reason.
    """
    stems = [PurePosixPath(one.name).stem for one in files]
    if len({parts_said(stem) for stem in stems}) > 1:
        return entry.kept_whole(Doubt.PARTS)
    try:
        # Two index rows may spell one file (an accented name): that is one file, never two copies.
        found = [(directory / one.name).stat() for one in files]
        if len({(stat.st_dev, stat.st_ino) for stat in found}) != len(files):
            return entry.kept_whole(KeptWhole.FILES_DIFFER)
        kept, reason, detail, identical = _choose(directory, files, facts, listed)
        if kept is None:
            return entry.kept_whole(reason or KeptWhole.FACTS_MISSING, detail)
        damage = damage_of(directory / kept.name)
        if damage is not None:
            return entry.kept_whole(Doubt.UNREAD if damage is Damage.UNREAD else Doubt.DAMAGED, kept.name)
        parent = (directory / kept.name).parent
        beside = [PurePosixPath(one).name for one in videos if (directory / one).parent == parent]
        going = [one.name for one in files if one is not kept]
        staying = [one for one in beside if one not in {PurePosixPath(name).name for name in going}]
        kept_name = PurePosixPath(kept.name).name
        others = [one for one in beside if one != kept_name]
        kept_companions = companions(parent, kept_name, others)
        judged = []
        for one, video in zip(files, entry.files, strict=True):
            if one is kept:
                judged.append(replace(video, verdict=CopyVerdict.KEEP))
                continue
            name = PurePosixPath(one.name).name
            own = companions(parent, name, staying)
            if "fr" not in facts[kept.name].audio_languages:
                lost = french_subtitle_among(own, name, kept_companions, kept_name)
                if lost is not None:
                    return entry.kept_whole(KeptWhole.FRENCH_SUBTITLE_LOST, lost)
            judged.append(replace(video, verdict=CopyVerdict.DELETE, companions=tuple(own)))
    except OSError:
        return entry.kept_whole(KeptWhole.FILES_DIFFER)
    return replace(entry, files=tuple(judged), reason=None, identical=identical)


def _doubled(copy: IndexCopy) -> list[tuple[int, tuple[int, ...], list[tuple[IndexFile, bool]], str | None]]:
    """The sets of videos of one directory to judge.

    Args:
        copy: The show's folder.

    Returns:
        ``(season, episodes, [(file, its name is certain)], reason already known)`` each.
    """
    sets: dict[tuple[str, int], dict[tuple[int, ...], list[tuple[IndexFile, bool]]]] = {}
    for one in copy.files:
        name = PurePosixPath(one.name)
        read = episodes_read(name.name) if is_video(one.name) else None
        if read is not None:
            beside = sets.setdefault((str(name.parent), read.season), {})
            beside.setdefault(read.numbers, []).append((one, read.certain))
    found: list[tuple[int, tuple[int, ...], list[tuple[IndexFile, bool]], str | None]] = []
    for (_parent, season), by_numbers in sorted(sets.items()):
        for numbers, held in sorted(by_numbers.items()):
            if len(held) > 1:
                found.append((season, numbers, held, None))
            if len(numbers) > 1:
                crossing = [
                    one
                    for other, some in sorted(by_numbers.items())
                    if other != numbers and set(other) & set(numbers)
                    for one in some
                ]
                if crossing:
                    found.append((season, numbers, [*held, *crossing], Doubt.RANGES_DIFFER))
    return found


def _not_as_named(held: Sequence[tuple[IndexFile, bool]], content: FolderContent) -> str | None:
    """Why a set cannot be judged: an unsure name, or a file that is not as indexed on the disk now."""
    if not all(certain for _one, certain in held):
        return Doubt.NAME_UNSURE
    for one, _certain in held:
        if content.videos.get(one.name) != one.size_bytes:
            return KeptWhole.FILES_DIFFER
        if content.modified.get(one.name) != one.mtime_ns // 1_000_000_000:
            return KeptWhole.FILES_DIFFER
    return None


def episode_copies(
    item_id: int,
    title: str,
    show_id: str,
    copy: IndexCopy,
    folder: tuple[Path, Path] | None,
    refused: str | None,
    ranking: RankingConfig,
    titles: Callable[[], Mapping[tuple[int, int], str]],
) -> list[EpisodeCopies]:
    """Judge every episode of one show folder held by several videos of one directory.

    Args:
        item_id: The show's index row.
        title: Its title.
        show_id: Its id at its catalogue's provider.
        copy: The folder, as the index holds it.
        folder: ``(mount point, folder)`` resolved, or ``None``.
        refused: Why nothing of this folder may go, or ``None``.
        ranking: The configured acquisition ranking.
        titles: Reads the show's catalogue: ``(season, episode)`` to title; asked only when a folder needs it.

    Returns:
        One entry per episode with several videos, and one per video covering several episodes beside others
        covering some of them.
    """
    found = _doubled(copy)
    if not found:
        return []

    content = None if refused or folder is None else read_folder(folder[1])
    facts = {one.name: one for one in translate(copy, content, ranking, "show")} if content else {}
    listed = titles() if content else {}
    root, directory = folder or (None, None)
    entries = []
    for season, numbers, held, doubt in found:
        files = [one for one, _certain in held]
        entry = EpisodeCopies(
            item_id=item_id,
            title=title,
            show_id=show_id,
            episode=f"S{season:02d}" + "".join(f"E{number:02d}" for number in numbers),
            folder=f"{copy.disk_label}:{copy.folder}",
            files=tuple(
                EpisodeVideo(one.file_id, (directory or Path(copy.folder)) / one.name, one.size_bytes, CopyVerdict.KEPT)
                for one in files
            ),
            reason=refused,
            root=root,
            media_folder=directory,
        )
        if refused is None and (content is None or directory is None):
            entry = entry.kept_whole(KeptWhole.FILES_DIFFER)
        elif refused is None and content is not None and directory is not None:
            doubt = doubt or _not_as_named(held, content)
            if doubt is not None:
                entry = entry.kept_whole(doubt)
            else:
                first = listed.get((season, numbers[0]))
                entry = _judge(entry, files, directory, tuple(content.videos), facts, first)
        entries.append(entry)
    return entries
