"""The acquisition reads' bodies: the release picker, the provider search, the deck and the ranking preview.

Written from the contract's ``Release``, ``SearchResults``, ``Suggestion`` and ``RankingPreview`` (and the
``RankingConfig`` the preview is asked with). The contract fixes what the wire says; two of its places
say more than the services hold, and the mapping is deliberate:

* a string the contract requires and the engine may not know (a release's ``resolution``, ``source`` and
  ``language``, a result's ``overview``) is ``""``, never ``null``;
* a suggestion's ``rating`` is ``null`` when none came with the title, never a ``0`` drawn as a value (row 940).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, SerializerFunctionWrapHandler, WithJsonSchema, field_validator, model_serializer

from personalscraper.app.acquisition.owned_copy import OwnedCopy
from personalscraper.app.acquisition.ranking import PreviewedRelease
from personalscraper.app.acquisition.recommendation_sources import SourceFact, SourceState
from personalscraper.app.acquisition.releases import ReleaseOffer
from personalscraper.app.acquisition.search import SearchedMedium, SearchPage
from personalscraper.app.acquisition.suggestions import SuggestedMedium, SuggestionPage
from personalscraper.conf.models._ranking import RankingBonuses, RankingConfig, RankingCriterion, ThresholdEntry
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.media import ProviderIdValue
from personalscraper.http_v1.models.ratio_measures import RatioCostModel

#: Bytes in the binary gigabyte (2**30, the interface's « Gio ») a release's size is told in: the unit of every
#: other size the interface tells, save a size ceiling, told as it was set (``acquire/cost_limits.py``).
_BYTES_PER_GIGABYTE = 2**30

#: The contract's nullable ``ProviderIds``: a map of ids, each an integer or a string, or ``null``.
ProviderIdsOrNull = Annotated[
    dict[str, ProviderIdValue] | None,
    WithJsonSchema(
        {
            "oneOf": [
                {"type": "object", "additionalProperties": {"oneOf": [{"type": "integer"}, {"type": "string"}]}},
                {"type": "null"},
            ]
        }
    ),
]

#: The wire names of a criterion's field, as the contract spells them, and the engine's own.
_ENGINE_FIELD = {"trackerRatioState": "tracker_ratio_state"}

#: The members of ``trackerRatioState`` the contract declares (its ``unknown`` is never served: see ``RatioStanding``).
_RatioState = Annotated[
    Literal["under_floor", "under_target", "comfortable", "unknown"] | None,
    WithJsonSchema(
        {"type": ["string", "null"], "enum": ["under_floor", "under_target", "comfortable", "unknown", None]}
    ),
]


#: A criterion's ``prefer``, with the ``null`` the contract lists among its enum members.
_Prefer = Annotated[
    Literal["higher", "lower"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["higher", "lower", None]}),
]


def ids_of(ref: MediaRef | None) -> dict[str, ProviderIdValue] | None:
    """Spell a medium's ids as the contract's ``ProviderIds``.

    Args:
        ref: The ids a medium is known by, or ``None`` for none.

    Returns:
        ``{"tvdb": 81189, "tmdb": 1396, "imdb": "tt0903747"}`` for the ids held; ``None`` when none is.
    """
    if ref is None:
        return None
    ids: dict[str, ProviderIdValue] = {}
    if ref.tvdb_id is not None:
        ids["tvdb"] = ref.tvdb_id
    if ref.tmdb_id is not None:
        ids["tmdb"] = ref.tmdb_id
    if ref.imdb_id is not None:
        ids["imdb"] = ref.imdb_id
    return ids or None


#: Why cost put a release first, with the ``null`` the contract lists among its enum members.
_FirstForCost = Annotated[
    Literal["freeleech", "tracker"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["freeleech", "tracker", None]}),
]


class ReleaseModel(ContractModel):
    """The contract's ``Release``: one candidate the picker offers.

    Attributes:
        id: The candidate's handle, which a grab chooses it by.
        name: The release name, as the tracker publishes it.
        resolution: Its resolution, ``""`` when unknown.
        source: Its source, ``""`` when unknown.
        language: Its language tag, ``""`` when unknown.
        seeders: Its seeders when searched.
        size_gigabytes: Its size in binary gigabytes (2**30 bytes), rounded to the hundredth.
        score: The ranking score.
        tracker: The tracker that offers it: a criterion of the score, and whose ratio a grab spends.
        freeleech: What its tracker said when searched: ``True`` free, ``False`` counted, ``None``
            when the tracker did not say (unknown is never free).
        ratio_cost: What taking it would add to the account's counted download, as its search read it.
        season: The season it numbers, ``None`` for a film.
        episode: The episode it numbers, ``None`` for a season and for a film.
        year_unsaid: Whether its name states no year, for a film or a show whose title carries its year.
        first_for_cost: Why what it costs in ratio put it first, ``None`` when cost did not decide.
    """

    id: str
    name: str
    resolution: str
    source: str
    language: str
    seeders: int
    size_gigabytes: float
    score: int
    tracker: str
    freeleech: bool | None
    ratio_cost: RatioCostModel
    season: int | None
    episode: int | None
    year_unsaid: bool
    first_for_cost: _FirstForCost

    @classmethod
    def from_offer(cls, offer: ReleaseOffer) -> ReleaseModel:
        """Map one offer.

        Args:
            offer: The candidate and the wanted row it was found for.

        Returns:
            The body.
        """
        candidate = offer.candidate
        return cls(
            id=offer.handle,
            name=candidate.title,
            resolution=candidate.resolution or "",
            source=candidate.source or "",
            language=candidate.language or "",
            seeders=candidate.seeders,
            size_gigabytes=round(candidate.size_bytes / _BYTES_PER_GIGABYTE, 2),
            score=candidate.score,
            tracker=candidate.provider,
            freeleech=candidate.freeleech,
            ratio_cost=RatioCostModel.from_cost(candidate.ratio_cost),
            season=candidate.season,
            episode=candidate.episode,
            year_unsaid=offer.year_unsaid,
            first_for_cost=candidate.first_for_cost,  # type: ignore[arg-type]  # the two words cost_order writes
        )


#: What filing a replacement meets of the held copy's seeding; null when the obligations cannot be read.
_SeedDuty = Annotated[
    Literal["none", "seedsElsewhere", "waits", "unknown"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["none", "seedsElsewhere", "waits", "unknown", None]}),
]


class OwnedCopyModel(ContractModel):
    """The contract's ``OwnedCopy``: the copy the library holds of a film, as the replacement dialog reads it.

    Attributes:
        seed_duty: What filing a replacement does to the held copy's torrent's seeding, from the filing's own
            functions: ``none`` (nothing owed), ``seedsElsewhere`` (owed, the torrent seeds its own files),
            ``waits`` (owed, the torrent seeds from the folder's own files: the filing waits until the seeding
            is met), ``unknown`` (owed, where the torrent seeds from cannot be read: the filing waits as well);
            ``None`` when the obligations cannot be read (the new version then waits in the staging).
        seed_owed_until: When the seeding owed is met, epoch seconds, when an instant is known.
        disk_readable: Every folder of the copy answers on its disk.
        replacing: The reader already asks a replacement of the film, not ended; another's is joined.
        folders: The copy's media folders as the library names them: what the replacement replaces.
        quality: The frame size of its largest video file, ``None`` when its streams were never read.
    """

    seed_duty: _SeedDuty
    seed_owed_until: int | None
    disk_readable: bool
    replacing: bool
    folders: list[str]
    quality: str | None

    @classmethod
    def from_copy(cls, copy: OwnedCopy) -> OwnedCopyModel:
        """Map one held copy.

        Args:
            copy: The service's held copy.

        Returns:
            The body.
        """
        return cls(
            seed_duty=copy.seed_duty,  # type: ignore[arg-type]  # the authority's four tokens, the contract's enum
            seed_owed_until=copy.seed_owed_until,
            disk_readable=copy.disk_readable,
            replacing=copy.replacing,
            folders=list(copy.folders),
            quality=copy.quality,
        )


class SearchResultModel(ContractModel):
    """The contract's ``SearchResult``: one medium a provider knows.

    Attributes:
        title: The provider's title.
        year: The release or first-air year, ``None`` when the provider gives none.
        kind: ``movie`` or ``show``.
        overview: The synopsis, ``""`` when none.
        owned: Whether the library holds it.
        followed: Whether a standing follow holds it.
        ids: Its provider identity, ``None`` when no sheet identifies it.
        poster: The poster's address, ``None`` when none is known.
        owned_copy: The held copy of an owned film (row 1012); left out for a show or a film not held.
    """

    title: str
    year: int | None
    kind: Literal["movie", "show"]
    overview: str
    owned: bool
    followed: bool
    ids: ProviderIdsOrNull
    poster: str | None
    owned_copy: OwnedCopyModel | None = None

    @model_serializer(mode="wrap")
    # NO RETURN ANNOTATION ON PURPOSE: one would replace the body's schema in the contract with a bare object.
    def _omit_absent_copy(self, handler: SerializerFunctionWrapHandler):  # type: ignore[no-untyped-def]
        """Leave ``ownedCopy`` out of the body for a result that names no held film.

        Args:
            handler: Pydantic's own serialisation of the model.

        Returns:
            The body, without ``ownedCopy`` when it is ``None``.
        """
        body = handler(self)
        if body.get("ownedCopy") is None:
            body.pop("ownedCopy", None)
        return body

    @classmethod
    def from_medium(cls, medium: SearchedMedium) -> SearchResultModel:
        """Map one result.

        Args:
            medium: The service's result.

        Returns:
            The body; a result whose provider id is not a number has no ``ids``.
        """
        ref = None
        if medium.provider_id > 0:
            ref = (
                MediaRef(tmdb_id=medium.provider_id)
                if medium.provider == "tmdb"
                else MediaRef(tvdb_id=medium.provider_id)
            )
        return cls(
            title=medium.title,
            year=medium.year,
            kind="movie" if medium.kind == "movie" else "show",
            overview=medium.overview or "",
            owned=medium.owned,
            followed=medium.followed,
            ids=ids_of(ref),
            poster=medium.poster_url,
            owned_copy=None if medium.owned_copy is None else OwnedCopyModel.from_copy(medium.owned_copy),
        )


class SearchDegradedModel(ContractModel):
    """The contract's ``SearchDegraded``: one provider a served lot is missing, and why.

    Attributes:
        provider: Which provider failed.
        cause: ``key_refused`` when it refused the key it was given, ``unavailable`` otherwise.
    """

    provider: Literal["tvdb", "tmdb"]
    cause: Literal["key_refused", "unavailable"]


class SearchResults(ContractModel):
    """The contract's ``SearchResults``: one page of a search, or the media found by an identifier.

    Attributes:
        total: How many the provider has.
        shown: How many this page carries.
        results: The page, best first.
        degraded: The providers one of whose searches failed while the page was served without it,
            so that results may be missing; empty for a whole lot.
    """

    total: int
    shown: int
    results: list[SearchResultModel]
    degraded: list[SearchDegradedModel] = []

    @classmethod
    def from_page(cls, page: SearchPage) -> SearchResults:
        """Map one page of a search.

        Args:
            page: The service's page.

        Returns:
            The body.
        """
        results = [SearchResultModel.from_medium(medium) for medium in page.results]
        degraded = [SearchDegradedModel(provider=one.provider, cause=one.cause) for one in page.degraded]  # type: ignore[arg-type]
        return cls(total=page.total, shown=len(results), results=results, degraded=degraded)

    @classmethod
    def from_media(cls, media: tuple[SearchedMedium, ...]) -> SearchResults:
        """Map the media an identifier resolved to.

        Args:
            media: The media found, possibly none.

        Returns:
            The body; its total is what was found.
        """
        results = [SearchResultModel.from_medium(medium) for medium in media]
        return cls(total=len(results), shown=len(results), results=results)

    @classmethod
    def empty(cls) -> SearchResults:
        """The answer to a search with nothing to search for, or an identifier no source knows.

        Returns:
            No result.
        """
        return cls(total=0, shown=0, results=[])


class SuggestionsShownModel(ContractModel):
    """The contract's ``SuggestionsShown``: the cards in front of a reader who asks for others.

    Attributes:
        shown: Their handles.
        kind: The kind read alone, ``None`` for both.
    """

    shown: list[str] = Field(max_length=2000)
    kind: Literal["movie", "show"] | None = None


class SuggestionsTurnModel(ContractModel):
    """The contract's ``SuggestionsTurn``: how asking for others ended.

    Attributes:
        restarted: Every card had been shown: the deck starts again.
    """

    restarted: bool


class SuggestionReasonModel(ContractModel):
    """The contract's ``SuggestionReason``: a code the interface words, and the values its words name.

    Attributes:
        code: Why the title is suggested.
        titles: The titles the reason names; empty when nothing holds the seed any more.
        count: How many titles recommend it, ``None``: the deck counts none (a title is stored
            for the first seed that recommended it).
        season: The season a ``new_season`` title is proposed for; ``None`` for any other reason.
        airs_on: The day that season starts, or started.
    """

    code: Literal[
        "similar_to_viewed",
        "similar_to_owned",
        "similar_to_followed",
        "on_plex_watchlist",
        "popular_now",
        "new_season",
        "for_you",
    ]
    titles: list[str]
    count: int | None
    season: int | None
    airs_on: date | None


class SuggestionModel(ContractModel):
    """The contract's ``Suggestion``: one card of the deck.

    Attributes:
        id: The card's handle, which a rejection and its undo address it by.
        title: The provider's title.
        year: The release or first-air year, ``None`` when the provider gives none.
        kind: ``movie`` or ``show``.
        rating: The provider's rating, ``None`` when none came with the title (row 940).
        why: The reason's code and parameters, which the interface words.
        ids: Its provider identity, ``None`` when it has none the library knows.
        poster: The poster's address, ``None`` when none is known.
        poster_high_definition: The full-screen poster, ``None``: the deck keeps none.
        standing: What already stands of a title of the reader's watchlist: ``held`` by the library,
            ``followed``, or ``requested`` (a film asked for); ``None`` when nothing does.
    """

    id: str
    title: str
    year: int | None
    kind: Literal["movie", "show"]
    rating: float | None
    why: SuggestionReasonModel
    ids: ProviderIdsOrNull
    poster: str | None
    poster_high_definition: str | None
    standing: Literal["held", "followed", "requested"] | None

    @classmethod
    def from_card(cls, card: SuggestedMedium) -> SuggestionModel:
        """Map one card of the deck.

        Args:
            card: The service's card.

        Returns:
            The body.
        """
        return cls(
            id=card.suggestion_id,
            title=card.title,
            year=card.year,
            kind=card.kind,
            rating=card.rating,
            why=SuggestionReasonModel(
                code=card.reason,
                titles=list(card.reason_titles),
                count=None,
                season=card.season,
                airs_on=card.airs_on,
            ),
            ids=ids_of(card.ids),
            poster=card.poster,
            poster_high_definition=None,
            standing=card.standing,
        )


class MissingSourceModel(ContractModel):
    """The contract's ``MissingSource``: one provider that could recommend and does not.

    Attributes:
        provider: The provider's name.
        secret: The key of the secret it needs.
        cause: ``key_missing`` (the secret is not set) or ``not_configured`` (it is set, the provider is not listed).
    """

    provider: str
    secret: str
    cause: Literal["key_missing", "not_configured"]


class SuggestionsUnavailableModel(ContractModel):
    """The contract's ``SuggestionsUnavailable``: why the deck cannot be refilled.

    Attributes:
        reason: ``no_source``: no provider that recommends is able to run; ``no_seed``: nothing is held nor followed.
        sources: The recommenders, each with why it is no source; empty for ``no_seed``.
    """

    reason: Literal["no_source", "no_seed"]
    sources: list[MissingSourceModel]


class RecommendationSourceModel(ContractModel):
    """The contract's ``RecommendationSource``: how the last suggestions refresh's ask of one source ended (row 916).

    Attributes:
        provider: The source's name.
        outcome: ``answered``, ``refused`` (it refuses our key: 401, 403), ``unreachable`` (a timeout, a 5xx, a 429)
            or ``never_asked``.
        http_status: The refusal's status, or the outage's last one; ``None`` when none came or none applies.
        at: When the refresh asked it, epoch seconds; ``None`` when never asked.
    """

    provider: str
    outcome: SourceState
    http_status: int | None
    at: int | None

    @classmethod
    def of(cls, fact: SourceFact) -> RecommendationSourceModel:
        """Map one source's fact.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        return cls(provider=fact.provider, outcome=fact.outcome, http_status=fact.http_status, at=fact.asked_at)


