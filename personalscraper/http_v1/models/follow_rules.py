"""The follow rules' bodies: a rule, the titles it proposes, a draft's preview, and the writes' bodies.

Written from the contract's ``FollowRule``, ``RuleMatch``, ``RuleMatches``, ``RulePreview``, ``RuleSubject`` and
``RuleRequestOutcome``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema

from personalscraper.app.acquisition.follow_rules import (
    MAX_AUTO_PER_WEEK,
    MAX_REQUESTS_PER_CALL,
    FollowsEstimate,
    MatchView,
    RequestOutcome,
    RuleChange,
    RuleDraft,
    RuleMatches,
    RuleView,
    SizeEstimate,
)
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.acquisition_reads import ProviderIdsOrNull, ids_of

RuleCriterion = Literal["studio", "director", "actor", "collection", "title", "imdb"]
RuleKinds = Literal["movie", "show", "both"]

#: ``FollowRule.failure``, with the ``null`` the contract lists among its members.
_Failure = Annotated[
    Literal["refused", "unreachable", "gone"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["refused", "unreachable", "gone", None]}),
]

#: ``RuleMatch.autoFailure``, likewise.
_AutoFailure = Annotated[
    Literal["no_tvdb_id", "ids_unread", "seasons_unread", "request_failed", "not_out", "not_allowed"] | None,
    WithJsonSchema(
        {
            "type": ["string", "null"],
            "enum": ["no_tvdb_id", "ids_unread", "seasons_unread", "request_failed", "not_out", "not_allowed", None],
        }
    ),
]


class RuleCountsModel(ContractModel):
    """The contract's ``RuleCounts``: how many of a rule's titles stand at each state.

    Attributes:
        proposed: Waiting for an answer.
        requested: Already asked for.
        held: Held by the library, now or before.
        refused: Refused by the account.
    """

    proposed: int
    requested: int
    held: int
    refused: int


class FollowRuleModel(ContractModel):
    """The contract's ``FollowRule``: a rule as its account reads it.

    Attributes:
        id: The rule's handle.
        criterion: What it matches on.
        value: What it matches: a provider id, the words of a title, or an IMDb id.
        label: Its name.
        kinds: Films, shows or both.
        since_year: The first year it covers, ``None`` for all.
        paused: Whether it is paused.
        auto_per_week: The most it asks for by itself in seven days, ``None`` when it never does.
        automatic_this_week: The places the account's rules took by themselves in the last seven days.
        created_at: When it was made, epoch seconds.
        matched_at: When its titles were last read whole, ``None`` until then.
        failure: Why the last ask of the provider gave nothing, ``None`` when it answered.
        total: How many titles the provider counts for it, read or not.
        read: How many of them were read.
        unread: How many shows are missing from its titles, their record not read; read again the next day.
        possession_unknown: The library cannot say what it holds.
        counts: Its titles by state.
    """

    id: int
    criterion: RuleCriterion
    value: str
    label: str
    kinds: RuleKinds
    since_year: int | None
    paused: bool
    auto_per_week: int | None
    automatic_this_week: int
    created_at: float
    matched_at: float | None
    failure: _Failure
    total: int
    read: int
    unread: int
    possession_unknown: bool
    counts: RuleCountsModel

    @classmethod
    def from_view(cls, view: RuleView) -> FollowRuleModel:
        """Map a rule.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        rule = view.rule
        assert rule.id is not None  # read from the store
        return cls(
            id=rule.id,
            criterion=rule.criterion,
            value=rule.value,
            label=rule.label,
            kinds=rule.kinds,
            since_year=rule.since_year,
            paused=rule.paused,
            auto_per_week=rule.auto_per_week,
            automatic_this_week=view.automatic_this_week,
            created_at=rule.created_at,
            matched_at=rule.matched_at,
            failure=rule.failure,
            total=rule.catalogue_total,
            read=rule.catalogue_read,
            unread=rule.unread,
            possession_unknown=view.possession_unknown,
            counts=RuleCountsModel(
                proposed=view.counts["proposed"],
                requested=view.counts["requested"],
                held=view.counts["held"],
                refused=view.counts["refused"],
            ),
        )


