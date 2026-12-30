"""The images and the episode sheets: what a folder lacks is asked for again, and each answer keeps its own dates."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from personalscraper.app.owed import image_marks, images
from personalscraper.app.owed.image_marks import ImageMarks
from personalscraper.app.owed.kinds import KINDS
from personalscraper.app.owed.model import Outcome, OwedKind, OwedMedium
from personalscraper.app.owed.trailer import TRAILER
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.lock import (
    FolderBusy,
    is_library_folder_held,
    is_tunnel_lock_held,
    library_folder_lock,
    tunnel_locks_dir_for,
)
from personalscraper.owed import OwedKindId
from personalscraper.reports.reasons import MissingPart, StepReason, StepReasonCode
from personalscraper.scraper import missing_images
from personalscraper.written_files import WrittenFiles
from tests._images import jpeg, stand_in

from .conftest import DAY, HOUR, Library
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
    for name in ("S01E01 - A.mkv", "S01E01 - A.nfo", "S01E02 - B.mkv"):
        (season / name).write_bytes(b"x")
    (season / "S01E01 - A-thumb.jpg").write_bytes(jpeg(size=(160, 90)))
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
        (_still("full"), Outcome.BLOCKED),
        (_still("unasked"), Outcome.FAILED),
        (_still("unjudged"), Outcome.BLOCKED),
        (_still("denied"), Outcome.BLOCKED),
        (_still("disk"), Outcome.BLOCKED),
        (_still("untraced"), Outcome.BLOCKED),
        (_still("gone"), Outcome.FAILED),
    ],
)
def test_the_repairs_answer_is_the_retrys(
    library: Library, monkeypatch: pytest.MonkeyPatch, answer: StepReason | None, outcome: Outcome
) -> None:
    """No provider has one, one failed, or the disk refuses: three different dates."""
    item, folder = library.movie("Solaris", "593")

    def repair(*_args: Any, **_kwargs: Any) -> StepReason | None:
        if answer is None:
            (folder / "poster.jpg").write_bytes(jpeg())
        return answer

    monkeypatch.setattr(images, "repair_missing_image", repair)

    assert _kind(OwedKindId.POSTER).obtain(_context(library), _medium(library, item, folder)).outcome is outcome


def test_one_try_asks_for_every_image_of_the_part(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each by its season and episode; what is there is not asked."""
    asked: list[tuple[Any, ...]] = []

    def repair(folder: Path, part: MissingPart, *, season: int | None, episode: int | None, **_kwargs: Any) -> None:
        asked.append((folder.name, part.value, season, episode))
        if episode is None:
            name = f"season{season:02d}-poster.jpg" if season else "season-specials-poster.jpg"
            (folder / name).write_bytes(jpeg())
        else:
            video = next(folder.rglob(f"S{season:02d}E{episode:02d}*.mkv"))
            video.with_name(f"{video.stem}-thumb.jpg").write_bytes(jpeg(size=(160, 90)))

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
    assert _kind(OwedKindId.POSTER).obtain(_context(library), medium).outcome is Outcome.BLOCKED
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


def _long_show(library: Library, episodes: int) -> tuple[OwedMedium, Path]:
    """A show just filed whose episodes have no image.

    Args:
        library: The library.
        episodes: How many it has.

    Returns:
        It, and its folder.
    """
    item = library.index.item("Orbit", kind="show", tvdb="501", created=int(library.now - 2 * HOUR))
    library.index.episodes(item, 1, list(range(1, episodes + 1)), folder="series/Orbit/Saison 01")
    folder = library.root / "series" / "Orbit"
    (folder / "Saison 01").mkdir(parents=True)
    (folder / "tvshow.nfo").write_text(
        '<tvshow><title>Orbit</title><uniqueid type="tvdb" default="true">501</uniqueid></tvshow>'
    )
    for number in range(1, episodes + 1):
        (folder / "Saison 01" / f"S01E{number:02d} - T.mkv").write_bytes(b"x")
    return _medium(library, item, folder), folder


def _episode_row(library: Library) -> OwedRow | None:
    """What is owed of the show's episode images."""
    return next((row for row in library.store.owed.rows() if row.kind == "episode_image"), None)


def test_a_try_asks_a_season_once_and_holds_the_folder_for_its_writes_alone(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filing of the show waited behind every download, and its provider was asked once an episode."""
    _show_medium, folder = _long_show(library, 3)
    data = Path(library.config.paths.data_dir)
    listed: list[int] = []
    held: dict[str, set[bool]] = {"network": set(), "write": set()}

    def is_held() -> bool:
        return is_library_folder_held(folder, data) or is_tunnel_lock_held(folder, tunnel_locks_dir_for(data))

    def season(_client: object, _show: int, seasons: list[int], _failed: list[int]) -> dict[tuple[int, int], Any]:
        held["network"].add(is_held())
        listed.extend(seasons)
        return {(1, number): {"still_path": f"http://img/{number}.jpg"} for number in range(1, 4)}

    def get(_session: object, _url: str, **_kwargs: Any) -> Any:
        held["network"].add(is_held())
        return SimpleNamespace(content=jpeg(size=(160, 90)), raise_for_status=lambda: None)

    note = WrittenFiles.note
    monkeypatch.setattr(missing_images, "_fetch_season_episodes_tvdb", season)
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(WrittenFiles, "note", lambda self, path: (held["write"].add(is_held()), note(self, path))[1])
    library.registry = MagicMock()

    library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()

    assert len(list(folder.rglob("*-thumb.jpg"))) == 3
    assert listed == [1]
    assert held == {"network": {False}, "write": {True}}
    assert not is_held()


def test_a_show_of_many_episodes_is_asked_for_over_several_passes(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Twelve a try; the next pass goes on after the last one, and the whole round counts for one try."""
    asked: list[int] = []

    def repair(_folder: Path, _part: MissingPart, *, episode: int, **_kwargs: Any) -> StepReason:
        asked.append(episode)
        return StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {"cause": "none"})

    monkeypatch.setattr(images, "repair_missing_image", repair)
    _long_show(library, 30)
    seen = []
    for _ in range(3):
        library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()
        row = _episode_row(library)
        assert row is not None and row.next_try is not None
        seen.append((len(asked), row.attempts, row.next_try - library.now))
        library.now += HOUR

    assert asked == list(range(1, 31))
    assert seen == [(12, 0, 0.0), (24, 0, 0.0), (30, 1, 8 * DAY)]


