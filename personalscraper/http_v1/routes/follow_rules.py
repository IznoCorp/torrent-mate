"""The follow rules' routes: state a rule, read what it proposes, ask for it or refuse it.

The contract files them under its ``acquisition`` tag. Each route makes ONE call on the rules' service; what a rule
matches, where each title stands and what asking for one does are the service's.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Path, Query
from pydantic import StringConstraints

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.acquisition.follow_rules import RuleDraft
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES, SQLITE_MAX_INTEGER
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.acquisition import Acknowledgement
from personalscraper.http_v1.models.follow_rules import (
    CreateFollowRuleBody,
    FollowEstimateModel,
    FollowRuleModel,
    RequestRuleMatchesBody,
    RuleCriterion,
    RuleKinds,
    RuleMatchesModel,
    RulePreviewModel,
    RuleRequestOutcomeModel,
    RuleSubjectModel,
    UpdateFollowRuleBody,
)

router = APIRouter()

#: The refusals of an act on one rule: the contract declares 404 for a rule the account does not have.
_RULE_RESPONSES = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

RuleIdParam = Annotated[
    int, Path(alias="ruleId", ge=1, le=SQLITE_MAX_INTEGER, description="the rule's handle, its `FollowRule.id`")
]
MatchIdParam = Annotated[
    str,
    Path(
        alias="matchId",
        description="the title's handle, its `RuleMatch.id` as it came",
        json_schema_extra={"pattern": "^(movie|show):tmdb:[0-9]+$"},
    ),
]
_VALUE_DESCRIPTION = (
    "what it matches: the TMDB id of a studio, a director or a collection (`RuleSubject.value`), the words of a "
    "title, or an IMDb id (`tt…`)"
)


@router.get(
    "/acquisition/rules",
    operation_id="readFollowRules",
    response_model=list[FollowRuleModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_follow_rules(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[FollowRuleModel]:
    """The signed-in account's own rules, the newest first.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The rules, each with its titles counted by state.
    """
    return [FollowRuleModel.from_view(one) for one in app_services.acquisition.rules.read(signed_in)]


@router.post(
    "/acquisition/rules",
    operation_id="createFollowRule",
    response_model=FollowRuleModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def create_follow_rule(
    body: Annotated[CreateFollowRuleBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowRuleModel:
    """State a rule: its titles are proposed, none is asked for.

    Args:
        body: The rule.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The rule, its proposals counted.

    Raises:
        AppBadRequest: ``request.invalid`` naming what cannot be read.
        AppConflict: ``rule.already_exists`` when the account has a rule on the same thing;
            ``rule.too_many`` when it has as many as it may.
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    return FollowRuleModel.from_view(app_services.acquisition.rules.create(signed_in, body.draft()))


