"""A film's search never takes another film: another year, another part of its saga, a film not out.

Seen on the preprod (2026-12-23): the request for « Avatar 5 » (announced for 2031) took a release of
« Avatar » (2009), at the cost of the operator's ratio. The follow held no year then, and
the title guard let a release leave a word out. Every way in goes through the same chain: the scheduled
search and a search asked by hand (:meth:`AcquisitionService.run_search`), the scheduled grab and a
release picked by hand (:meth:`AcquisitionService.run`), and the list a pick is made from
(:class:`ReleaseReads`). These tests drive the real matcher over real release names, the real orchestrator
and a real store; the tracker registry and the provider read are fakes.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_orchestrator_resolvers
from personalscraper.acquire._filters import other_film_named
from personalscraper.acquire.domain import FollowedSeries, WantedCandidate, WantedItem
from personalscraper.acquire.film_release import release_can_exist
from personalscraper.acquire.orchestrator import GrabOrchestrator, filter_to_movie
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.app.acquisition.releases import ReleaseReads
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

#: The release the preprod took for « Avatar 5 », word for word.
TAKEN = "Avatar.2009.Extended.Collector's.Edition.BluRay.1080p.DTS-HD.MA.5.1.AVC.HYBRID.REMUX-FraMeSToR"
#: The other candidates its search kept: the films of 2009, 2022 and 2025.
KEPT_THEN = [
    TAKEN,
    "Avatar (2009) Extended Collector's Edition (1080p BDRip x265 10bit DTS-HD MA 5.1 - WEM)[TAoE]",
    "Avatar- Fire and Ash 2025 2160p iT WEB-DL DDP 5.1 Atmos DV HDR10 H.265-BYNDR",
    "Avatar- The Way of Water 2022 2160p UHD BluRay DD 5.1 HDR x265-Rob74",
    "Avatar.2009.Extended.1080p.(Multi).BluRay.HEVC.x265.5.1.BONE",
]
_REF = MediaRef(tmdb_id=393209)
_TODAY = date(2026, 12, 27)
#: Noon of :data:`_TODAY`.
_NOW = 1_798_369_200

DUNE_2 = ["Dune : Deuxième partie", "Dune: Part Two"]  # french-ok: a French title the matcher reads
HARRY_1 = [
    "Harry Potter et les reliques de la mort : 1ère partie",  # french-ok: a French title the matcher reads
    "Harry Potter and the Deathly Hallows: Part 1",
]
HARRY_2 = [
    "Harry Potter et les reliques de la mort : 2ème partie",  # french-ok: a French title the matcher reads
    "Harry Potter and the Deathly Hallows: Part 2",
]
KILL_BILL_2 = ["Kill Bill : Volume 2", "Kill Bill: Vol. 2"]
WICKED_2 = ["Wicked : Partie II", "Wicked: For Good"]
SPACE_ODYSSEY = [
    "2001 : L'Odyssée de l'espace",
    "2001: A Space Odyssey",
]  # french-ok: a French title the matcher reads
YUMA = ["3 h 10 pour Yuma", "3:10 to Yuma"]
TEN_THOUSAND = ["10 000", "10,000 BC"]
LEAGUES = [
    "20 000 lieues sous les mers",  # french-ok: a French title the matcher reads
    "20,000 Leagues Under the Sea",
]
AVATAR_3 = [
    "Avatar : De feu et de cendres",  # french-ok: a French title the matcher reads
    "Avatar: Fire and Ash",
]
PADDINGTON_3 = ["Paddington au Pérou", "Paddington in Peru"]  # french-ok: a French title the matcher reads
THE_GOOD = [
    "Le Bon, la Brute et le Truand",  # french-ok: a French title the matcher reads
    "Il buono, il brutto, il cattivo",
]


WICKED = ["Wicked", "Wicked"]
KAAMELOTT_1 = ["Kaamelott : Deuxième Volet, partie 1"] * 2  # french-ok: a French title the matcher reads
KAAMELOTT_2 = ["Kaamelott : Deuxième Volet, partie 2"] * 2  # french-ok: a French title the matcher reads
CITY_OF_GOD = ["La Cité de Dieu", "Cidade de Deus"]  # french-ok: a French title the matcher reads
OSS_3 = ["OSS 117 : Alerte rouge en Afrique noire"] * 2  # french-ok: a French title the matcher reads
MANOR = ["Le Manoir du diable"] * 2  # french-ok: a French title the matcher reads
ROGUE_ONE = ["Rogue One : A Star Wars Story", "Rogue One: A Star Wars Story"]


def _result(title: str, seeders: int = 50) -> TrackerResult:
    """A conforming French 1080p release of a fake tracker."""
    return TrackerResult(
        provider="c411",
        tracker_id=str(abs(hash(title))),
        title=title,
        size=ByteSize(5_000_000_000),
        seeders=seeders,
        leechers=0,
        resolution="1080p",
        info_hash=f"{abs(hash(title)):040x}"[:40],
        download_url="https://tracker.test/torrent/1",
        language="MULTI",
        tracker_language="FRENCH",
    )


def _kept(titles: list[str | None], year: int | None, release: str) -> bool:
    """Tell whether the real matcher keeps *release* for the film."""
    return filter_to_movie([_result(release)], titles, year) != []


# --- the matcher -----------------------------------------------------------------


@pytest.mark.parametrize("release", KEPT_THEN)
@pytest.mark.parametrize(("titles", "year"), [(["Avatar 5", "Avatar 5"], None), (["Avatar 5", None], 2031)])
def test_no_avatar_already_out_is_avatar_5(titles: list[str | None], year: int | None, release: str) -> None:
    """The releases the preprod's search kept for « Avatar 5 » are refused, its year known or not."""
    assert not _kept(titles, year, release)


