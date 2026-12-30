"""The library's subtitles take the names Plex reads, on a person's word: proposed first, never a video touched.

The names are those of production (read on 2026-12-30), over a temporary library: 62 subtitles of one show, 13 of
another and one of a third say no language, and Plex shows each as « Unknown ».
"""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from personalscraper.conf.ids import NON_VIDEO_CATEGORY_IDS, TV_CATEGORY_IDS
from personalscraper.conf.models.config import Config
from personalscraper.core.delete_permit import ALLOW, FilingBreak, ObligationsUnreadable, PermitDecision, veto
from personalscraper.core.unread import UnreadReason
from personalscraper.lock import library_folder_lock
from personalscraper.maintenance.subtitle_names import NotNamed, SubtitleNames, name_filed_subtitles
from tests._destruction_journal import RecordingJournal
from tests.scraper.test_loose_subtitles import _ENGLISH, _FRENCH, _srt, _subtitles, _write


class _Seeding:
    """What the deletion authority answers."""

    def __init__(self, broken: FilingBreak | None = None, *, unreadable: bool = False) -> None:
        """Answer always the same.

        Args:
            broken: What taking the files away would break; ``None`` for a folder that owes nothing.
            unreadable: The obligations cannot be read.
        """
        self._broken = broken
        self._unreadable = unreadable
        self.asked: list[Path] = []

    def may_delete(self, path: Path) -> PermitDecision:
        """Whether nothing is owed.

        Args:
            path: The folder.

        Returns:
            The decision.

        Raises:
            ObligationsUnreadable: As asked.
        """
        if self._unreadable:
            raise ObligationsUnreadable("no store")
        return ALLOW if self._broken is None else veto("owed")

    def filing_break(self, path: Path, destroyed: Sequence[Path] | None = None) -> FilingBreak:
        """What it would break.

        Args:
            path: The folder.
            destroyed: The files.

        Returns:
            It.
        """
        self.asked += list(destroyed or ())
        return self._broken or FilingBreak.NONE


def _folder(config: Config, kind: str, name: str) -> Path:
    """A medium's folder on the first disk that takes its kind.

    Args:
        config: The configuration.
        kind: The category.
        name: The folder's name.

    Returns:
        It, not made yet.
    """
    disk = next(one for one in config.disks if kind in one.categories)
    return Path(disk.path) / config.category(kind).folder_name / name


