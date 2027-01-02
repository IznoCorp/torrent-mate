"""The card bodies (K4b P20): a read-model card spelt as the contract's ``QueueCard``."""

from __future__ import annotations

import dataclasses

import pytest

from personalscraper.acquire.domain import SeasonReason
from personalscraper.acquire.ratio_cost import RatioCost
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    FilingUnit,
    LiftedBlock,
    Resumes,
    Rung,
    TunnelId,
    TunnelKind,
)
from personalscraper.app.tunnels.plex_wait import PlexCheck
from personalscraper.app.tunnels.read_model import (
    Card,
    CardRequester,
    Closure,
    LadderRung,
    PlexMatch,
    RequesterVia,
    Stage,
    StageState,
    StageWait,
    StagingBuckets,
    WholeSeason,
)
from personalscraper.dispatch.filing_progress import FilingProgress, FilingState
from personalscraper.http_v1.models.cards import LiftedBlockModel, QueueCardModel
from personalscraper.http_v1.models.staging import StagingBucketsModel
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.conftest import LoggedEvents


def _card(**overrides: object) -> Card:
    """A card with one ladder rung, overridden as asked.

    Args:
        **overrides: The fields to set.

    Returns:
        The card.
    """
    values: dict[str, object] = {
        "journey_id": TunnelId("tunnel-1"),
        "title": "Dark",
        "kind": None,
        "media_key": None,
        "info_hash": None,
        "ladder": (Stage(LadderRung.ARRIVED, StageState.WAITING),),
        "requesters": (),
        "trigger": None,
        "season": None,
        "episode": None,
    }
    values.update(overrides)
    return Card(**values)  # type: ignore[arg-type]


def test_a_card_of_unknown_kind_has_no_kind_no_ids_and_no_poster() -> None:
    """Nothing says the folder's kind (row 106): ``kind`` is ``null``; no key, no ids; no poster known."""
    body = QueueCardModel.from_card(_card()).model_dump(by_alias=True, exclude_unset=True)

    assert (body["kind"], body["ids"], body["poster"], body["withoutPoster"], body["acquisitionId"]) == (
        None,
        None,
        None,
        True,
        None,
    )
    assert "requester" not in body and "closure" not in body and "secondaryLine" not in body


def test_a_copy_under_way_is_on_its_rung_under_the_contract_s_names() -> None:
    """What is not known goes out ``null``, and its rank only where it has one; when it arrived stays inside."""
    filing = FilingProgress(
        item="Film (2024)",
        disk="disk1",
        folder="movies/Film (2024)",
        state=FilingState.COPYING,
        since=1000.0,
        arrived_at=990.0,
        bytes_done=5,
        bytes_total=12,
        eta_s=None,
    )
    stage = Stage(LadderRung.SHELVED, StageState.NOW, filing=filing)

    body = QueueCardModel.from_card(_card(ladder=(stage,))).model_dump(by_alias=True, exclude_unset=True)

    assert body["ladder"][0]["filing"] == {
        "item": "Film (2024)",
        "disk": "disk1",
        "folder": "movies/Film (2024)",
        "state": "copying",
        "since": 1000.0,
        "bytesDone": 5,
        "bytesTotal": 12,
        "etaSeconds": None,
        "position": None,
        "queueLength": None,
    }


def test_a_film_keyed_by_its_provider_carries_its_ids() -> None:
    """``tmdb:603`` is the contract's ``{"tmdb": 603}``; a film is a ``movie``."""
    body = QueueCardModel.from_card(_card(kind=TunnelKind.MOVIE, media_key="tmdb:603")).model_dump(by_alias=True)

    assert (body["kind"], body["ids"]) == ("movie", {"tmdb": 603})


def test_a_blocked_rung_names_its_details_under_the_contract_s_names() -> None:
    """``threshold`` is ``minimumRatio``, ``size_bytes`` is ``size``; a pack's kept episodes are labelled."""
    stage = Stage(
        LadderRung.SHELVED,
        StageState.BLOCKED,
        at=5,
        reason=BlockReason.RATIO_BELOW_THRESHOLD,
        resumes=Resumes.AUTO,
        blocked_since=4,
        details={"tracker": "c411", "threshold": 2, "size_bytes": 4_000_000_000, "ratio": 1.0},
        kept_newer=(FilingUnit(media_key="tvdb:1", season=3, episode=7),),
    )

    body = QueueCardModel.from_card(_card(ladder=(stage,))).model_dump(by_alias=True, exclude_unset=True)

    assert body["ladder"] == [
        {
            "rung": "shelved",
            "state": "blocked",
            "at": 5.0,
            "reason": "ratio_below_threshold",
            "blockedSince": 4.0,
            "resumes": "auto",
            "tracker": "c411",
            "minimumRatio": 2.0,
            "ratio": 1.0,
            "size": 4_000_000_000.0,
            "keptNewer": ["S03E07"],
        }
    ]


