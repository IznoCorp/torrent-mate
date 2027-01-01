"""The follow rules: a criterion a person states, and the films and shows of the provider's catalogue that match it.

A rule asks for nothing: it PROPOSES (``app/acquisition/follow_rules.py`` reads the proposals and asks for what the
account accepts). This module holds the rule's facts and reads its matches from TMDB, in a bounded number of calls:

* a studio: its most popular released titles, then the ones ahead, from the rule's first year; once these were
  read, only what was released since (sixty days before that read) or is ahead;
* a director, a collection: one call each, the whole list, films only;
* an actor: one call for each kind, the parts the explore pages lay first (no appearance as oneself, no small part);
* words of a title: the titles whose own words hold every one of them, among the first sixty the provider finds;
* an IMDb id: the one title it numbers, which may not be in the catalogue yet.

A show is asked one call more: its TVDB id, by which the library knows most shows, and its number of episodes; once
both are known it is not asked again.
A show whose record could not be read is left out and counted (``unread``), never proposed as « not held » by guess. A
refused key, a rate limit or an open circuit ends the read: every other record would fail too.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Final, Literal, Protocol

import requests

from personalscraper.acquire.domain import FollowKind
from personalscraper.api._contracts import ApiError, CircuitOpenError, MediaType
from personalscraper.api.metadata._tmdb_catalogue import (
    CatalogueTitle,
    CatalogueTitles,
    FilmFacts,
    NamedSubject,
    ShowFacts,
)
from personalscraper.core._contracts import refuses_key
from personalscraper.core.identity import MediaRef
from personalscraper.core.letters import without_accents
from personalscraper.logger import get_logger

log = get_logger("acquire.follow_rules")

__all__ = [
    "FILM_ONLY",
    "TRANSPORT_FAILURES",
    "AskFailure",
    "Catalogue",
    "Criterion",
    "FollowRule",
    "Found",
    "RuleFailure",
    "RuleKinds",
    "RuleMatch",
    "RuleRequest",
    "find_matches",
    "holds_off",
    "kinds_of",
    "title_words",
]

type Criterion = Literal["studio", "director", "actor", "collection", "title", "imdb"]
type RuleKinds = Literal["movie", "show", "both"]

#: Why the last ask of the provider gave nothing: it refuses our key, it did not answer, or it knows no such studio,
#: director or collection any more.
type RuleFailure = Literal["refused", "unreachable", "gone"]

#: Why a rule could not ask for a title by itself: the provider gives a show no TVDB id, by which the library knows it;
#: the title's other ids, or its seasons, could not be read; or the request itself failed.
type AskFailure = Literal["no_tvdb_id", "ids_unread", "seasons_unread", "request_failed"]

#: The criteria the provider lists films only for.
FILM_ONLY: Final[frozenset[Criterion]] = frozenset({"director", "collection"})

#: What a call raises when the provider or the way to it fails; anything else is a defect of ours.
TRANSPORT_FAILURES: Final = (ApiError, CircuitOpenError, requests.RequestException)

#: Pages (20 titles, one call each) read of a studio's released titles, per kind.
_POPULAR_PAGES: Final[Mapping[FollowKind, int]] = {"movie": 5, "show": 2}
#: Pages read of its titles ahead.
_AHEAD_PAGES: Final[Mapping[FollowKind, int]] = {"movie": 2, "show": 1}
#: Pages read of what a title's words find.
_TITLE_PAGES: Final[int] = 3
#: How far before the last whole read a studio's titles are read again: a release dated late is still seen.
_LATELY_DAYS: Final[int] = 60
#: Pages read of them at most. A few are enough every day; a long pause leaves more, and none is to be lost.
_LATELY_PAGES: Final[int] = 20
#: Shows asked their record at once (the client's own limiter paces them).
_SHOW_READERS: Final[int] = 6

_WORD = re.compile(r"[^\W_]+")


class Catalogue(Protocol):
    """The provider's catalogue, read by criterion (``TmdbCatalogueReads``)."""

    def studio_titles(
        self,
        company_id: int,
        media_type: MediaType,
        *,
        released_from: str | None = None,
        released_to: str | None = None,
        max_pages: int = 1,
    ) -> CatalogueTitles:
        """Read a studio's titles, the most popular first."""
        ...

    def named_titles(self, words: str, media_type: MediaType, *, max_pages: int = 1) -> CatalogueTitles:
        """Read the titles found for some words."""
        ...

    def directed_films(self, person_id: int) -> CatalogueTitles:
        """Read the films a person directed."""
        ...

    def acted_titles(self, person_id: int, media_type: MediaType) -> CatalogueTitles:
        """Read the titles a person plays a part in."""
        ...

    def collection_films(self, collection_id: int) -> CatalogueTitles:
        """Read the films of a collection."""
        ...

    def titles_by_imdb(self, imdb_id: str) -> CatalogueTitles:
        """Read the title an IMDb id numbers."""
        ...

    def show_facts(self, tv_id: int) -> ShowFacts:
        """Read a show's other ids and its number of episodes."""
        ...

    def film_facts(self, movie_id: int) -> FilmFacts:
        """Read a film's other ids and its release date."""
        ...

    def find_studios(self, name: str) -> list[NamedSubject]:
        """Find studios by name."""
        ...

    def find_directors(self, name: str) -> list[NamedSubject]:
        """Find people by name."""
        ...

    def show_seasons(self, tv_id: int) -> list[tuple[str | None, int]]:
        """Read a show's seasons: their first air date and number of episodes."""
        ...

    def find_actors(self, name: str) -> list[NamedSubject]:
        """Find actors by name."""
        ...

    def find_collections(self, name: str) -> list[NamedSubject]:
        """Find collections by name."""
        ...


