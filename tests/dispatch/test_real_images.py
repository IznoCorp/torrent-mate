"""A filing never loses a real image of the library to one the application took from a video."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from personalscraper.dispatch import _movie, _transfer, _tv, crash_recovery, real_images
from personalscraper.dispatch.real_images import keep_real_images
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg, stand_in

_NAME = "Film (2020)"


@pytest.fixture(autouse=True)
def _decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have every whole image decode, no cut one, where ``ffmpeg`` is not installed too.

    ``test_image_file.py`` asks the real one.

    Args:
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *asked: asked[2:] != (True,))


@pytest.fixture(autouse=True)
def _plain_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Copy without rsync: what is judged is the swap.

    Args:
        monkeypatch: Pytest's patcher.
    """

    def copy(source: Path, dest: Path, **_: object) -> bool:
        """Copy a folder."""
        for file in (one for one in source.rglob("*") if one.is_file()):
            (dest / file.relative_to(source)).parent.mkdir(parents=True, exist_ok=True)
            (dest / file.relative_to(source)).write_bytes(file.read_bytes())
        return True

    monkeypatch.setattr(_transfer, "rsync", copy)


def _folder(folder: Path, files: dict[str, bytes]) -> Path:
    """Lay a folder.

    Args:
        folder: It.
        files: Its files, by path below it.

    Returns:
        It.
    """
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)
    return folder