def test_a_disk_with_no_room_says_how_much_the_medium_needs() -> None:
    """« n'a la place de le recevoir () »: the filing writes gibibytes, the card served bytes alone."""
    stage = Stage(
        LadderRung.SHELVED,
        StageState.BLOCKED,
        at=5,
        reason=BlockReason.LIBRARY_FULL,
        resumes=Resumes.AUTO,
        blocked_since=4,
        details={"category": "tv_shows", "size_gb": 4.5, "needed_gb": 104.5},
    )

    [rung] = QueueCardModel.from_card(_card(ladder=(stage,))).model_dump(by_alias=True, exclude_unset=True)["ladder"]

    assert rung["size"] == 4.5 * 1024**3


def test_the_one_disk_that_lacks_the_room_is_named() -> None:
    """A copy in place keeps its disk: the card said no disk had room, when that one alone was full."""
    details = {"size_gb": 4.5, "needed_gb": 104.5, "disk": "disk_b"}
    stage = Stage(
        LadderRung.SHELVED,
        StageState.BLOCKED,
        at=5,
        reason=BlockReason.LIBRARY_FULL,
        resumes=Resumes.AUTO,
        blocked_since=4,
        details=details,
    )
    anywhere = dataclasses.replace(stage, details={**details, "disk": None})

    [named] = QueueCardModel.from_card(_card(ladder=(stage,))).model_dump(by_alias=True, exclude_unset=True)["ladder"]
    [any_disk] = QueueCardModel.from_card(_card(ladder=(anywhere,))).model_dump(by_alias=True, exclude_unset=True)[
        "ladder"
    ]

    assert named["disk"] == "disk_b"
    assert "disk" not in any_disk


def test_the_rung_of_the_choice_names_the_trackers_that_did_not_answer() -> None:
    """``unansweredTrackers`` is on the rung that holds names, and on no other."""
    ladder = (
        Stage(LadderRung.SEARCHED, StageState.DONE, at=5),
        Stage(LadderRung.GRABBED, StageState.DONE, at=6, unanswered_trackers=("v3x",)),
    )

    body = QueueCardModel.from_card(_card(ladder=ladder)).model_dump(by_alias=True, exclude_unset=True)

    assert body["ladder"] == [
        {"rung": "searched", "state": "done", "at": 5.0},
        {"rung": "grabbed", "state": "done", "at": 6.0, "unansweredTrackers": ["v3x"]},
    ]


def test_a_direct_add_names_its_requester_and_a_closure_is_carried() -> None:
    """The first requester is the card's ``requester``; the closure is served until seen."""
    owner = CardRequester(AccountId("account-owner"), "Owner", RequesterVia.QBITTORRENT)
    card = _card(requesters=(owner,), closure=Closure(ClosureReason.SUPERSEDED, 9, "Dark.S01.2160p"))

    body = QueueCardModel.from_card(card).model_dump(by_alias=True, exclude_unset=True)

    assert body["requester"] == {"name": "Owner", "via": "qbittorrent"}
    assert body["requesters"] == [{"id": "account-owner", "name": "Owner", "via": "qbittorrent"}]
    assert body["closure"] == {"reason": "superseded", "at": 9.0, "winner": "Dark.S01.2160p"}


def test_each_requester_carries_its_own_via_not_the_first_askers() -> None:
    """A series asked once by one account and followed by another says both (row 586).

    ``requester`` stays the first asker's; ``requesters`` each carry their own.
    """
    asker = CardRequester(AccountId("account-a"), "A", RequesterVia.REQUEST)
    follower = CardRequester(AccountId("account-b"), "B", RequesterVia.FOLLOW)

    body = QueueCardModel.from_card(_card(requesters=(asker, follower))).model_dump(by_alias=True, exclude_unset=True)

    assert body["requester"] == {"name": "A", "via": "request"}
    assert body["requesters"] == [
        {"id": "account-a", "name": "A", "via": "request"},
        {"id": "account-b", "name": "B", "via": "follow"},
    ]