def test_a_try_begins_no_image_past_its_time(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider that hangs keeps the pass no longer than two minutes and the image under way."""
    clock = iter([0.0, 50.0, 130.0])
    asked: list[int] = []
    medium, _folder = _long_show(library, 5)
    monkeypatch.setattr(images, "repair_missing_image", lambda *_a, episode, **_k: asked.append(episode))
    monkeypatch.setattr(images.time, "monotonic", lambda: next(clock))

    attempt = _kind(OwedKindId.EPISODE_IMAGE).obtain(_context(library), medium)

    assert (attempt.outcome, asked) == (Outcome.MORE, [1, 2])


def test_a_filing_that_comes_during_a_try_stops_it_and_the_next_pass_goes_on(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write that finds the folder taken writes nothing."""
    asked: list[int] = []
    taken = True

    def repair(_folder: Path, _part: MissingPart, *, episode: int, **_kwargs: Any) -> StepReason:
        if episode == 3 and taken:
            raise FolderBusy("the folder is in use")
        asked.append(episode)
        return StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {"cause": "none"})

    monkeypatch.setattr(images, "repair_missing_image", repair)
    _long_show(library, 5)
    library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()
    assert asked == [1, 2]

    taken = False
    library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()
    assert asked == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("cause", ["gone", "disk", None])
def test_a_folder_that_goes_away_during_a_try_is_never_said_obtained(
    library: Library, monkeypatch: pytest.MonkeyPatch, cause: str | None
) -> None:
    """Its line and its history went, and nothing asked for its images again."""
    _long_show(library, 2)

    def repair(folder: Path, _part: MissingPart, **_kwargs: Any) -> StepReason | None:
        if folder.exists():
            folder.rename(library.root / "away")
        return _still(cause)

    monkeypatch.setattr(images, "repair_missing_image", repair)
    library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()

    row = _episode_row(library)
    assert row is not None
    assert (row.attempts, row.next_try) == (0, library.now + HOUR)


def test_a_special_whose_title_was_not_read_waits_an_hour_and_spends_no_try(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An outage of the French list, counted as « nobody has one », put its next try eight days away, then ended."""
    unread = StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {"cause": "failed", "errorClass": "TitleUnread"})
    monkeypatch.setattr(images, "repair_missing_image", lambda *_a, **_k: unread)
    _long_show(library, 1)

    for _ in range(6):
        library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()
        row = _episode_row(library)
        assert row is not None
        assert (row.attempts, row.next_try) == (0, library.now + HOUR)
        library.now += HOUR


@pytest.mark.parametrize(("cause", "tried"), [("denied", 5), ("full", 1)])
def test_a_medium_its_disk_refuses_gives_its_place_to_the_next(
    library: Library, monkeypatch: pytest.MonkeyPatch, cause: str, tried: int
) -> None:
    """Four recent media one disk refused took every try of their kind each hour; a full disk refuses them all."""
    asked: list[str] = []

    def repair(folder: Path, _part: MissingPart, **_kwargs: Any) -> StepReason | None:
        asked.append(folder.name)
        if folder.name == "Film5":
            (folder / "poster.jpg").write_bytes(jpeg())
            return None
        return _still(cause)

    monkeypatch.setattr(images, "repair_missing_image", repair)
    for number in range(1, 6):
        library.movie(f"Film{number}", str(number), age=2 * HOUR)
    library.work(_kind(OwedKindId.POSTER)).run()

    assert len(asked) == tried
    assert ("Film5" in asked) is (cause == "denied")


def test_a_link_whose_target_is_away_is_not_a_missing_image(library: Library) -> None:
    """A person's image kept elsewhere: written over, the link would be lost."""
    place = library.root / "poster.jpg"
    place.symlink_to(library.root / "elsewhere" / "poster.jpg")

    assert ImageMarks(library.config.app_db_path).state(place) is ImageState.UNREAD


def test_a_folder_taken_during_a_download_gets_nothing_and_is_asked_again(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filing that comes while the provider answers has the folder at once; the image is written at the next pass."""
    _medium_of, folder = _long_show(library, 1)
    data = Path(library.config.paths.data_dir)
    filing: list[Any] = [library_folder_lock(folder, data, timeout=0)]

    def get(_session: object, _url: str, **_kwargs: Any) -> Any:
        if filing:
            filing[0].__enter__()
        return SimpleNamespace(content=jpeg(size=(160, 90)), raise_for_status=lambda: None)

    listing = {(1, 1): {"still_path": "http://img/1.jpg"}}
    monkeypatch.setattr(missing_images, "_fetch_season_episodes_tvdb", lambda *_args: listing)
    monkeypatch.setattr(requests.Session, "get", get)
    library.registry = MagicMock()

    library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()
    assert list(folder.rglob("*-thumb.jpg")) == []
    row = _episode_row(library)
    assert row is not None and row.attempts == 0

    filing.pop().__exit__(None, None, None)
    library.work(_kind(OwedKindId.EPISODE_IMAGE)).run()
    assert len(list(folder.rglob("*-thumb.jpg"))) == 1