@pytest.mark.parametrize(
    ("titles", "year", "release"),
    [
        # Another year.
        (["Dune", "Dune"], 2021, "Dune.1984.MULTi.1080p.BluRay"),
        (["Wicker", "Wicker"], 2026, "The.Wicker.Man.2006.1080p.BluRay"),
        # The part before or after, one year away: inside the tolerance the year is given.
        (DUNE_2, 2024, "Dune.Part.One.2023.MULTi.1080p"),
        (HARRY_2, 2011, "Harry.Potter.And.The.Deathly.Hallows.Part.1.2010.MULTi.1080p"),
        (HARRY_1, 2010, "Harry.Potter.And.The.Deathly.Hallows.Part.2.2011.MULTi.1080p"),
        (KILL_BILL_2, 2004, "Kill.Bill.Vol.1.2003.MULTi.1080p.BluRay"),
        (KILL_BILL_2, 2004, "Kill.Bill.Volume.1.2003.MULTi.1080p.BluRay"),
        (["Kill Bill : Volume 1", "Kill Bill: Vol. 1"], 2003, "Kill.Bill.Vol.2.2004.MULTi.1080p"),
        (["Back in Action 2", "Back in Action 2"], 2026, "Back.in.Action.2025.MULTi.1080p.WEB"),
        (WICKED_2, 2025, "Wicked.2024.MULTi.1080p.WEB"),
        (WICKED_2, 2025, "Wicked.Part.I.2024.MULTi.1080p.WEB"),
        (["Wicked", "Wicked"], 2024, "Wicked.For.Good.2025.MULTi.1080p.WEB"),
        # Another part, its release naming no year.
        (["Avatar 5", None], 2031, "Avatar.MULTi.1080p.BluRay.x264-GRP"),
        (["Avatar", "Avatar"], 2009, "Avatar.3.MULTi.1080p.WEB-GRP"),
        (["Rocky", "Rocky"], 1976, "Rocky.II.MULTi.1080p.BluRay"),
        (["Rocky", "Rocky"], 1976, "Rocky.Balboa.MULTi.1080p.BluRay"),
        (["Ocean's Eleven", "Ocean's Eleven"], 2001, "Oceans.12.MULTi.1080p.BluRay"),
        (KILL_BILL_2, 2004, "Kill.Bill.Vol.1.MULTi.1080p.BluRay"),
        (["Kill Bill", "Kill Bill"], None, "Kill.Bill.Vol.2.MULTi.1080p.BluRay"),
        (["Wonder Woman 1984", "Wonder Woman 1984"], 2020, "Wonder.Woman.MULTi.1080p.BluRay"),
        # Another film of the saga, named with a year-like number and no other year.
        (["Blade Runner", "Blade Runner"], 1982, "Blade.Runner.2049.MULTi.1080p.BluRay.x264-GRP"),
        (["Blade Runner", "Blade Runner"], 1982, "Blade.Runner.2049.2160p.UHD.MULTi"),
        (["Blade Runner", "Blade Runner"], 1982, "Blade.Runner.2049.FRENCH"),
        (["Blade Runner", None], 1982, "Blade.Runner.2049.FRENCH"),
        (["Death Race", "Death Race"], 2008, "Death.Race.2050.MULTi.1080p.BluRay"),
        # The film's subtitle is not there in full, or the number parts two words of an unmarked title.
        (["Thor", "Thor"], 2011, "Thor.3.Ragnarok.MULTi.1080p"),
        (AVATAR_3, 2025, "Avatar.3.MULTi.1080p"),
        (["Fast & Furious", "Fast & Furious"], 2009, "Fast.2.Furious.MULTi.1080p"),
        # The first film for its sequel, or the reverse, an article aside.
        (["Matrix Reloaded", "The Matrix Reloaded"], 2003, "Matrix.MULTi.1080p"),
        (["Fast and Furious", "The Fast and the Furious"], 2001, "The.Fast.and.the.Furious.Tokyo.Drift.MULTi.1080p"),
        # The same numbers in another order, and a title made of a number for one that only holds it.
        (["Fahrenheit 9/11", "Fahrenheit 9/11"], 2004, "Fahrenheit.11.9.MULTi.1080p"),
        (["Class 1984", "Class of 1984"], 1982, "1984.MULTi.1080p"),
        # The subtitle stands after a dash.
        (WICKED, 2024, "Wicked.-.For.Good.2025.MULTi.1080p.WEB"),
        (WICKED, 2024, "Wicked- For Good 2025 2160p iT WEB-DL DDP 5.1 Atmos-GRP"),
        (["28 Years Later"] * 2, 2025, "28 Years Later - The Bone Temple 2026 1080p WEB-GRP"),
        (ROGUE_ONE, 2016, "Star.Wars.-.Les.Derniers.Jedi.2017.MULTi.1080p"),
        (["Tintin au Tibet"] * 2, 1992, "Tintin.-.Tintin.en.Amerique.1992.MULTi.1080p"),
        (["Avatar", "Avatar"], None, "Avatar- Fire and Ash 2160p iT WEB-DL-GRP"),
        (["Avatar", "Avatar"], 2024, "Avatar- Fire and Ash AKA Avatar 3 2025 2160p WEB-GRP"),
        # The part's number, where the title holds the same one already.
        (KAAMELOTT_2, 2026, "Kaamelott.Deuxieme.Volet.Partie.1.2025.FRENCH.1080p.WEB"),
        (KAAMELOTT_1, 2025, "Kaamelott.Deuxieme.Volet.Partie.2.2026.FRENCH.1080p.WEB"),
        (KAAMELOTT_1, 2025, "Kaamelott.Deuxieme.Volet.Partie.2.FRENCH.1080p.WEB"),
        # No year, and words before the title or missing from its front.
        (["Justice League", "Justice League"], 2017, "Zack.Snyder.s.Justice.League.MULTi.1080p"),
        (["Spider-Man", "Spider-Man"], 2002, "The.Amazing.Spider.Man.MULTi.1080p"),
        (["Star Wars", "Star Wars"], 1977, "Rogue.One.A.Star.Wars.Story.MULTi.1080p"),
        (["Le Roi lion", "The Lion King"], 1994, "Mufasa.Le.Roi.Lion.MULTi.1080p"),
        (ROGUE_ONE, 2016, "Star.Wars.MULTi.1080p"),
        (["Beetlejuice Beetlejuice"] * 2, 2024, "Beetlejuice.MULTi.1080p.BluRay"),
        (["Beetlejuice", "Beetlejuice"], 1988, "Beetlejuice.Beetlejuice.MULTi.1080p.BluRay"),
        # The same, its year one off.
        (["The Wild", "The Wild"], 2006, "Into.the.Wild.2007.MULTi.1080p.BluRay"),
    ],
)
def test_another_film_is_refused(titles: list[str | None], year: int | None, release: str) -> None:
    """A release naming another year or another part of the saga is never the wanted film."""
    assert not _kept(titles, year, release)


