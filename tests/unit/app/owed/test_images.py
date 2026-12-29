"""The images and the episode sheets: what a folder lacks is asked for again, and each answer keeps its own dates."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.owed import images
from personalscraper.app.owed.kinds import KINDS
from personalscraper.app.owed.model import Outcome, OwedKind, OwedMedium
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
        ("Orbit", "season_poster", 1, None),
        ("Orbit", "episode_image", 0, 1),
        ("Orbit", "episode_image", 1, 2),
    ]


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
    real = images.folder_lacks

    def counted(mounted: Any, kind: Any) -> Any:
        reads.append(mounted[0][1])
        return real(mounted, kind)

    def repair(folder: Path, part: MissingPart, **_kwargs: Any) -> None:
        (folder / f"{part.value}.jpg").write_bytes(jpeg(size=(60, 90) if part is MissingPart.POSTER else (160, 90)))

    monkeypatch.setattr(images, "folder_lacks", counted)
    monkeypatch.setattr(images, "repair_missing_image", repair)
    _item, folder = library.movie("Solaris", "593", age=30 * DAY)
    work = library.work(*images.IMAGES)

    work._look(images.IMAGES[0], *_opened(library))
    work._look(images.IMAGES[1], *_opened(library))
    assert reads == ["films/Solaris"]
    work.run()

    assert (folder / "poster.jpg").exists() and (folder / "landscape.jpg").exists()
    assert library.store.owed.rows() == []


def _opened(library: Library) -> tuple[Any, dict[str, Any]]:
    """An open index and its media, as a pass holds them."""
    from personalscraper.indexer.library_view import LibraryIndex

    context = LibraryIndex(library.index.path).reader()
    reader = context.__enter__()
    return reader, {"movie:tmdb:593": next(iter(reader.live_items()))}
