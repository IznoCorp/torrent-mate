"""A cleaning of the staging takes a sheet or an image only when the application wrote it, over the real record.

The names lie: a person's poster bears the name the application would give its own, and so does a release's sheet. Each
step that used to remove such a file by its name is run here over a folder a person put something in, then over the same
folder with the application's own file there.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.enforce.run import run_enforce
from personalscraper.indexer.destructive_journal import INTENT_PREFIX
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper._match_score import MatchResult
from personalscraper.scraper._writeback import remove_sheets_aside
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.episode_manager import rename_episodes
from personalscraper.scraper.existing_validator import ExistingValidatorMixin
from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs, _cleanup_stale_files
from personalscraper.scraper.scraper import Scraper
from personalscraper.verify.checker import MediaChecker
from personalscraper.verify.checks.base import Severity
from personalscraper.verify.run import run_verify
from personalscraper.written_files import WrittenFiles, set_sheet_aside, sheets_aside
from tests._destruction_journal import RecordingJournal

_FILM_SHEET = '<movie><title>Film</title><year>2025</year><uniqueid type="tmdb">900001</uniqueid></movie>'
_SHOW_SHEET = (
    "<tvshow><title>Show</title><year>2025</year><genre>Drama</genre>"
    '<uniqueid type="tvdb" default="true">900002</uniqueid></tvshow>'
)
_NO_MEDIUM = "<movie><plot>A note of mine</plot></movie>"


@pytest.fixture
def written(test_config: Config) -> WrittenFiles:
    """The real record of what the application wrote, in the configuration's own ``app.db``.

    Args:
        test_config: The tests' configuration.

    Returns:
        The record.
    """
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
    return WrittenFiles(test_config.app_db_path)


@pytest.fixture
def film(test_config: Config) -> Path:
    """A staged film with its sheet and its poster.

    Args:
        test_config: The tests' configuration.

    Returns:
        Its folder.
    """
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Film (2025)"
    folder.mkdir(parents=True)
    (folder / "Film.nfo").write_text(_FILM_SHEET)
    (folder / "Film.mkv").write_bytes(b"\x00")
    (folder / "Film-poster.jpg").write_bytes(b"the first poster")
    return folder


@pytest.fixture
def show(test_config: Config) -> Path:
    """A staged show with its sheet and one episode in its season.

    Args:
        test_config: The tests' configuration.

    Returns:
        Its folder.
    """
    folder = test_config.paths.staging_dir / "002-TVSHOWS" / "Show (2025)"
    (folder / "Saison 01").mkdir(parents=True)
    (folder / "tvshow.nfo").write_text(_SHOW_SHEET)
    (folder / "Saison 01" / "S01E01 - Pilot.mkv").write_bytes(b"\x00")
    return folder


def _enforce(config: Config, journal: RecordingJournal | None) -> None:
    """Run the structure step over the staging.

    Args:
        config: The configuration.
        journal: The journal it is handed.
    """
    run_enforce(MagicMock(), config, only=frozenset(), event_bus=EventBus(), destruction=journal)


def _validator(written: WrittenFiles, journal: RecordingJournal, *, dry_run: bool = False) -> ExistingValidatorMixin:
    """The scrape's repair, over the real record.

    Args:
        written: The record.
        journal: The journal.
        dry_run: Whether it only says what it would do.

    Returns:
        The repair.
    """
    made = ExistingValidatorMixin.__new__(ExistingValidatorMixin)
    made._written, made._journal, made.dry_run, made.patterns = written, journal, dry_run, NamingPatterns()
    made._registry = MagicMock()
    return made


def _repair_film(_config: Config, written: WrittenFiles, folder: Path, journal: RecordingJournal) -> None:
    """Repair an already scraped film.

    Args:
        _config: Unused.
        written: The record.
        folder: The film.
        journal: The journal.
    """
    _validator(written, journal)._repair_movie_dir(folder, "Film")


def _repair_show(_config: Config, written: WrittenFiles, folder: Path, journal: RecordingJournal) -> None:
    """Repair an already scraped show.

    Args:
        _config: Unused.
        written: The record.
        folder: The show.
        journal: The journal.
    """
    _validator(written, journal)._repair_tvshow_dir(folder)


def _structure(config: Config, _written: WrittenFiles, _folder: Path, journal: RecordingJournal) -> None:
    """Run the structure step.

    Args:
        config: The configuration.
        _written: Unused: the step opens its own.
        _folder: Unused.
        journal: The journal.
    """
    _enforce(config, journal)


def _after_a_title(_config: Config, written: WrittenFiles, folder: Path, journal: RecordingJournal) -> None:
    """Clean a film whose title was « Movie » and is now « Film ».

    Args:
        _config: Unused.
        written: The record.
        folder: The film.
        journal: The journal.
    """
    _cleanup_stale_files(folder, "Movie", "Film", written=written, journal=journal)


def _rename_episode(_config: Config, written: WrittenFiles, folder: Path, journal: RecordingJournal) -> None:
    """Give an episode of season 1 its name.

    Args:
        _config: Unused.
        written: The record.
        folder: The show.
        journal: The journal.
    """
    video = folder / "Saison 01" / "S01E02.mkv"
    video.write_bytes(b"\x01")
    rename_episodes(
        {video: {"season": 1, "episode": 2, "api_title": "Second"}},
        folder,
        NamingPatterns(),
        remove_sibling=written.remover(journal, actor="scrape", detail="renamed"),
    )
    assert (folder / "Saison 01" / "S01E02 - Second.mkv").exists()


_Step = Callable[[Config, WrittenFiles, Path, RecordingJournal], None]
#: The step, the medium's fixture, the file it took by its name, and what the file holds.
_BY_NAME = [
    pytest.param(_structure, "film", "my-notes.nfo", _NO_MEDIUM, id="structure-sheet-naming-no-medium"),
    pytest.param(_structure, "film", "other-poster.jpg", "mine", id="structure-second-poster"),
    pytest.param(_structure, "film", "Film-poster (1).jpg", "mine", id="structure-copy-of-the-poster"),
    pytest.param(_structure, "show", "season07-poster.jpg", "mine", id="structure-poster-of-an-absent-season"),
    pytest.param(_repair_film, "film", "Another cut.nfo", _FILM_SHEET, id="scrape-second-film-sheet"),
    pytest.param(_repair_show, "show", "my-notes.nfo", _NO_MEDIUM, id="scrape-second-show-sheet"),
    pytest.param(_after_a_title, "film", "Movie-poster.jpg", "mine", id="title-poster"),
    pytest.param(_after_a_title, "film", "Movie.nfo", _NO_MEDIUM, id="title-sheet"),
    pytest.param(_rename_episode, "show", "Saison 01/S01E02.nfo", "<episodedetails/>", id="episode-sheet"),
    pytest.param(_rename_episode, "show", "Saison 01/S01E02-thumb.jpg", "mine", id="episode-thumbnail"),
]


@pytest.mark.parametrize(("step", "medium", "name", "holds"), _BY_NAME)
def test_a_file_a_person_put_there_stays(
    step: _Step,
    medium: str,
    name: str,
    holds: str,
    test_config: Config,
    written: WrittenFiles,
    request: pytest.FixtureRequest,
) -> None:
    """Nothing records it as the application's: the step leaves it as it is, and journals nothing."""
    folder: Path = request.getfixturevalue(medium)
    file, journal = folder / name, RecordingJournal()
    file.write_text(holds)

    step(test_config, written, folder, journal)

    assert file.read_text() == holds
    assert journal.rows == []