@pytest.mark.parametrize(
    ("titles", "year", "release"),
    [
        # The film itself, its year one off between two countries, or not named.
        (["Dune", "Dune"], 2021, "Dune.2020.MULTi.1080p.WEB"),
        (["Dune", "Dune"], 2021, "Dune.Part.One.2021.MULTi.1080p.BluRay"),
        (["Avatar", "Avatar"], 2009, "Avatar.MULTi.1080p.BluRay.x264-GRP"),
        (["Avatar", "Avatar"], 2009, TAKEN),
        # Its number, written any way, its year named or not.
        (DUNE_2, 2024, "Dune.Part.Two.2024.MULTi.1080p"),
        (DUNE_2, 2024, "Dune.Part.Two.MULTi.1080p.WEB"),
        (DUNE_2, 2024, "Dune.Deuxieme.Partie.2024.FRENCH.1080p"),
        (HARRY_2, 2011, "Harry.Potter.et.les.reliques.de.la.mort.Partie.2.2011.FRENCH"),
        (KILL_BILL_2, 2004, "Kill.Bill.Vol.2.2004.MULTi.1080p.BluRay"),
        (KILL_BILL_2, 2004, "Kill.Bill.Vol.2.MULTi.1080p.BluRay"),
        (["Rocky II", "Rocky II"], 1979, "Rocky.2.MULTi.1080p.BluRay"),
        # The exact year vouches for a number or a subtitle one side leaves out.
        (WICKED_2, 2025, "Wicked.Part.Two.2025.MULTi.1080p.WEB"),
        (HARRY_2, 2011, "Harry.Potter.And.The.Deathly.Hallows.2011.MULTi.1080p"),
        (["Les Trois Mousquetaires : Milady"] * 2, 2023, "Les.Trois.Mousquetaires.Partie.2.Milady.2023.FRENCH"),
        # A title that holds a number, or a year.
        (["Blade Runner 2049", "Blade Runner 2049"], 2017, "Blade.Runner.2049.MULTi.1080p.BluRay"),
        (["Blade Runner 2049", "Blade Runner 2049"], 2017, "Blade.Runner.2049.2017.MULTi.1080p"),
        (["1917", "1917"], 2019, "1917.MULTi.1080p.BluRay"),
        (["1917", "1917"], 2019, "1917.2019.MULTi.1080p.BluRay"),
        (["2012", "2012"], 2009, "2012.MULTi.1080p.BluRay"),
        (["Wonder Woman 1984", "Wonder Woman 1984"], 2020, "Wonder.Woman.1984.MULTi.1080p.BluRay"),
        (SPACE_ODYSSEY, 1968, "2001.A.Space.Odyssey.MULTi.1080p.BluRay"),
        (["127 heures", "127 Hours"], 2010, "127.Heures.2010.FRENCH.1080p.BluRay"),
        (["Ocean's Eleven", "Ocean's Eleven"], 2001, "Oceans.11.2001.MULTi.1080p.BluRay"),
        # A number written with a separator, glued or split by the release, its year named or not.
        (YUMA, 2007, "310.To.Yuma.2007.MULTi.1080p.BluRay.x264-GRP"),
        (YUMA, 2007, "310.To.Yuma.MULTi.1080p.BluRay.x264-GRP"),
        (YUMA, 2007, "3H10.Pour.Yuma.2007.MULTi.1080p"),
        (TEN_THOUSAND, 2008, "10000.BC.2008.MULTi.1080p"),
        (TEN_THOUSAND, 2008, "10.000.BC.MULTi.1080p"),
        (LEAGUES, 1954, "20000.Lieues.Sous.Les.Mers.1954.MULTi.1080p"),
        (LEAGUES, 1954, "20000.Leagues.Under.the.Sea.1954.MULTi.1080p"),
        (["Fahrenheit 9/11", "Fahrenheit 9/11"], 2004, "Fahrenheit.911.2004.MULTi.1080p"),
        (["Fahrenheit 9/11", "Fahrenheit 9/11"], 2004, "Fahrenheit.9.11.2004.MULTi.1080p"),
        (["50/50", "50/50"], 2011, "5050.2011.MULTi.1080p"),
        # A cut's name, or its saga's number before the film's own subtitle.
        (["Apocalypse Now", "Apocalypse Now"], 1979, "Apocalypse.Now.Final.Cut.MULTi.1080p"),
        (["Apocalypse Now", "Apocalypse Now"], 1979, "Apocalypse.Now.Redux.MULTi.1080p"),
        (["Blade Runner", "Blade Runner"], 1982, "Blade.Runner.The.Final.Cut.MULTi.1080p"),
        (THE_GOOD, 1966, "Le.Bon.La.Brute.Et.Le.Truand.Version.Longue.MULTi.1080p"),
        (["The Final Cut", "The Final Cut"], 2004, "The.Final.Cut.MULTi.1080p"),
        (["Alien", "Alien"], 1979, "Alien.40th.Anniversary.Edition.MULTi.1080p"),
        (["Thor : Ragnarok", "Thor: Ragnarok"], 2017, "Thor.3.Ragnarok.MULTi.1080p"),
        (AVATAR_3, 2025, "Avatar.3.Fire.and.Ash.MULTi.1080p"),
        (PADDINGTON_3, 2024, "Paddington.3.Au.Perou.2025.MULTi.1080p"),
        (PADDINGTON_3, 2024, "Paddington.3.Au.Perou.MULTi.1080p"),
        # Its subtitle after a dash, or a translation of it no provider names.
        (["Alien : Romulus", "Alien: Romulus"], 2024, "Alien - Romulus 2025 MULTi 1080p"),
        (["Alien : Romulus", "Alien: Romulus"], 2024, "Alien.-.Romulus.MULTi.1080p"),
        (AVATAR_3, 2025, "Avatar- Fire and Ash 2160p iT WEB-DL-GRP"),
        (["Alien", "Alien"], 1979, "Alien - Le huitieme passager 1979 MULTi 1080p"),
        (["Heat", "Heat"], 1995, "Heat.1996.Pacino.De.Niro.MULTi.1080p"),
        # Its two titles in one name.
        (CITY_OF_GOD, 2002, "Cidade.de.Deus.AKA.City.of.God.2003.MULTi.1080p"),
        (CITY_OF_GOD, 2002, "La.Cite.de.Dieu.-.Cidade.de.Deus.2003.MULTi.1080p"),
        (["Mandibules", "Mandibules"], 2021, "Mandibules AKA Mandibles 2020 1080p BluRay"),
        # A title the parser cuts at a word it takes for a tag.
        (OSS_3, 2021, "OSS.117.Alerte.Rouge.En.Afrique.Noire.2020.FRENCH.1080p.WEB"),
        (OSS_3, 2021, "OSS.117.Alerte.Rouge.En.Afrique.Noire.FRENCH.1080p.WEB"),
        (["South Park: Bigger, Longer & Uncut"] * 2, 1999, "South.Park.Bigger.Longer.and.Uncut.2000.1080p"),
        (
            ["A Nightmare on Elm Street Part 2: Freddy's Revenge"] * 2,
            1985,
            "A.Nightmare.on.Elm.Street.Part.2.Freddys.Revenge.1986.1080p.BluRay",
        ),
        # A film of the 1890s, its year named.
        (MANOR, 1896, "Le.Manoir.du.Diable.1896.FRENCH.1080p.BluRay"),
        (MANOR, 1897, "Le.Manoir.du.Diable.1896.FRENCH.1080p.BluRay"),
        # Every part of a numbered title there, and a studio before it.
        (KAAMELOTT_2, 2026, "Kaamelott.Deuxieme.Volet.Partie.2.FRENCH.1080p.WEB"),
        (["Avengers", "The Avengers"], 2012, "Marvels.The.Avengers.MULTi.1080p.BluRay"),
    ],
)
def test_the_film_itself_is_kept(titles: list[str | None], year: int, release: str) -> None:
    """What is legitimate is not refused: a year one off, no year, a title holding a number or a year."""
    assert _kept(titles, year, release)


