"""The subtitles a release puts elsewhere than beside its video: brought there, under the name Plex reads.

``Subs/2_English.srt``, ``Subs/<episode's release>/3_French.srt``, ``French/<release>.srt``: Plex attaches none of them.
Each is moved beside the video it goes with, named by :mod:`._film_subtitles`' rules, its language and its marks read in
its name, in the folders it is in, then in the file. Two that say the same are numbered.

NOTHING IS LOST: nothing is written over, no subtitle is deleted, and one whose video cannot be told stays where it is
and is said. A folder emptied so is removed, being empty. Only a STAGED medium is touched by a scrape. A FILED one is
only read here (:func:`plan_filed_subtitles`): the names proposed are given by ``library-name-subtitles``, which a
person confirms (:mod:`personalscraper.maintenance.subtitle_names`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from personalscraper.core.media_types import (
    EXTRAS_DIR_NAMES,
    SAMPLE_DIR_NAMES,
    VIDEO_EXTENSIONS,
    is_sample_filename,
    is_trailer_filename,
)
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE
from personalscraper.nfo_utils import parse_title_year
from personalscraper.scraper._film_subtitles import (
    _FLAGS_NAMED,
    _FRENCH_TAGS,
    _KINDS,
    _NAMED,
    _NOT_THE_FEATURE,
    _TECHNICAL,
    _YEAR,
    _cuts,
    _Film,
    _film_of,
    _fold,
    _folded,
    _groups,
    _is_given,
    _is_named,
    _key,
    _Marks,
    _marks_of,
    _move_together,
    _read_marks,
    _words,
    say_not_renamed,
    say_subtitles,
    with_language,
)
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper._subtitle_episodes import (
    after_episode,
    episodes_of_name,
    said_episodes,
    same_episodes,
    seasons_allowed,
)

__all__ = [
    "PlannedSubtitle",
    "SubtitlePlan",
    "attach_episode_subtitles",
    "attach_film_subtitles",
    "plan_filed_subtitles",
]

log = get_logger("scraper")

#: The folders a release puts its subtitles in, folded.
_SUBTITLE_DIRS: Final[frozenset[str]] = frozenset(
    {"sub", "subs", "subtitle", "subtitles", "vobsub", "vobsubs", "srt", "st", "sous-titre", "sous-titres"}
    | {"sous titre", "sous titres"}
)


@dataclass
class _Group:
    """One subtitle: its file, or its index and its images.

    Attributes:
        folder: The folder it is in.
        parts: That folder's path below the medium's.
        stem: Its name, without its extension.
        files: Its files.
    """

    folder: Path
    parts: tuple[str, ...]
    stem: str
    files: list[Path]

    @property
    def said(self) -> str:
        """Its first file, by its path below the medium's folder.

        Returns:
            The path.
        """
        return "/".join((*self.parts, self.files[0].name))

    @property
    def linked(self) -> bool:
        """Whether one of its files is a link, which a move would break.

        Returns:
            Whether it is.
        """
        return any(file.is_symlink() for file in self.files)


@dataclass
class _Tree:
    """What a medium's folder holds, what is no part of the medium left out.

    Attributes:
        groups: Its subtitles, the ones of a folder in the order of their numbers.
        videos: Its videos, by path below the folder.
        unread: The folders that could not be listed, likewise.
    """

    groups: list[_Group]
    videos: list[Path]
    unread: list[str]


def _in_order(stem: str) -> tuple[int, str]:
    """What puts « 2_English » before « 10_English ».

    Args:
        stem: The name.

    Returns:
        The key.
    """
    return len(stem), stem


def _read_tree(root: Path) -> _Tree:
    """List a medium's subtitles and videos, an extra's, a sample's and what a dot hides left out.

    Args:
        root: The medium's folder.

    Returns:
        Them.
    """
    tree = _Tree([], [], [])

    def unread(exc: OSError) -> None:
        log.warning("subtitles_folder_unread", directory=str(exc.filename), error=str(exc))
        tree.unread.append(os.path.relpath(exc.filename, root))

    for name, dirs, files in os.walk(root, onerror=unread):
        folder = Path(name)
        dirs[:] = sorted(
            one for one in dirs if not one.startswith(".") and _fold(one) not in SAMPLE_DIR_NAMES | EXTRAS_DIR_NAMES
        )
        below = folder.relative_to(root)
        tree.videos += [
            below / one
            for one in files
            if Path(one).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            and not one.startswith(".")
            and not is_sample_filename(one)
            and not is_trailer_filename(one)
        ]
        try:
            groups = _groups(folder)
        except OSError as exc:
            unread(exc)
            continue
        tree.groups += [_Group(folder, below.parts, stem, groups[stem]) for stem in sorted(groups, key=_in_order)]
    return tree


def _marks_of_folders(parts: Iterable[str]) -> _Marks:
    """What the folders a subtitle is in say of it: « French », « Forced ».

    Args:
        parts: Their names.

    Returns:
        The marks of those that say nothing else.
    """
    found = _Marks()
    for part in parts:
        rest, marks = _read_marks(_words(part))
        if not rest and _fold(part) not in _SUBTITLE_DIRS:
            found = _Marks((), marks.languages or found.languages, tuple(dict.fromkeys(found.flags + marks.flags)))
    return found


def _is_subtitles_folder(parts: tuple[str, ...]) -> bool:
    """Whether a folder is one a release puts its subtitles in, or below one, or bears a language's name.

    Args:
        parts: Its path below the medium's folder.

    Returns:
        Whether it is.
    """
    return any(_fold(part) in _SUBTITLE_DIRS for part in parts) or bool(
        parts and _marks_of_folders(parts[-1:]).languages
    )


def _plain_marks(stem: str) -> _Marks:
    """What a name says of a subtitle its place already gives a video.

    A language and a mark are read wherever they stand (« 4_English_SDH_Track »), and what else it says is kept
    (« Latin American »), unless it is a release's name.

    Args:
        stem: The name, without its extension; what follows the episode, for one that says it.

    Returns:
        The marks.
    """
    words = _words(stem)
    rest, marks = _read_marks(words)
    folded = [_FLAGS_NAMED.get(_fold(word), _fold(word)) for word in rest]
    if any(_TECHNICAL.fullmatch(word) or _YEAR.fullmatch(word) for word in folded):
        french = ("fr",) if any(word in _FRENCH_TAGS for word in folded) else ()
        kinds = tuple(word for word, plain in zip(rest, folded, strict=True) if plain in _KINDS)
        return _Marks(kinds, marks.languages or french, marks.flags)
    inside = dict.fromkeys(_NAMED[word] for word in folded if word in _NAMED)
    flags = tuple(word for word in folded if word in {"forced", "sdh", "cc"})
    languages = marks.languages or (tuple(inside) if len(inside) == 1 else ())
    kept = tuple(
        word
        for word, plain in zip(rest, folded, strict=True)
        if plain not in flags and not (plain in _NAMED and _NAMED[plain] in languages) and not _is_rank(word)
    )
    return _Marks(kept, languages, tuple(dict.fromkeys(flags + marks.flags)))


def _is_rank(word: str) -> bool:
    """Whether a word is the number a release gives its subtitles.

    Args:
        word: The word.

    Returns:
        Whether it is.
    """
    return word.isdigit() and len(word) <= 2


def _with_folders(marks: _Marks, parts: tuple[str, ...]) -> _Marks:
    """What a subtitle's name says, completed by what its folders do.

    Args:
        marks: What its name says.
        parts: Its folders.

    Returns:
        Both.
    """
    around = _marks_of_folders(parts)
    flags = tuple(dict.fromkeys(marks.flags + around.flags))
    return replace(marks, languages=marks.languages or around.languages, flags=flags)


def _film_marks(group: _Group, film: _Film) -> _Marks | None:
    """What a subtitle in a film's folder of subtitles says, when nothing says that it is another's.

    Args:
        group: The subtitle.
        film: The film.

    Returns:
        Its marks; ``None`` for another cut's, another year's, a sample's.
    """
    named = _words(group.stem)
    around = [word for part in group.parts for word in _words(part)]
    here = _cuts(_words(film.former))
    if _cuts([*named, *around]) - here or any(_fold(word) in _NOT_THE_FEATURE for word in named):
        return None
    marks = _marks_of(group.stem, film)
    if marks is None:
        years = {word for word in named if _YEAR.fullmatch(word)}
        a_release = any(_TECHNICAL.fullmatch(_fold(word)) for word in named)
        if (years and not years & film.years) or (a_release and here - _cuts(named)):
            return None
        marks = _plain_marks(group.stem)
    return _with_folders(marks, group.parts)


@dataclass(frozen=True)
class PlannedSubtitle:
    """The name a filed subtitle would take, for Plex to attach it with its language.

    Attributes:
        files: Its files, where they are: one, or an index and its images.
        folder: The folder it would be in: its video's.
        stem: The name it would bear, without its extension.
        silent: Its language could not be told: the name says none.
    """

    files: tuple[Path, ...]
    folder: Path
    stem: str
    silent: bool = False


@dataclass
class SubtitlePlan:
    """What is read of a filed medium's subtitles, none of them touched.

    Attributes:
        planned: Those with a name to take.
        left: Those whose video is not known for sure, by path below the medium's folder.
        silent: Those beside their video whose language could not be told, likewise: their name stays.
        unread: The folders that could not be listed, likewise.
    """

    planned: list[PlannedSubtitle] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    silent: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)


class _Attaching:
    """Brings subtitles beside their videos, and gathers what is to be said of them."""

    def __init__(self, root: Path, result: ScrapeResult, *, plan: SubtitlePlan | None = None) -> None:
        """Start with nothing moved.

        Args:
            root: The medium's folder.
            result: The scrape's result, given the reasons.
            plan: Receives all that is found, in place of *result*: nothing is moved, then.
        """
        self._root = root
        self._result = result
        self._plan = plan
        self._left: list[str] = []
        self._unknown: list[str] = []
        self._taken: dict[Path, set[str]] = {}
        self.moved = False

    def leave_unread(self, folder: str) -> None:
        """Say a folder that could not be listed: what it holds stays.

        Args:
            folder: Its path below the medium's folder.
        """
        (self._left if self._plan is None else self._plan.unread).append(folder)

    def leave(self, said: str) -> None:
        """Keep a subtitle where it is, and say so.

        Args:
            said: Its path below the medium's folder.
        """
        self._left.append(said)

    def attach(self, group: _Group, video: Path, marks: _Marks) -> None:
        """Bring a subtitle beside its video, under the name its marks make, unless it bears one already.

        Args:
            group: The subtitle.
            video: The video.
            marks: What the subtitle's name and folders say.
        """
        if group.linked:
            self.leave(group.said)
            return
        silent = not marks.languages
        marks, known = with_language(marks, group.files)
        beside = group.folder == video.parent
        if beside and _is_given(group.stem, video.stem, marks) and not (silent and marks.languages):
            self._unknown.extend([] if known else [group.said])
            return
        name = ""
        try:
            taken = self._names_of(video.parent)
            number = 1
            while _key(marks.stem(video.stem, number)) in taken:
                number += 1
            name = marks.stem(video.stem, number)
            if self._plan is not None:
                taken.add(_key(name))
                self._plan.planned.append(PlannedSubtitle(tuple(group.files), video.parent, name, silent=not known))
                return
            moved = _move_together(group.files, video.parent, name)
        except OSError as exc:
            log.warning("subtitle_not_attached", source=group.said, dest=name, error=str(exc))
            if self._plan is not None:
                self.leave_unread(os.path.relpath(exc.filename or video.parent, self._root))
                return
            say_not_renamed(self._result, group.files[0].name, exc)
            return
        taken.add(_key(name))
        self.moved = True
        log.info("subtitle_attached", source=group.said, dest=moved[0][1].name)
        self._unknown.extend([] if known else [moved[0][1].name])
        remove_emptied(self._root, group.folder)

    def say(self) -> None:
        """Give the result, or the plan, what was left, and what has no language."""
        if self._plan is not None:
            self._plan.left, self._plan.silent = sorted(self._left), sorted(self._unknown)
            return
        say_subtitles(self._result, left=self._left, unknown=self._unknown)

    def _names_of(self, folder: Path) -> set[str]:
        """The names the subtitles of a folder hold.

        Args:
            folder: The folder.

        Returns:
            Them, by their key; kept up to date by the caller.
        """
        if folder not in self._taken:
            self._taken[folder] = {_key(stem) for stem in _groups(folder)}
        return self._taken[folder]


def remove_emptied(root: Path, folder: Path) -> None:
    """Remove a folder a subtitle left empty, and each above it that is then empty too: ``rmdir`` refuses any other.

    Args:
        root: The medium's folder, never removed.
        folder: The folder a subtitle left.
    """
    while folder != root and folder.is_relative_to(root):
        try:
            folder.rmdir()
        except OSError:
            return
        log.info("subtitles_folder_emptied", directory=str(folder.relative_to(root)))
        folder = folder.parent


def attach_film_subtitles(
    movie_dir: Path,
    video: Path,
    result: ScrapeResult,
    *,
    former: Path,
    titles: Iterable[str | None],
    years: Iterable[int | None],
    dry_run: bool,
) -> bool:
    """Bring beside a staged film's video the subtitles its release put in folders of their own.

    Run once the video bears its name, after :func:`._film_subtitles.name_film_subtitles`, which names those found
    beside it. With two videos in the folder, whose they are would be a guess: they stay, and are said.

    Args:
        movie_dir: The film's folder.
        video: The video, under its name now.
        result: The scrape's result, given what is to be said.
        former: The video where and as it was found.
        titles: The titles the film is known by.
        years: Its years, those known.
        dry_run: Move nothing; log what is loose.

    Returns:
        Whether a subtitle was moved.
    """
    tree = _read_tree(movie_dir)
    loose = [
        group
        for group in tree.groups
        if group.folder != former.parent and not (group.folder == movie_dir and _is_named(group.stem, video.stem))
    ]
    if dry_run:
        for group in loose:
            log.info("subtitle_would_be_attached", source=group.said)
        return False
    attaching = _Attaching(movie_dir, result)
    for folder in tree.unread:
        attaching.leave(folder)
    film = _film_of(former, titles, years)
    # The video itself, or the one a refused rename left under its former name.
    alone = len(tree.videos) <= 1
    for group in loose:
        marks = _film_marks(group, film) if alone and (not group.parts or _is_subtitles_folder(group.parts)) else None
        if marks is None:
            attaching.leave(group.said)
        else:
            attaching.attach(group, video, marks)
    attaching.say()
    return attaching.moved


class _Episodes:
    """The episodes of a staged show: those the scrape placed, and the videos it did not."""

    def __init__(self, root: Path, videos: list[Path]) -> None:
        """Read which video holds which episode.

        Args:
            root: The show's folder.
            videos: Its videos, by path below it.
        """
        from personalscraper.scraper.episode_manager import episode_name_span  # noqa: PLC0415 — it imports the names

        self.placed: dict[tuple[int, int], list[Path]] = {}
        self.videos: list[Path] = []
        self.unplaced: list[Path] = []
        for below in videos:
            span = episode_name_span(below.name) if _is_placed(below) else None
            if span is None:
                self.unplaced.append(below)
                continue
            season, first, last = span
            self.videos.append(root / below)
            for number in range(first, last + 1):
                self.placed.setdefault((season, number), []).append(root / below)

    def video_of(self, episodes: Iterable[tuple[int, int]]) -> Path | None:
        """The one video that holds these episodes.

        Args:
            episodes: The episodes.

        Returns:
            It; ``None`` when none does, or several.
        """
        found = {video for one in episodes for video in self.placed.get(one, [])}
        return found.pop() if len(found) == 1 and all(one in self.placed for one in episodes) else None

    def beside(self, group: _Group) -> Path | None:
        """The placed video whose name a subtitle beside it begins by, the longest one.

        Args:
            group: The subtitle.

        Returns:
            It, or ``None``.
        """
        near = [video for video in self.videos if video.parent == group.folder and _begins_by(group.stem, video.stem)]
        return max(near, key=lambda video: len(video.stem), default=None)

    def beside_unplaced(self, group: _Group) -> bool:
        """Whether a subtitle stands beside a video that was not placed, under its name: it waits with it.

        Args:
            group: The subtitle.

        Returns:
            Whether it does. That video is said by the scrape, and Plex would attach its subtitle.
        """
        return any(group.parts == one.parent.parts and _begins_by(group.stem, one.stem) for one in self.unplaced)

    def may_be_unplaced(self, group: _Group, episodes: frozenset[tuple[int, int]]) -> bool:
        """Whether a subtitle may be the one of a video that was not placed.

        Args:
            group: The subtitle.
            episodes: The episodes it says, none when it says none.

        Returns:
            Whether it may: one that says an episode, when such a video bears it too.
        """
        if not episodes:
            return bool(self.unplaced)
        from personalscraper.dispatch import covered_episodes  # noqa: PLC0415 — dispatch imports this package

        # What a name certainly says first counts too: « S01E01 & E02 » holds the first at the least.
        return any(
            episodes & {*(covered_episodes(one.name) or ()), *covered_episodes(one.name, marked_only=True)}
            for one in self.unplaced
        )

    def seasons(self) -> set[int]:
        """The seasons the show has here, the ones of the videos that wait among them.

        Returns:
            Them.
        """
        waiting = {
            season
            for one in self.unplaced
            for season, _number in episodes_of_name(one.stem) or ()
            if season is not None
        }
        return waiting | {season for season, _number in self.placed}


def _begins_by(subtitle: str, video: str) -> bool:
    """Whether a subtitle is named after a video beside it, and says no other episode.

    Args:
        subtitle: The subtitle's name, without its extension.
        video: The video's.

    Returns:
        Whether it is.
    """
    return re.match(re.escape(_key(video)) + r"(?![^\W_])", _key(subtitle)) is not None and same_episodes(
        subtitle, video
    )


def _is_placed(below: Path) -> bool:
    """Whether a video is an episode the scrape filed in its season.

    Args:
        below: Its path below the show's folder.

    Returns:
        Whether it is.
    """
    return (
        len(below.parts) == 2
        and SEASON_DIR_RE.match(below.parts[0]) is not None
        and re.match(r"S\d{2,4}E\d{2,}", below.name, re.IGNORECASE) is not None
    )


def _episode_marks(group: _Group, found: str) -> _Marks:
    """What the name of a subtitle that says its episode says beside it.

    The words it shares with its video's own name are that release's (« S01E05.The.Italian ») and name no language.

    Args:
        group: The subtitle.
        found: The name its video was found under, or nothing.

    Returns:
        Its marks.
    """
    after, video = _words(after_episode(group.stem)), _folded(after_episode(found))
    shared = 0
    while shared < min(len(after), len(video)) and _fold(after[shared]) == video[shared]:
        shared += 1
    marks = _plain_marks(" ".join(after[shared:]))
    if not marks.languages and any(_fold(word) in _FRENCH_TAGS for word in after):
        marks = replace(marks, languages=("fr",))
    # An episode's title is no word of its subtitle's.
    return replace(marks, words=tuple(word for word in marks.words if _fold(word) in _KINDS))


def _episode_of(group: _Group, episodes: _Episodes, formers: dict[tuple[int, int], str]) -> tuple[Path, _Marks] | None:
    """The placed video a subtitle is certainly the one of, and what the subtitle says of itself.

    Args:
        group: The subtitle.
        episodes: The show's.
        formers: The name each episode's video was found under.

    Returns:
        Both; ``None`` when a doubt is left: another season, an episode absent or placed twice, one that waits.
    """
    told = said_episodes(group.stem, group.parts, episodes.seasons())
    if told is None or any(_fold(word) in _NOT_THE_FEATURE for word in _words(group.stem)):
        return None
    said, own = told
    if episodes.may_be_unplaced(group, said):
        return None
    if said:
        video = episodes.video_of(said)
    else:
        allowed = seasons_allowed((group.stem, *group.parts))
        here = {season for season, _number in episodes.placed}
        alone = len(episodes.videos) == 1 and (allowed is None or here <= allowed)
        video = episodes.videos[0] if alone else None
    if video is None:
        return None
    former = next((formers[one] for one in sorted(said) if one in formers), "")
    marks = _episode_marks(group, former) if own else _plain_marks(group.stem)
    return video, _with_folders(marks, group.parts)


def attach_episode_subtitles(
    show_dir: Path, result: ScrapeResult, *, found: Iterable[Path], plan: SubtitlePlan | None = None
) -> bool:
    """Bring each subtitle of a staged show beside its episode, under the name Plex reads.

    Run once the episodes are placed. A subtitle goes with the episode its name says, else the one a folder of its
    path says, else the only one there is; its folders' season is the one that counts. One already beside its video is
    given the code of the language it says in full. Any doubt keeps it where it is, and it is said.

    Args:
        show_dir: The show's folder.
        result: The scrape's result, given what is to be said.
        found: The videos as this scrape found them.
        plan: Receives all that is found, in place of *result*: nothing is moved, then.

    Returns:
        Whether a subtitle was moved.
    """
    from personalscraper.dispatch import covered_episodes  # noqa: PLC0415 — dispatch imports this package

    tree = _read_tree(show_dir)
    episodes = _Episodes(show_dir, tree.videos)
    formers = {one: video.stem for video in found for one in covered_episodes(video.name) or ()}
    attaching = _Attaching(show_dir, result, plan=plan)
    for folder in tree.unread:
        attaching.leave_unread(folder)
    # Those beside their video first: they keep the first names.
    for group in sorted(tree.groups, key=lambda one: episodes.beside(one) is None):
        if (video := episodes.beside(group)) is not None:
            suffix = group.stem[len(video.stem) :]
            if not (_is_named(group.stem, video.stem) and _read_marks(_words(suffix))[1].languages):
                attaching.attach(group, video, _plain_marks(suffix))
            continue
        if episodes.beside_unplaced(group):
            # In the staging it waits with its video; in the library, nothing will come to place either.
            if plan is not None and not _says_its_language(group, tree.videos):
                attaching.leave(group.said)
            continue
        if (told := _episode_of(group, episodes, formers)) is None:
            attaching.leave(group.said)
        else:
            attaching.attach(group, *told)
    attaching.say()
    return attaching.moved


def _says_its_language(group: _Group, videos: Iterable[Path]) -> bool:
    """Whether a subtitle is named after a video beside it, with its language: Plex reads it as it is.

    Args:
        group: The subtitle.
        videos: The medium's videos, by path below its folder.

    Returns:
        Whether it is.
    """
    return any(
        _is_named(group.stem, video.stem) and _read_marks(_words(group.stem[len(video.stem) :]))[1].languages
        for video in videos
        if video.parent.parts == group.parts
    )


def plan_filed_subtitles(media_dir: Path, *, is_show: bool) -> SubtitlePlan:
    """The names a filed medium's subtitles would take for Plex to attach each, with its language. NOTHING IS TOUCHED.

    One filed before its release's folders were read is still in its ``Subs/``, or beside its video under a name that
    says no language: Plex shows it as « Unknown », and never chooses it. One that says its language already has nothing
    to gain, whatever the form of its name.

    Args:
        media_dir: The medium's folder in the library.
        is_show: Whether it is a show.

    Returns:
        The names proposed, and what is left as it is or could not be read; empty when the medium has nothing to gain.
    """
    plan = SubtitlePlan()
    nothing = ScrapeResult(media_path=media_dir, media_type="tvshow" if is_show else "movie")
    if is_show:
        attach_episode_subtitles(media_dir, nothing, found=(), plan=plan)
        return plan
    tree = _read_tree(media_dir)
    attaching = _Attaching(media_dir, nothing, plan=plan)
    for folder in tree.unread:
        attaching.leave_unread(folder)
    # Two videos: whose each subtitle is would be a guess.
    video = media_dir / tree.videos[0] if len(tree.videos) == 1 and not tree.unread else None
    title, year = parse_title_year(media_dir.name)
    film = None if video is None else _film_of(video, (video.stem, title), (year,))
    for group in tree.groups:
        if _says_its_language(group, tree.videos):
            continue
        if video is None or film is None:
            attaching.leave(group.said)
        elif group.folder == video.parent and _begins_by(group.stem, video.stem):
            suffix = _words(group.stem[len(video.stem) :])
            if any(_YEAR.fullmatch(word) or _TECHNICAL.fullmatch(_fold(word)) for word in suffix):
                # A release's name beside it: « Alien.Resurrection.1997.1080p » begins by « Alien » and is another film.
                attaching.leave(group.said)
            else:
                attaching.attach(group, video, _plain_marks(group.stem[len(video.stem) :]))
        elif group.parts and _is_subtitles_folder(group.parts) and (marks := _film_marks(group, film)) is not None:
            attaching.attach(group, video, marks)
        else:
            attaching.leave(group.said)
    attaching.say()
    return plan
