"""A media folder name never starts with a dot (row 789).

« .45 » (2006) was renamed « .45 (2006) »: a hidden folder, which the scraper's listing, the enforcer and
the dispatch all skip without a word, so the film stayed in the staging area unseen. The canonical name
loses its leading dots; a title made of dots alone names no folder and is refused, with the reason said.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from personalscraper.naming_patterns import PATTERNS
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.movie_service import MovieServiceMixin
from personalscraper.scraper.tv_service_write import TvServiceWriteMixin
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.text_utils import canonical_name, sanitize_filename


def test_the_canonical_folder_and_its_files_lose_the_leading_dot() -> None:
    """The folder and every file named after the medium start with the title's first real character."""
    assert PATTERNS.format("movie_dir", Title=".45", Year=2006) == "45 (2006)"
    assert PATTERNS.format("movie_nfo", Title=".45") == "45.nfo"
    assert PATTERNS.format("movie_poster", Title="...And Justice for All") == "And Justice for All-poster.jpg"
    assert PATTERNS.format_base_filename(Title=".45") == "45"


def test_a_dot_inside_a_name_is_kept() -> None:
    """Only the leading dots leave: a title's inner dots and an episode's name are untouched."""
    assert canonical_name("Mr. Nobody (2009)") == "Mr. Nobody (2009)"
    assert PATTERNS.format("movie_dir", Title="E.T.", Year=1982) == "E.T. (1982)"


def test_a_name_read_from_a_disk_keeps_its_dot() -> None:
    """The sanitizer applied to names found on a disk does not unhide a sidecar or a parked copy."""
    assert sanitize_filename(".plexmatch") == ".plexmatch"


def test_a_title_of_dots_alone_names_nothing() -> None:
    """A title made of dots and spaces gives the empty name the canonical rename refuses."""
    assert canonical_name("...") == ""
    assert canonical_name(" . .") == ""


def test_the_sorter_never_names_a_folder_with_a_leading_dot() -> None:
    """The sort's destination folder of a release titled with a leading dot is not hidden."""
    name = NameCleaner().clean_for_folder(".45.2006.1080p.BluRay.x264-GRP")

    assert not name.startswith(".")
    assert "45" in name


class _Service(MovieServiceMixin, TvServiceWriteMixin):
    """The two write-backs over a pattern set, with a title resolver that answers what it is given."""

    patterns = PATTERNS
    dry_run = False
    _journal = None

    def _resolve_title(self, api_title: str, _data: object, _kind: str) -> str:
        """Answer the provider's title as it is."""
        return api_title

    @staticmethod
    def _strip_trailing_year(title: str) -> str:
        """Answer the title as it is."""
        return title


def test_the_movie_write_back_refuses_a_title_of_dots(tmp_path: Path) -> None:
    """A film whose provider title is dots alone keeps its folder; the refusal is the item's error."""
    folder = tmp_path / "Unnamed (2031)"
    folder.mkdir()
    result = ScrapeResult(media_path=folder, media_type="movie")

    answered = _Service()._write_confirmed_movie(
        folder, SimpleNamespace(api_title="...", api_year=2031), {}, "Unnamed", 2031, result
    )

    assert answered.error is not None and "Rename refused" in answered.error
    assert [entry.name for entry in tmp_path.iterdir()] == ["Unnamed (2031)"]


def test_the_show_write_back_refuses_a_title_of_dots(tmp_path: Path) -> None:
    """A show whose resolved title is dots alone keeps its folder; the refusal is the item's error."""
    folder = tmp_path / "Unnamed"
    folder.mkdir()
    result = ScrapeResult(media_path=folder, media_type="tvshow")

    answered = _Service()._write_confirmed_show(
        folder,
        SimpleNamespace(api_title="...", api_year=2031),
        {},
        None,
        "...",
        "Unnamed",
        2031,
        result,
        drift_rescrape_episode_nfo=False,
    )

    assert answered.error is not None and "Rename refused" in answered.error
    assert [entry.name for entry in tmp_path.iterdir()] == ["Unnamed"]


def test_the_scraper_listing_sees_the_renamed_folder(tmp_path: Path) -> None:
    """A staged film titled with a leading dot is listed once canonically named; the hidden spelling is not."""
    movies = tmp_path / "movies"
    canonical = movies / PATTERNS.format("movie_dir", Title=".45", Year=2006)
    canonical.mkdir(parents=True)
    (movies / ".45 (2006)").mkdir()

    listed = sorted(d.name for d in movies.iterdir() if d.is_dir() and not d.name.startswith("."))

    assert listed == ["45 (2006)"]