@pytest.mark.parametrize(("step", "medium", "name", "holds"), _BY_NAME)
def test_the_application_s_own_goes_journaled_first(
    step: _Step,
    medium: str,
    name: str,
    holds: str,
    test_config: Config,
    written: WrittenFiles,
    request: pytest.FixtureRequest,
) -> None:
    """The very same file, recorded when the application wrote it, goes; its intent is journaled before."""
    folder: Path = request.getfixturevalue(medium)
    file, journal = folder / name, RecordingJournal()
    file.write_text(holds)
    written.note(file)

    step(test_config, written, folder, journal)

    assert not file.exists()
    assert [(row["op"], row["path"]) for row in journal.rows] == [("delete", str(file))] * 2
    assert [str(row["detail"]).startswith(INTENT_PREFIX) for row in journal.rows] == [True, False]


@pytest.mark.parametrize(("step", "medium", "name", "holds"), _BY_NAME)
def test_one_a_person_edited_after_the_application_wrote_it_stays(
    step: _Step,
    medium: str,
    name: str,
    holds: str,
    test_config: Config,
    written: WrittenFiles,
    request: pytest.FixtureRequest,
) -> None:
    """The proof is the content: once edited, the file is the person's."""
    folder: Path = request.getfixturevalue(medium)
    file = folder / name
    file.write_text(holds)
    written.note(file)
    file.write_text(f"{holds}<!-- edited -->")

    step(test_config, written, folder, RecordingJournal())

    assert file.exists()