@dataclass(frozen=True)
class FollowRule:
    """One rule of one account (``follow_rule``, migration 057).

    Attributes:
        account_id: The account whose rule it is.
        criterion: What the rule matches on.
        value: What it matches: the provider's id of a studio, a director or a collection, the words of a title,
            or an IMDb id.
        label: Its name, as every screen says it.
        kinds: Films, shows or both.
        since_year: Only titles of this year or after, and those with no date; ``None`` for all.
        paused: It matches nothing and asks for nothing.
        auto_per_week: The most it asks for by itself in seven days; ``None``: it never does.
        auto_since: When it was allowed to, epoch seconds; ``None`` with ``auto_per_week``.
        created_at: When it was made, epoch seconds.
        tried_at: When the provider was last asked, answered or not.
        matched_at: When its whole answer was last read; ``None`` until then.
        failure: Why the last ask gave nothing, ``None`` when it answered.
        movie_total: How many films the provider counts for it, read or not.
        movie_read: How many of them were read.
        show_total: How many shows it counts.
        show_read: How many of them were read.
        show_unread: How many shows the last read left out, their record not read; they are read again.
        deleted_at: When it was deleted; its row stays, which what it asked for names.
        id: Its rowid, ``None`` before it is stored.
    """

    account_id: str
    criterion: Criterion
    value: str
    label: str
    kinds: RuleKinds
    created_at: int
    since_year: int | None = None
    paused: bool = False
    auto_per_week: int | None = None
    auto_since: int | None = None
    tried_at: int | None = None
    matched_at: int | None = None
    failure: RuleFailure | None = None
    movie_total: int = 0
    movie_read: int = 0
    show_total: int = 0
    show_read: int = 0
    show_unread: int = 0
    deleted_at: int | None = None
    id: int | None = None

    @property
    def catalogue_total(self) -> int:
        """How many titles of the kinds it covers the provider counts."""
        return sum({"movie": self.movie_total, "show": self.show_total}[kind] for kind in kinds_of(self.kinds))

    @property
    def catalogue_read(self) -> int:
        """How many of them were read: fewer than the provider counts when only the first were."""
        return sum({"movie": self.movie_read, "show": self.show_read}[kind] for kind in kinds_of(self.kinds))

    @property
    def unread(self) -> int:
        """How many shows it covers could not be read, and are missing from its titles until they are."""
        return self.show_unread if "show" in kinds_of(self.kinds) else 0


