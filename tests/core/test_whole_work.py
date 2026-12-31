"""Which arriving videos are the whole of their work: forty names judged by hand, before the code."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.core.whole_work import (
    WHOLE_EPISODE,
    WHOLE_FILM,
    Doubt,
    Piece,
    Said,
    after_year,
    complete_parts,
    doubt_of,
    is_piece,
    part_suffix,
    parts_said,
    said_by,
    same_parts,
)

#: Name, titles, year, runtime (the provider's, minutes), length, and what it is: ``None`` for the whole film.
FILMS: list[tuple[str, tuple[str, ...], int, int | None, float | None, Piece | None]] = [
    ("1917.2019.BONUS.MULTi.1080p.BluRay.x264-LOST", ("1917",), 2019, 119, 25, Piece.BONUS),
    ("1917.2019.MULTi.1080p.BluRay.x264-LOST", ("1917",), 2019, 119, 119, None),
    ("Parasite.2019.Making.Of.VOSTFR.1080p.WEB", ("Parasite", "기생충"), 2019, 133, 30, Piece.BONUS),
    ("Toy.Story.1995.TRAILER.1080p.WEB.H264-FW", ("Toy Story",), 1995, 81, 2, Piece.BONUS),
    ("Amadeus.1984.FRENCH.DVDRip.XviD-UTT.CD1", ("Amadeus",), 1984, 160, 80, Piece.PART),
    ("amadeus-utt-cd2", ("Amadeus",), 1984, 160, 80, Piece.PART),
    ("Alien.1979.Scènes.Coupées.FRENCH.DVDRip", ("Alien",), 1979, 117, 12, Piece.BONUS),  # french-ok: release titles
    ("Alien.1979.Bande-Annonce.VF.1080p", ("Alien",), 1979, 117, 2, Piece.BONUS),  # french-ok: release titles
    ("Heat.1995.Behind.the.Scenes.1080p", ("Heat",), 1995, 170, None, Piece.BONUS),
    ("Heat.1995.MULTi.1080p.BluRay.BONUS-GRP", ("Heat",), 1995, 170, 171, None),
    ("Heat.1995.MULTi.1080p.BluRay.BONUS-PAL", ("Heat",), 1995, 170, 163, None),
    ("The.Interview.2014.MULTi.1080p.BluRay", ("L'Interview qui tue !", "The Interview"), 2014, 112, 112, None),
    ("The.Making.Of.Dunkirk.2017.1080p.WEB", ("The Making Of Dunkirk",), 2017, 50, 50, None),
    ("Kill.Bill.Vol.1.2003.MULTi.1080p", ("Kill Bill : Volume 1",), 2003, 111, 111, None),
    ("Dune.Part.One.2021.MULTi.2160p.WEB", ("Dune : Première partie", "Dune"), 2021, 155, 155, None),
    ("Dune.2021.Part.One.2160p.WEB", ("Dune : Première partie", "Dune"), 2021, 155, None, None),
    (
        "Harry.Potter.Et.Les.Reliques.De.La.Mort.Partie.1.MULTi.1080p",  # french-ok: release titles
        ("Harry Potter et les Reliques de la mort : 1ère partie",),
        2010,
        146,
        None,
        None,
    ),
    ("Extras.2001.1080p.WEB", ("Extras",), 2001, 90, 90, None),
    ("Sample.2019.1080p.WEB", ("Sample",), 2019, 90, 90, None),
    ("Trailer.Park.Boys.The.Movie.2006.DVDRip", ("Trailer Park Boys: The Movie",), 2006, 95, 95, None),
    ("The.Lord.of.the.Rings.2001.EXTENDED.1080p", ("The Lord of the Rings",), 2001, 179, 228, None),
    ("Blade.Runner.2049.2017.DVD9.MULTi", ("Blade Runner 2049",), 2017, 164, 164, None),
    ("2012.2009.MULTi.1080p.BluRay", ("2012",), 2009, 158, None, None),
    ("The.Odyssey.The.Making.of.an.Epic.2026.1080p.WEB.h264-EDITH", ("The Odyssey",), 2026, 172, 58, Piece.BONUS),
    ("Your.Name.2016.BONUS.MULTI.VFF.1080p.BluRay.HDLight", ("Your Name.",), 2016, 106, 106, None),
    ("Dune.Premiere.Partie.2021.BONUS.VOSTFR.1080p.BluRay-ZEKEY", ("Dune",), 2021, 155, 70, Piece.BONUS),
    ("Film.2019.MULTi.1080p.BluRay.+.BONUS-GRP", ("Film",), 2019, None, None, None),
    ("1917.CD1.2019", ("1917",), 2019, 119, 60, Piece.PART),
    ("1917.CD1.2019", ("1917",), 2019, None, None, Piece.PART),
    ("Amadeus.Part.1.1984.DVDRip", ("Amadeus",), 1984, 160, 80, Piece.PART),
    ("Dune.Part.One.2021.2160p.WEB", ("Dune",), 2021, None, 155, None),
    ("Nymphomaniac.2013.1of2.1080p", ("Nymphomaniac",), 2013, None, 117, Piece.PART),
]

#: What follows the episode's number, the episode's titles, runtime, length, and what it is.
EPISODES: list[tuple[str, tuple[str, ...], int | None, float | None, Piece | None]] = [
    (".Part.1.1080p.WEB", ("Episode 1",), 60, 28, Piece.PART),
    (".Part.1.1080p.WEB", ("Episode 1 (bis)",), None, None, Piece.PART),
    (".Part.1.1080p.WEB", ("Part 1",), None, None, None),
    (".Part.One.1080p.WEB", ("Partie 1",), None, None, None),  # french-ok: provider's title
    (".Partie.III.MULTi", ("Part Three",), None, None, None),  # french-ok: release titles
    (".Klumageddon.Part.2.DVDRip", ("Klumageddon (2)",), None, None, None),
    (".Part.1.1080p.WEB", ("Une aube nouvelle",), 60, 57, None),  # french-ok: provider's title
    (".Behind.the.Scenes.1080p", ("Secrets",), 51, 8, Piece.BONUS),
    (".The.Interview.MULTi.AD.1080p.WEB", ("The Interview",), None, None, None),
    (".The.Interview.MULTi.AD.1080p.WEB", ("L'entretien",), 45, 42, None),  # french-ok: provider's title
    (".The.Interview.1080p.WEB", ("L'entretien",), 60, 42, None),  # french-ok: provider's title
    (".Part.1.1080p.WEB", ("Une aube nouvelle",), 60, 42, None),  # french-ok: provider's title
    (".BONUS.1080p.WEB", ("Une aube nouvelle",), 60, 42, Piece.BONUS),  # french-ok: provider's title
    (".Making.Of.VOSTFR.1080p.WEB", ("Dollar Store",), 48, 12, Piece.BONUS),
    (".BONUS.VOSTFR.1080p.BluRay", ("Que la terre s'ouvre !",), 62, 6, Piece.BONUS),  # french-ok: provider's title
    (".Gag.Reel.1080p", ("Pilot",), 22, 5, Piece.BONUS),
    (".Prout.l'extra-terrestre.MULTi", ("Autre",), None, None, None),  # french-ok: release titles
    (".MULTi.1080p.BluRay.DTS.5.1.x264-GRP", ("Secrets",), 51, 51, None),
    (".The.Partisans.1080p", ("Partisans",), None, None, None),
    (".Bonus.VOSTFR", ("Un bonus d'empathie",), None, None, None),  # french-ok: provider's title
    (".Part.2.of.3.HDTV", ("The Wild Wales (Part 2 of 3)",), None, None, None),
]


@pytest.mark.parametrize(("name", "titles", "year", "runtime", "minutes", "expected"), FILMS)
def test_a_film_is_a_piece_only_when_its_name_and_its_length_say_so(
    name: str, titles: tuple[str, ...], year: int, runtime: int | None, minutes: float | None, expected: Piece | None
) -> None:
    """The words after the year, less the titles', then the length."""
    said = said_by(after_year(name, [year]), titles, film=name)
    kind = said.kind if said is not None and is_piece(said, minutes, runtime, WHOLE_FILM) else None
    assert kind is expected