class SuggestionTotalsModel(ContractModel):
    """The contract's ``SuggestionTotals``: what there is to discover, by kind (row 939).

    Attributes:
        movies: The films the reader neither owns, follows nor rejected, over the whole deck.
        shows: The shows, likewise.
        plex: The titles of the reader's own Plex watchlist, the list read apart; 0 when they have none.
        seasons: The shows of the library with a new season to propose, the other list read apart.
    """

    movies: int
    shows: int
    plex: int
    seasons: int


class SuggestionsRefreshModel(ContractModel):
    """The contract's ``SuggestionsRefresh``: how the deck is rebuilt.

    Attributes:
        cron: The schedule it is rebuilt on, a 5-field cron expression; ``None`` when nothing rebuilds it by itself.
    """

    cron: str | None


class SuggestionPageModel(ContractModel):
    """The contract's ``SuggestionPage``: one page of the suggestions deck.

    Attributes:
        suggestions: The page's cards, in deck order.
        next_cursor: The ``cursor`` the next page is asked with, ``None`` once the deck has no more.
        unavailable: Why the deck cannot be refilled, on the deck's first page; absent otherwise.
        source: The provider the deck was fed by (row 924), ``None`` when the deck holds no card.
        totals: What there is to discover, by kind, counted over the deck, on the first page; absent otherwise.
        refresh: How the deck is rebuilt, on the first page; absent otherwise.
    """

    suggestions: list[SuggestionModel]
    next_cursor: str | None
    source: str | None
    unavailable: SuggestionsUnavailableModel | None = None
    totals: SuggestionTotalsModel | None = None
    refresh: SuggestionsRefreshModel | None = None

    @model_serializer(mode="wrap")
    # NO RETURN ANNOTATION ON PURPOSE: one would replace the body's schema in the contract with a bare object.
    def _omit_absent_reason(self, handler: SerializerFunctionWrapHandler):  # type: ignore[no-untyped-def]
        """Leave ``unavailable``, ``totals`` and ``refresh`` out of the body when the page says nothing of them.

        Args:
            handler: Pydantic's own serialisation of the model.

        Returns:
            The body, without those that are ``None``.
        """
        body = handler(self)
        for absent in ("unavailable", "totals", "refresh"):
            if body.get(absent) is None:
                body.pop(absent, None)
        return body

    @classmethod
    def from_page(cls, page: SuggestionPage) -> SuggestionPageModel:
        """Map one page of the deck.

        Args:
            page: The service's page.

        Returns:
            The body.
        """
        return cls(
            suggestions=[SuggestionModel.from_card(card) for card in page.items],
            next_cursor=page.after,
            source=page.source,
            unavailable=(
                SuggestionsUnavailableModel(
                    reason="no_source",
                    sources=[
                        MissingSourceModel(provider=one.provider, secret=one.secret, cause=one.cause)
                        for one in page.no_source
                    ],
                )
                if page.no_source
                else SuggestionsUnavailableModel(reason="no_seed", sources=[])
                if page.nothing_to_resemble
                else None
            ),
            totals=(
                None
                if page.totals is None
                else SuggestionTotalsModel(
                    movies=page.totals.get("movie", 0),
                    shows=page.totals.get("show", 0),
                    plex=page.plex_total or 0,
                    seasons=page.seasons_total or 0,
                )
            ),
            refresh=SuggestionsRefreshModel(cron=page.refresh_cron) if page.refresh_told else None,
        )


