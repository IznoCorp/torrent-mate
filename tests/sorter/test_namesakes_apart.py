"""Two works of one title never share a staging folder; two spellings of one work go on sharing it.

The pairs were judged by hand, from what the works are, before the code was written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.namesakes import stated_years
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.matcher import find_matching_directory
from personalscraper.sorter.run import media_root_for, sort_one
from tests.fixtures.config import CANONICAL_STAGING_DIRS

#: The folder in place, the release that arrives, and whether they are one film.
_FILMS = [
    ("Kill Bill Volume 1 (2003)", "Kill.Bill.Volume.2.2004.MULTi.1080p.BluRay.x264-GRP", False),
    ("Kill Bill Volume 2 (2004)", "Kill.Bill.Volume.1.2003.MULTi.1080p.BluRay.x264-GRP", False),
    ("Kill Bill Volume 1 (2003)", "Kill.Bill.Vol.1.2003.MULTi.1080p.BluRay.x264-GRP", True),
    ("Kill Bill Volume 1 (2003)", "Kill.Bill.Vol.2.MULTi.1080p.BluRay.x264-GRP", False),
    ("Back to the Future Part II (1989)", "Back.to.the.Future.Part.III.1990.1080p.BluRay.x264-GRP", False),
    ("Back to the Future Part II (1989)", "Back.to.the.Future.Part.2.1989.1080p.BluRay.x264-GRP", True),
    (
        "Harry Potter and the Deathly Hallows Part 1 (2010)",
        "Harry.Potter.and.the.Deathly.Hallows.Part.2.2011.1080p.BluRay.x264-GRP",
        False,
    ),
    ("Dune (2021)", "Dune.Part.Two.2024.MULTi.1080p.WEB.H264-GRP", False),
    ("The Hunger Games Mockingjay Part 1 (2014)", "The.Hunger.Games.Mockingjay.2014.MULTi.1080p.WEB.H264-GRP", True),
    ("Dune (1984)", "Dune.2021.MULTi.1080p.WEB.H264-GRP", False),
    ("Rocky (1976)", "Rocky.II.1979.1080p.BluRay.x264-GRP", False),
    ("Blade Runner (1982)", "Blade.Runner.2049.2017.1080p.BluRay.x264-GRP", False),
    ("Heat (1995)", "Heat.1995.REMASTERED.1080p.BluRay.x264-GRP", True),
    ("The Grand Budapest Hotel (2014)", "The.Grand.Budapest.Hotel.2013.1080p.BluRay.x264-GRP", True),
    ("Heat (1995)", "Heat.1080p.BluRay.x264-GRP", True),
    ("2012 (2009)", "2012.2009.1080p.BluRay.x264-GRP", True),
]

#: The same for shows: what the staged folder holds, the episode that arrives, and whether they are one show.
_SHOWS = [
    ("Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.2023.S01E01.1080p.WEB.H264-GRP", False),
    ("Doctor.Who.2023.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP", False),
    ("Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.2005.S01E02.1080p.WEB.H264-GRP", True),
    ("Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.S01E02.1080p.WEB.H264-GRP", True),
    ("Doctor.Who.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.2005.S01E02.1080p.WEB.H264-GRP", True),
    ("Doctor.Who.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.S01E02.1080p.WEB.H264-GRP", True),
    ("Scrubs.2001.S01E01.1080p.WEB.H264-GRP", "Scrubs.2026.S01E01.1080p.WEB.H264-GRP", False),
    ("Scrubs.2001.S01E01.1080p.WEB.H264-GRP", "Scrubs.S01E02.1080p.WEB.H264-GRP", True),
    ("Catastrophe.2015.S01E01.1080p.WEB.H264-GRP", "Catastrophe.2016.S01E02.1080p.WEB.H264-GRP", True),
    ("Fargo.S01E01.1080p.WEB.H264-GRP", "Fargo.S02E01.1979.1080p.WEB.H264-GRP", True),
    ("Cosmos.1999.S01E01.1080p.WEB.H264-GRP", "Cosmos.1999.S01E02.1080p.WEB.H264-GRP", True),
    ("1923.S01E01.1080p.WEB.H264-GRP", "1923.S01E02.1080p.WEB.H264-GRP", True),
    ("Shogun.1980.S01.1080p.WEB.H264-GRP", "Shogun.2024.S01.1080p.WEB.H264-GRP", False),
    ("Shogun.2024.S01.1080p.WEB.H264-GRP", "Shogun.2024.S02.1080p.WEB.H264-GRP", True),
    ("Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.2005-2014.S01-S08.COMPLETE.1080p.WEB-GRP", True),
    ("Doctor.Who.2005-2014.S01-S08.COMPLETE.1080p.WEB-GRP", "Doctor.Who.2005.S09E01.1080p.WEB.H264-GRP", True),
    ("Doctor.Who.2023.S01E01.1080p.WEB.H264-GRP", "Doctor.Who.2005-2014.S01-S08.COMPLETE.1080p.WEB-GRP", False),
    ("Breaking.Bad.2008.S01E01.1080p.WEB.H264-GRP", "Breaking.Bad.2008-2013.S01-S05.1080p.BluRay-GRP", True),
    ("Breaking.Bad.S01E01.1080p.WEB.H264-GRP", "Breaking.Bad.2008-13.S01-S05.1080p.BluRay-GRP", True),
    ("Naruto.2002-2007.S01-S05.1080p.WEB.H264-GRP", "Naruto.2005.S03E01.1080p.WEB.H264-GRP", True),
]


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A configuration whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The configuration.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


class _Grabs:
    """A provenance registry that knows what some names were grabbed for."""

    def __init__(self, known: dict[str, MediaRef]) -> None:
        """Keep what each release was grabbed for.

        Args:
            known: By release name.
        """
        self._known = known
        self._at: dict[str, MediaRef] = {}

    def kinds_under(self, folder: str) -> frozenset[str]:
        """Every grab here is an episode's.

        Args:
            folder: Where.

        Returns:
            The kinds.
        """
        return frozenset({"episode"})

    def refs_under(self, folder: str) -> frozenset[MediaRef]:
        """The works a path holds.

        Args:
            folder: The path.

        Returns:
            Their ids.
        """
        held = {ref for at, ref in self._at.items() if at == folder}
        named = self._known.get(Path(folder).stem)
        return frozenset(held | ({named} if named is not None else set()))

    def move_path(self, old_path: str, new_path: str) -> None:
        """Follow a release into its folder.

        Args:
            old_path: Where it was.
            new_path: Where it is.
        """
        self._at[new_path] = self._known[Path(old_path).stem]


def _sort(config: Config, name: str, provenance: _Grabs | None = None) -> Path:
    """Put one release in the ingest and sort it.

    Args:
        config: The configuration.
        name: The release.
        provenance: What the grabs are known for.

    Returns:
        The media folder it went into.
    """
    item = config.paths.staging_dir / "097-TEMP" / f"{name}.mkv"
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_bytes(name.encode())
    result = sort_one(item, config, event_bus=EventBus(), provenance=provenance)  # type: ignore[arg-type]
    assert result.status == "moved", result.message
    return media_root_for(result.destination, config.paths.staging_dir)


@pytest.mark.parametrize(("folder", "arriving", "one_work"), _FILMS)
def test_a_film_joins_only_its_own_folder(config: Config, folder: str, arriving: str, one_work: bool) -> None:
    """A film's release finds the staged folder of the same film, never of another part or another year."""
    in_place = config.paths.staging_dir / "001-MOVIES" / folder
    in_place.mkdir(parents=True)

    assert (_sort(config, arriving) == in_place) is one_work


