"""The images and the episode sheets: what a folder lacks is asked for again, and each answer keeps its own dates."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.owed import image_marks, images
from personalscraper.app.owed.image_marks import ImageMarks
from personalscraper.app.owed.kinds import KINDS
from personalscraper.app.owed.model import Outcome, OwedKind, OwedMedium
from personalscraper.app.owed.trailer import TRAILER
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.owed import OwedKindId
from personalscraper.reports.reasons import MissingPart, StepReason, StepReasonCode
from tests._images import jpeg, stand_in

from .conftest import DAY, Library
from .test_kinds import _context, _medium

_KINDS = {kind.id: kind for kind in KINDS}


@pytest.fixture(autouse=True)
def _nothing_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no reading remembered."""
    monkeypatch.setattr(images, "_read", {})
    images._marks_of.cache_clear()


def _kind(kind: OwedKindId) -> OwedKind:
    """The registered kind."""
    return _KINDS[kind]


def _lacks(library: Library, medium: OwedMedium, kind: OwedKindId) -> bool | None:
    """Whether the medium misses it, as a pass asks."""
    lacks = _kind(kind).lacks
    assert lacks is not None
    return lacks(library.config, medium)


def _still(cause: str | None, code: StepReasonCode = StepReasonCode.SCRAPE_IMAGE_MISSING) -> StepReason | None:
    """What the repair answers."""
    return None if cause is None else StepReason(code, {"part": "poster", "cause": cause})


def _show(library: Library) -> tuple[int, OwedMedium]:
    """A show of two episodes of season 1 and a special: one image, one sheet, one season poster missing."""
    item = library.index.item("Orbit", kind="show", tvdb="501", created=int(library.now))
    library.index.episodes(item, 1, [1, 2], folder="series/Orbit/Saison 01")
    folder = library.root / "series" / "Orbit"
    season, specials = folder / "Saison 01", folder / "Saison 00"
    season.mkdir(parents=True)
    specials.mkdir()
    for name in ("S01E01 - A.mkv", "S01E01 - A.nfo", "S01E01 - A-thumb.jpg", "S01E02 - B.mkv"):
        (season / name).write_bytes(b"x")
    (specials / "S00E01 - S.mkv").write_bytes(b"x")
    return item, _medium(library, item, folder)


def test_every_part_a_folder_may_lack_is_a_kind_of_the_retry() -> None:
    """A part the scrape says is missing and the retry does not know would never be asked for again."""
    assert {part.value for part in MissingPart} <= {kind.id.value for kind in KINDS}


def test_a_film_misses_what_its_folder_does_not_hold_a_stand_in_included(library: Library) -> None:
    """An image of the video is there for want of better: the real one is still asked for."""
    item, folder = library.movie("Solaris", "593")
    medium = _medium(library, item, folder)
    (folder / "poster.jpg").write_bytes(stand_in())
    (folder / "landscape.jpg").write_bytes(jpeg(size=(160, 90)))

    assert _lacks(library, medium, OwedKindId.POSTER) is True
    assert _lacks(library, medium, OwedKindId.LANDSCAPE) is False


def test_a_folder_that_cannot_be_read_says_nothing(library: Library) -> None:
    """« Lacks nothing » would drop what is owed."""
    item, folder = library.movie("Solaris", "593")
    medium = _medium(library, item, folder)

    away = OwedMedium(medium.keys, medium.item, Path(library.root / "films" / "away"))

    assert _lacks(library, away, OwedKindId.POSTER) is None


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (_still(None), Outcome.OBTAINED),
        (_still("none"), Outcome.NOTHING),
        (_still("none", StepReasonCode.SCRAPE_IMAGE_STAND_IN), Outcome.NOTHING),
        (_still("failed"), Outcome.FAILED),
        (_still("failed", StepReasonCode.SCRAPE_IMAGE_STAND_IN), Outcome.FAILED),
        (_still("full"), Outcome.UNANSWERED),
        (_still("unasked"), Outcome.FAILED),
        (_still("unjudged"), Outcome.UNANSWERED),
        (_still("denied"), Outcome.UNANSWERED),
        (_still("disk"), Outcome.UNANSWERED),
        (_still("untraced"), Outcome.UNANSWERED),
        (_still("gone"), Outcome.OBTAINED),
    ],
)
def test_the_repairs_answer_is_the_retrys(
    library: Library, monkeypatch: pytest.MonkeyPatch, answer: StepReason | None, outcome: Outcome
) -> None:
    """No provider has one, one failed, or the disk refuses: three different dates."""
    monkeypatch.setattr(images, "repair_missing_image", lambda *_args, **_kwargs: answer)
    item, folder = library.movie("Solaris", "593")

    assert _kind(OwedKindId.POSTER).obtain(_context(library), _medium(library, item, folder)).outcome is outcome


