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
        ("OSS.117.Rio.ne.repond.plus.MULTi.VFF.1080p.BluRay.x264-GRP", "OSS 117 Rio ne repond plus"),
        ("OSS.117.Lost.in.Rio.2009.MULTi.1080p.WEB.x264-GRP", "OSS 117 Lost in Rio (2009)"),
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
    "raw,folder,cleaned",
    [
        ("Dexter.S01.2006.MULTi.1080p.BluRay.x265-GRP", "Dexter (2006)", "Dexter S01"),
        ("Breaking.Bad.S01E01.2008.MULTi.1080p.BluRay.x264-GRP", "Breaking Bad (2008)", "Breaking Bad S01E01"),
        ("The.Office.US.S02.2005.MULTi.1080p.WEB.x264-GRP", "The Office (2005)", "The Office S02"),
        ("Show.Name.Saison.2.2020.MULTi.1080p.WEB.x264-GRP", "Show Name (2020)", "Show Name S02"),
        ("Show.Name.1x02.2020.MULTi.1080p.WEB.x264-GRP", "Show Name (2020)", "Show Name S01E02"),
    ],
)
def test_a_season_marker_before_the_year_ends_the_title_whole(
    cleaner: NameCleaner, raw: str, folder: str, cleaned: str
) -> None:
    """The marker leaves with its letter: guessit's season match is the digits, the « S » stands before it.

    A title cut at the digits kept a stray « S », and the show's staging folder (built from ``clean``
    minus its season token) named another show.
    """
    assert cleaner.clean_for_folder(raw) == folder
    assert cleaner.clean(raw) == cleaned


def test_an_episode_marker_alone_before_the_year_is_not_a_title_word(cleaner: NameCleaner) -> None:
    """« E02 » standing before the year is the episode, never a word of the show's title."""
    assert cleaner.clean_for_folder("Show.Name.E02.2020.MULTi.1080p.WEB.x264-GRP") == "Show Name (2020)"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Inception.PROPER.2010.1080p.BluRay.x264-GRP", "Inception (2010)"),
        ("The.Batman.REPACK.2022.1080p.BluRay.x264-GRP", "The Batman (2022)"),
        (
            "The.Lord.of.the.Rings.The.Fellowship.of.the.Ring.EXTENDED.2001.1080p.BluRay.x264-GRP",
            "The Lord of the Rings The Fellowship of the Ring (2001)",
        ),
        ("Gladiator.EXTENDED.REMASTERED.2000.1080p.BluRay.x264-GRP", "Gladiator (2000)"),
        ("Amadeus.Directors.Cut.1984.1080p.BluRay.x264-GRP", "Amadeus (1984)"),
        ("Die.Hard.UNRATED.1988.1080p.BluRay.x264-GRP", "Die Hard (1988)"),
        ("Avatar.3D.2009.1080p.BluRay.x264-GRP", "Avatar (2009)"),
        ("Le.Diner.de.Cons.FRENCH.1998.1080p.BluRay.x264-GRP", "Le Diner de Cons (1998)"),
        ("Some.Film.VF.2010.1080p.BluRay.x264-GRP", "Some Film (2010)"),
        ("Some.Film.FR.EN.2010.1080p.BluRay.x264-GRP", "Some Film (2010)"),
        ("Some.Film.DC.2010.1080p.BluRay.x264-GRP", "Some Film (2010)"),
        ("Some.Film.HDR.2010.2160p.BluRay.x265-GRP", "Some Film (2010)"),
        ("Some.Film.HDLight.2010.1080p.x264-GRP", "Some Film (2010)"),
        ("Some.Film.iNTERNAL.2010.1080p.BluRay.x264-GRP", "Some Film (2010)"),
        ("Some.Film.LiMiTED.2010.1080p.BluRay.x264-GRP", "Some Film (2010)"),
        ("Some.Film.HDCAM.2010.x264-GRP", "Some Film (2010)"),
        ("Some.Film.TS.2010.x264-GRP", "Some Film (2010)"),
        ("Some.Film.DVDRIP.2010.XviD-GRP", "Some Film (2010)"),
        ("Some.Film.BluRay.2010.1080p.x264-GRP", "Some Film (2010)"),
        ("Some.Film.COMPLETE.BLURAY.2010-GRP", "Some Film (2010)"),
    ],
)
def test_a_release_tag_before_the_year_is_not_a_title_word(cleaner: NameCleaner, raw: str, expected: str) -> None:
    """An edition, a source, a repack or a language written as a tag leaves, wherever the year stands.

    Only the words guessit files under a key a title word can hide in (a language, a release group, a
    volume, an alternative title) are given back to the title, and only written as words: « English »
    of « Broken English » stays, « FRENCH » of a release leaves.
    """
    assert cleaner.clean_for_folder(raw) == expected


