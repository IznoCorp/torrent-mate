"""The name cleaner never drops a word that belongs to the title (row 699).

guessit files a title's own words under other keys: « Volume 1 » is a volume, « Rio ne répond plus » an
alternative title, « En » a language, « Episodes » an episode detail, « Dolby Atmos » an audio codec,
« Afrique noire » a release group. The staging rename then built its folder from the title key alone,
and a cut title can be scraped to ANOTHER film, whose library folder a film's dispatch replaces.

The names are real: the library folders of the dev instance and of the tests' corpus, written as a
release names them. Every word standing before the release year belongs to the title; a name with no
year keeps the words it starts with.
"""

from pathlib import Path

import pytest

from personalscraper.process.reclean import reclean_folder
from personalscraper.sorter.cleaner import NameCleaner
from tests._destruction_journal import RecordingJournal


@pytest.fixture
def cleaner() -> NameCleaner:
    """Provide a NameCleaner instance."""
    return NameCleaner()


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Kill.Bill.Volume.1.2003.MULTi.1080p.BluRay.x264-GRP", "Kill Bill Volume 1 (2003)"),
        ("Les.Gardiens.de.la.Galaxie.Volume.3.2023.MULTi.1080p.WEB-GRP", "Les Gardiens de la Galaxie Volume 3 (2023)"),
        ("OSS.117.Rio.ne.répond.plus.2009.MULTi.1080p.WEB.x264-GRP", "OSS 117 Rio ne répond plus (2009)"),
        (
            "OSS.117.Alerte.rouge.en.Afrique.noire.2021.MULTi.1080p.WEB.x264-GRP",
            "OSS 117 Alerte rouge en Afrique noire (2021)",
        ),
        ("En.plein.vol.2024.MULTi.1080p.WEB.x264-GRP", "En plein vol (2024)"),
        ("Episodes.2011.MULTi.1080p.WEB.x264-GRP", "Episodes (2011)"),
        ("Kaamelott.-.Premier.volet.2021.MULTi.1080p.WEB.x264-GRP", "Kaamelott - Premier volet (2021)"),
        ("Les.Simpson.-.Le.film.2007.MULTi.1080p.WEB.x264-GRP", "Les Simpson - Le film (2007)"),
        ("Orwell.2+2=5.2025.MULTi.1080p.WEB.x264-GRP", "Orwell 2+2=5 (2025)"),
        ("Broken.English.2007.MULTi.1080p.WEB.x264-GRP", "Broken English (2007)"),
    ],
)
def test_every_word_before_the_release_year_is_kept(cleaner: NameCleaner, raw: str, expected: str) -> None:
    """A release of a real title is cleaned to that title, whole, and its year."""
    assert cleaner.clean_for_folder(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Dolby.Atmos.Demo.1080p.x264-GRP", "Dolby Atmos Demo"),
        ("En.plein.vol.MULTi.1080p.WEB.x264-GRP", "En plein vol"),
    ],
)
def test_a_name_with_no_year_keeps_the_words_it_starts_with(cleaner: NameCleaner, raw: str, expected: str) -> None:
    """A sound-format word or a language word opening the name is a title word."""
    assert cleaner.clean_for_folder(raw) == expected


def test_a_name_made_of_a_year_and_a_source_keeps_the_year_as_its_title(cleaner: NameCleaner) -> None:
    """« 2012 » released with no year of its own is the film « 2012 », never a folder named « (2012) »."""
    assert cleaner.clean_for_folder("2012.BluRay.1080p.x264-GRP") == "2012"
    assert cleaner.extract_year("2012.BluRay.1080p.x264-GRP") is None


@pytest.mark.parametrize(
    "raw,expected",
    [
        # What the cleaner already did right stays as it was.
        ("Dune.Part.Two.2024.MULTi.1080p.BluRay.x264-GRP", "Dune Part Two (2024)"),
        ("Blade.Runner.2049.2017.MULTi.1080p.BluRay.x264-GRP", "Blade Runner 2049 (2017)"),
        ("The.Matrix.1999.1080p.BluRay.x264-GRP", "The Matrix (1999)"),
        ("[Grp] Some Show (2020) [1080p]", "Some Show (2020)"),
    ],
)
def test_release_debris_still_leaves(cleaner: NameCleaner, raw: str, expected: str) -> None:
    """The year, the tags after it and a group in brackets before the title are not title words."""
    assert cleaner.clean_for_folder(raw) == expected


@pytest.mark.parametrize(
    "name",
    [
        "OSS 117 Alerte rouge en Afrique noire (2021)",
        "Mulan 2 (la mission de l'Empereur) (2004)",
        "South Park (Ne convient pas aux enfants) (2023)",
        "Casting(s) (2013)",
    ],
)
def test_the_staging_rename_leaves_a_filed_name_whole(tmp_path: Path, cleaner: NameCleaner, name: str) -> None:
    """A staged folder already named as its library folder is not renamed to a cut title.

    The pollution check flags these names (guessit reads a release group or an alternative title in
    them); the rename it triggered cut them to « OSS 117 (2021) », « Mulan 2 (2004) », « South Park
    (2023) » and « Casting (2013) ».
    """
    folder = tmp_path / name
    folder.mkdir()
    (folder / "film.mkv").write_bytes(b"x")

    result = reclean_folder(folder, cleaner, journal=RecordingJournal(), media_type="movie")

    assert result.folder == folder
    assert folder.is_dir()
    assert sorted(child.name for child in tmp_path.iterdir()) == [name]
    assert result.report.renames == {}