def test_an_undated_film_joins_neither_of_two_namesakes(config: Config) -> None:
    """Which of two staged films of one title it is of is not said: neither is given it."""
    for year in (1986, 1995):
        (config.paths.staging_dir / "001-MOVIES" / f"Heat ({year})").mkdir(parents=True)

    assert _sort(config, "Heat.1080p.BluRay.x264-GRP").name == "Heat"


def test_an_undated_film_joins_the_namesake_it_was_grabbed_for(config: Config) -> None:
    """Two staged films of one title, and the ids of the grab: they say which."""
    provenance = _Grabs(
        {
            "Heat.1986.1080p.BluRay.x264-GRP": MediaRef(tmdb_id=1),
            "Heat.1995.1080p.BluRay.x264-GRP": MediaRef(tmdb_id=2),
            "Heat.2160p.BluRay.x265-GRP": MediaRef(tmdb_id=2),
        }
    )
    _sort(config, "Heat.1986.1080p.BluRay.x264-GRP", provenance)
    wanted = _sort(config, "Heat.1995.1080p.BluRay.x264-GRP", provenance)

    assert _sort(config, "Heat.2160p.BluRay.x265-GRP", provenance) == wanted


@pytest.mark.parametrize(("first", "arriving", "one_work"), _SHOWS)
def test_an_episode_joins_only_its_own_show(config: Config, first: str, arriving: str, one_work: bool) -> None:
    """An episode finds the staged folder of the same show, never of its namesake."""
    in_place = _sort(config, first)

    assert (_sort(config, arriving) == in_place) is one_work


def test_an_undated_episode_joins_neither_of_two_namesakes(config: Config) -> None:
    """Which of two staged shows, each under its year, it is of is not said: neither is given it."""
    old = _sort(config, "Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP")
    in_place = old.rename(old.with_name("Doctor Who (2005)"))
    new = _sort(config, "Doctor.Who.2023.S01E01.1080p.WEB.H264-GRP")

    assert _sort(config, "Doctor.Who.S01E03.1080p.WEB.H264-GRP") not in (in_place, new)