def test_one_try_asks_for_every_image_of_the_part(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each by its season and episode; what is there is not asked."""
    asked: list[tuple[Any, ...]] = []

    def repair(folder: Path, part: MissingPart, *, season: int | None, episode: int | None, **_kwargs: Any) -> None:
        asked.append((folder.name, part.value, season, episode))

    monkeypatch.setattr(images, "repair_missing_image", repair)
    _item, medium = _show(library)

    for kind in (OwedKindId.SEASON_POSTER, OwedKindId.EPISODE_IMAGE):
        assert _kind(kind).obtain(_context(library), medium).outcome is Outcome.OBTAINED

    assert asked == [
        ("Orbit", "season_poster", 0, None),
        ("Orbit", "season_poster", 1, None),
        ("Orbit", "episode_image", 0, 1),
        ("Orbit", "episode_image", 1, 2),
    ]


def test_an_image_nothing_can_judge_is_neither_missing_nor_come(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A person's image of another format: it is asked of nobody, and what is recorded of it stays."""
    asked: list[Path] = []
    monkeypatch.setattr(images, "repair_missing_image", lambda folder, *_args, **_kwargs: asked.append(folder))
    item, folder = library.movie("Solaris", "593")
    medium = _medium(library, item, folder)
    (folder / "poster.jpg").write_bytes(b"GIF89a" + b"\0" * 100)

    assert _lacks(library, medium, OwedKindId.POSTER) is None
    assert _kind(OwedKindId.POSTER).obtain(_context(library), medium).outcome is Outcome.UNANSWERED
    assert asked == []


def test_the_repair_is_handed_the_journal_of_the_retry(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without one it writes over nothing: a stand-in would never give way to a real image."""
    handed: list[Any] = []
    monkeypatch.setattr(images, "repair_missing_image", lambda *_args, journal, **_kwargs: handed.append(journal))
    item, folder = library.movie("Solaris", "593")
    context = _context(library)

    _kind(OwedKindId.POSTER).obtain(context, _medium(library, item, folder))

    assert handed == [context.journal]


def test_a_missing_sheet_asks_the_shows_rescrape_and_a_specials_does_not(library: Library) -> None:
    """The rescrape writes no special's sheet: owed, it would be asked for in vain."""
    item, medium = _show(library)
    kind = _kind(OwedKindId.EPISODE_NFO)

    first = kind.obtain(_context(library), medium)
    (medium.folder / "Saison 01" / "S01E02 - B.nfo").write_text("<episodedetails/>")
    second = kind.obtain(_context(library), medium)

    assert (first.outcome, second.outcome) == (Outcome.ASKED, Outcome.OBTAINED)
    assert library.rescrapes == [item]


def test_a_pass_reads_a_folder_once_for_every_kind_and_puts_the_poster_in_place(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reading decodes images: five kinds over a whole library would read each one five times."""
    reads: list[str] = []
    real = images.lacks_of_folder

    def counted(folder: Path, **asked: Any) -> Any:
        reads.append(folder.name)
        return real(folder, **asked)

    def repair(folder: Path, part: MissingPart, **_kwargs: Any) -> None:
        (folder / f"{part.value}.jpg").write_bytes(jpeg(size=(60, 90) if part is MissingPart.POSTER else (160, 90)))

    monkeypatch.setattr(images, "lacks_of_folder", counted)
    monkeypatch.setattr(images, "repair_missing_image", repair)
    _item, folder = library.movie("Solaris", "593", age=30 * DAY)
    work = library.work(*images.IMAGES)

    work._look(images.IMAGES[0], *_opened(library))
    work._look(images.IMAGES[1], *_opened(library))
    assert reads == ["Solaris"]
    work.run()

    assert (folder / "poster.jpg").exists() and (folder / "landscape.jpg").exists()
    assert library.store.owed.rows() == []


def _opened(library: Library) -> tuple[Any, dict[str, Any]]:
    """An open index and its media, as a pass holds them."""
    from personalscraper.indexer.library_view import LibraryIndex

    context = LibraryIndex(library.index.path).reader()
    reader = context.__enter__()
    return reader, {"movie:tmdb:593": next(iter(reader.live_items()))}


def _next_day(library: Library, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Look at the whole library in a new process, a day later.

    Args:
        library: The library.
        monkeypatch: Pytest's.

    Returns:
        Every file opened under the library's disk.
    """
    images._read.clear()
    images._marks_of.cache_clear()
    library.now += DAY + 1
    opened: list[str] = []
    real = io.open

    def counted(file: Any, *args: Any, **kwargs: Any) -> Any:
        if str(file).startswith(str(library.root)):
            opened.append(Path(file).name)
        return real(file, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(io, "open", counted)
        patched.setattr("builtins.open", counted)
        library.work(TRAILER, *images.IMAGES).run()
    return opened


def _complete_film(library: Library) -> Path:
    """A film that lacks nothing.

    Args:
        library: The library.

    Returns:
        Its folder.
    """
    _item, folder = library.movie("Solaris", "593", age=30 * DAY)
    (folder / "poster.jpg").write_bytes(jpeg())
    (folder / "landscape.jpg").write_bytes(jpeg(size=(160, 90)))
    (folder / "Solaris-trailer.mp4").write_bytes(b"trailer")
    return folder


def test_a_daily_look_where_nothing_changed_opens_no_file_of_the_library(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every poster and landscape of every disk was read whole and decoded, each day."""
    _complete_film(library)
    _next_day(library, monkeypatch)

    assert _next_day(library, monkeypatch) == []


def test_only_the_image_that_changed_is_read_again(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cut short since the last look: its size says so, and decoding it says what it became."""
    folder = _complete_film(library)
    _next_day(library, monkeypatch)
    poster = folder / "poster.jpg"
    poster.write_bytes(poster.read_bytes()[:-40])

    # The try that follows reads the film's own sheet; its landscape is not opened.
    assert {name for name in _next_day(library, monkeypatch) if name.endswith(".jpg")} == {"poster.jpg"}

    [row] = library.store.owed.rows()
    assert row.kind == "poster"


@pytest.mark.parametrize(
    ("content", "state", "decoded"),
    [
        pytest.param(jpeg(), ImageState.REAL, False, id="whole"),
        pytest.param(stand_in(), ImageState.STAND_IN, False, id="taken from the video"),
        pytest.param(jpeg()[:-40], ImageState.BROKEN, True, id="cut short"),
        pytest.param(jpeg() + b"\0" * 8, ImageState.REAL, True, id="padded after its end"),
        pytest.param(b"<html></html>", ImageState.BROKEN, True, id="no image"),
        pytest.param(b"", ImageState.BROKEN, True, id="empty"),
    ],
)
def test_an_image_never_seen_is_decoded_only_when_its_ends_do_not_settle_it(
    library: Library, monkeypatch: pytest.MonkeyPatch, content: bytes, state: ImageState, decoded: bool
) -> None:
    """The first look at a library reads 128 bytes of a sound image."""
    asked: list[Path] = []

    def whole(path: Path) -> ImageState:
        asked.append(path)
        return image_state(path)

    monkeypatch.setattr(image_marks, "image_state", whole)
    library.store.owed.rows()  # the store is there before anything is judged
    place = library.root / "poster.jpg"
    place.write_bytes(content)
    marks = ImageMarks(library.config.app_db_path)

    assert marks.state(place) is state
    assert bool(asked) is decoded
    marks.keep()
    assert ImageMarks(library.config.app_db_path).state(place) is state
    assert len(asked) == int(decoded)