@pytest.mark.parametrize(
    ("old", "new", "kept"),
    [
        (jpeg(10), stand_in(), jpeg(10)),
        (jpeg(10), None, jpeg(10)),
        (jpeg(10), jpeg(200), jpeg(10)),
        (jpeg()[:-30], stand_in(), stand_in()),
    ],
    ids=["over-the-video-s", "over-none", "over-a-real-one", "a-broken-one-goes"],
)
def test_a_replaced_film_keeps_its_real_poster(tmp_path: Path, old: bytes, new: bytes | None, kept: bytes) -> None:
    """The library's poster follows the new copy, over the one that copy brought.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a real image of the library stays when its medium is filed again.
    """
    dest = _folder(tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", "folder.jpg": old})
    files = {"Film.mkv": b"new", **({} if new is None else {"Film-poster.jpg": new})}
    source = _folder(tmp_path / "staging" / _NAME, files)

    assert _movie.replace(source, dest)

    held = {one.name: one.read_bytes() for one in dest.iterdir()}
    assert held == {"Film.mkv": b"new", "folder.jpg" if new is None else "Film-poster.jpg": kept}


def test_a_show_s_real_images_are_not_merged_over(tmp_path: Path) -> None:
    """The staged images of the video whose place the library fills for real go; the others are merged."""
    library = _folder(
        tmp_path / "library",
        {"folder.jpg": jpeg(), "season01-poster.jpg": jpeg()[:-30], "Saison 01/S01E01 - T-thumb.jpg": jpeg()},
    )
    staged = _folder(
        tmp_path / "staged",
        {
            "poster.jpg": stand_in(),
            "landscape.jpg": stand_in(),
            "season01-poster.jpg": stand_in(),
            "Saison 01/S01E01 - T.mkv": b"new",
            "Saison 01/S01E01 - T-thumb.jpg": stand_in(),
            "Saison 01/S01E02 - T-thumb.jpg": stand_in(),
        },
    )

    keep_real_images(staged, library)

    left = {str(one.relative_to(staged)): one.read_bytes() for one in staged.rglob("*.jpg")}
    assert left == {
        "landscape.jpg": stand_in(),
        "season01-poster.jpg": stand_in(),
        "Saison 01/S01E01 - T-thumb.jpg": jpeg(),
        "Saison 01/S01E02 - T-thumb.jpg": stand_in(),
    }


def _md5(folder: Path) -> dict[str, str]:
    """Sum a folder's images.

    Args:
        folder: It.

    Returns:
        Their sums, by path below it.
    """
    return {
        str(one.relative_to(folder)): hashlib.md5(one.read_bytes(), usedforsecurity=False).hexdigest()
        for one in folder.rglob("*")
        if one.suffix.lower() in {".jpg", ".png"}
    }


def test_a_person_s_posters_stay_when_an_episode_is_filed(tmp_path: Path) -> None:
    """S01E01 filed, a person puts their posters, S01E02 comes with the provider's: theirs stay, byte for byte.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a real image of the library stays when its medium is filed again.
    """
    show = _folder(
        tmp_path / "library",
        {
            "poster.jpg": jpeg(10),
            "season01-poster.jpg": jpeg(20),
            "landscape.jpg": jpeg(30, (160, 90)),
            "Saison 01/S01E01 - One.mkv": b"one",
            "Saison 01/S01E01 - One-thumb.jpg": jpeg(40, (160, 90)),
        },
    )
    for one in show.rglob("*.jpg"):
        os.utime(one, (1_700_000_000, 1_700_000_000))
    before = _md5(show)
    source = _folder(
        tmp_path / "staged",
        {
            "poster.jpg": jpeg(200),
            "season01-poster.jpg": jpeg(210),
            "landscape.jpg": jpeg(220, (160, 90)),
            "season02-poster.jpg": jpeg(230),
            "Saison 01/S01E02 - Two.mkv": b"two",
            "Saison 01/S01E02 - Two-thumb.jpg": jpeg(240, (160, 90)),
        },
    )
    came = {name: _md5(source)[name] for name in ("season02-poster.jpg", "Saison 01/S01E02 - Two-thumb.jpg")}

    assert _tv.merge(source, show)

    assert _md5(show) == before | came, "what the library held stays, an empty place is filled"
    assert (show / "Saison 01" / "S01E02 - Two.mkv").read_bytes() == b"two"


@pytest.mark.parametrize("name", ["Casino-poster.jpg", "poster.jpg", "Cover.JPG", "Casino.png"])
def test_a_person_s_poster_stays_when_the_film_is_filed_again(tmp_path: Path, name: str) -> None:
    """The video is the last arrival's, the images the library's, under any name Plex reads.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a real image of the library stays when its medium is filed again.
    """
    held = {name: jpeg(10), "Casino-landscape.jpg": jpeg(20, (160, 90)), "Casino-fanart.jpg": jpeg(30, (160, 90))}
    film = _folder(tmp_path / "Disk1" / "films" / "Casino (1995)", {"Casino.mkv": b"old", **held})
    before = _md5(film)
    new = {
        "Casino-poster.jpg": jpeg(200),
        "Casino-landscape.jpg": jpeg(210, (160, 90)),
        "Casino-fanart.jpg": jpeg(220, (160, 90)),
    }
    source = _folder(tmp_path / "staging" / "Casino (1995)", {"Casino.mkv": b"new", **new})

    assert _movie.replace(source, film)

    assert sorted(_md5(film).values()) == sorted(before.values())
    assert (film / "Casino.mkv").read_bytes() == b"new"


@pytest.mark.parametrize("new", ["S01E01 - Old", "S01E01 - New"], ids=["same-name", "another-title"])
@pytest.mark.parametrize("suffix", [".jpg", ".JPG", ".png"])
def test_a_person_s_episode_image_stays_when_the_episode_is_filed_again(tmp_path: Path, new: str, suffix: str) -> None:
    """It follows the episode's new file, alone."""
    held = f"Saison 01/S01E01 - Old-thumb{suffix}"
    show = _folder(tmp_path / "library", {"Saison 01/S01E01 - Old.mkv": b"former", held: jpeg(10, (160, 90))})
    source = _folder(
        tmp_path / "staged",
        {f"Saison 01/{new}.mkv": b"new", f"Saison 01/{new}-thumb.jpg": jpeg(200, (160, 90))},
    )

    assert _tv.merge(source, show)

    files = {one.name.lower(): one.read_bytes() for one in (show / "Saison 01").iterdir()}
    assert files == {f"{new}.mkv".lower(): b"new", f"{new}-thumb{suffix}".lower(): jpeg(10, (160, 90))}


@pytest.mark.parametrize("held", ["poster.jpg", "folder.jpg", "Cover.jpg", "show.PNG"])
def test_a_staged_poster_gives_way_to_the_library_s_under_any_name(tmp_path: Path, held: str) -> None:
    """The library's is the one shown: no second one comes beside it."""
    library = _folder(tmp_path / "library", {held: jpeg(10)})
    staged = _folder(tmp_path / "staged", {"poster.jpg": jpeg(200), "tvshow.nfo": b"x"})

    keep_real_images(staged, library)

    assert [one.name for one in staged.iterdir()] == ["tvshow.nfo"]


@pytest.mark.parametrize("held", [None, stand_in(), jpeg()[:-30]], ids=["empty", "of-the-video", "broken"])
def test_a_staged_image_takes_a_place_no_real_one_holds(tmp_path: Path, held: bytes | None) -> None:
    """An empty place, a broken image, a frame of the video: the provider's comes, for a show and for a film."""
    old = {} if held is None else {"poster.jpg": held}
    show = _folder(tmp_path / "library", {"Saison 01/S01E01 - T.mkv": b"one", **old})
    film = _folder(tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", **old})
    came = _folder(tmp_path / "staged", {"Saison 01/S01E02 - T.mkv": b"two", "poster.jpg": jpeg(200)})
    again = _folder(tmp_path / "staging" / _NAME, {"Film.mkv": b"new", "poster.jpg": jpeg(200)})

    assert _tv.merge(came, show)
    assert _movie.replace(again, film)

    assert ((show / "poster.jpg").read_bytes(), (film / "poster.jpg").read_bytes()) == (jpeg(200), jpeg(200))


@pytest.mark.parametrize("theirs", ["2", None], ids=["another-medium", "unnamed"])
def test_a_folder_of_another_medium_never_gives_its_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, theirs: str | None
) -> None:
    """The rule is for the same medium: the guard each filing asks first refuses any other, before anything moves."""

    def sheet(root: str, number: str | None) -> bytes:
        """Write a sheet's bytes."""
        named = "" if number is None else f'<uniqueid type="tvdb">{number}</uniqueid>'
        return f"<{root}><title>T</title>{named}</{root}>".encode()

    film = _folder(tmp_path / "library" / _NAME, {f"{_NAME}.nfo": sheet("movie", theirs), "poster.jpg": jpeg(10)})
    show = _folder(tmp_path / "library" / "Show", {"tvshow.nfo": sheet("tvshow", theirs), "poster.jpg": jpeg(10)})
    new_film = _folder(tmp_path / "staging" / _NAME, {f"{_NAME}.nfo": sheet("movie", "1"), "poster.jpg": jpeg(200)})
    new_show = _folder(tmp_path / "staging" / "Show", {"tvshow.nfo": sheet("tvshow", "1"), "poster.jpg": jpeg(200)})

    film_guard, show_guard = _movie._MOVIE_SPEC.identity_guard, _tv._TV_SPEC.identity_guard
    assert film_guard is not None and show_guard is not None
    assert film_guard(new_film, film)
    assert show_guard(new_show, show)

    # The same medium passes: what is refused is the other one, not the fixture.
    (film / f"{_NAME}.nfo").write_bytes(sheet("movie", "1"))
    (show / "tvshow.nfo").write_bytes(sheet("tvshow", "1"))
    assert (film_guard(new_film, film), show_guard(new_show, show)) == (None, None)


def test_a_person_s_poster_put_during_the_merge_wins_over_the_one_brought(tmp_path: Path) -> None:
    """The copy ran for minutes: rsync moved theirs to the backup, under the provider's."""
    library = _folder(tmp_path / "library", {"poster.jpg": jpeg(200)})
    backup = _folder(library / ".merge_backup", {"poster.JPG": jpeg(10)})
    source = _folder(tmp_path / "staged", {"poster.jpg": jpeg(200)})

    _tv._clean_after_merge(source, backup, library)

    assert [one.read_bytes() for one in library.iterdir()] == [jpeg(10)]


@pytest.mark.parametrize(
    ("new", "held"),
    [
        ({}, {"folder.jpg": jpeg(10)}),
        ({"folder.jpg": stand_in()}, {"folder.jpg": jpeg(10)}),
        ({"Film-poster.jpg": stand_in()}, {"Film-poster.jpg": jpeg(10)}),
        ({"folder.jpg": jpeg(200)}, {"folder.jpg": jpeg(10)}),
        ({"folder.jpg": b"cut"}, {"folder.jpg": jpeg(10)}),
        ({"Film-poster.jpg": b"cut"}, {"Film-poster.jpg": jpeg(10)}),
    ],
    ids=["none", "of-the-video", "of-the-video-elsewhere", "another", "broken", "broken-elsewhere"],
)
def test_a_library_image_nothing_could_judge_outlives_the_video_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new: dict[str, bytes], held: dict[str, bytes]
) -> None:
    """An image that cannot be judged stays: it takes the place of whatever the new copy brought."""
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *_: None)
    dest = _folder(tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", "folder.jpg": jpeg(10)})
    source = _folder(tmp_path / "staging" / _NAME, {"Film.mkv": b"new", **new})

    assert _movie.replace(source, dest)

    assert {one.name: one.read_bytes() for one in dest.glob("*.jpg")} == held


def test_a_show_s_unjudged_image_is_not_merged_over_by_the_video_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same in a merge: the staged image of the video goes."""
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *_: None)
    library = _folder(tmp_path / "library", {"poster.jpg": jpeg(10)})
    staged = _folder(tmp_path / "staged", {"poster.jpg": stand_in()})

    keep_real_images(staged, library)

    assert list(staged.iterdir()) == []


@pytest.mark.parametrize("beside", ["poster.jpg", "folder.jpg", "cover.jpg", "Movie.PNG", "Film.jpg"])
def test_a_person_s_poster_beside_ours_survives_the_replacement(tmp_path: Path, beside: str) -> None:
    """Every name Plex reads for a poster counts: the real one wins, whatever stands beside it."""
    dest = _folder(
        tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", "Film-poster.jpg": stand_in(), beside: jpeg(10)}
    )
    source = _folder(tmp_path / "staging" / _NAME, {"Film.mkv": b"new", "Film-poster.jpg": stand_in(60)})

    assert _movie.replace(source, dest)

    held = {one.name: one.read_bytes() for one in dest.iterdir() if one.suffix != ".mkv"}
    assert list(held.values()) == [jpeg(10)], "the real one alone: no image of the video beside it"


def test_every_real_poster_of_the_replaced_film_is_kept(tmp_path: Path) -> None:
    """A person's and a provider's: neither is lost, for want of a real one in the new copy."""
    dest = _folder(
        tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", "Film-poster.jpg": jpeg(20), "poster.jpg": jpeg(10)}
    )
    source = _folder(tmp_path / "staging" / _NAME, {"Film.mkv": b"new"})

    assert _movie.replace(source, dest)

    assert {one.read_bytes() for one in dest.glob("*.jpg")} == {jpeg(10), jpeg(20)}


def test_no_poster_of_the_new_copy_stays_beside_the_library_s(tmp_path: Path) -> None:
    """The new copy holds two, one real: both give way, or Plex could show either."""
    dest = _folder(tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", "poster.jpg": jpeg(10)})
    new = {"Film.mkv": b"new", "Film-poster.jpg": stand_in(), "poster.jpg": jpeg(200)}

    assert _movie.replace(_folder(tmp_path / "staging" / _NAME, new), dest)

    assert {one.name: one.read_bytes() for one in dest.glob("*.jpg")} == {"poster.jpg": jpeg(10)}


def test_a_poster_that_cannot_be_moved_does_not_stop_the_landscape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One failed move costs one image, not the next one too."""
    parked = _folder(tmp_path / "parked", {"poster.jpg": jpeg(10), "landscape.jpg": jpeg(10, (160, 90))})
    dest = _folder(tmp_path / "dest", {"Film.mkv": b"new"})
    move = real_images.os.replace

    def refuse(old: Path, new: Path) -> None:
        """Refuse the poster."""
        if "poster" in old.name:
            raise PermissionError("denied")
        move(old, new)

    monkeypatch.setattr(real_images.os, "replace", refuse)

    real_images.carry_real_images(parked, dest)

    assert (dest / "landscape.jpg").read_bytes() == jpeg(10, (160, 90))


@pytest.mark.parametrize("staged", ["S01E01 - New.mkv", "S01E01 - Old.mp4"], ids=["another-title", "another-container"])
def test_an_episode_keeps_its_real_image_when_its_file_changes(tmp_path: Path, staged: str) -> None:
    """The merge moves the former episode away with its image: ours came in its place. Judged by the episode's number.

    The whole merge runs: it falls when nothing protects the library's images there.
    """
    library = _folder(
        tmp_path / "library",
        {"Saison 01/S01E01 - Old.mkv": b"old", "Saison 01/S01E01 - Old-thumb.jpg": jpeg(10, (160, 90))},
    )
    thumb = f"Saison 01/{Path(staged).stem}-thumb.jpg"
    source = _folder(tmp_path / "staged", {f"Saison 01/{staged}": b"new", thumb: stand_in()})

    assert _tv.merge(source, library)

    held = {one.name: one.read_bytes() for one in (library / "Saison 01").iterdir()}
    assert held == {staged: b"new", Path(thumb).name: jpeg(10, (160, 90))}


def test_the_specials_real_poster_is_kept_under_its_other_name(tmp_path: Path) -> None:
    """``season-specials-poster.jpg`` is season 0's, for Plex as for us."""
    library = _folder(tmp_path / "library", {"season-specials-poster.jpg": jpeg(10)})
    staged = _folder(tmp_path / "staged", {"season00-poster.jpg": stand_in(), "poster.jpg": stand_in()})

    keep_real_images(staged, library)

    assert [one.name for one in staged.iterdir()] == ["poster.jpg"], "it is no poster of the show"


def test_a_season_s_real_poster_is_found_by_its_number(tmp_path: Path) -> None:
    """A person named it as Plex reads it too."""
    library = _folder(tmp_path / "library", {"Saison 01/Season01.jpg": jpeg(10)})
    staged = _folder(tmp_path / "staged", {"season01-poster.jpg": stand_in(), "season02-poster.jpg": stand_in()})

    keep_real_images(staged, library)

    assert [one.name for one in staged.iterdir()] == ["season02-poster.jpg"]


def _close(image: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have a file of long ago refuse to be read, the way a failing disk does.

    Its date is another than the staged one's: rsync takes two files of one size and date for the same.

    Args:
        image: The file.
        monkeypatch: Pytest's patcher.
    """
    os.utime(image, (1_700_000_000, 1_700_000_000))
    opened = Path.open

    def refuse(self: Path, *how: object, **also: object) -> object:
        """Open any other file."""
        if self.name == image.name and self.parent == image.parent:
            raise OSError(5, "Input/output error")
        return opened(self, *how, **also)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "open", refuse)


@pytest.mark.parametrize("staged", ["S01E01 - Old", "S01E01 - New"], ids=["same-name", "another-title"])
@pytest.mark.parametrize("image", [stand_in(), jpeg(200, (160, 90)), None], ids=["of-the-video", "real", "none"])
def test_a_library_image_that_cannot_be_read_is_never_merged_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, staged: str, image: bytes | None
) -> None:
    """The disk does not give it for a moment: it stays where it is, and outlives the merge and its backup."""
    library = _folder(
        tmp_path / "library",
        {"Saison 01/S01E01 - Old.mkv": b"old", "Saison 01/S01E01 - Old-thumb.jpg": jpeg(10, (160, 90))},
    )
    files = {f"Saison 01/{staged}.mkv": b"new"}
    if image is not None:
        files[f"Saison 01/{staged}-thumb.jpg"] = image
    source = _folder(tmp_path / "staged", files)
    held = library / "Saison 01" / "S01E01 - Old-thumb.jpg"

    with monkeypatch.context() as disk:
        _close(held, disk)
        assert _tv.merge(source, library)

    assert held.read_bytes() == jpeg(10, (160, 90))


def test_a_show_s_poster_that_cannot_be_read_is_never_merged_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same at the show's root, for a real staged poster too: nobody can say what it would erase."""
    library = _folder(tmp_path / "library", {"Saison 01/S01E01 - T.mkv": b"old", "poster.jpg": jpeg(10)})
    source = _folder(tmp_path / "staged", {"Saison 01/S01E02 - T.mkv": b"new", "poster.jpg": jpeg(200)})

    with monkeypatch.context() as disk:
        _close(library / "poster.jpg", disk)
        assert _tv.merge(source, library)

    assert (library / "poster.jpg").read_bytes() == jpeg(10)


@pytest.mark.parametrize(
    ("moved", "merged", "left"),
    [
        ("poster.jpg", {"poster.jpg": stand_in()}, {"poster.jpg": jpeg(10)}),
        ("folder.jpg", {"poster.jpg": stand_in()}, {"poster.jpg": jpeg(10)}),
        ("poster.jpg", {"poster.jpg": jpeg(200)}, {"poster.jpg": jpeg(200)}),
        ("fanart.jpg", {"fanart.jpg": jpeg(200)}, {"fanart.jpg": jpeg(200)}),
        (
            "Saison 01/S01E01 - Old-thumb.jpg",
            {"Saison 01/S01E01 - New-thumb.jpg": stand_in()},
            {"Saison 01/S01E01 - New-thumb.jpg": jpeg(10)},
        ),
        ("Saison 01/S01E01 - Old-thumb.jpg", {}, {"Saison 01/S01E01 - New-thumb.jpg": jpeg(10)}),
        ("Saison 01/S01E02 - Gone-thumb.jpg", {}, {}),
    ],
    ids=["over-the-video-s", "another-name", "replaced", "another-kind", "episode", "episode-without", "no-episode"],
)
def test_the_backup_gives_back_the_real_images_nothing_real_replaces(
    tmp_path: Path, moved: str, merged: dict[str, bytes], left: dict[str, bytes]
) -> None:
    """A person put it there while the merge copied: its backup holds the only copy, and is about to be removed."""
    library = _folder(tmp_path / "library", {"Saison 01/S01E01 - New.mkv": b"new", **merged})
    backup = _folder(library / ".merge_backup", {moved: jpeg(10)})
    source = _folder(tmp_path / "staged", {"Saison 01/S01E01 - New.mkv": b"new"})

    _tv._clean_after_merge(source, backup, library)

    assert {str(one.relative_to(library)): one.read_bytes() for one in library.rglob("*.jpg")} == left
    assert not backup.exists()


def test_a_backup_whose_image_cannot_be_given_back_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The disk refuses: the only copy stays in the backup, for the next sweep to say."""
    library = _folder(tmp_path / "library", {"poster.jpg": stand_in()})
    backup = _folder(library / ".merge_backup", {"poster.jpg": jpeg(10)})

    def full(*_: object, **__: object) -> None:
        """Refuse."""
        raise OSError(28, "full")

    monkeypatch.setattr(real_images, "take_place", full)

    _tv._clean_after_merge(_folder(tmp_path / "staged", {"tvshow.nfo": b"x"}), backup, library)

    assert (backup / "poster.jpg").read_bytes() == jpeg(10)


def test_a_poster_put_in_the_new_copy_meanwhile_is_not_written_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The replaced film's poster is brought back under the same last look."""
    parked = _folder(tmp_path / "parked", {"poster.jpg": jpeg(10)})
    dest = _folder(tmp_path / "dest", {"poster.jpg": stand_in()})
    taken = real_images.take_place

    def late(new: Path, place: Path, **how: object) -> None:
        """Have a person's come right before."""
        place.write_bytes(jpeg(90))
        taken(new, place, **how)  # type: ignore[arg-type]

    monkeypatch.setattr(real_images, "take_place", late)

    real_images.carry_real_images(parked, dest)

    assert (dest / "poster.jpg").read_bytes() == jpeg(90)


def test_the_images_of_what_stays_in_the_staging_are_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A release nobody could place is not filed: its image is the staging's, whatever the library's of that name is."""
    name = "Saison 01/S01E01 - T-thumb.jpg"
    library = _folder(tmp_path / "library", {name: jpeg(10, (160, 90))})
    staged = _folder(tmp_path / "staged", {name: stand_in(), "Saison 01/S01E01 - T.mkv": b"new"})

    with monkeypatch.context() as disk:
        _close(library / name, disk)
        stay = keep_real_images(staged, library, frozenset({Path("Saison 01")}))

    assert (stay, (staged / name).read_bytes()) == (frozenset(), stand_in())


def _merge_whose_image_cannot_be_given_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """End a merge whose disk refuses to give a person's poster back.

    Args:
        tmp_path: Pytest's temporary directory.
        monkeypatch: Pytest's patcher.

    Returns:
        The library's show: the image of the video in place, the backup kept.
    """
    show = _folder(
        tmp_path / "disk" / "series" / "Show (2020)",
        {
            "poster.jpg": stand_in(),
            "Saison 01/S01E01 - New.mkv": b"new",
            ".merge_backup/poster.jpg": jpeg(10),
            ".merge_backup/Saison 01/S01E01 - Old.mkv": b"old",
        },
    )

    def refuse(*_: object, **__: object) -> None:
        """Refuse, for this time."""
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as disk:
        disk.setattr(real_images, "take_place", refuse)
        _tv._clean_after_merge(_folder(tmp_path / "staged", {"tvshow.nfo": b"x"}), show / ".merge_backup", show)
    assert (show / ".merge_backup" / "poster.jpg").read_bytes() == jpeg(10)
    return show


def _sweep(show: Path, left: list[Path]) -> int:
    """Run the sweep over the show's disk.

    Args:
        show: The show.
        left: Receives the backups left.

    Returns:
        What it settled.
    """
    root = crash_recovery.SweepRoot(show.parent.parent, crash_recovery.RootKind.MEDIA_TREE)
    return crash_recovery.sweep_orphans([root], dry_run=False, destruction=RecordingJournal(), left=left)


def test_the_sweep_gives_back_the_image_a_merge_could_not(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The former episode does not come back beside the new one, and the show is free for its next merge."""
    show = _merge_whose_image_cannot_be_given_back(tmp_path, monkeypatch)
    left: list[Path] = []

    assert _sweep(show, left) == 1

    held = {str(one.relative_to(show)): one.read_bytes() for one in show.rglob("*") if one.is_file()}
    assert held == {"poster.jpg": jpeg(10), "Saison 01/S01E01 - New.mkv": b"new"}
    assert (left, (show / ".merge_backup").exists()) == ([], False)


def test_the_show_s_next_merge_gives_it_back_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No show is blocked for good by an image: the merge settles it, then runs."""
    show = _merge_whose_image_cannot_be_given_back(tmp_path, monkeypatch)
    source = _folder(tmp_path / "next", {"Saison 01/S01E02 - T.mkv": b"two"})

    assert _tv.merge(source, show)

    assert (show / "poster.jpg").read_bytes() == jpeg(10)
    assert (show / "Saison 01" / "S01E02 - T.mkv").exists()
    assert not (show / ".merge_backup").exists()


def test_a_real_image_obtained_meanwhile_frees_the_show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The retry found the poster since: the show has a real one, and the backup goes."""
    show = _merge_whose_image_cannot_be_given_back(tmp_path, monkeypatch)
    (show / "poster.jpg").write_bytes(jpeg(200))

    assert _sweep(show, []) == 1

    assert ((show / "poster.jpg").read_bytes(), (show / ".merge_backup").exists()) == (jpeg(200), False)


def test_an_image_still_refused_stays_and_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The disk still refuses: the only copy is never dropped, and the run's report names the backup."""
    show = _merge_whose_image_cannot_be_given_back(tmp_path, monkeypatch)

    def refuse(*_: object, **__: object) -> None:
        """Refuse again."""
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(real_images, "take_place", refuse)
    left: list[Path] = []

    assert _sweep(show, left) == 0

    assert ((show / ".merge_backup" / "poster.jpg").read_bytes(), left) == (jpeg(10), [show / ".merge_backup"])


_BRIDE_THUMB, _OPENING_THUMB = (f"Saison 00/S00E02 - {words}-thumb.jpg" for words in ("The Bride", "Opening"))


@pytest.mark.parametrize(("words", "shown"), [("Opening", stand_in()), ("the bride", jpeg())])
def test_a_special_never_takes_the_image_of_another_of_its_number(tmp_path: Path, words: str, shown: bytes) -> None:
    """The opening song was filed with the TV film's image: they share a number, and nothing else."""
    library = _folder(tmp_path / "library", {_BRIDE_THUMB: jpeg()})
    name = f"Saison 00/S00E02 - {words}"
    staged = _folder(tmp_path / "staged", {f"{name}.mkv": b"new", f"{name}-thumb.jpg": stand_in()})

    keep_real_images(staged, library)

    assert (staged / f"{name}-thumb.jpg").read_bytes() == shown


def test_a_special_s_image_given_back_never_replaces_another_s(tmp_path: Path) -> None:
    """Moved away by the merge, it came back in the place of the image of the other special of its number."""
    backup = _folder(tmp_path / "backup", {_BRIDE_THUMB: jpeg()})
    library = _folder(tmp_path / "library", {_OPENING_THUMB: stand_in(), "Saison 00/S00E02 - The Bride.mkv": b"bride"})

    assert real_images.restore_real_images(backup, library)

    assert (library / _BRIDE_THUMB).read_bytes() == jpeg()
    assert (library / _OPENING_THUMB).read_bytes() == stand_in()


@pytest.mark.parametrize("name", ["S00E03", "S00E03 - Episode 3", "Show.S00E03.1080p.WEB-GRP", "S00E03 - Opening"])
def test_a_special_filed_again_under_its_very_name_keeps_its_real_image(tmp_path: Path, name: str) -> None:
    """One name is one file, whatever it says: read as another special, its real image went with the backup."""
    library = _folder(tmp_path / "library", {f"Saison 00/{name}.mkv": b"old", f"Saison 00/{name}-thumb.jpg": jpeg()})
    staged = _folder(tmp_path / "staged", {f"Saison 00/{name}.mkv": b"new", f"Saison 00/{name}-thumb.jpg": stand_in()})

    keep_real_images(staged, library)

    assert (staged / f"Saison 00/{name}-thumb.jpg").read_bytes() == jpeg()

    backup = _folder(tmp_path / "backup", {f"Saison 00/{name}-thumb.jpg": jpeg()})
    (library / f"Saison 00/{name}-thumb.jpg").write_bytes(stand_in())
    assert real_images.restore_real_images(backup, library, brought=real_images.images_brought(library))
    assert (library / f"Saison 00/{name}-thumb.jpg").read_bytes() == jpeg()


def test_a_special_s_image_moved_away_is_kept_at_a_doubt(tmp_path: Path) -> None:
    """The one file of its number says other words, or none: the image may be of neither, and was thrown away."""
    backup = _folder(tmp_path / "backup", {_BRIDE_THUMB: jpeg()})
    library = _folder(tmp_path / "library", {"Saison 00/S00E02.mkv": b"which"})

    assert real_images.restore_real_images(backup, library)

    assert (library / _BRIDE_THUMB).read_bytes() == jpeg()


def test_a_landscape_of_the_library_and_the_fanart_that_comes_are_both_kept(tmp_path: Path) -> None:
    """A film filed by an earlier version, filed again: its landscape stays, and Plex reads the new ``fanart.jpg``."""
    held = {"Film-landscape.jpg": jpeg(10, (160, 90))}
    dest = _folder(tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", **held})

    assert _movie.replace(
        _folder(tmp_path / "staging" / _NAME, {"Film.mkv": b"new", "fanart.jpg": jpeg(200, (160, 90))}), dest
    )

    assert {one.name: one.read_bytes() for one in dest.glob("*.jpg")} == {**held, "fanart.jpg": jpeg(200, (160, 90))}