def test_a_closure_names_the_staging_folder_leaving_only_when_it_did() -> None:
    """``folderGone`` is served on the closure that is the staging folder leaving, and left out of any other."""
    gone = _card(closure=Closure(ClosureReason.FILES_ABSENT, 9, None, folder_gone=True))
    other = _card(closure=Closure(ClosureReason.FILES_ABSENT, 9, None))

    served = QueueCardModel.from_card(gone).model_dump(by_alias=True, exclude_unset=True)["closure"]
    left_out = QueueCardModel.from_card(other).model_dump(by_alias=True, exclude_unset=True)["closure"]

    assert served == {"reason": "files_absent", "at": 9.0, "winner": None, "folderGone": True}
    assert left_out == {"reason": "files_absent", "at": 9.0, "winner": None}


def test_a_step_error_at_the_plex_rung_names_no_failed_step() -> None:
    """``plex`` is no step the contract's ``failedStep`` names: the field is left out, the card served."""
    body = QueueCardModel.from_card(_card(failed_step=Rung.PLEX)).model_dump(by_alias=True, exclude_unset=True)

    assert "failedStep" not in body


def test_a_pipeline_step_error_is_named() -> None:
    """A step error at a pipeline step is the card's ``failedStep``."""
    body = QueueCardModel.from_card(_card(failed_step=Rung.SCRAPE)).model_dump(by_alias=True, exclude_unset=True)

    assert body["failedStep"] == "scrape"


def test_a_card_serves_the_step_reason_that_stopped_it() -> None:
    """A step that said why it refused is served as ``failedReason``: the code and its facts, beside ``failedStep``."""
    said = StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": "Dune (2021)", "cause": "old_style_nfo"})

    body = QueueCardModel.from_card(_card(failed_step=Rung.DISPATCH, failed_reason=said)).model_dump(
        by_alias=True, exclude_unset=True
    )

    assert body["failedReason"] == {
        "code": "step.dispatch.identity_unverified",
        "params": {"name": "Dune (2021)", "cause": "old_style_nfo"},
    }
    assert body["failedStep"] == "dispatch"


@pytest.mark.parametrize(("error", "served"), [("killed", {"stopped": True}), ("the disk is gone", {})])
def test_a_block_lifted_after_a_stop_says_it_was_one(error: str, served: dict[str, bool]) -> None:
    """A journey resumed after « Arrêter » said its step had failed there."""
    block = LiftedBlock(Rung.SCRAPE, BlockReason.STEP_ERROR, {"error": error}, 5.0, 9.0)

    body = LiftedBlockModel.from_block(block).model_dump(by_alias=True, exclude_unset=True)

    assert body == {"reason": "step_error", "since": 5.0, "resumedAt": 9.0, **served}


def test_a_card_whose_step_said_nothing_serves_no_failed_reason() -> None:
    """With no step reason the field is left out: the card names the step alone."""
    body = QueueCardModel.from_card(_card(failed_step=Rung.DISPATCH)).model_dump(by_alias=True, exclude_unset=True)

    assert "failedReason" not in body


def test_a_card_the_contract_cannot_spell_leaves_the_others_served(monkeypatch: pytest.MonkeyPatch) -> None:
    """One card failing its mapping is left out of its bucket; the staging still answers the rest."""
    mapped = QueueCardModel.from_card

    def from_card(card: Card) -> QueueCardModel:
        """Fail on the card titled ``Bad``, map the rest.

        Args:
            card: The card.

        Returns:
            Its body.
        """
        if card.title == "Bad":
            QueueCardModel.model_validate({})
        return mapped(card)

    monkeypatch.setattr(QueueCardModel, "from_card", staticmethod(from_card))
    buckets = StagingBuckets(stuck=(_card(title="Bad"), _card(title="Dark")), moving=(), settled=())

    body = StagingBucketsModel.from_buckets(buckets)

    assert [card.title for card in body.stuck] == ["Dark"]


def test_a_card_names_its_acquisition_by_its_wanted_row() -> None:
    """The wanted row is the card's ``acquisitionId``, opaque on the wire."""
    body = QueueCardModel.from_card(_card(wanted_id=7)).model_dump(by_alias=True)

    assert body["acquisitionId"] == "7"


def test_a_series_card_is_a_show() -> None:
    """A card the read model knows for a series (its show's directory) is a ``show``."""
    body = QueueCardModel.from_card(_card(series=True)).model_dump(by_alias=True)

    assert body["kind"] == "show"


def test_an_episode_is_a_show() -> None:
    """An episode's or a season's card is a ``show``."""
    body = QueueCardModel.from_card(_card(kind=TunnelKind.EPISODE)).model_dump(by_alias=True)

    assert body["kind"] == "show"