@router.get(
    "/acquisition/rules/subjects",
    operation_id="searchRuleSubjects",
    response_model=list[RuleSubjectModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def search_rule_subjects(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    criterion: Annotated[Literal["studio", "director", "actor", "collection"], Query(description="what is looked for")],
    query: Annotated[str, Query(description="what was typed")],
) -> list[RuleSubjectModel]:
    """The studios, directors or collections a name names.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        criterion: What is looked for.
        query: What was typed.

    Returns:
        What the provider found; empty under two characters.

    Raises:
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    return [
        RuleSubjectModel(value=str(one.subject_id), name=one.name, detail=one.detail, image=one.image)
        for one in app_services.acquisition.rules.find_subjects(signed_in, criterion, query)
    ]


@router.get(
    "/acquisition/followed/estimate",
    operation_id="estimateFollows",
    response_model=FollowEstimateModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def estimate_follows(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    medium: Annotated[
        list[Annotated[str, StringConstraints(pattern=r"^(movie|show):tmdb:[0-9]{1,9}$")]],
        Query(min_length=1, max_length=10, description="the titles, each `movie:tmdb:<id>` or `show:tmdb:<id>`"),
    ],
) -> FollowEstimateModel:
    """What following some titles would ask for; nothing is followed.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        medium: The titles.

    Returns:
        Their seasons and weight.

    Raises:
        AppUnavailable: ``provider.unavailable`` when no client is built.
    """
    return FollowEstimateModel.from_estimate(app_services.acquisition.rules.estimate_follows(signed_in, medium))


@router.get(
    "/acquisition/rules/preview",
    operation_id="previewFollowRule",
    response_model=RulePreviewModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def preview_follow_rule(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    criterion: Annotated[RuleCriterion, Query(description="what the rule matches on")],
    value: Annotated[str, Query(description=_VALUE_DESCRIPTION)],
    kinds: Annotated[RuleKinds, Query(description="films, shows or both")] = "both",
    since_year: Annotated[int | None, Query(alias="sinceYear", description="the first year it covers")] = None,
) -> RulePreviewModel:
    """What a rule would propose; nothing is stored.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        criterion: What the rule matches on.
        value: What it matches.
        kinds: Films, shows or both.
        since_year: The first year it covers.

    Returns:
        The titles, their count and about what they would weigh.

    Raises:
        AppBadRequest: ``request.invalid`` naming what cannot be read.
        AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``.
    """
    draft = RuleDraft(criterion=criterion, value=value, kinds=kinds, since_year=since_year)
    return RulePreviewModel.from_matches(app_services.acquisition.rules.preview(signed_in, draft))


@router.patch(
    "/acquisition/rules/{ruleId}",
    operation_id="updateFollowRule",
    response_model=FollowRuleModel,
    status_code=200,
    responses=_RULE_RESPONSES,
)
def update_follow_rule(
    rule_id: RuleIdParam,
    body: Annotated[UpdateFollowRuleBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FollowRuleModel:
    """Pause or resume a rule, change what it covers, or whether it may ask by itself.

    Args:
        rule_id: The rule.
        body: What changes; a field left out is left as it is.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The rule as it now stands.

    Raises:
        AppBadRequest: ``request.invalid`` naming what cannot be read.
        AppNotFound: ``rule.not_found``.
        AppUnavailable: The rule covers one kind more and the provider did not answer.
    """
    return FollowRuleModel.from_view(app_services.acquisition.rules.update(signed_in, rule_id, body.change()))


@router.delete(
    "/acquisition/rules/{ruleId}",
    operation_id="deleteFollowRule",
    response_model=Acknowledgement,
    status_code=200,
    responses=_RULE_RESPONSES,
)
def delete_follow_rule(
    rule_id: RuleIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledgement:
    """Delete a rule; what it asked for stays, and still says which rule asked.

    Args:
        rule_id: The rule.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppNotFound: ``rule.not_found``.
    """
    app_services.acquisition.rules.remove(signed_in, rule_id)
    return Acknowledgement(ok=True)


@router.get(
    "/acquisition/rules/{ruleId}/matches",
    operation_id="readFollowRuleMatches",
    response_model=RuleMatchesModel,
    status_code=200,
    responses=_RULE_RESPONSES,
)
def read_follow_rule_matches(
    rule_id: RuleIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RuleMatchesModel:
    """A rule and every title it matched, the proposals first.

    Args:
        rule_id: The rule.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The rule, its titles and about what its proposals would weigh.

    Raises:
        AppNotFound: ``rule.not_found``.
    """
    return RuleMatchesModel.from_matches(app_services.acquisition.rules.matches(signed_in, rule_id))


@router.post(
    "/acquisition/rules/{ruleId}/requests",
    operation_id="requestRuleMatches",
    response_model=list[RuleRequestOutcomeModel],
    status_code=200,
    responses=_RULE_RESPONSES,
)
def request_rule_matches(
    rule_id: RuleIdParam,
    body: Annotated[RequestRuleMatchesBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[RuleRequestOutcomeModel]:
    """Ask for proposals of a rule: each becomes a follow of the signed-in account.

    Args:
        rule_id: The rule.
        body: The proposals.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What each came to.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``matchIds``.
        AppNotFound: ``rule.not_found``.
    """
    outcomes = app_services.acquisition.rules.request(signed_in, rule_id, body.match_ids)
    return [RuleRequestOutcomeModel.from_outcome(one) for one in outcomes]


@router.post(
    "/acquisition/rules/{ruleId}/matches/{matchId}/refusal",
    operation_id="refuseRuleMatch",
    response_model=Acknowledgement,
    status_code=200,
    responses=_RULE_RESPONSES,
)
def refuse_rule_match(
    rule_id: RuleIdParam,
    match_id: MatchIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledgement:
    """Refuse a proposal: it is never proposed to the account again.

    Args:
        rule_id: The rule.
        match_id: The title.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``matchId``.
        AppNotFound: ``rule.not_found``.
    """
    app_services.acquisition.rules.refuse(signed_in, rule_id, match_id)
    return Acknowledgement(ok=True)


@router.delete(
    "/acquisition/rules/{ruleId}/matches/{matchId}/refusal",
    operation_id="undoRuleMatchRefusal",
    response_model=Acknowledgement,
    status_code=200,
    responses=_RULE_RESPONSES,
)
def undo_rule_match_refusal(
    rule_id: RuleIdParam,
    match_id: MatchIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> Acknowledgement:
    """Take a refusal back: the title is proposed again.

    Args:
        rule_id: The rule.
        match_id: The title.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``matchId``.
        AppNotFound: ``rule.not_found``.
    """
    app_services.acquisition.rules.undo_refusal(signed_in, rule_id, match_id)
    return Acknowledgement(ok=True)