@pytest.mark.parametrize(("step", "medium", "name", "holds"), _BY_NAME)
def test_nothing_goes_when_the_journal_does_not_answer(
    step: _Step,
    medium: str,
    name: str,
    holds: str,
    test_config: Config,
    written: WrittenFiles,
    request: pytest.FixtureRequest,
) -> None:
    """A removal that cannot be traced is not done, even of the application's own; the step goes on."""
    folder: Path = request.getfixturevalue(medium)
    file = folder / name
    file.write_text(holds)
    written.note(file)

    step(test_config, written, folder, RecordingJournal(reachable=False))

    assert file.exists()


@pytest.mark.parametrize(("step", "medium", "name", "holds"), _BY_NAME)
def test_nothing_goes_when_the_record_cannot_be_read(
    step: _Step,
    medium: str,
    name: str,
    holds: str,
    test_config: Config,
    written: WrittenFiles,
    request: pytest.FixtureRequest,
) -> None:
    """A record that does not answer proves nothing: the file stays, and the step goes on."""
    folder: Path = request.getfixturevalue(medium)
    file = folder / name
    file.write_text(holds)
    written.note(file)
    for left in test_config.app_db_path.parent.glob(f"{test_config.app_db_path.name}-*"):
        left.unlink()
    test_config.app_db_path.write_bytes(b"no database at all, and long enough to be read as one" * 40)

    step(test_config, written, folder, RecordingJournal())

    assert file.exists()


def test_the_structure_step_handed_no_journal_removes_nothing(
    test_config: Config, written: WrittenFiles, film: Path
) -> None:
    """Without a journal, no sheet nor image goes, the application's own included."""
    second = film / "other-poster.jpg"
    second.write_text("ours")
    written.note(second)

    _enforce(test_config, None)

    assert second.exists()


def test_a_dry_repair_says_only_what_a_real_one_would_do(written: WrittenFiles, film: Path) -> None:
    """A trial over a person's sheet says nothing to repair; over the application's own, it says so and touches none."""
    theirs, ours = film / "Theirs.nfo", film / "Ours.nfo"
    theirs.write_text(_NO_MEDIUM)
    trial = _validator(written, RecordingJournal(), dry_run=True)
    assert trial._repair_movie_dir(film, "Film") is False

    ours.write_text("<movie><plot>ours</plot></movie>")
    written.note(ours)
    assert trial._repair_movie_dir(film, "Film") is True
    assert theirs.exists() and ours.exists()


@pytest.mark.parametrize("name", ["-poster.jpg", ".nfo"])
def test_a_former_title_with_nothing_under_the_new_one_stays(written: WrittenFiles, film: Path, name: str) -> None:
    """The application's own file is not removed when none of its kind bears the new title."""
    (film / f"Film{name}").unlink()
    former = film / f"Movie{name}"
    former.write_text(_NO_MEDIUM)
    written.note(former)

    _cleanup_stale_files(film, "Movie", "Film", written=written, journal=RecordingJournal())

    assert former.exists()


@pytest.mark.parametrize("suffix", [".mkv", ".fr.srt", ".pdf"])
@pytest.mark.parametrize("same", [True, False])
def test_a_video_or_a_subtitle_of_the_former_title_goes_only_when_it_is_the_same_bytes(
    written: WrittenFiles, film: Path, suffix: str, same: bool
) -> None:
    """Two cuts of a film, or two subtitles, bear the same name but for the title: only a true copy goes."""
    kept, former, journal = film / f"Film{suffix}", film / f"Movie{suffix}", RecordingJournal()
    kept.write_bytes(b"cut A")
    former.write_bytes(b"cut A" if same else b"cut B")

    _cleanup_stale_files(film, "Movie", "Film", written=written, journal=journal)

    assert former.exists() is not same
    assert kept.read_bytes() == b"cut A"
    assert len(journal.rows) == (2 if same else 0)