# --- a film not out ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("release_date", "unreleased", "year", "lead", "exists"),
    [
        ("2031-12-19", True, 2031, 0, False),
        ("2031-12-19", True, 2031, 30, False),
        (None, True, None, 30, False),
        (None, False, 2031, 30, False),
        ("2027-01-10", True, 2027, 0, False),
        ("2027-01-10", True, 2027, 30, True),
        ("2026-12-27", True, 2026, 0, True),
        ("2009-12-16", False, 2009, 0, True),
        # Said released by its provider, its primary date (one country's cinemas) still ahead.
        ("2027-05-03", False, 2027, 0, True),
        (None, False, 2009, 0, True),
        (None, False, None, 0, True),
    ],
)
def test_when_a_release_can_exist(
    release_date: str | None, unreleased: bool, year: int | None, lead: int, exists: bool
) -> None:
    """A film ahead or announced has none, a person's lead aside; nothing known refuses nothing."""
    assert release_can_exist(release_date, unreleased, year, _TODAY, lead_days=lead) is exists


# --- every way in, over the real chain -----------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _follow(store: ConcreteAcquireStore, *, year: int | None = None) -> int:
    """Follow « Avatar 5 » as the preprod held it."""
    return store.follow.add(
        FollowedSeries(
            media_ref=_REF, title="Avatar 5", original_title="Avatar 5", added_at=1, kind="movie", year=year
        )  # fmt: skip
    )