def test_a_search_that_found_nothing_is_served_with_its_next_search() -> None:
    """Row 585: ``foundNothing`` and ``nextSearchAt`` are served when the card holds them, left out otherwise."""
    said = QueueCardModel.from_card(_card(found_nothing=True, next_search_at=1800000000))
    silent = QueueCardModel.from_card(_card())

    assert said.model_dump(by_alias=True, exclude_unset=True)["foundNothing"] is True
    assert said.model_dump(by_alias=True, exclude_unset=True)["nextSearchAt"] == 1800000000
    assert {"foundNothing", "nextSearchAt"}.isdisjoint(silent.model_dump(by_alias=True, exclude_unset=True))


def test_a_card_whose_releases_all_failed_the_profile_is_served_all_filtered() -> None:
    """Review finding 4: ``allFiltered`` is served when the card holds it, left out (never ``false``) otherwise."""
    said = QueueCardModel.from_card(_card(found_nothing=True, all_filtered=True))
    silent = QueueCardModel.from_card(_card(found_nothing=True))

    assert said.model_dump(by_alias=True, exclude_unset=True)["allFiltered"] is True
    assert "allFiltered" not in silent.model_dump(by_alias=True, exclude_unset=True)


def test_a_card_whose_ask_waits_in_the_queue_is_served_search_queued() -> None:
    """[551]: ``searchQueued`` is served when the card holds it, left out (never ``false``) otherwise."""
    said = QueueCardModel.from_card(_card(search_queued=True))
    silent = QueueCardModel.from_card(_card())

    assert said.model_dump(by_alias=True, exclude_unset=True)["searchQueued"] is True
    assert "searchQueued" not in silent.model_dump(by_alias=True, exclude_unset=True)


def test_a_card_whose_trackers_refuse_the_key_is_served_tracker_key_refused() -> None:
    """[888]: ``trackerKeyRefused`` is served when the card holds it, left out (never ``false``) otherwise."""
    said = QueueCardModel.from_card(_card(tracker_key_refused=True))
    silent = QueueCardModel.from_card(_card())

    assert said.model_dump(by_alias=True, exclude_unset=True)["trackerKeyRefused"] is True
    assert "trackerKeyRefused" not in silent.model_dump(by_alias=True, exclude_unset=True)


def test_a_card_of_unknown_kind_is_not_logged(logged_events: LoggedEvents) -> None:
    """A card whose kind nothing says is served ``null`` (row 106): a fact, no warning."""
    with logged_events() as logs:
        QueueCardModel.from_card(_card(media_id="m-1"))

    assert [one for one in logs if one["log_level"] == "warning"] == []


def test_a_card_names_its_staged_medium() -> None:
    """A staged folder's card carries its staging id: the key the staging verbs are addressed by (row 106)."""
    body = QueueCardModel.from_card(_card(media_id="0123456789abcdef")).model_dump(by_alias=True)

    assert body["mediaId"] == "0123456789abcdef"


def test_a_card_no_staged_medium_backs_names_none() -> None:
    """A card with no staging folder behind it serves ``mediaId`` ``null``, never left out."""
    body = QueueCardModel.from_card(_card()).model_dump(by_alias=True, exclude_unset=True)

    assert body["mediaId"] is None


def test_a_known_kind_logs_nothing(logged_events: LoggedEvents) -> None:
    """A film, a series: no warning."""
    with logged_events() as logs:
        QueueCardModel.from_card(_card(kind=TunnelKind.MOVIE))
        QueueCardModel.from_card(_card(series=True))

    assert [one for one in logs if one["log_level"] == "warning"] == []


@pytest.mark.parametrize(
    ("match", "served"),
    [
        (PlexMatch("Dark", "tvdb:334824"), {"title": "Dark", "ids": {"tvdb": 334824}}),
        (PlexMatch("Dark", None, found=False), {"title": "Dark", "ids": None, "found": False}),
        (
            PlexMatch("Dark (2017)", "tvdb:334824", title_suspect=True),
            {"title": "Dark (2017)", "ids": {"tvdb": 334824}, "titleSuspect": True},
        ),
        (PlexMatch("Dark", None, recognised=False), {"title": "Dark", "ids": None, "recognised": False}),
        (
            PlexMatch("Dark", None, found=False, no_section=True),
            {"title": "Dark", "ids": None, "found": False, "noSection": True},
        ),
        (
            PlexMatch("Dark", "tvdb:334824", year=2017, held_year=2004, held_key="tvdb:77398"),
            {
                "title": "Dark",
                "ids": {"tvdb": 334824},
                "year": 2017,
                "heldYear": 2004,
                "heldIds": {"tvdb": 77398},
            },
        ),
    ],
    ids=["found", "not_found", "title_suspect", "unrecognised", "no_section", "same_title"],
)
def test_a_plex_match_leaves_out_what_does_not_apply(match: PlexMatch, served: dict[str, object]) -> None:
    """``found`` is served only when false: a match is a match unless it says otherwise."""
    body = QueueCardModel.from_card(_card(plex_match=match)).model_dump(by_alias=True, exclude_unset=True)

    assert body["plexMatch"] == served