@pytest.mark.parametrize(
    "raw,folder,cleaned",
    [
        ("www.Torrent9.uno - Some Film 2020 FRENCH 1080p WEB x264", "Some Film (2020)", "Some Film"),
        ("www.Torrent9.uno.Inception.FRENCH.DVDRIP.XviD", "Inception", "Inception"),
        ("S01E02.Pilot.1080p.WEB.mkv", "Pilot", "Pilot S01E02"),
        ("S01E02 - Pilot.mkv", "Pilot", "Pilot S01E02"),
        ("1x02.Pilot.720p.mkv", "Pilot", "Pilot S01E02"),
    ],
)
def test_a_site_or_an_episode_marker_opening_a_name_is_not_a_title_word(
    cleaner: NameCleaner, raw: str, folder: str, cleaned: str
) -> None:
    """What a name opens with is put back into its title only when it can be a title word.

    The scrape reads ``clean`` of an episode file to recover a show's title: a site prefix or the
    episode's own marker in it names no show.
    """
    assert cleaner.clean_for_folder(raw) == folder
    assert cleaner.clean(raw) == cleaned


@pytest.mark.parametrize(
    "raw,folder,cleaned",
    [
        # A season numbered by its year: the « year » is the marker's own number and cuts nothing.
        ("Top Chef - S2024E05 - Cinq.mkv", "Top Chef (2024)", "Top Chef S2024E05"),
        ("Show.S1946E14E15.1080p.mkv", "Show (1946)", "Show S1946E14"),
        ("S1946E14 - Invented Title.mkv", "Invented Title (1946)", "Invented Title S1946E14"),
        # A double episode opening a name: its second number belongs to the marker.
        ("S09E23-24 - Finale.mkv", "Finale", "Finale S09E23"),
        # A group in brackets opening a name, with or without a year.
        ("[Grp] Show - 1x04 [1080p].mkv", "Show", "Show S01E04"),
        # A disc number, a release group written as one word, a sound format after the title.
        ("Some.Film.CD1.2010.DVDRip.XviD-GRP", "Some Film (2010)", "Some Film"),
        ("Some Film 7 1 somegroup (2025).nfo", "Some Film (2025)", "Some Film"),
        ("Some.Film.Atmos.2010.1080p.BluRay.x264-GRP", "Some Film (2010)", "Some Film"),
    ],
)
def test_what_guessit_read_right_stays_as_it_read_it(cleaner: NameCleaner, raw: str, folder: str, cleaned: str) -> None:
    """Giving its words back to a title takes nothing a release wrote around it into that title."""
    assert cleaner.clean_for_folder(raw) == folder
    assert cleaner.clean(raw) == cleaned


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Cam.2018.FRENCH.1080p.BluRay.x264-GRP.mkv", "Cam (2018)"),
        ("Dark.Web.2019.MULTi.1080p.WEB.x264-GRP", "Dark Web (2019)"),
        ("1923.S02.MULTi.1080p.WEB.x264-GRP", "1923"),
    ],
)
def test_a_word_guessit_reads_as_a_source_is_a_title_word_when_written_as_one(
    cleaner: NameCleaner, raw: str, expected: str
) -> None:
    """« Cam » and « Dark Web » are films: a source written as a word before the year is in the title."""
    assert cleaner.clean_for_folder(raw) == expected


@pytest.mark.parametrize(
    "name",
    [
        "OSS 117 Alerte rouge en Afrique noire (2021)",
        "Mulan 2 (la mission de l'Empereur) (2004)",
        "South Park (Not Suitable for Children) (2023)",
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


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Matrix.1999-2003.Trilogy.1080p.BluRay-GRP", "Matrix (2003)"),
        ("Matrix.Trilogy.1999-2003.MULTi.1080p", "Matrix Trilogy (2003)"),
    ],
)
def test_a_run_of_years_gives_one_year(cleaner: NameCleaner, raw: str, expected: str) -> None:
    """A name stating a run of years, with no season, takes its last: guessit answers the two as a list."""
    assert cleaner.clean_for_folder(raw) == expected
    assert cleaner.extract_year(raw) == 2003