def _want(store: ConcreteAcquireStore, fid: int, status: str = "pending") -> int:
    """Add the film's wanted row."""
    return store.wanted.add(
        WantedItem(media_ref=_REF, kind="movie", status=status, enqueued_at=_NOW - 3600, followed_id=fid)  # type: ignore[arg-type]
    )


def _service(
    store: ConcreteAcquireStore, releases: list[str], *, year: int | None = 2031
) -> tuple[AcquisitionService, MagicMock, MagicMock]:
    """The acquisition service over the real orchestrator; the trackers answer *releases*."""
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(
        results=[_result(one) for one in releases], trackers_queried=1, trackers_errored=0
    )
    registry.transports.return_value = {"c411": MagicMock()}
    client = MagicMock()
    orchestrator = GrabOrchestrator(
        torrent_client=client,
        tracker_registry=registry,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        bandwidth=BandwidthConfig(),
        **build_orchestrator_resolvers(store, {}, film_year=lambda ref: year),
    )
    config = SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))
    service = AcquisitionService(store=store, orchestrator=orchestrator, event_bus=EventBus(), config=config)  # type: ignore[arg-type]
    return service, registry, client


@pytest.mark.parametrize("by_hand", [False, True])
@pytest.mark.parametrize("year", [None, 2031])
def test_a_search_never_finds_avatar_for_avatar_5(store: ConcreteAcquireStore, by_hand: bool, year: int | None) -> None:
    """Scheduled or asked by hand, with its release never read, the search keeps nothing and says why."""
    fid = _follow(store)
    wid = _want(store, fid)
    service, _registry, _client = _service(store, KEPT_THEN, year=year)

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        summary = service.run_search(followed_id=fid if by_hand else None, before_release=by_hand)

    assert summary.available == 0
    row = store.wanted.get(wid)
    assert row is not None and row.status == "pending"
    assert store.candidates.list_for(wid) == []
    refusals = row.last_search_refusals
    assert refusals is not None and refusals.causes == {RefusalCause.TITLE: len(KEPT_THEN)}