@dataclass(frozen=True)
class RuleMatch:
    """One title a rule matched, as the provider gave it.

    Attributes:
        kind: ``"movie"`` or ``"show"``.
        tmdb_id: Its TMDB id.
        title: Its title in the metadata language.
        release_date: Its release (or first air) date, ISO; ``None`` when the provider gives none.
        poster: Its poster's address, or ``None``.
        tvdb_id: A show's TVDB id, when known.
        imdb_id: Its IMDb id, when known.
        episodes: A show's number of episodes, when known.
        popularity: The provider's popularity.
        held_at: When the library was first seen holding it; ``None`` when it never was.
        original_title: Its original title, empty when the provider gives none.
        seasons: A show's seasons out when the rule last read them, as its follow would ask for them; ``None`` until
            then.
        failed_at: When the rule last failed to ask for it by itself.
        failure: Why it did; ``None`` when it did not, or no longer.
    """

    kind: FollowKind
    tmdb_id: int
    title: str
    release_date: str | None = None
    poster: str | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None
    episodes: int | None = None
    popularity: float = 0.0
    held_at: int | None = None
    original_title: str = ""
    seasons: int | None = None
    failed_at: int | None = None
    failure: AskFailure | None = None

    @property
    def key(self) -> tuple[FollowKind, int]:
        """Its identity: its kind and its TMDB id."""
        return (self.kind, self.tmdb_id)

    @property
    def places(self) -> int:
        """What asking for it takes of the week: one for a film, one for each season out for a show."""
        return max(1, self.seasons or 1) if self.kind == "show" else 1

    @property
    def ref(self) -> MediaRef:
        """The ids the library and the follows know it by."""
        return MediaRef(tvdb_id=self.tvdb_id, tmdb_id=self.tmdb_id, imdb_id=self.imdb_id)

    @property
    def year(self) -> int | None:
        """The year of its release, ``None`` when it has no date."""
        head = (self.release_date or "")[:4]
        return int(head) if head.isascii() and head.isdigit() else None


@dataclass(frozen=True)
class RuleRequest:
    """What a rule asked for: the follow made of one of its matches.

    Attributes:
        rule_id: The rule.
        kind: The title's kind.
        tmdb_id: Its TMDB id.
        automatic: The rule asked by itself; ``False`` when the account accepted the proposal.
        requested_at: When, epoch seconds.
        places: What it took of the week.
    """

    rule_id: int
    kind: FollowKind
    tmdb_id: int
    automatic: bool
    requested_at: int
    places: int = 1


@dataclass(frozen=True)
class Found:
    """What one ask of the provider gave for one kind.

    Attributes:
        matches: The titles that match.
        total: How many the provider counts, read or not.
        read: How many were read, matching or not.
        unread: Shows left out because their record could not be read.
    """

    matches: tuple[RuleMatch, ...] = field(default_factory=tuple)
    total: int = 0
    read: int = 0
    unread: int = 0


def kinds_of(kinds: RuleKinds) -> tuple[FollowKind, ...]:
    """Name the kinds a rule covers.

    Args:
        kinds: The rule's kinds.

    Returns:
        ``"movie"``, ``"show"`` or both.
    """
    return ("movie", "show") if kinds == "both" else (kinds,)


def holds_off(failure: BaseException) -> bool:
    """Whether the provider asks to be left alone for a while: a rate limit, or its circuit open.

    Args:
        failure: What a call raised.

    Returns:
        ``True`` when asking on would only hammer it.
    """
    return isinstance(failure, CircuitOpenError) or getattr(failure, "http_status", None) == 429