@pytest.mark.parametrize(("rest", "titles", "runtime", "minutes", "expected"), EPISODES)
def test_an_episode_is_a_piece_only_when_its_name_and_its_length_say_so(
    rest: str, titles: tuple[str, ...], runtime: int | None, minutes: float | None, expected: Piece | None
) -> None:
    """The words after its number, less its titles', then the length."""
    said = said_by(rest, titles)
    kind = said.kind if said is not None and is_piece(said, minutes, runtime, WHOLE_EPISODE) else None
    assert kind is expected


@pytest.mark.parametrize(
    ("new", "held", "runtime", "expected"),
    [
        (25, 119, 119, Doubt.SHORTER),  # a bonus under the film's own name
        (80, 160, None, Doubt.SHORTER),  # one disc of two
        (114, 119, 119, None),  # a PAL speed-up
        (178, 228, 179, None),  # the theatrical cut after the extended one
        (149, 293, 149, None),  # « Das Boot » after its series cut
        (228, 178, 179, None),  # a longer cut
        (22, 48, None, Doubt.SHORTER),  # one half of a double under one number
        (None, 119, 119, Doubt.ARRIVAL_UNREAD),  # no ffprobe, or a slow disk
        (0, 119, 119, Doubt.ARRIVAL_UNREAD),  # no video, or cut before its end
        (0, 0, None, Doubt.ARRIVAL_UNREAD),
        (None, None, None, Doubt.ARRIVAL_UNREAD),
        (90, None, None, Doubt.HELD_UNREAD),  # our failure says nothing of the copy held
        (110, None, 119, None),  # ... the runtime does
        (25, None, 119, Doubt.SHORTER),
        (86, None, 120, None),  # a stand-up whose runtime is a placeholder
        (90, 0, None, None),  # the copy held is no readable video
        (25, 0, 119, Doubt.SHORTER),
    ],
)
def test_a_video_takes_no_place_on_a_doubt(
    new: float | None, held: float | None, runtime: float | None, expected: Doubt | None
) -> None:
    """Compared to the copy held and to the runtime: both must say that it is short; a length unread says nothing."""
    assert doubt_of(new, held, runtime) is expected