@pytest.mark.parametrize(
    ("title", "original", "year", "release", "found"),
    [
        ("3 h 10 pour Yuma", "3:10 to Yuma", 2007, "310.To.Yuma.2007.MULTi.1080p.BluRay.x264-GRP", 1),
        ("10 000", "10,000 BC", 2008, "10000.BC.2008.MULTi.1080p.BluRay.x264-GRP", 1),
        ("Blade Runner", "Blade Runner", 1982, "Blade.Runner.2049.MULTi.1080p.BluRay.x264-GRP", 0),
    ],
)
def test_a_search_reads_a_titles_number(
    store: ConcreteAcquireStore, title: str, original: str, year: int, release: str, found: int
) -> None:
    """Over the whole chain: a glued number finds its film, a year-like one never the first film of a saga."""
    fid = store.follow.add(
        FollowedSeries(
            media_ref=_REF, title=title, original_title=original, added_at=1, kind="movie", year=year
        )  # fmt: skip
    )
    wid = _want(store, fid)
    service, _registry, _client = _service(store, [release], year=year)

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        assert service.run_search(followed_id=fid).available == found
    row = store.wanted.get(wid)
    assert row is not None and row.status == ("available" if found else "pending")


@pytest.mark.parametrize("by_hand", [False, True])
def test_a_film_announced_for_2031_asks_no_tracker(store: ConcreteAcquireStore, by_hand: bool) -> None:
    """Its date known, or announced with none, no search of it reaches a tracker."""
    fid = _follow(store, year=2031)
    _want(store, fid)
    service, registry, _client = _service(store, ["Avatar.5.2031.MULTi.1080p.WEB-FAKE"])

    for release_date in ("2031-12-19", None):
        store.follow.set_release(fid, release_date=release_date, unreleased=True, read_at=_NOW)
        with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
            summary = service.run_search(followed_id=fid if by_hand else None, before_release=by_hand)
        assert summary.skipped == 1

    registry.search_candidates.assert_not_called()