def stops_every_ask(failure: BaseException) -> bool:
    """Whether what one show's record ran into would stop the others' too.

    Args:
        failure: What the call raised.

    Returns:
        ``True`` for a refused key, a rate limit or an open circuit.
    """
    return holds_off(failure) or refuses_key(failure)


def title_words(text: str) -> tuple[str, ...]:
    """Split a title into the words it is compared by: no accent, no case, no punctuation.

    Args:
        text: The title, or what was typed.

    Returns:
        Its words.
    """
    return tuple(_WORD.findall(without_accents(text).casefold()))


def _holds_words(title: str, words: Collection[str]) -> bool:
    """Whether a title's own words hold every word asked.

    Args:
        title: The title.
        words: The words asked, as :func:`title_words` gives them.

    Returns:
        ``True`` when each is a whole word of the title.
    """
    return set(words) <= set(title_words(title))


def find_matches(
    catalogue: Catalogue,
    criterion: Criterion,
    value: str,
    kind: FollowKind,
    *,
    today: date,
    since_year: int | None = None,
    known: Mapping[tuple[FollowKind, int], RuleMatch] | None = None,
    read_on: date | None = None,
) -> Found:
    """Read the titles of one kind a criterion matches.

    Args:
        catalogue: The provider's catalogue.
        criterion: The criterion.
        value: Its value.
        kind: Films or shows.
        today: Today's date.
        since_year: The first year asked of a studio's titles, ``None`` for all. The provider takes no first year for
            the other criteria, whose titles the caller leaves out by their dates.
        known: Matches already stored: a show among them is not asked its record again once its TVDB id and its
            number of episodes are known.
        read_on: When the whole catalogue was last read: a studio's is read from sixty days before it on.

    Returns:
        The matches.

    Raises:
        ApiError: The provider refused or failed the ask.
        CircuitOpenError: It is held off after repeated failures.
        requests.RequestException: It could not be reached.
    """
    if kind == "show" and criterion in FILM_ONLY:
        return Found()
    media_type = MediaType.MOVIE if kind == "movie" else MediaType.TV
    read = _titles(catalogue, criterion, value, kind, media_type, today=today, since_year=since_year, read_on=read_on)
    words = title_words(value) if criterion == "title" else ()
    titles = [
        one
        for one in read.titles
        if one.media_type == media_type
        and (_holds_words(one.title, words) or _holds_words(one.original_title, words) or not words)
    ]
    # A TITLE'S WORDS FIND MORE THAN WAS READ: read to the end, what is counted is what matches; cut, both numbers
    # are the provider's list, so that what was left unread is told.
    cut = read.total > len(read.titles)
    counted = (read.total, len(read.titles)) if cut else (len(titles), len(titles))
    if kind == "movie":
        return Found(tuple(_match_of(one, ShowFacts()) for one in titles), *counted)
    return _with_show_facts(catalogue, titles, counted, known or {})