# ── The folder a release came in, once its episodes are placed ───────────────

_RELEASE = "Show.S01E01.1080p.WEB-GROUP"


@pytest.mark.parametrize(
    "leaves",
    [
        [],
        [f"{_RELEASE}.nfo"],
        [f"{_RELEASE.lower()}.nfo", "checksums.sfv", ".DS_Store"],
        ["Sample/show.s01e01-sample.mkv"],
    ],
    ids=["nothing", "its-sheet", "its-sheet-and-junk", "a-sample"],
)
def test_a_release_folder_goes_with_what_the_release_left(
    written: WrittenFiles, show: Path, test_config: Config, leaves: list[str]
) -> None:
    """The sheet bearing its own name, a checksum list, a sample, a system's junk: the folder goes, journaled."""
    release, journal = show / _RELEASE, RecordingJournal()
    release.mkdir()
    for name in leaves:
        (release / name).parent.mkdir(exist_ok=True)
        (release / name).write_bytes(b"x")

    removed = _cleanup_empty_release_dirs(
        show, staging_dir=test_config.paths.staging_dir, journal=journal, written=written
    )

    assert (removed, release.exists()) == (1, False)
    assert len(journal.rows) == 2


@pytest.mark.parametrize(
    "left",
    ["photo.jpg", "scans/cover.PNG", "notes.nfo", "readme.txt", "booklet.pdf", "track.mka", "no-extension"],
)
def test_a_release_folder_holding_anything_else_stays_and_the_show_is_filed(
    written: WrittenFiles, show: Path, test_config: Config, left: str
) -> None:
    """An image or a sheet nobody recorded, a file of an unknown kind: the folder stays, and blocks no filing."""
    checker = MediaChecker(NamingPatterns(), test_config)
    for name in ("poster.jpg", "landscape.jpg"):
        (show / name).write_bytes(b"\xff")
    before = {check.name for check in checker.check_tvshow(show) if not check.passed}
    file, journal = show / _RELEASE / left, RecordingJournal()
    file.parent.mkdir(parents=True)
    file.write_bytes(b"mine")

    removed = _cleanup_empty_release_dirs(
        show, staging_dir=test_config.paths.staging_dir, journal=journal, written=written
    )

    assert (removed, file.read_bytes(), journal.rows) == (0, b"mine", [])
    assert {check.name for check in checker.check_tvshow(show) if not check.passed} == before


def test_a_release_folder_holding_an_image_the_application_wrote_goes(
    written: WrittenFiles, show: Path, test_config: Config
) -> None:
    """A thumbnail the application fetched beside an episode, before it was placed, keeps no folder."""
    release = show / _RELEASE
    release.mkdir()
    thumb = show / "Saison 01" / "S01E01 - Pilot-thumb.jpg"
    thumb.write_bytes(b"ours")
    written.note(thumb)
    thumb.rename(release / "Show.S01E01-thumb.jpg")

    _cleanup_empty_release_dirs(
        show, staging_dir=test_config.paths.staging_dir, journal=RecordingJournal(), written=written
    )

    assert not release.exists()


@pytest.mark.parametrize("name", ["tvshow.nfo", "tvshow.nfo.former", ".plexmatch", "poster.jpg"])
@pytest.mark.parametrize("ours", [True, False])
def test_a_joined_show_s_folder_goes_only_when_all_it_still_holds_is_ours(
    written: WrittenFiles, show: Path, test_config: Config, name: str, ours: bool
) -> None:
    """A show joined whole to another leaves its sheet, its hint and its images: ours go, a person's keep the folder."""
    joined = show / "Shw (2025)"
    joined.mkdir()
    (joined / "tvshow.nfo").write_text(_SHOW_SHEET)
    if ours:
        written.note(joined / "tvshow.nfo")
    if name == "tvshow.nfo.former":
        set_sheet_aside(joined / "tvshow.nfo")
    elif name != "tvshow.nfo":
        (joined / name).write_bytes(b"content")
        if ours:
            written.note(joined / name)
        (joined / "tvshow.nfo").unlink()

    removed = _cleanup_empty_release_dirs(
        show, staging_dir=test_config.paths.staging_dir, journal=RecordingJournal(), written=written
    )

    assert (removed, joined.exists()) == ((1, False) if ours else (0, True))


