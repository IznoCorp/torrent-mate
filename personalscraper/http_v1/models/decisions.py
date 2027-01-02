"""The decisions' bodies: both lists, the verbs' asks and answers (K4b P19).

Written from the contract's ``decisions`` operations, ``PendingDecision``, ``SettledDecision``,
``DecisionChoice`` and ``DecisionCandidate``. The service's facts are shaped here:

* a candidate's ``provider_id`` and ``poster_url`` are the contract's ``id`` and ``poster``; a candidate
  with no poster carries ``withoutPoster`` true;
* ``mediaId`` is the staged medium the decision's folder is, as its staging card names it
  (:class:`~personalscraper.app.decisions.staged_medium.DecisionMedia`), ``null`` where no card names
  the folder;
* ``journeyId`` is the latest tunnel opened on the decision's folder, ``null`` where none was (row 141);
* a pending decision's ``id`` is the row's key, the one it keeps once settled (row 141).
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

from personalscraper.app.decisions.staged_medium import DecisionPlaces, HeldIdentity
from personalscraper.app.tunnels.decisions import (
    DecisionChoice,
    Decisions,
    PendingDecision,
    Reopened,
    SettledDecision,
)
from personalscraper.core.decision_port import ReleasedFolder
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.text import SearchText, TitleText

if TYPE_CHECKING:
    from personalscraper.scraper.decision_candidate import DecisionCandidate

#: The contract's ``DecisionState``.
_DecisionState = Literal["resolved", "dismissed", "superseded"]

#: The contract's ``DecisionRoute``.
_DecisionRoute = Literal["pick", "search_override"]

#: The contract's ``DecisionOrigin``: a person's two routes, and the engine's own match.
_DecisionOrigin = Literal["pick", "search_override", "auto_match"]


class DecisionCandidateModel(ContractModel):
    """The contract's ``DecisionCandidate``: one medium a decision offers, or a search found.

    Attributes:
        title: Its title.
        year: Its year; ``None`` where the provider names none.
        provider: ``tmdb`` or ``tvdb``.
        id: The provider's id.
        score: The match score.
        without_poster: True where the provider has no poster.
        overview: Its overview, where the provider gives one.
        poster: Its own poster's address, or ``None``.
        held: True where the library held it when the question was filed.
    """

    title: str
    year: int | None
    provider: str
    id: int
    score: float
    without_poster: bool | None = None
    overview: str | None = None
    poster: str | None
    held: bool | None = None

    @classmethod
    def from_candidate(cls, candidate: DecisionCandidate) -> DecisionCandidateModel:
        """Map one candidate.

        Args:
            candidate: The scraper's candidate.

        Returns:
            The body; ``withoutPoster``, ``overview`` and ``held`` left out where they say nothing.
        """
        values: dict[str, Any] = {
            "title": candidate.title,
            "year": candidate.year,
            "provider": candidate.provider,
            "id": candidate.provider_id,
            "score": candidate.score,
            "poster": candidate.poster_url,
        }
        if candidate.poster_url is None:
            values["without_poster"] = True
        if candidate.overview is not None:
            values["overview"] = candidate.overview
        if candidate.held:
            values["held"] = True
        return cls(**values)


def _origin(via: str) -> _DecisionOrigin:
    """Name how a choice was reached, as the contract names it.

    Args:
        via: The route the decision holds.

    Returns:
        The route; ``pick`` for one the contract does not name.
    """
    if via == "auto_match":
        return "auto_match"
    return "search_override" if via == "search_override" else "pick"


class DecisionChoiceModel(ContractModel):
    """The contract's ``DecisionChoice``: the identity a decision was settled with, or kept.

    Attributes:
        title: The chosen medium's title.
        provider: ``tmdb`` or ``tvdb``.
        id: The provider's id.
        via: ``pick`` or ``search_override`` for a person's choice, ``auto_match`` for the engine's own.
        poster: The chosen medium's poster, or ``None``.
    """

    title: str
    provider: str
    id: int
    via: _DecisionOrigin
    poster: str | None

    @classmethod
    def from_choice(cls, choice: DecisionChoice) -> DecisionChoiceModel:
        """Map one choice.

        Args:
            choice: The service's choice.

        Returns:
            The body.
        """
        return cls(
            title=choice.title,
            provider=choice.provider,
            id=choice.provider_id,
            via=_origin(choice.via),
            poster=choice.poster,
        )


class PendingDecisionModel(ContractModel):
    """The contract's ``PendingDecision``: a decision awaiting arbitration.

    Attributes:
        id: The decision, as the verbs address it.
        folder: The staging folder it settles: its path for ``pipeline.control``, its name for anyone else.
        media_id: The staged medium its folder's card names; ``None`` where none does.
        journey_id: The latest tunnel opened on its folder; ``None`` where none was.
        kind: ``movie`` or ``show``.
        title: The title read from the folder.
        reason: Why the scrape could not decide alone, as a token.
        at: When it was filed, epoch seconds.
        candidates: What it offers.
        year: The year, where the folder names one.
        kept: A re-opened decision's earlier choice; left out on one never settled.
    """

    id: str
    folder: str
    media_id: str | None
    journey_id: str | None
    kind: Literal["movie", "show"]
    title: str
    reason: str
    at: float
    candidates: list[DecisionCandidateModel]
    year: int | None = None
    kept: DecisionChoiceModel | None = None

    @classmethod
    def from_pending(
        cls, decision: PendingDecision, media_id: str | None, journey_id: str | None
    ) -> PendingDecisionModel:
        """Map one pending decision.

        Args:
            decision: The service's decision.
            media_id: The staged medium its folder's card names, or ``None``.
            journey_id: The latest tunnel opened on its folder, or ``None``.

        Returns:
            The body; ``kept`` left out on a decision never settled.
        """
        values: dict[str, Any] = {
            "id": str(decision.id),
            "folder": decision.folder,
            "media_id": media_id,
            "journey_id": journey_id,
            "kind": decision.kind,
            "title": decision.title,
            "reason": decision.reason,
            "at": decision.at,
            "candidates": [DecisionCandidateModel.from_candidate(one) for one in decision.candidates],
            "year": decision.year,
        }
        if decision.kept is not None:
            values["kept"] = DecisionChoiceModel.from_choice(decision.kept)
        return cls(**values)


class HeldIdentityModel(ContractModel):
    """The contract's ``HeldIdentity``: a medium by its provider's number.

    Attributes:
        provider: ``tmdb`` or ``tvdb``.
        id: The number there.
    """

    provider: str
    id: int


class SettledDecisionModel(ContractModel):
    """The contract's ``SettledDecision``: a decision already settled.

    Attributes:
        id: The decision, as the verbs address it.
        folder: The folder it settled: its path for ``pipeline.control``, its name for anyone else.
        media_id: The staged medium its folder's card names; ``None`` where none does.
        journey_id: The latest tunnel opened on its folder; ``None`` where none was.
        kind: ``movie`` or ``show``.
        title: The title read from the folder.
        reason: Why the scrape could not decide alone, as a token.
        state: ``resolved``, ``dismissed`` or ``superseded``.
        at: When it was settled, epoch seconds.
        year: The year, where the folder names one.
        choice: The identity it was resolved with; left out when dismissed or superseded.
        candidates: What it offered.
        settled_by: ``operator`` or ``engine``.
        held_as: The medium the folder is still held as where ``choice`` was not applied, ``None`` where nothing
            says which; left out where ``choice`` is what the folder is.
        applying: Beside ``held_as``, ``True`` while ``choice`` is still being applied; left out where it was refused.
    """

    id: str
    folder: str
    media_id: str | None
    journey_id: str | None
    kind: Literal["movie", "show"]
    title: str
    reason: str
    state: _DecisionState
    at: float
    year: int | None = None
    choice: DecisionChoiceModel | None = None
    candidates: list[DecisionCandidateModel]
    settled_by: Literal["operator", "engine"]
    held_as: HeldIdentityModel | None = None
    applying: bool | None = None

    @classmethod
    def from_settled(cls, decision: SettledDecision, places: DecisionPlaces) -> SettledDecisionModel:
        """Map one settled decision.

        Args:
            decision: The service's decision.
            places: What its folder is.

        Returns:
            The body; ``held_as``, ``applying``, ``year`` and ``choice`` left out where the decision holds none.
        """
        released = ReleasedFolder.read(decision.folder)
        values: dict[str, Any] = {
            "id": str(decision.id),
            "folder": decision.folder if released is None else released.folder,
            "media_id": places.media_ids.get(decision.folder),
            "journey_id": places.journey_ids.get(decision.folder),
            "kind": decision.kind,
            "title": decision.title,
            "reason": decision.reason,
            "state": decision.state,
            "at": decision.at,
            "candidates": [DecisionCandidateModel.from_candidate(one) for one in decision.candidates],
            "settled_by": decision.settled_by,
        }
        if decision.year is not None:
            values["year"] = decision.year
        if decision.choice is not None:
            values["choice"] = DecisionChoiceModel.from_choice(decision.choice)
        if decision.folder in places.held_as:
            held: HeldIdentity | None = places.held_as[decision.folder]
            choice = decision.choice
            # ITS SHEET NAMES THE CHOICE, only the former medium's files left to remove: the choice is what it is.
            if held is None or choice is None or not held.is_the(choice.provider, choice.provider_id):
                values["held_as"] = None if held is None else HeldIdentityModel(provider=held.provider, id=held.id)
                if choice is not None and decision.folder in places.applying:
                    values["applying"] = True
        return cls(**values)


class DecisionsModel(ContractModel):
    """``readDecisions``' answer: both lists.

    Attributes:
        pending: The decisions awaiting arbitration, oldest first.
        settled: The decisions settled, latest first.
    """

    pending: list[PendingDecisionModel]
    settled: list[SettledDecisionModel]

    @classmethod
    def from_decisions(cls, decisions: Decisions, places: DecisionPlaces, *, located: bool) -> DecisionsModel:
        """Map both lists.

        Args:
            decisions: The service's lists.
            places: By decision folder, the staged medium its card names and the journey on it.
            located: Whether the reader is served each folder's path; else its name alone, no path of the machine.

        Returns:
            The body.
        """
        media, journeys = places.media_ids, places.journey_ids
        pending = [
            PendingDecisionModel.from_pending(one, media.get(one.folder), journeys.get(one.folder))
            for one in decisions.pending
        ]
        settled = [SettledDecisionModel.from_settled(one, places) for one in decisions.settled]
        if not located:
            pending = [one.model_copy(update={"folder": PurePosixPath(one.folder).name}) for one in pending]
            settled = [one.model_copy(update={"folder": PurePosixPath(one.folder).name}) for one in settled]
        return cls(pending=pending, settled=settled)


class ResolveAsk(ContractModel):
    """``resolveDecision``'s ask.

    Attributes:
        provider: ``tmdb`` or ``tvdb``.
        provider_id: The provider's id of the chosen medium.
        via: How the candidate was reached: ``search_override`` for one ``searchForDecision`` found,
            ``pick`` (the default) for one the decision offered (row 141).
        title: The chosen medium's title, as it was shown: kept, never matched on.
    """

    provider: str
    provider_id: int
    via: _DecisionRoute = "pick"
    title: TitleText | None = None


class SearchAsk(ContractModel):
    """``searchForDecision``'s ask.

    Attributes:
        query: The title searched.
    """

    query: SearchText


class DecisionStateModel(ContractModel):
    """``dismissDecision``'s answer: the decision's new state.

    Attributes:
        state: ``resolved`` or ``dismissed``.
    """

    state: _DecisionState


class DecisionResolved(DecisionStateModel):
    """``resolveDecision``'s answer.

    Attributes:
        queued: Something keeps the scrape the choice asks from starting now: it runs in its turn.
    """

    queued: bool


class ReopenedModel(ContractModel):
    """``reopenDecision``'s answer: the decision pending again.

    Attributes:
        decision_id: The decision.
        folder: The folder the candidates screen is addressed by.
        candidates_count: How many candidates it offers.
    """

    decision_id: str
    folder: str
    candidates_count: int

    @classmethod
    def from_reopened(cls, reopened: Reopened) -> ReopenedModel:
        """Map the reopen's answer.

        Args:
            reopened: The service's answer.

        Returns:
            The body.
        """
        return cls(
            decision_id=str(reopened.decision_id),
            folder=reopened.folder,
            candidates_count=reopened.candidates_count,
        )