def test_two_parts_are_no_whole_when_one_is_cut_off() -> None:
    """Disc 1 whole and disc 2 stopped at 35 minutes of 80: added up, 0.72 of the film."""
    assert doubt_of(115, 160, 160, parts=True) is Doubt.SHORTER
    assert doubt_of(154, 160, 160, parts=True) is None


def test_parts_make_a_work_only_when_all_are_there() -> None:
    """Numbered from 1, none missing nor twice, as long together as the work."""
    one, two, three = Path("a"), Path("b"), Path("c")
    part = {number: Said(Piece.PART, number) for number in (1, 2, 3)}
    minutes: dict[Path, float | None] = {one: 80, two: 79, three: 80}
    assert complete_parts({two: part[2], one: part[1]}, minutes, 160, WHOLE_FILM) == [one, two]
    assert complete_parts({two: part[2], one: part[1]}, minutes, None, WHOLE_FILM) == [one, two]
    assert complete_parts({two: part[2], one: part[1]}, minutes, 240, WHOLE_FILM) is None
    assert complete_parts({one: part[1]}, minutes, 160, WHOLE_FILM) is None
    assert complete_parts({one: part[1], three: part[3]}, minutes, 160, WHOLE_FILM) is None
    assert complete_parts({one: part[1], two: part[1]}, minutes, 160, WHOLE_FILM) is None
    assert complete_parts({one: part[1], two: None}, minutes, 160, WHOLE_FILM) is None
    assert complete_parts({one: Said(Piece.PART, 1, 3), two: Said(Piece.PART, 2, 3)}, minutes, None, WHOLE_FILM) is None


def test_a_placed_part_is_told_from_a_title() -> None:
    """« Fary Hexagone-part1 » is a part, « Super Part 2 of 3 » alone is a title."""
    assert part_suffix("Fary Hexagone-part1") == "-part1"
    assert part_suffix("S01E23 - La guerre des ombres ! - pt2") == " - pt2"  # french-ok: a filed title
    assert part_suffix("Kill Bill Volume 1") is None
    assert same_parts(["Amadeus - cd2", "Amadeus - cd1"]) == "Amadeus"
    assert same_parts(["Amadeus - cd1"]) is None
    assert same_parts(["Amadeus - cd1", "Amadeus"]) is None
    assert same_parts(["Amadeus - cd1", "Amadeus - cd3"]) is None


@pytest.mark.parametrize(
    ("name", "parts"),
    [
        ("Kill.Bill.CD1", {1}),
        ("film_disc_2", {2}),
        ("Origines-part1", {1}),
        ("Film.pt.03.1080p", {3}),
        # Before, the clearing of a film's root knew a digit after « part » alone: the older of these was removed.
        ("Film.2019.Part.II", {2}),
        ("Film.2019.Partie.2", {2}),  # french-ok: a release's own word
        ("Film.2019.2of2", {2}),
        # What touches the number hides no part: each of these was read before, and its file kept.
        ("Film.2010.CD1of2", {1}),
        ("Film.part1of2", {1}),
        ("Film.2010.CD1a", {1}),
        ("Film.cd1x264", {1}),
        ("Film.part21", {21}),
        ("Film.2010CD1", {1}),
        ("Film.CD-_2", {2}),
        ("Film.2010.CD.II", {2}),
        ("Film.2010.Disc.Two", {2}),
        ("Film.2019.MULTi.1080p", set()),
        ("Participant.2019", set()),
        ("Film.2019.DVD9", set()),
    ],
)
def test_the_parts_a_name_says(name: str, parts: set[int]) -> None:
    """One reading for the clearing of a film's root, its subtitles and what is filed."""
    assert parts_said(name) == parts