def test_two_followed_shows_of_one_title_are_told_apart_by_their_ids(config: Config) -> None:
    """Neither release states a year: what each was grabbed for parts them, and joins the next of the same show."""
    old, new = MediaRef(tvdb_id=76156), MediaRef(tvdb_id=465690)
    grabs = _Grabs({"Scrubs.S01E01.OLD-GRP": old, "Scrubs.S01E01.NEW-GRP": new, "Scrubs.S01E02.OLD-GRP": old})

    first = _sort(config, "Scrubs.S01E01.OLD-GRP", grabs)
    second = _sort(config, "Scrubs.S01E01.NEW-GRP", grabs)

    assert first != second
    assert _sort(config, "Scrubs.S01E02.OLD-GRP", grabs) == first


def test_the_year_of_an_episode_put_in_its_season_is_read(config: Config) -> None:
    """The show waits for an answer: its file is in ``Saison 01`` under its own name, and still says 2005."""
    old = _sort(config, "Doctor.Who.2005.S01E01.1080p.WEB.H264-GRP")
    season = old / "Saison 01"
    season.mkdir()
    for one in old.glob("*.mkv"):
        one.rename(season / one.name)

    assert _sort(config, "Doctor.Who.2023.S01E01.1080p.WEB.H264-GRP") != old


def test_what_both_were_grabbed_for_comes_before_the_year(config: Config) -> None:
    """The season's year does not part a release from its own show's folder."""
    show = MediaRef(tvdb_id=255968)
    first, late = "Top.Chef.2010.S01E01.1080p.WEB-GRP", "Top.Chef.2025.S16E01.1080p.WEB-GRP"
    grabs = _Grabs({first: show, late: show})
    in_place = _sort(config, first, grabs)

    assert _sort(config, late, grabs) == in_place


@pytest.mark.parametrize(
    ("release", "years"),
    [
        ("Doctor.Who.S01E01", None),
        ("Doctor.Who.2005.S01E01", (2005, 2005)),
        ("Doctor.Who.2005-2014.S01-S08.COMPLETE", (2005, 2014)),
        ("Doctor Who (2005-2014) S01-S08", (2005, 2014)),
        ("Doctor Who 2005 - 2014 S01-S08", (2005, 2014)),
        ("Doctor.Who.2005\u20132014.S01-S08", (2005, 2014)),
        ("Doctor.Who.S01-S08.2005-2014.1080p", (2005, 2014)),
        ("Breaking.Bad.2008-13.S01-S05", (2008, 2013)),
        ("Chernobyl.S01.INTEGRALE.2019", (2019, 2019)),
        ("Top.Chef.2025.S16E01", (2025, 2025)),
        ("Fargo.S01E02.1979", None),
        ("1923.S01E01", None),
        ("Blade.Runner.2099.2026.S01E01", (2026, 2026)),
        ("The.Daily.Show.2025-10-12.S30E01", (2025, 2025)),
        ("The.Daily.Show.2005-10.S10E01", (2005, 2010)),
    ],
)
def test_the_years_a_release_states(release: str, years: tuple[int, int] | None) -> None:
    """Each shape a year takes in a show's release."""
    assert stated_years(release) == years


@pytest.mark.parametrize(
    ("release", "folder"),
    [
        ("Breaking.Bad.2008-2013.S01-S05.1080p.BluRay-GRP", "Breaking Bad"),
        ("Doctor Who (2005-2014) S01-S08 1080p", "Doctor Who"),
    ],
)
def test_a_run_of_years_leaves_none_in_the_folder(config: Config, release: str, folder: str) -> None:
    """One of the two years stayed in the title: the folder was « Breaking Bad 2008 »."""
    assert _sort(config, release).name == folder


@pytest.mark.parametrize(
    ("release", "folder"),
    [("Kill.Bill.Vol.2.MULTi.1080p.BluRay.x264-GRP", "2"), ("Dune.Part.Two.MULTi.1080p.WEB.H264-GRP", "2")],
)
def test_an_undated_part_keeps_its_number(release: str, folder: str) -> None:
    """Without it, the folder of the second film is searched as the first."""
    assert NameCleaner().clean_for_folder(release).endswith(folder)


def test_the_library_search_never_answers_another_part(tmp_path: Path) -> None:
    """The year that ends a name is the work's, whatever number its title holds."""
    held = tmp_path / "Belhousse 2022 (2023)"
    held.mkdir()

    assert find_matching_directory("Belhousse 2023 (2024)", [held]) is None
    assert find_matching_directory("Belhousse 2022 (2023)", [held]) == held
