"""Which uploads of a search are taken for the medium's trailer, on titles YouTube really answered."""

from __future__ import annotations

import pytest

from personalscraper.trailers.discovery.upload_judge import (
    MAX_UPLOADS,
    Upload,
    is_the_trailer,
    other_than_the_trailer,
    same_title,
    trailers_among,
)


@pytest.mark.parametrize(
    ("title", "titles", "year"),
    [
        ("Nathalie Granger, 1972, trailer", ["Nathalie Granger"], 1973),
        (
            "Un Homme qui dort de Georges Perec et Bernard Queysanne (1973) // La Bande Annonce",
            ["Un homme qui dort"],
            1974,
        ),
        ("THE MAN WHO SLEEPS TRAILER (1974)", ["Un homme qui dort", "The Man Who Sleeps"], 1974),
        ("MOULIN Bande Annonce (2026) Gilles Lellouche", ["Moulin"], 2026),
        ("Heat: Official Trailer (1995)", ["Heat"], 1995),
        ("Bande-annonce : L’Été dernier (2023)", ["L'été dernier"], 2023),
        ("Détruire, dit-elle | Bande annonce", ["Détruire dit-elle"], 1969),
        ("1917 - Official Trailer [HD] (2019)", ["1917"], 2019),
    ],
)
def test_the_medium_s_trailer_is_taken(title: str, titles: list[str], year: int) -> None:
    """The title stands whole, the year agrees, and it calls itself a trailer."""
    assert is_the_trailer(Upload("x", title, 110), titles, year)


@pytest.mark.parametrize(
    ("title", "titles", "year"),
    [
        # another film whose title begins with the same word, taken before this judge
        ("VINA: BEFORE 7 DAYS - Official Trailer (2024)", ["Vina"], 2025),
        ("Vina Before 7 Days Trailer 2025", ["Vina"], 2025),
        # another film of the same name, another year
        ("Heat (1986) Trailer", ["Heat"], 1995),
        # a short title with no year names no medium
        ("Convoy Trailer", ["Convoy"], 1978),
        # what is about the medium, and is not its trailer
        ("Le Camion (extrait) - Marguerite Duras", ["Le Camion"], 1977),
        ("Sorcerer (Modern Trailer) 1977", ["Sorcerer"], 1977),
        ("Dune (2021) Trailer Reaction", ["Dune"], 2021),
        ("Heat 1995 trailer review", ["Heat"], 1995),
        ("Dune (2021) fan made trailer", ["Dune"], 2021),
        ("Animat 'Un Homme Qui Dort' soundtrack trailer 1974", ["Un homme qui dort"], 1974),
        ('Michael Lonsdale dans "Détruire dit-elle" (1969)', ["Détruire dit-elle"], 1969),
        ("Bande-annonce de 1974 pour ABC : L'Homme qui valait trois milliards", ["Un homme qui dort"], 1974),
    ],
)
def test_another_upload_is_refused(title: str, titles: list[str], year: int) -> None:
    """A wrong trailer filed beside a medium is worse than none.

    Design: docs/reference/trailers.md#which-addresses-are-tried
    Contract: An upload found by the search is taken only when it is the medium's trailer.
    """
    assert not is_the_trailer(Upload("x", title, 110), titles, year)


@pytest.mark.parametrize(("duration", "taken"), [(None, False), (12, False), (20, True), (300, True), (6000, False)])
def test_it_lasts_what_a_trailer_lasts(duration: float | None, taken: bool) -> None:
    """A short, an excerpt or the whole film is no trailer; an unknown length proves nothing."""
    assert is_the_trailer(Upload("x", "Heat (1995) trailer", duration), ["Heat"], 1995) is taken


def test_a_season_must_be_named() -> None:
    """Another season's trailer is not this one's."""
    wanted = Upload("x", "Le Problème à 3 corps - Saison 2 | Bande-annonce officielle VF", 135)
    assert is_the_trailer(wanted, ["Le Problème à 3 corps"], 2024, season=2)
    assert not is_the_trailer(wanted, ["Le Problème à 3 corps"], 2024, season=1)


def test_the_very_year_comes_first_and_the_list_is_bounded() -> None:
    """Best first: those naming the medium's year, then YouTube's own order."""
    uploads = [Upload(str(n), "Le Grand Bleu trailer", 100) for n in range(4)]
    uploads.append(Upload("dated", "Le Grand Bleu 1988 trailer", 100))
    kept = trailers_among(uploads, ["Le Grand Bleu"], 1988)
    assert [upload.id for upload in kept] == ["dated", "0", "1"]
    assert len(kept) == MAX_UPLOADS