class RuleMatchModel(ContractModel):
    """The contract's ``RuleMatch``: one title a rule matched.

    Attributes:
        id: Its handle, ``<kind>:tmdb:<id>``.
        title: Its title.
        kind: ``movie`` or ``show``.
        year: Its year, ``None`` when it has no date.
        release_date: Its release (or first air) date, ISO, ``None`` when unknown.
        poster: Its poster's address, or ``None``.
        ids: Its provider identity, which its sheet opens by.
        episodes: A show's number of episodes, ``None`` for a film or when unknown.
        state: Where it stands for the account.
        automatic: The rule asked for it by itself.
        waiting: The rule may ask for it by itself, and it waits for a place in the week.
        seasons_beyond: The seasons out of a show, when they are more than the week's number: the rule never asks for
            it by itself. ``None`` otherwise.
        auto_failure: Why the rule could not ask for it by itself, ``None`` when nothing failed.
        estimated_bytes: What it would weigh, about; ``None`` when nothing tells, or when it is not proposed.
    """

    id: str
    title: str
    kind: Literal["movie", "show"]
    year: int | None
    release_date: str | None
    poster: str | None
    ids: ProviderIdsOrNull
    episodes: int | None
    state: Literal["proposed", "requested", "held", "refused"]
    automatic: bool
    waiting: bool
    seasons_beyond: int | None
    auto_failure: _AutoFailure
    estimated_bytes: int | None

    @classmethod
    def from_view(cls, view: MatchView) -> RuleMatchModel:
        """Map one title.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        match = view.match
        return cls(
            id=view.match_id,
            title=match.title,
            kind=match.kind,
            year=match.year,
            release_date=match.release_date,
            poster=match.poster,
            ids=ids_of(match.ref),
            episodes=match.episodes,
            state=view.state,
            automatic=view.automatic,
            waiting=view.waiting,
            seasons_beyond=view.seasons_beyond,
            auto_failure=view.auto_failure,
            estimated_bytes=view.estimate,
        )


class SizeEstimateModel(ContractModel):
    """The contract's ``SizeEstimate``: what the proposals would weigh together, about.

    Attributes:
        bytes: The sum of the sizes known.
        unknown: How many titles it leaves out.
    """

    bytes: int
    unknown: int

    @classmethod
    def from_estimate(cls, estimate: SizeEstimate) -> SizeEstimateModel:
        """Map an estimate.

        Args:
            estimate: The service's.

        Returns:
            The body.
        """
        return cls(bytes=estimate.bytes, unknown=estimate.unknown)


class RuleMatchesModel(ContractModel):
    """The contract's ``RuleMatches``: a rule and every title it matched.

    Attributes:
        rule: The rule.
        matches: Its titles, the proposals first.
        estimate: What the proposals would weigh together.
    """

    rule: FollowRuleModel
    matches: list[RuleMatchModel]
    estimate: SizeEstimateModel

    @classmethod
    def from_matches(cls, read: RuleMatches) -> RuleMatchesModel:
        """Map a rule's titles.

        Args:
            read: The service's answer for a stored rule.

        Returns:
            The body.
        """
        assert read.view is not None  # a stored rule's answer carries it
        return cls(
            rule=FollowRuleModel.from_view(read.view),
            matches=[RuleMatchModel.from_view(one) for one in read.matches],
            estimate=SizeEstimateModel.from_estimate(read.estimate),
        )


class RulePreviewModel(ContractModel):
    """The contract's ``RulePreview``: what a rule would propose, nothing stored.

    Attributes:
        matches: Its titles, the proposals first.
        total: How many the provider counts, read or not.
        read: How many of them were read.
        unread: How many shows are missing from its titles, their record not read.
        possession_unknown: The library cannot say what it holds.
        estimate: What the proposals would weigh together.
        existing_rule_id: The account's rule on the same thing, ``None`` when it has none.
    """

    matches: list[RuleMatchModel]
    total: int
    read: int
    unread: int
    possession_unknown: bool
    estimate: SizeEstimateModel
    existing_rule_id: int | None

    @classmethod
    def from_matches(cls, read: RuleMatches) -> RulePreviewModel:
        """Map a draft's titles.

        Args:
            read: The service's answer.

        Returns:
            The body.
        """
        return cls(
            matches=[RuleMatchModel.from_view(one) for one in read.matches],
            total=read.total,
            read=read.read,
            unread=read.unread,
            possession_unknown=read.possession_unknown,
            estimate=SizeEstimateModel.from_estimate(read.estimate),
            existing_rule_id=read.existing,
        )


class RuleSubjectModel(ContractModel):
    """The contract's ``RuleSubject``: a studio, a director or a collection a name found.

    Attributes:
        value: Its provider id, the rule's ``value``.
        name: Its name, the rule's ``label``.
        detail: What tells it from its namesakes: a country, the titles a person is known for; empty when nothing.
        image: Its logo, portrait or poster, or ``None``.
    """

    value: str
    name: str
    detail: str
    image: str | None


class RuleRequestOutcomeModel(ContractModel):
    """The contract's ``RuleRequestOutcome``: what asking for one proposal came to.

    Attributes:
        id: The title's handle.
        result: ``requested``, ``already_requested``, ``held`` or ``failed``.
    """

    id: str
    result: Literal["requested", "already_requested", "held", "failed"]

    @classmethod
    def from_outcome(cls, outcome: RequestOutcome) -> RuleRequestOutcomeModel:
        """Map an outcome.

        Args:
            outcome: The service's.

        Returns:
            The body.
        """
        return cls(id=outcome.match_id, result=outcome.result)


class CreateFollowRuleBody(ContractModel):
    """The contract's ``createFollowRule`` body.

    Attributes:
        criterion: What the rule matches on.
        value: What it matches.
        label: Its name; the words themselves, or the title found, when absent.
        kinds: Films, shows or both.
        since_year: The first year it covers.
        auto_per_week: The most it may ask for by itself in seven days; absent or ``None``, never.
    """

    criterion: RuleCriterion
    value: str
    label: str = ""
    kinds: RuleKinds = "both"
    since_year: int | None = None
    auto_per_week: int | None = Field(default=None, ge=1, le=MAX_AUTO_PER_WEEK)

    def draft(self) -> RuleDraft:
        """Read the rule stated.

        Returns:
            The service's draft.
        """
        return RuleDraft(
            criterion=self.criterion,
            value=self.value,
            kinds=self.kinds,
            since_year=self.since_year,
            label=self.label,
            auto_per_week=self.auto_per_week,
        )


class UpdateFollowRuleBody(ContractModel):
    """The contract's ``updateFollowRule`` body: a field left out is left as it is.

    Attributes:
        kinds: Films, shows or both.
        since_year: The first year it covers; ``None`` lifts it.
        paused: Whether it is paused.
        auto_per_week: The most it may ask for by itself in seven days; ``None``, never again.
    """

    kinds: RuleKinds = "both"
    since_year: int | None = None
    paused: bool = False
    auto_per_week: int | None = Field(default=None, ge=1, le=MAX_AUTO_PER_WEEK)

    def change(self) -> RuleChange:
        """Read what changes.

        Returns:
            The service's change, naming the fields the body gave.
        """
        return RuleChange(
            changed=self.model_fields_set,
            kinds=self.kinds,
            since_year=self.since_year,
            paused=self.paused,
            auto_per_week=self.auto_per_week,
        )


class RequestRuleMatchesBody(ContractModel):
    """The contract's ``requestRuleMatches`` body.

    Attributes:
        match_ids: The proposals asked for.
    """

    match_ids: list[str] = Field(min_length=1, max_length=MAX_REQUESTS_PER_CALL)


class FollowEstimateItemModel(ContractModel):
    """The contract's ``FollowEstimateItem``.

    Attributes:
        medium: The title, as asked.
        kind: ``movie`` or ``show``.
        seasons: A show's seasons already out, or ``None``.
        episodes: Their episodes, or ``None``.
        bytes: About what it would weigh, or ``None``.
    """

    medium: str
    kind: Literal["movie", "show"]
    seasons: int | None
    episodes: int | None
    bytes: int | None


class FollowEstimateModel(ContractModel):
    """The contract's ``FollowEstimate``.

    Attributes:
        items: One per title asked.
        estimate: Their sum.
    """

    items: list[FollowEstimateItemModel]
    estimate: SizeEstimateModel

    @classmethod
    def from_estimate(cls, read: FollowsEstimate) -> FollowEstimateModel:
        """Map an estimate.

        Args:
            read: The service's.

        Returns:
            The body.
        """
        return cls(
            items=[
                FollowEstimateItemModel(
                    medium=one.medium,
                    kind="show" if one.kind == "show" else "movie",
                    seasons=one.seasons,
                    episodes=one.episodes,
                    bytes=one.bytes,
                )
                for one in read.items
            ],
            estimate=SizeEstimateModel.from_estimate(read.estimate),
        )