class RankingThresholdBody(ContractModel):
    """The contract's ``RankingThreshold``.

    Attributes:
        at: The threshold: bytes for a size, a count for seeders. A size may be written as the file allows,
            a literal such as ``"1GB"``; it reads as bytes, as the engine's ``ThresholdEntry`` reads it.
        score: The score awarded when the field meets it.
    """

    at: float | str
    score: int

    @field_validator("at", mode="after")
    @classmethod
    def _read_size_literal(cls, value: float | str) -> float:
        """Read a size literal as bytes, the way the engine reads the same file.

        ``ranking.json5`` lets a size threshold be written ``"1GB"``; the engine converts it with ``ByteSize``.
        The preview reads the file the engine ranks with, so it converts the same way instead of refusing it.

        Args:
            value: The threshold as sent: a number, or a size literal.

        Returns:
            The threshold as a number.

        Raises:
            ValueError: The text is no size literal (becomes ``request.invalid``).
        """
        return float(ByteSize.parse(value).bytes) if isinstance(value, str) else value


class RankingCriterionBody(ContractModel):
    """The contract's ``RankingCriterion``.

    Attributes:
        field: The release field it scores.
        weight: The multiplier applied to its score.
        values: A score per value, for a categorical field.
        thresholds: Ordered thresholds, for a numeric field.
        prefer: For thresholds, whether higher or lower is better.
    """

    field: str
    weight: float
    values: dict[str, int] | None = None
    thresholds: list[RankingThresholdBody] | None = None
    prefer: _Prefer = None

    def to_engine(self) -> RankingCriterion:
        """Translate the criterion to the engine's, field name included.

        The contract spells a field the way the API does (``trackerRatioState``); the engine reads the
        attribute of ``TrackerResult`` (``tracker_ratio_state``). Any other name is the
        engine's own and passes as written.

        Returns:
            The engine's criterion.
        """
        return RankingCriterion(
            field=_ENGINE_FIELD.get(self.field, self.field),
            weight=self.weight,
            values=self.values,
            thresholds=None
            if self.thresholds is None
            else [ThresholdEntry(at=int(t.at), score=t.score) for t in self.thresholds],
            prefer=self.prefer,
        )