@pytest.mark.parametrize(("release_date", "unreleased"), [("2027-05-03", False), ("2027-05-03", True)])
def test_a_film_said_released_or_replaced_is_searched_before_its_primary_date(
    store: ConcreteAcquireStore, release_date: str, unreleased: bool
) -> None:
    """A later primary date holds back neither a film its provider says out, nor one a copy is held of."""
    fid = _follow(store, year=2027)
    _want(store, fid)
    store.follow.set_release(fid, release_date=release_date, unreleased=unreleased, read_at=_NOW)
    if unreleased:
        store.follow.set_replace_owned(fid)
    service, registry, _client = _service(store, [])

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        service.run_search()

    registry.search_candidates.assert_called_once()


def _keep_the_old_set(store: ConcreteAcquireStore, wid: int) -> None:
    """Keep on the row what the preprod's search of 2026-12-23 kept."""
    store.candidates.replace(
        wid,
        [
            WantedCandidate(
                rank=rank,
                provider="c411",
                title=title,
                info_hash=None,
                size_bytes=5_000_000_000,
                seeders=10,
                resolution="1080p",
                source="BluRay",
                language=None,
                score=100,
                season=None,
                episode=None,
                searched_at=_NOW,
            )  # fmt: skip
            for rank, title in enumerate(KEPT_THEN, start=1)
        ],
    )


@pytest.mark.parametrize("picked", [None, TAKEN])
def test_no_grab_takes_avatar_for_avatar_5(store: ConcreteAcquireStore, picked: str | None) -> None:
    """An older search left the row takeable: neither the scheduled grab nor a hand pick adds the release."""
    fid = _follow(store)
    wid = _want(store, fid, status="available")
    _keep_the_old_set(store, wid)
    service, _registry, client = _service(store, KEPT_THEN)

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        summary = service.run(followed_id=fid, release=picked, wanted_id=wid if picked else None)

    assert summary.grabbed == 0
    client.add.assert_not_called()


def test_the_pick_list_offers_no_other_film(store: ConcreteAcquireStore) -> None:
    """The set an older search kept is not offered to a hand pick: every one of it is another film."""
    fid = _follow(store)
    wid = _want(store, fid, status="available")
    _keep_the_old_set(store, wid)
    row = store.wanted.get(wid)

    assert ReleaseReads(store, owner=MagicMock())._offers_of_row(row) == ()