@pytest.mark.parametrize("target", ["tvshow.nfo", "Saison 01"])
def test_a_release_folder_holding_a_link_stays(
    written: WrittenFiles, show: Path, test_config: Config, target: str
) -> None:
    """A link is of no kind a release leaves: the folder stays, and so does what the link points at."""
    release = show / _RELEASE
    release.mkdir()
    (release / f"{_RELEASE}.nfo").symlink_to(show / target)

    removed = _cleanup_empty_release_dirs(
        show, staging_dir=test_config.paths.staging_dir, journal=RecordingJournal(), written=written
    )

    assert (removed, release.exists()) == (0, True)


# ── What stays does not keep the medium from being filed ─────────────────────


def _errors(checker: MediaChecker, show: Path) -> list[str]:
    """The failed checks of a show that keep it from being filed.

    Args:
        checker: The checker.
        show: The show.

    Returns:
        Their names.
    """
    return [one.name for one in checker.check_tvshow(show) if not one.passed and one.severity is Severity.ERROR]


def test_an_episode_sheet_left_with_no_video_does_not_block_the_show(test_config: Config, show: Path) -> None:
    """A person's ``S01E01.nfo`` left beside the renamed episode names no id: nothing reads it, nothing is blocked."""
    checker = MediaChecker(NamingPatterns(), test_config)
    (show / "Saison 01" / "S01E01.nfo").write_text("<episodedetails><title>Mine</title></episodedetails>")

    assert "episode_canonical_uniqueid_present" not in _errors(checker, show)


def test_an_episode_sheet_of_a_video_still_blocks_without_its_id(test_config: Config, show: Path) -> None:
    """The sheet of the episode itself is read: without the show's provider id it still blocks, and is named."""
    checker = MediaChecker(NamingPatterns(), test_config)
    (show / "Saison 01" / "S01E01 - Pilot.nfo").write_text("<episodedetails><title>Pilot</title></episodedetails>")

    assert "episode_canonical_uniqueid_present" in _errors(checker, show)


def test_a_film_keeping_a_person_s_sheet_and_poster_fails_no_check_more(
    test_config: Config, written: WrittenFiles, film: Path
) -> None:
    """The structure step leaves both, and the verification says of the film what it said without them."""
    checker = MediaChecker(NamingPatterns(), test_config)
    before = {one.name for one in checker.check_movie(film) if not one.passed}
    (film / "a-note.nfo").write_text(_NO_MEDIUM)
    (film / "a-poster.jpg").write_bytes(b"mine")

    _enforce(test_config, RecordingJournal())

    assert (film / "a-note.nfo").exists() and (film / "a-poster.jpg").exists()
    assert {one.name for one in checker.check_movie(film) if not one.passed} == before


_DRIFTED_SHOW_SHEET = (
    "<tvshow><title>Show</title><year>2019</year><genre>Drama</genre>"
    '<uniqueid type="tvdb" default="true">900002</uniqueid></tvshow>'
)


def _searcher(config: Config, written: WrittenFiles, registry: ProviderRegistry) -> Scraper:
    """The scrape itself, over the real record.

    Args:
        config: The configuration.
        written: The record.
        registry: The providers.

    Returns:
        The scrape.
    """
    made = Scraper(
        MagicMock(),
        NamingPatterns(),
        config=config,
        event_bus=EventBus(),
        registry=registry,
        journal=RecordingJournal(),
    )
    made._written = written
    return made


def _filed(config: Config) -> list[str]:
    """The media the verification step lets the batch file.

    Args:
        config: The configuration.

    Returns:
        Their folders' names.
    """
    _report, dispatchable = run_verify(MagicMock(), config, fix=False, event_bus=EventBus())
    return [one.media_path.name for one in dispatchable]