class RankingBonusesBody(ContractModel):
    """The contract's ``RankingBonuses``.

    Attributes:
        freeleech: Added to a freeleech release.
        silverleech: Added to a silverleech release.
    """

    freeleech: int
    silverleech: int


class RankingConfigBody(ContractModel):
    """The contract's ``RankingConfig``: the ranking the preview scores the samples under.

    Attributes:
        criteria: Every criterion, in order.
        min_seeders: A release with fewer seeders is excluded.
        bonuses: The bonuses.
    """

    criteria: list[RankingCriterionBody]
    min_seeders: int
    bonuses: RankingBonusesBody

    def to_engine(self) -> RankingConfig:
        """Translate the ranking to the engine's.

        Returns:
            The engine's ranking.
        """
        return RankingConfig(
            criteria=[criterion.to_engine() for criterion in self.criteria],
            bonuses=RankingBonuses(freeleech=self.bonuses.freeleech, silverleech=self.bonuses.silverleech),
            min_seeders=self.min_seeders,
        )


class RankingPreviewReleaseModel(ContractModel):
    """The contract's ``RankingPreviewRelease``: one sample scored under the ranking asked for.

    Attributes:
        title: The release's title.
        provider: The tracker it stands for.
        size_bytes: Its size.
        seeders: Its seeders.
        leechers: Its leechers.
        freeleech: Whether it is freeleech.
        resolution: Its resolution token.
        codec: Its video codec token.
        source: Its media source token.
        language: Its language marker.
        score: Its score under that ranking.
        excluded: Whether it has fewer seeders than ``minSeeders``.
        tracker_ratio_state: Where its tracker's ratio stands against that tracker's own economy.
    """

    title: str
    provider: str
    size_bytes: int
    seeders: int
    leechers: int
    freeleech: bool
    resolution: str | None
    codec: str | None
    source: str | None
    language: str | None
    score: int
    excluded: bool
    tracker_ratio_state: _RatioState

    @classmethod
    def from_preview(cls, release: PreviewedRelease) -> RankingPreviewReleaseModel:
        """Map one scored sample.

        Args:
            release: The service's scored sample.

        Returns:
            The body.
        """
        return cls(
            title=release.title,
            provider=release.provider,
            size_bytes=release.size_bytes,
            seeders=release.seeders,
            leechers=release.leechers,
            freeleech=release.freeleech,
            resolution=release.resolution,
            codec=release.codec,
            source=release.source,
            language=release.language,
            score=release.score,
            excluded=release.excluded,
            tracker_ratio_state=release.tracker_ratio_state,  # type: ignore[arg-type]  # a standing the service validated
        )


class RankingPreviewModel(ContractModel):
    """The contract's ``RankingPreview``: the sample set, scored and ordered.

    Attributes:
        ranked: Every sample, scored, in the order the ranking puts them.
        known_trackers: The configured trackers, the values a tracker-keyed criterion is offered.
    """

    ranked: Annotated[list[RankingPreviewReleaseModel], Field(description="every sample, scored")]
    known_trackers: list[str]