@pytest.mark.parametrize(
    ("check", "served"),
    [
        (PlexCheck(300, 405), {"since": 300, "until": 405}),
        (PlexCheck(300, None), {"since": 300}),
    ],
    ids=["begun", "waiting_its_turn"],
)
def test_a_plex_check_says_until_when_once_it_began(check: PlexCheck, served: dict[str, object]) -> None:
    """Its end is left out while it waits its turn, and a card not under check carries none."""
    body = QueueCardModel.from_card(_card(plex_check=check)).model_dump(by_alias=True, exclude_unset=True)

    assert body["plexCheck"] == served
    assert "plexCheck" not in QueueCardModel.from_card(_card()).model_dump(by_alias=True, exclude_unset=True)


@pytest.mark.parametrize("reason", [ClosureReason.KEPT_FOR_SEEDING, ClosureReason.NOT_OWN])
def test_a_closure_of_the_triage_is_served_under_its_own_name(reason: ClosureReason) -> None:
    """Row 866 (b): the two closures of the triage reach the wire, named as the contract spells them."""
    body = QueueCardModel.from_card(_card(closure=Closure(reason, 9, None))).model_dump(
        by_alias=True, exclude_unset=True
    )

    assert body["closure"]["reason"] == reason.value


def test_a_replacement_s_card_is_served_replacing_and_another_leaves_it_out() -> None:
    """Row 1012: ``replacing`` true on the card of a replacement, absent on any other."""
    said = QueueCardModel.from_card(_card(kind=TunnelKind.MOVIE, media_key="tmdb:603", replacing=True))
    silent = QueueCardModel.from_card(_card(kind=TunnelKind.MOVIE, media_key="tmdb:603"))

    assert said.model_dump(by_alias=True, exclude_unset=True)["replacing"] is True
    assert "replacing" not in silent.model_dump(by_alias=True, exclude_unset=True)


@pytest.mark.parametrize("reason", [StageWait.KEPT_FOR_SEEDING, StageWait.NOT_OWN])
def test_a_complete_download_the_triage_keeps_serves_its_reason_on_arrived(reason: StageWait) -> None:
    """« arrivé » waiting for a hand names the triage's reason, dated by the download's completion."""
    stage = Stage(LadderRung.ARRIVED, StageState.WAITING, reason=reason, resumes=Resumes.HAND, blocked_since=40)

    body = QueueCardModel.from_card(_card(ladder=(stage,))).model_dump(by_alias=True, exclude_unset=True)

    assert body["ladder"] == [
        {
            "rung": "arrived",
            "state": "waiting",
            "at": None,
            "reason": reason.value,
            "blockedSince": 40.0,
            "resumes": "hand",
        }
    ]


def test_a_card_says_what_its_release_cost_and_nothing_when_no_grab_recorded_it() -> None:
    """An unknown factor is an unknown cost; a card with no recorded grab has no cost at all."""
    said = QueueCardModel.from_card(_card(release_cost=RatioCost(4_000, None))).model_dump(by_alias=True, mode="json")

    assert said["releaseCost"] == {"sizeBytes": 4_000, "downloadFactor": None, "costBytes": None}
    assert "releaseCost" not in QueueCardModel.from_card(_card()).model_dump(
        by_alias=True, mode="json", exclude_unset=True
    )


@pytest.mark.parametrize(
    ("size", "said"),
    [
        (None, {"episodes": [21], "aired": 22, "held": 20}),
        (48, {"episodes": [21], "aired": 22, "held": 20, "sizeBytes": 48}),
    ],
)
def test_a_card_says_what_its_whole_season_is_taken_for(size: int | None, said: dict[str, object]) -> None:
    """The size is left out before a pack is found, and the whole fact off any other card."""
    card = _card(whole_season=WholeSeason(SeasonReason((21,), 22, 20), size))
    body = QueueCardModel.from_card(card).model_dump(by_alias=True, mode="json", exclude_unset=True)

    assert body["wholeSeason"] == said
    assert "wholeSeason" not in QueueCardModel.from_card(_card()).model_dump(by_alias=True, exclude_unset=True)