def _titles(
    catalogue: Catalogue,
    criterion: Criterion,
    value: str,
    kind: FollowKind,
    media_type: MediaType,
    *,
    today: date,
    since_year: int | None,
    read_on: date | None,
) -> CatalogueTitles:
    """Ask the provider for the titles a criterion names.

    Args:
        catalogue: The provider's catalogue.
        criterion: The criterion.
        value: Its value.
        kind: Films or shows.
        media_type: The same, in the provider's words.
        today: Today's date.
        since_year: The first year asked of a studio.
        read_on: When its whole catalogue was last read; ``None`` reads it whole.

    Returns:
        The titles, each once, and how many the provider counts.
    """
    match criterion:
        case "studio":
            studio = int(value)
            first = None if since_year is None else date(since_year, 1, 1)
            if read_on is not None:
                lately = min(read_on, today) - timedelta(days=_LATELY_DAYS)
                return catalogue.studio_titles(
                    studio,
                    media_type,
                    released_from=max(lately, first or lately).isoformat(),
                    max_pages=_LATELY_PAGES,
                )
            tomorrow = today + timedelta(days=1)
            ahead = catalogue.studio_titles(
                studio,
                media_type,
                released_from=max(tomorrow, first or tomorrow).isoformat(),
                max_pages=_AHEAD_PAGES[kind],
            )
            if first is not None and first > today:
                return ahead
            out = catalogue.studio_titles(
                studio,
                media_type,
                released_from=None if first is None else first.isoformat(),
                released_to=today.isoformat(),
                max_pages=_POPULAR_PAGES[kind],
            )
            titles = {one.tmdb_id: one for one in (*out.titles, *ahead.titles)}
            return CatalogueTitles(tuple(titles.values()), out.total + ahead.total)
        case "director":
            return catalogue.directed_films(int(value))
        case "actor":
            return catalogue.acted_titles(int(value), media_type)
        case "collection":
            return catalogue.collection_films(int(value))
        case "title":
            return catalogue.named_titles(value, media_type, max_pages=_TITLE_PAGES)
        case "imdb":
            named = catalogue.titles_by_imdb(value)
            own = tuple(one for one in named.titles if one.media_type == media_type)
            return CatalogueTitles(own, len(own))


def _match_of(title: CatalogueTitle, facts: ShowFacts) -> RuleMatch:
    """Make a match of a title of the catalogue.

    Args:
        title: The title.
        facts: A show's own facts; empty for a film.

    Returns:
        The match.
    """
    tvdb = facts.external_ids.get("tvdb", "")
    return RuleMatch(
        kind="show" if title.media_type == MediaType.TV else "movie",
        tmdb_id=title.tmdb_id,
        title=title.title,
        release_date=title.release_date,
        poster=title.poster,
        tvdb_id=int(tvdb) if tvdb.isdecimal() else None,
        imdb_id=facts.external_ids.get("imdb"),
        episodes=facts.episodes,
        popularity=title.popularity,
        original_title=title.original_title,
    )


def _with_show_facts(
    catalogue: Catalogue,
    titles: Sequence[CatalogueTitle],
    counted: tuple[int, int],
    known: Mapping[tuple[FollowKind, int], RuleMatch],
) -> Found:
    """Read the record of each show not known whole yet, and make the matches.

    Args:
        catalogue: The provider's catalogue.
        titles: The shows.
        counted: How many the provider counts, and how many were read.
        known: The matches already stored.

    Returns:
        The matches; the shows whose record could not be read are counted, not made.

    Raises:
        ApiError: The provider refuses the key, or holds the calls off.
        CircuitOpenError: Its circuit is open.
    """

    def facts_of(title: CatalogueTitle) -> ShowFacts | None:
        """Read one show's record.

        Args:
            title: The show.

        Returns:
            Its facts, ``None`` when the provider did not give them.

        Raises:
            ApiError: The provider refuses the key, or holds the calls off.
            CircuitOpenError: Its circuit is open.
        """
        stored: ShowFacts | None = None
        before = known.get(("show", title.tmdb_id))
        if before is not None:
            ids = {"tvdb": before.tvdb_id, "imdb": before.imdb_id}
            stored = ShowFacts({name: str(one) for name, one in ids.items() if one is not None}, before.episodes)
            if before.tvdb_id is not None and before.episodes is not None:
                return stored
        try:
            return catalogue.show_facts(title.tmdb_id)
        except TRANSPORT_FAILURES as exc:
            if stops_every_ask(exc):
                raise
            log.warning("acquire.follow_rules.show_unread", tmdb_id=title.tmdb_id, error=str(exc))
            return stored

    with ThreadPoolExecutor(max_workers=_SHOW_READERS) as readers:
        read = list(readers.map(facts_of, titles))
    matches = tuple(_match_of(title, facts) for title, facts in zip(titles, read, strict=True) if facts is not None)
    return Found(matches, *counted, unread=len(titles) - len(matches))