@pytest.mark.parametrize(
    ("release", "titles", "year", "said"),
    [
        (TAKEN, ("Avatar 5", None), 2031, "Avatar (2009)"),
        # THE PREPROD'S OWN ROW: its follow was removed before the film's date was read, so no year is known.
        (TAKEN, ("Avatar 5", "Avatar 5"), None, "Avatar (2009)"),
        ("Rocky.1976.MULTi.1080p.BluRay.x264-GRP", ("Rocky 4", "Rocky IV"), None, "Rocky (1976)"),
        ("Rocky.IV.1985.MULTi.1080p.BluRay.x264-GRP", ("Rocky 4", "Rocky IV"), None, None),
        ("Fast.And.Furious.2009.MULTi.1080p.BluRay", ("Fast and Furious 4", "Fast & Furious"), None, None),
        ("Fast.And.Furious.2009.MULTi.1080p.BluRay", ("Fast and Furious 4", None), None, None),
        ("Mission.Impossible.Ghost.Protocol.2011.1080p", ("Mission Impossible 4",) * 2, None, None),
        ("Mandibules.2021.VOF.1080p.BluRay.HDLight.x265", ("Mandibules", "Mandibules"), None, None),
        ("Dune.2024.MULTi.1080p.BluRay", ("Dune : Deuxi\u00e8me partie", "Dune: Part Two"), None, None),
        ("Dune.2024.MULTi.1080p.BluRay", ("Dune partie 2", "Dune: Part Two"), None, None),
        ("Sisu.2023.MULTi.1080p.BluRay", ("Sisu 1", "Sisu 1"), None, None),
        ("Blade.Runner.1982.MULTi.1080p", ("Blade Runner 2049",) * 2, None, None),
        ("Kill.Bill.Vol.1.MULTi.1080p.BluRay.x264-GRP", ("Kill Bill: Vol. 2", None), 2004, "Kill Bill vol 1"),
        # What only fails to confirm the film contradicts nothing: a title in a language the follow does not know.
        (
            "Before.I.Go.To.Sleep.2014.MULTi.1080p.BluRay.x264-GRP",
            ("Avant d'aller dormir", None),
            2014,
            None,
        ),  # french-ok: a French title the matcher reads
        ("Heat.1995.MULTi.1080p.BluRay.x264-GRP", ("Heat", "Heat"), 1996, None),
        ("Heat.MULTi.1080p.BluRay.x264-GRP", ("Heat", "Heat"), 1995, None),
        ("1917.MULTi.1080p.BluRay.x264-GRP", ("1917", "1917"), 2019, None),
        ("Heat.1995.MULTi.1080p.BluRay.x264-GRP", ("Heat", None), None, None),
        ("Heat.1995.Remastered.2019.MULTi.1080p.BluRay.x264-GRP", ("Heat", "Heat"), 1995, None),
        ("310.To.Yuma.2007.MULTi.1080p.BluRay.x264-GRP", tuple(YUMA), 2007, None),
        ("10000.BC.2008.MULTi.1080p.BluRay.x264-GRP", tuple(TEN_THOUSAND), 2008, None),
        ("20000.Leagues.Under.the.Sea.1954.MULTi.1080p", tuple(LEAGUES), 1954, None),
        ("Blade.Runner.2049.MULTi.1080p.BluRay.x264-GRP", ("Blade Runner", None), 1982, "Blade Runner 2049"),
        ("Blade.Runner.2049.MULTi.1080p.BluRay.x264-GRP", ("Blade Runner 2049", None), 2017, None),
        ("Le.manoir.du.diable.1896.4K.Remastered.2019", tuple(MANOR), 1896, None),
        ("Avatar- Fire and Ash 2025 2160p WEB-GRP", ("Avatar 5", None), 2031, "Avatar Fire and Ash (2025)"),
        (
            "Kaamelott.Deuxieme.Volet.Partie.1.2025.FRENCH.1080p.WEB",
            tuple(KAAMELOTT_2),
            2026,
            "Kaamelott Deuxieme Volet Partie 1 (2025)",
        ),
    ],
)
def test_a_release_taken_is_said_another_film_only_where_its_name_contradicts_it(
    release: str, titles: tuple[str | None, ...], year: int | None, said: str | None
) -> None:
    """A stated year or a part's number contradicts; an unknown title does not."""
    assert other_film_named(release, titles, year) == said