@pytest.mark.parametrize(
    ("title", "medium", "taken"),
    [
        ("Bande annonce - Nathalie Granger", "Nathalie Granger", True),
        ("Convoy Trailer", "Convoy", False),  # one word says too little, even alone
        ("Nathalie Granger (1984) trailer", "Nathalie Granger", False),
    ],
)
def test_two_words_do_without_a_year_when_no_other_medium_bears_them(title: str, medium: str, taken: bool) -> None:
    """A real trailer of « Nathalie Granger » (1973) names no year, and was refused."""
    upload = Upload("x", title, 109)
    assert is_the_trailer(upload, [medium], 1973, sole=True) is taken
    assert not is_the_trailer(upload, [medium], 1973)


def test_two_titles_are_compared_by_their_words() -> None:
    """Case, accents and marks do not count; a word more does."""
    assert same_title("Vase de Noces", "VASE DE NOCES !")
    assert not same_title("Swan Song", "Swan Song 2")


@pytest.mark.parametrize(
    ("title", "duration_s", "titles"),
    [
        ("\N{ROLLING ON THE FLOOR LAUGHING}" * 40, 27, ["Luxo Jr."]),
        ("Mark Kermode reviews Plan 9 from Outer Space (1958) | BFI Player", 205, ["Plan 9 from Outer Space"]),
        ("Dana Gould on PLAN 9 FROM OUTER SPACE", 176, ["Plan 9 from Outer Space"]),
        ("Un homme qui dort (1974)", 4665, ["Un homme qui dort"]),
        ("Alan Parker on Fame | TCM Interviews | TCM", 101, ["Fame"]),
        ('"Fame" Wins Original Song: 1981 Oscars', 193, ["Fame"]),
        ("Kenny Loggins - Footloose (Official Video)", 176, ["Footloose"]),
        ('Halloween / Featurette "Les Coulisses" [Au cinéma le 24 Octobre]', 61, ["Halloween"]),
        ("Cowboy Bebop - Opening | Tank!", 90, ["Cowboy Bebop"]),
        ("Alien : Covenant\xa0| Prologue : La Traversée", 165, ["Alien : Covenant"]),
        ("Dune - Trailer Reaction", 120, ["Dune"]),
    ],
)
def test_what_tmdb_lists_and_is_no_trailer(title: str, duration_s: float, titles: list[str]) -> None:
    """Real entries TMDB holds as « trailer » or « teaser », read on 2026-12-30 (the last one is made up)."""
    assert other_than_the_trailer(title, duration_s, titles) is not None


@pytest.mark.parametrize(
    ("title", "duration_s", "titles"),
    [
        ("Partly Cloudy - Trailer", 93, ["Passages nuageux"]),
        ("ONE DEADLY SUMMER - Trailer", 152, ["L'Été meurtrier"]),
        ("NOSFERATU HD Restoration 2013 Theatrical Trailer (Masters of Cinema)", 109, ["Nosferatu le vampire"]),
        ("New trailer for Akira Kurosawa's Rashomon - back in cinemas from 6 January 2023 | BFI", 92, ["Rashomon"]),
        ("Qui a tué Bambi ?", 119, ["Qui a tué Bambi ?"]),
        ("Rebelle (War Witch)", 106, ["Rebelle"]),
        ("La Cicatrice intérieure - Philippe Garrel", 93, ["La Cicatrice intérieure"]),
        ("Mortelle Adèle sur Gulli", 45, ["Mortelle Adèle"]),
        ("Le jeu de la dame | Date de lancement VOSTFR | Netflix France", 48, ["Le Jeu de la dame"]),
        ("The Game - bande-annonce", 120, ["The Game"]),
        ("YANNICK - Teaser 3", 32, ["Yannick"]),
        ("The Rules of the Game (1939) Trailer", 170, ["La Règle du jeu"]),
        ("Scenes from a Marriage - Trailer", 95, ["Scènes de la vie conjugale", "Scener ur ett äktenskap"]),
        ("Making a Murderer | Trailer", 120, ["Un coupable idéal"]),
        ("Popiół i diament - zwiastun", 90, ["Cendres et diamant"]),
        ("映画『羅生門』予告編", 100, ["Rashomon"]),
        ("기생충 메인 예고편", 110, ["Parasite"]),
        ("《英雄》预告片", 120, ["Hero"]),
        ("Сталкер — трейлер", 130, ["Stalker"]),
        ("Κυνόδοντας - Τρέιλερ", 90, ["Canine"]),
        ("فروشنده - تريلر", 90, ["Le Client"]),
        ("Das Boot – Kinotrailer deutsch", 90, ["Le Bateau"]),
        ("Any trailer", None, ["Another title"]),
    ],
)
def test_what_tmdb_lists_and_is_a_trailer(title: str, duration_s: float | None, titles: list[str]) -> None:
    """Real ones, kept whatever their language, their year or the words they lack (the last one is made up)."""
    assert other_than_the_trailer(title, duration_s, titles) is None


def test_an_excerpt_said_in_another_language_is_no_trailer() -> None:
    """« La Luna - Trecho do novo curta » is thirty seconds of the film in Portuguese."""
    title = "La Luna - Trecho do novo curta da Pixar - Disney Mania"
    assert other_than_the_trailer(title, 30, ["La luna"]) is not None