def _wants_nothing_more(show: Path) -> None:
    """Give the staged show all the verification asks, but a sheet the scrape agrees with.

    Args:
        show: The show.
    """
    (show / "tvshow.nfo").write_text(_DRIFTED_SHOW_SHEET)
    (show / "Saison 01" / "S01E01 - Pilot.nfo").write_text(
        '<episodedetails><title>Pilot</title><uniqueid type="tvdb" default="true">900003</uniqueid></episodedetails>'
    )
    for name in ("poster.jpg", "landscape.jpg", "season01-poster.jpg"):
        (show / name).write_bytes(b"image")


_SEARCH = "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed"
_TWO_SHOWS = [
    DecisionCandidate(provider="tvdb", provider_id=900010 + n, title="Show", year=2025, score=0.95) for n in (1, 2)
]


@pytest.mark.parametrize(
    "found",
    [
        pytest.param({"return_value": (None, [])}, id="nothing"),
        pytest.param({"side_effect": ConnectionError("down")}, id="no-answer"),
        pytest.param(
            {"return_value": (MatchResult(900011, "Show", 2025, 0.95, "tvdb"), _TWO_SHOWS)}, id="waits-for-a-decision"
        ),
    ],
)
def test_a_drifted_show_searched_in_vain_is_held_back_its_sheet_kept(
    test_config: Config, written: WrittenFiles, show: Path, mock_registry: ProviderRegistry, found: dict[str, Any]
) -> None:
    """Its complete former sheet in place, the batch would file it under the identity in doubt.

    The sheet is a person's: it is kept, byte for byte, under a name the verification does not read.
    """
    _wants_nothing_more(show)
    assert _filed(test_config) == ["Show (2025)"]

    with patch(_SEARCH, **found):
        result = _searcher(test_config, written, mock_registry).scrape_tvshow(show)

    assert result.action in {"skipped_low_confidence", "error", "queued_for_decision"}
    assert _filed(test_config) == []
    assert (show / "tvshow.nfo.former").read_text() == _DRIFTED_SHOW_SHEET


@pytest.mark.parametrize(
    "sheet",
    [
        pytest.param("<movie><title>Film</title><year>2025</year></movie>", id="no-id"),
        pytest.param(_FILM_SHEET.replace("900001", "0"), id="placeholder-id"),
        pytest.param(None, id="absent"),
    ],
)
def test_a_film_searched_in_vain_is_held_back(
    test_config: Config, written: WrittenFiles, film: Path, mock_registry: ProviderRegistry, sheet: str | None
) -> None:
    """A film is searched again only when its own sheet names no medium, or is absent: neither is ever filed."""
    (film / "Film-landscape.jpg").write_bytes(b"image")
    (film / "Film.nfo").write_text(_FILM_SHEET)
    assert _filed(test_config) == ["Film (2025)"]
    (film / "Film.nfo").unlink()
    if sheet is not None:
        (film / "Film.nfo").write_text(sheet)
    (film / "another.nfo").write_text(_FILM_SHEET)

    with patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(None, [])):
        result = _searcher(test_config, written, mock_registry).scrape_movie(film)

    assert result.action == "skipped_low_confidence"
    assert _filed(test_config) == []


def test_a_sheet_set_aside_is_never_written_over(tmp_path: Path) -> None:
    """A show searched in vain twice keeps both sheets."""
    for text in ("first", "second"):
        (tmp_path / "tvshow.nfo").write_text(text)
        set_sheet_aside(tmp_path / "tvshow.nfo")

    assert [one.read_text() for one in sheets_aside(tmp_path)] == ["first", "second"]


def test_once_written_again_only_the_application_s_sheet_set_aside_goes(tmp_path: Path, written: WrittenFiles) -> None:
    """Ours goes, journaled first; a person's stays beside the new one."""
    journal = RecordingJournal()
    for text in (_SHOW_SHEET, "mine"):
        (tmp_path / "tvshow.nfo").write_text(text)
        if text != "mine":
            written.note(tmp_path / "tvshow.nfo")
        set_sheet_aside(tmp_path / "tvshow.nfo")

    remove_sheets_aside(written, tmp_path, journal)

    assert [one.read_text() for one in sheets_aside(tmp_path)] == ["mine"]
    assert [Path(str(one["path"])).name for one in journal.rows if str(one["detail"]).startswith(INTENT_PREFIX)] == [
        "tvshow.nfo.former"
    ]