def _refuse_to_list(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """Have the disk refuse to list one folder.

    Args:
        monkeypatch: The test's patcher.
        folder: It.
    """
    real_iterdir, real_scandir = Path.iterdir, os.scandir

    def iterdir(self: Path) -> Iterator[Path]:
        """List a folder.

        Args:
            self: The folder.

        Returns:
            What it holds.

        Raises:
            PermissionError: For that one.
        """
        if self == folder:
            raise PermissionError(errno.EACCES, "refused", str(folder))
        return real_iterdir(self)

    def scandir(path: str) -> object:
        """Scan a folder.

        Args:
            path: The folder.

        Returns:
            What it holds.

        Raises:
            PermissionError: For that one.
        """
        if Path(path) == folder:
            raise PermissionError(errno.EACCES, "refused", str(folder))
        return real_scandir(path)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    monkeypatch.setattr(os, "scandir", scandir)


def _run(config: Config, *, apply: bool, seeding: _Seeding | None = None) -> tuple[SubtitleNames, list[Path]]:
    """Run the pass.

    Args:
        config: The configuration.
        apply: Give the names.
        seeding: What the seeding says; nothing owed by default.

    Returns:
        What it found, and the folders the index and Plex are told of.
    """
    told: list[Path] = []
    found = name_filed_subtitles(
        config, apply=apply, seeding=seeding or _Seeding(), journal=RecordingJournal(), on_named=told.append
    )
    return found, told


@pytest.fixture
def show(test_config: Config) -> Path:
    """A show as production holds it: subtitles with no language, beside one that says it.

    Args:
        test_config: The configuration.

    Returns:
        Its folder.
    """
    folder = _folder(test_config, "tv_shows", "Six Feet Under (2001)")
    _write(
        folder,
        {
            "Saison 01/S01E07 - Fraternité.avi": b"video",
            "Saison 01/S01E07 - Fraternité.srt": _srt(_FRENCH),
            "Saison 02/S02E04 - Le rapatriement de M. Mossback.avi": b"video",
            "Saison 02/S02E04 - Le rapatriement de M. Mossback.srt": _srt(_FRENCH),
            "Saison 03/S03E01 - Chacun cherche sa voie.avi": b"video",
            "Saison 03/S03E01 - Chacun cherche sa voie.fr.srt": _srt(_FRENCH),
        },
    )
    return folder


def test_nothing_is_touched_until_a_person_says_so(test_config: Config, show: Path) -> None:
    """The pass proposes each name, and leaves the disk as it is."""
    before = _subtitles(show)

    found, told = _run(test_config, apply=False)

    assert _subtitles(show) == before
    assert told == []
    [medium] = found.media
    assert [(one.former, one.name) for one in medium.names] == [
        ("Saison 01/S01E07 - Fraternité.srt", "Saison 01/S01E07 - Fraternité.fr.srt"),
        (
            "Saison 02/S02E04 - Le rapatriement de M. Mossback.srt",
            "Saison 02/S02E04 - Le rapatriement de M. Mossback.fr.srt",
        ),
    ]


def test_a_subtitle_takes_its_language_and_its_video_keeps_everything(test_config: Config, show: Path) -> None:
    """Plex reads « .fr.srt » as French; the index and Plex are told once, and a second pass has nothing to do."""
    videos = {one: one.stat().st_ino for one in show.rglob("*.avi")}

    found, told = _run(test_config, apply=True)

    assert found.count(kept=False) == 2
    assert sorted(_subtitles(show)) == [
        "Saison 01/S01E07 - Fraternité.fr.srt",
        "Saison 02/S02E04 - Le rapatriement de M. Mossback.fr.srt",
        "Saison 03/S03E01 - Chacun cherche sa voie.fr.srt",
    ]
    assert {one: one.stat().st_ino for one in show.rglob("*.avi")} == videos
    assert told == [show]
    assert _run(test_config, apply=True)[0].media == []


def test_a_film_s_subs_folder_is_brought_beside_its_video(test_config: Config) -> None:
    """Filed before ``Subs/`` was read, they are attached to nothing; an accented title is no hindrance."""
    film = _folder(test_config, "movies", "Le Côté obscur (2019)")
    _write(
        film,
        {
            "Le Côté obscur.mkv": b"video",
            "Le Côté obscur-trailer.mp4": b"trailer",
            "Subs/2_French.srt": _srt(_FRENCH),
            "Subs/3_French.forced.srt": _srt(_FRENCH),
            "Subs/4_English_SDH.srt": _srt(_ENGLISH),
        },
    )

    _run(test_config, apply=True)

    assert sorted(_subtitles(film)) == [
        "Le Côté obscur.fr.forced.srt",
        "Le Côté obscur.fr.srt",
        "Le Côté obscur.sdh.en.srt",
    ]
    assert not (film / "Subs").exists()


def test_a_subtitle_in_place_is_never_replaced(test_config: Config) -> None:
    """Two that say the same are numbered; the words of one that says more stay."""
    film = _folder(test_config, "movies", "Mommy Dead and Dearest (2017)")
    files = {
        "Mommy Dead and Dearest.mp4": b"video",
        "Mommy Dead and Dearest.EN_monkee.srt": _srt(_ENGLISH + " One."),
        "Mommy Dead and Dearest.Eng.srt": _srt(_ENGLISH + " Two."),
        "Mommy Dead and Dearest.fr.srt": _srt(_FRENCH + " Un."),
        "Mommy Dead and Dearest.srt": _srt(_FRENCH + " Deux."),
    }
    _write(film, files)

    _run(test_config, apply=True)

    assert _subtitles(film) == {
        "Mommy Dead and Dearest.EN.monkee.en.srt": files["Mommy Dead and Dearest.EN_monkee.srt"],
        "Mommy Dead and Dearest.Eng.srt": files["Mommy Dead and Dearest.Eng.srt"],
        "Mommy Dead and Dearest.fr.srt": files["Mommy Dead and Dearest.fr.srt"],
        "Mommy Dead and Dearest.2.fr.srt": files["Mommy Dead and Dearest.srt"],
    }
    assert _run(test_config, apply=True)[0].media == [], "nothing is renamed twice"


def test_a_doubt_keeps_every_subtitle_where_it_is(test_config: Config) -> None:
    """Two videos in a film's folder, another film's subtitle, a text too short to tell its language."""
    two = _folder(test_config, "movies", "Deux films (2001)")
    _write(two, {"Un.mkv": b"1", "Deux.mkv": b"2", "Subs/French.srt": _srt(_FRENCH)})
    other = _folder(test_config, "movies", "Alien (1979)")
    _write(
        other,
        {"Alien.mkv": b"1", "Alien.Resurrection.1997.1080p.srt": _srt(_ENGLISH), "Alien.srt": b"1\n\nHm.\n"},
    )
    before = _subtitles(two), _subtitles(other)

    found, _told = _run(test_config, apply=True)

    assert (_subtitles(two), _subtitles(other)) == before
    assert {one.folder.name: [(name.former, name.kept) for name in one.names] for one in found.media} == {
        "Deux films (2001)": [("Subs/French.srt", NotNamed.OWNER_UNKNOWN)],
        "Alien (1979)": [
            ("Alien.Resurrection.1997.1080p.srt", NotNamed.OWNER_UNKNOWN),
            ("Alien.srt", NotNamed.LANGUAGE_UNKNOWN),
        ],
    }


@pytest.mark.parametrize(
    ("seeding", "kept"),
    [
        (_Seeding(FilingBreak.OWED), NotNamed.SEEDED),
        (_Seeding(FilingBreak.RULES_UNWRITTEN), NotNamed.SEEDED),
        (_Seeding(FilingBreak.UNREADABLE), NotNamed.SEEDING_UNKNOWN),
        (_Seeding(unreadable=True), NotNamed.SEEDING_UNKNOWN),
        (_Seeding(FilingBreak.NONE), None),
    ],
)
def test_a_subtitle_a_torrent_seeds_from_keeps_its_name(
    test_config: Config, show: Path, seeding: _Seeding, kept: NotNamed | None
) -> None:
    """Renamed, it would no longer be seeded; what cannot be read is no permission. The trial says the same."""
    before = _subtitles(show)

    trial, _ = _run(test_config, apply=False, seeding=seeding)
    found, told = _run(test_config, apply=True, seeding=seeding)

    assert {one.kept for one in found.media[0].names} == {one.kept for one in trial.media[0].names} == {kept}
    assert (_subtitles(show) == before) is (kept is not None)
    assert bool(told) is (kept is None)


def test_without_the_authority_nothing_is_named(test_config: Config, show: Path) -> None:
    """The acquisition store away, no one says what is seeded."""
    before = _subtitles(show)

    found = name_filed_subtitles(
        test_config, apply=True, seeding=None, journal=RecordingJournal(), on_named=lambda _folder: None
    )

    assert _subtitles(show) == before
    assert {one.kept for one in found.media[0].names} == {NotNamed.SEEDING_UNKNOWN}


def test_a_folder_another_act_holds_is_left(test_config: Config, show: Path) -> None:
    """A deletion or a filing under way keeps the folder: nothing is renamed under it, and it is said."""
    before = _subtitles(show)

    with library_folder_lock(show, test_config.paths.data_dir, timeout=0):
        found, told = _run(test_config, apply=True)

    assert _subtitles(show) == before
    assert {one.kept for one in found.media[0].names} == {NotNamed.BUSY}
    assert told == []


def test_a_rename_the_disk_refuses_is_said_and_the_next_ones_go_on(
    test_config: Config, show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One file refused loses nothing, and stops nothing."""
    real = Path.rename

    def refuse(self: Path, target: Path) -> Path:
        """Refuse the first episode's.

        Args:
            self: The file.
            target: Its new name.

        Returns:
            The new path.

        Raises:
            OSError: For that one.
        """
        if self.name.startswith("S01E07"):
            raise OSError("refused")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", refuse)

    found, told = _run(test_config, apply=True)

    assert [one.kept for one in found.media[0].names] == [NotNamed.REFUSED, None]
    assert "Saison 01/S01E07 - Fraternité.srt" in _subtitles(show)
    assert told == [show]


@pytest.mark.parametrize("apply", [False, True])
def test_a_folder_nobody_can_list_is_said_and_its_medium_is_not_counted_as_read(
    test_config: Config, show: Path, monkeypatch: pytest.MonkeyPatch, apply: bool
) -> None:
    """An unreadable ``Subs/`` counted as read, with nothing in it."""
    film = _folder(test_config, "movies", "Alien (1979)")
    _write(film, {"Alien.mkv": b"1", "Subs/French.srt": _srt(_FRENCH)})
    _refuse_to_list(monkeypatch, film / "Subs")

    found, _told = _run(test_config, apply=apply)

    assert {(one.entry, one.reason) for one in found.unread} >= {("Alien (1979)/Subs", UnreadReason.FOLDER)}
    assert (found.looked_at, [one.folder for one in found.media]) == (1, [show])


def test_a_category_nobody_can_list_hides_none_of_the_others(
    test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It ended the disk's walk: the categories after it were neither read nor named."""
    disk = test_config.disks[0]
    first, *others = [one for one in disk.categories if one not in NON_VIDEO_CATEGORY_IDS]
    for kind in (first, *others):
        name = "S01E01 - Un" if kind in TV_CATEGORY_IDS else "Un"
        below = "Saison 01/" if kind in TV_CATEGORY_IDS else ""
        _write(
            Path(disk.path) / test_config.category(kind).folder_name / "Un (2001)",
            {f"{below}{name}.mkv": b"1", f"{below}{name}.srt": _srt(_FRENCH)},
        )
    assert others
    listing = Path(disk.path) / test_config.category(first).folder_name
    _refuse_to_list(monkeypatch, listing)

    found, _told = _run(test_config, apply=False)

    assert len(found.media) == len(others)
    assert f"{disk.id}/{listing.name}" in {one.entry for one in found.unread}


def test_a_subtitle_moved_without_its_language_says_so(test_config: Config, show: Path) -> None:
    """Beside its video, it shows; its language, too short a text to tell, is said missing, at a second pass too."""
    _write(show, {"Saison 01/S01E07 - Fraternit\u00e9.srt": b"1\n\nHm.\n"})
    film = _folder(test_config, "movies", "Alien (1979)")
    _write(film, {"Alien.mkv": b"1", "Subs/2.srt": b"1\n\nHm.\n"})

    found, _told = _run(test_config, apply=True)
    [moved] = next(one.names for one in found.media if one.folder == film)
    assert (moved.former, moved.name, moved.kept, moved.silent) == ("Subs/2.srt", "Alien.srt", None, True)

    again, _told = _run(test_config, apply=True)
    [kept] = next(one.names for one in again.media if one.folder == film)
    assert (kept.former, kept.kept) == ("Alien.srt", NotNamed.LANGUAGE_UNKNOWN)


def test_a_film_of_two_videos_says_nothing_of_a_subtitle_plex_reads(test_config: Config) -> None:
    """« CD1.fr » beside « CD1 » needs nothing: only what is left in doubt is said."""
    film = _folder(test_config, "movies", "Deux (2001)")
    _write(film, {"CD1.avi": b"1", "CD2.avi": b"2", "CD1.fr.srt": _srt(_FRENCH), "CD2.srt": _srt(_FRENCH)})

    found, _told = _run(test_config, apply=False)

    assert [[one.former for one in medium.names] for medium in found.media] == [["CD2.srt"]]


def test_a_subtitle_beside_a_video_of_no_known_episode_is_said(test_config: Config) -> None:
    """In the staging it waits for its video's place; in the library nothing gives it one."""
    folder = _folder(test_config, "tv_shows", "Un (2001)")
    _write(folder, {"Un.S01E01.mkv": b"1", "Un.S01E01.srt": _srt(_FRENCH)})

    found, _told = _run(test_config, apply=False)

    [medium] = found.media
    assert [(one.former, one.kept) for one in medium.names] == [("Un.S01E01.srt", NotNamed.OWNER_UNKNOWN)]
