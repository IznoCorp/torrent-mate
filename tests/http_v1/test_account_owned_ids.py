"""Another account's identifiers: refused, or answered as identifiers nothing holds.

Every operation of the contract that takes an input is named in one of two tables:
:data:`OWNED`, whose inputs name something an account owns, each with what proves the
refusal, and :data:`NOT_OWNED`, with why none is. A new operation, or a new input on an old
one, is in neither and fails here until somebody decides which it is.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from _repo_paths import CONTRACT
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests.http_v1.conftest import LISTED_ROLE_ID
from tests.http_v1.test_acquisition_run_routes import SILO, _offer
from tests.http_v1.test_staging_routes import _folder

ClientFactory = Callable[..., TestClient]

#: The rights of a member who may do everything with its own acquisitions, and nothing with another's.
_MEMBER = frozenset(
    {
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_QUALITY_OWN,
        Right.ACQUISITION_PAUSE_OWN,
    }
)

#: The follow's wire key, and one nothing holds.
_KEY, _NO_KEY = "tvdb:403245", "tvdb:999999"

_RELEASE = "<release>"


@dataclass(frozen=True)
class _Act:
    """One request naming something of an account.

    Attributes:
        method: The method.
        path: The path; ``{id}`` stands for the identifier.
        body: The body; a string ``{id}`` stands for the identifier.
        says_so: Whether its owner is answered otherwise than for an identifier nothing holds,
            which proves the identifier named something.
    """

    method: str
    path: str
    body: dict[str, Any] | None = None
    says_so: bool = True


#: The operations naming a follow or a request by its medium's key.
_FOLLOW_ACTS: dict[str, _Act] = {
    "updateFollow": _Act("PATCH", "/acquisition/followed/{id}", {"status": "disabled"}),
    "deleteFollow": _Act("DELETE", "/acquisition/followed/{id}"),
    "keepFollow": _Act("POST", "/acquisition/followed/{id}/keep"),
    "searchForFollow": _Act("POST", "/acquisition/followed/{id}/search"),
    "setEpisodeAside": _Act("POST", "/acquisition/followed/{id}/seasons/1/set-aside", {"episode": 1}),
    "resumeSeason": _Act("DELETE", "/acquisition/followed/{id}/seasons/1/set-aside"),
    "grabSeasonForFollow": _Act("POST", "/acquisition/follows/{id}/seasons/1/grab"),
    "grabForFollow": _Act("POST", "/acquisition/followed/{id}/grab", {"releaseId": _RELEASE}),
    "readFollowCompleteness": _Act("GET", "/acquisition/followed/{id}/completeness"),
    "setAcquisitionProfile": _Act("PUT", "/acquisition/followed/{id}/profile", {"override": {"sources": ["BluRay"]}}),
    "setAcquisitionPause": _Act("PUT", "/acquisition/followed/{id}/pause", {"paused": True}),
    "readReleases": _Act("GET", "/acquisition/releases?followedId={id}&season=1&episode=1"),
    # A key with no one-off request reads empty, its owner included.
    "readFollows": _Act("GET", "/acquisition/followed?requestOf={id}", says_so=False),
}

#: The operations naming a journey, asked for by an account through its follow.
_JOURNEY_ACTS: dict[str, _Act] = {
    "readJourney": _Act("GET", "/acquisition/journeys/{id}"),
    "requeueJourney": _Act("POST", "/acquisition/journeys/{id}/requeue"),
    "setJourneyYear": _Act("POST", "/acquisition/journeys/{id}/year", {"year": 1999}),
    "answerJourneyAudio": _Act("POST", "/acquisition/journeys/{id}/audio", {"answer": "keep"}),
    "rescrapeJourney": _Act("POST", "/acquisition/journeys/{id}/rescrape"),
    "dismissClosure": _Act("POST", "/acquisition/journeys/{id}/closure/seen"),
}


@dataclass(frozen=True)
class _Owned:
    """An operation taking an identifier an account owns.

    Attributes:
        inputs: Every input the contract gives it.
        proof: The test of this module or of another, ``module::Class.test``, that calls it
            as another account.
    """

    inputs: str
    proof: str


_HERE = "tests.http_v1.test_account_owned_ids"
_FOLLOWS = f"{_HERE}::test_another_account_s_follow_is_answered_as_none"
_JOURNEYS = f"{_HERE}::test_another_account_s_journey_is_answered_as_none"
_REJECTIONS = "tests.http_v1.test_suggestion_rejection_routes"

#: The operations taking something an account owns.
OWNED: dict[str, _Owned] = {
    "updateFollow": _Owned("followedId status", _FOLLOWS),
    "deleteFollow": _Owned("followedId requestOnly", _FOLLOWS),
    "keepFollow": _Owned("followedId", _FOLLOWS),
    "searchForFollow": _Owned("followedId", _FOLLOWS),
    "setEpisodeAside": _Owned("followedId season episode", _FOLLOWS),
    "resumeSeason": _Owned("followedId season", _FOLLOWS),
    "grabSeasonForFollow": _Owned("followedId season", _FOLLOWS),
    "grabForFollow": _Owned("followedId releaseId", _FOLLOWS),
    "readFollowCompleteness": _Owned("followedId", _FOLLOWS),
    "setAcquisitionProfile": _Owned("followedId floor override subtitlesAccepted", _FOLLOWS),
    "setAcquisitionPause": _Owned("followedId paused", _FOLLOWS),
    "readReleases": _Owned("followedId season episode", _FOLLOWS),
    "readFollows": _Owned("requestOf scenario", _FOLLOWS),
    "restoreFollow": _Owned("followedId", f"{_HERE}::test_restoring_another_s_follow_joins_it_and_names_nobody"),
    "readJoinedProfile": _Owned("followedId kind", f"{_HERE}::test_what_an_add_would_join_names_nobody"),
    "readJourney": _Owned("journeyId", _JOURNEYS),
    "requeueJourney": _Owned("journeyId", _JOURNEYS),
    "setJourneyYear": _Owned("journeyId year", _JOURNEYS),
    "answerJourneyAudio": _Owned("journeyId answer", _JOURNEYS),
    "rescrapeJourney": _Owned("journeyId", _JOURNEYS),
    "dismissClosure": _Owned("journeyId", _JOURNEYS),
    "readStagedMediaCopies": _Owned(
        "mediaId journeyId", f"{_HERE}::test_another_account_s_staged_files_are_answered_as_none"
    ),
    "readAcquisitionStatus": _Owned("runUid", f"{_HERE}::test_another_account_s_run_is_answered_as_none"),
    "revokeAssistantAccess": _Owned(
        "accessId",
        "tests.http_v1.test_mcp::TestTheKey.test_an_admin_sees_and_revokes_every_access_and_a_member_only_its_own",
    ),
    "revokeOwnSession": _Owned("sessionId", f"{_HERE}::test_another_account_s_session_is_answered_as_none"),
    "unregisterPushDevice": _Owned("token", f"{_HERE}::test_another_account_s_device_is_answered_as_none"),
    # A push token is the device's own secret, never served: whoever registers it holds the device.
    "registerPushDevice": _Owned(
        "token platform",
        "tests.http_v1.test_notification_devices_routes::"
        "TestRegisterPushDevice.test_a_token_registered_moves_from_another_account",
    ),
    "markNoticesRead": _Owned(
        "upTo", "tests.http_v1.test_notices_routes::TestMarkNoticesRead.test_never_marks_another_accounts_notice"
    ),
    "cancelQueuedAct": _Owned(
        "uid", "tests.http_v1.test_acts_routes::TestTakingAnActBack.test_another_accounts_act_is_unknown_to_it"
    ),
    "rejectSuggestion": _Owned(
        "suggestionId", f"{_REJECTIONS}::TestReject.test_the_card_leaves_the_rejecting_accounts_deck_only"
    ),
    "undoSuggestionRejection": _Owned(
        "suggestionId", f"{_REJECTIONS}::TestUndo.test_what_the_account_did_not_reject_is_not_found"
    ),
    # The PIN is bound to the browser that started it, by its nonce.
    "signInWithPlex": _Owned(
        "pinId", "tests.unit.app.accounts.test_plex_sign_in::TestPin.test_a_foreign_nonce_is_pin_unknown"
    ),
}

_DOOR = "no session yet: the credentials are the identifier"
_SELF = "acts on the session's own account, which no input names"
_CATALOGUE = "names a medium, a person or a list every reader of the right shares"
_INSTANCE = "the instance's own object, opened by a right over it whoever asked"

#: The other operations with an input: their inputs, and why none is an account's.
NOT_OWNED: dict[str, tuple[str, str]] = {
    "signIn": ("email password", _DOOR),
    "createAssistantAccess": ("name reach days", _SELF),
    "changeOwnPassword": ("currentPassword newPassword", _SELF),
    "setOwnLanguage": ("language", _SELF),
    "updateNotificationPreference": ("type enabled", _SELF),
    "showOtherSuggestions": ("kind shown", _SELF),
    "readSuggestions": ("cursor kind of", _SELF),
    "readAcquisitionQueue": ("scenario", _SELF),
    "readStaging": ("scenario", _SELF),
    "readLibraryItems": ("category page query reversed sort", _CATALOGUE),
    "readLibraryIndex": ("category query reversed sort", _CATALOGUE),
    "readLibraryMembership": ("provider providerId", _CATALOGUE),
    "readMediaSheet": ("ahead kind provider providerId", _CATALOGUE),
    "readMediaSeasons": ("kind provider providerId", _CATALOGUE),
    "readMediaFiles": ("provider providerId", _CATALOGUE),
    "readMediaPoster": ("kind provider providerId", _CATALOGUE),
    "readMediaCrossSeed": ("kind provider providerId", _CATALOGUE),
    "readPerson": ("personId", _CATALOGUE),
    "readPersonTitles": ("job kind page personId section", _CATALOGUE),
    "readStudio": ("of studioId", _CATALOGUE),
    "readStudioTitles": ("all kind of page section studioId year", _CATALOGUE),
    "readSagaTitles": ("sagaId", _CATALOGUE),
    "searchProviders": ("kind limit offset query", _CATALOGUE),
    "searchProviderById": ("id provider", _CATALOGUE),
    # Asking for a medium others asked for joins it, by design: the medium is nobody's.
    "createFollow": ("kind profile provider providerId title year", _CATALOGUE),
    "askReplacement": ("kind provider providerId resolution title year", _CATALOGUE),
    "deleteLibraryItems": ("media", _INSTANCE),
    "previewLibraryDeletion": ("media", _INSTANCE),
    "rescrapeMedia": ("kind provider providerId", _INSTANCE),
    "keepLibraryFolder": ("keep kind ref seen", _INSTANCE),
    "reidentifyLibraryFolder": ("folder kind ref seen", _INSTANCE),
    "readFolderIdentity": ("decisionId folder kind provider providerId search", _INSTANCE),
    "correctFolderIdentity": ("decisionId folder kind provider providerId ref seen title via", _INSTANCE),
    "acceptOffCatalogue": ("accepted episodes", _INSTANCE),
    "previewEpisodeCorrection": ("episode fileId lastEpisode season toProvider toProviderId", _INSTANCE),
    "correctEpisode": ("episode fileId lastEpisode season seen to", _INSTANCE),
    "undoEpisodeCorrection": ("correctionId seen", _INSTANCE),
    "dismissEpisodeCorrection": ("correctionId seen", _INSTANCE),
    "deleteStagedMedia": ("journeyId journeys mediaId videos", _INSTANCE),
    "discardStagedMedia": ("journeyId journeys mediaId videos", _INSTANCE),
    "continueStagedMedia": ("choice mediaId outcome", _INSTANCE),
    "reclassifyStagedMedia": ("destination journeyId journeys mediaId", _INSTANCE),
    "restoreReclassifiedMedia": ("mediaId", _INSTANCE),
    "enqueueForResolution": ("mediaId mediaKind", _INSTANCE),
    "deleteQuarantined": ("entries", _INSTANCE),
    "returnQuarantined": ("id state", _INSTANCE),
    "resolvePlexMatch": ("identity journeyId outcome", _INSTANCE),
    "abandonJourney": ("journeyId", _INSTANCE),
    "resolveDecision": ("decisionId provider providerId title via", _INSTANCE),
    "dismissDecision": ("decisionId", _INSTANCE),
    "searchForDecision": ("decisionId query", _INSTANCE),
    "reopenDecision": ("decisionId", _INSTANCE),
    "unresolveDecision": ("decisionId", _INSTANCE),
    "readPipelineHistory": ("kind limit offset sort", _INSTANCE),
    "readRun": ("runUid", _INSTANCE),
    "setWatcher": ("enabled", _INSTANCE),
    "runMaintenanceAction": ("actionId dryRun", _INSTANCE),
    "readDeletionJournal": ("limit offset", _INSTANCE),
    "readConfigurationFile": ("name", _INSTANCE),
    "updateConfigurationFile": ("digest edits name stopRunningCrossSeeds", _INSTANCE),
    "previewRanking": ("bonuses criteria minSeeders", _INSTANCE),
    "removeDownload": ("deleteFiles infoHash", _INSTANCE),
    "takeRatioCandidate": ("candidateId", _INSTANCE),
    "readTrackerLedger": ("tracker", _INSTANCE),
    "markBrokenObligationSeen": ("infoHash tracker", _INSTANCE),
    "cutCrossSeed": ("infoHash tracker", _INSTANCE),
    "searchCrossSeed": ("infoHash tracker", _INSTANCE),
    "writeCrossSeedExclusion": ("infoHash tracker", _INSTANCE),
    "undoCrossSeedExclusion": ("infoHash tracker", _INSTANCE),
    "readCrossSeedUpload": ("infoHash tracker", _INSTANCE),
    "uploadCrossSeed": ("act infoHash sheet tracker", _INSTANCE),
    "settleCrossSeedUpload": ("infoHash published tracker", _INSTANCE),
    "discardCrossSeedDraft": ("infoHash tracker", _INSTANCE),
    # Who manages accounts, or moves a request between two, reaches every account: that is the right.
    "reassignRequester": ("acquisition from kind to", _INSTANCE),
    "createAccount": ("email name password role", _INSTANCE),
    "updateAccount": ("accountId role", _INSTANCE),
    "deleteAccount": ("accountId", _INSTANCE),
    "resetAccountPassword": ("accountId password", _INSTANCE),
    "setAccountAccess": ("accountId signInAllowed", _INSTANCE),
    "setAccountSharedProfile": ("accountId profileId shared", _INSTANCE),
    "createRole": ("name rights", _INSTANCE),
    "updateRole": ("name rights roleId seenName", _INSTANCE),
    "deleteRole": ("roleId", _INSTANCE),
    # What the house watched and its players: one right over the household, no finer grain.
    "readViewings": ("device from kind limit offset person provider providerId q to", _INSTANCE),
    "readViewingPoster": ("viewingId", _INSTANCE),
    "readMediumViewings": ("kind provider providerId", _INSTANCE),
    "readRemote": ("deviceId", _INSTANCE),
    "commandRemote": ("deviceId expects item value verb", _INSTANCE),
    "readRemoteResume": ("deviceId kind provider providerId", _INSTANCE),
    "readEpisodeStill": ("episode provider providerId season", _INSTANCE),
    "playOnDevice": ("deviceId episode kind medium order positionMs replaces scope season", _INSTANCE),
    "changeRemoteQueue": ("act after deviceId episode expectsVersion item items medium on season", _INSTANCE),
    "stopPlayback": ("message playId", _INSTANCE),
}


def _resolved(document: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """Follow a node's ``$ref``.

    Args:
        document: The OpenAPI document.
        node: A node of it.

    Returns:
        The node referred to, or itself.
    """
    while "$ref" in node:
        target: Any = document
        for part in node["$ref"].split("/")[1:]:
            target = target[part]
        node = target
    return node


def _properties(document: dict[str, Any], schema: dict[str, Any]) -> set[str]:
    """The top-level properties a body schema names, its unions included.

    Args:
        document: The OpenAPI document.
        schema: A schema.

    Returns:
        Their names.
    """
    schema = _resolved(document, schema)
    names = set(schema.get("properties", {}))
    for key in ("allOf", "anyOf", "oneOf"):
        for branch in schema.get(key, []):
            names |= _properties(document, branch)
    return names


def _inputs(*documents: dict[str, Any]) -> dict[str, set[str]]:
    """Every operation's inputs, headers left out.

    Args:
        *documents: The contract and the served document.

    Returns:
        ``operationId`` → names, for the operations that take any.
    """
    inputs: dict[str, set[str]] = {}
    for document in documents:
        for item in document["paths"].values():
            for operation in item.values():
                if not isinstance(operation, dict) or "operationId" not in operation:
                    continue
                parameters = [_resolved(document, one) for one in operation.get("parameters", [])]
                names = {one["name"] for one in parameters if one["in"] != "header"}
                for content in operation.get("requestBody", {}).get("content", {}).values():
                    names |= _properties(document, content["schema"])
                if names:
                    inputs.setdefault(operation["operationId"], set()).update(names)
    return inputs


# ── the tables ──────────────────────────────────────────────────────────────


def test_every_operation_with_an_input_is_in_one_table(v1_client: ClientFactory) -> None:
    """A new operation, or a new input, waits for the decision."""
    served = v1_client(role=None).app.openapi()  # type: ignore[attr-defined]
    inputs = _inputs(json.loads(CONTRACT.read_text(encoding="utf-8")), served)
    named = {one: set(owned.inputs.split()) for one, owned in OWNED.items()}
    named.update({one: set(names.split()) for one, (names, _why) in NOT_OWNED.items()})

    assert not set(OWNED) & set(NOT_OWNED)
    assert named == inputs


@pytest.mark.parametrize("proof", sorted({owned.proof for owned in OWNED.values()}))
def test_every_proof_named_exists(proof: str) -> None:
    """A test renamed or deleted leaves no operation held by nothing."""
    module, _, path = proof.partition("::")
    found: Any = importlib.import_module(module)
    for name in path.split("."):
        found = getattr(found, name)

    assert callable(found)


def test_the_acts_tried_here_are_the_ones_held_here() -> None:
    """Every operation the two walks prove is tried by them."""
    assert {one for one, owned in OWNED.items() if owned.proof == _FOLLOWS} == set(_FOLLOW_ACTS)
    assert {one for one, owned in OWNED.items() if owned.proof == _JOURNEYS} == set(_JOURNEY_ACTS)


# ── two accounts ────────────────────────────────────────────────────────────


def _services(client: TestClient) -> AppServices:
    """The services behind a client.

    Args:
        client: The client.

    Returns:
        Its application's services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _two(v1_client: ClientFactory) -> tuple[TestClient, TestClient]:
    """Two accounts on the same member's rights.

    Args:
        v1_client: The factory.

    Returns:
        The owner and the other.
    """
    return v1_client(rights=_MEMBER), v1_client(role=LISTED_ROLE_ID)


def _account_id(client: TestClient) -> str:
    """The signed-in account's key.

    Args:
        client: A signed-in client.

    Returns:
        Its id.
    """
    return str(client.get("/auth/me").json()["id"])


def _followed(client: TestClient) -> tuple[int, int, str]:
    """Follow Silo, with one release found for an episode.

    Args:
        client: Who follows.

    Returns:
        The follow's row, the release's wanted row and its handle.
    """
    assert client.post("/acquisition/followed", json=SILO).status_code == 200
    wanted_id, handle = _offer(client, "Silo.S01E01.1080p")
    store = _services(client).acquisition.triggers._open_store()
    try:
        (row,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=403245), kind="show")
    finally:
        store.close()
    assert row.id is not None
    return row.id, wanted_id, handle


def _answer(client: TestClient, act: _Act, identifier: str, release: str = "") -> tuple[int, str]:
    """Call an act naming an identifier, the identifier itself erased from the answer.

    Args:
        client: The caller.
        act: The act.
        identifier: The identifier.
        release: The release's handle, for the body that takes one.

    Returns:
        The status and the body.
    """
    body = None
    if act.body is not None:
        body = {name: release if value == _RELEASE else value for name, value in act.body.items()}
    response = client.request(act.method, act.path.replace("{id}", identifier), json=body)
    return response.status_code, response.text.replace(identifier, "{id}")


@pytest.mark.parametrize("operation_id", sorted(_FOLLOW_ACTS))
def test_another_account_s_follow_is_answered_as_none(v1_client: ClientFactory, operation_id: str) -> None:
    """The other account is told what a key nothing holds is told, and nothing of the follow moves."""
    owner, other = _two(v1_client)
    _row, _wanted, release = _followed(owner)
    act = _FOLLOW_ACTS[operation_id]
    before = owner.get("/acquisition/followed").json()

    theirs = _answer(other, act, _KEY, release)
    nobodys = _answer(other, act, _NO_KEY, release)

    assert theirs == nobodys
    assert owner.get("/acquisition/followed").json() == before
    assert (_answer(owner, act, _KEY, release) != _answer(owner, act, _NO_KEY, release)) is act.says_so


def test_restoring_another_s_follow_joins_it_and_names_nobody(v1_client: ClientFactory) -> None:
    """A medium is nobody's: asking for it again joins it, the other's ask untouched and unnamed."""
    owner, other = _two(v1_client)
    _followed(owner)
    before = owner.get("/acquisition/followed").json()

    response = other.post(f"/acquisition/followed/{_KEY}/restore")

    assert response.status_code == 200, response.text
    assert [one["id"] for one in response.json()["requesters"]] == [_account_id(other)]
    assert "Account 1" not in response.text
    (after,) = owner.get("/acquisition/followed").json()
    assert (after["requesters"], after["ownQuality"]) == (before[0]["requesters"], before[0]["ownQuality"])


def test_what_an_add_would_join_names_nobody(v1_client: ClientFactory) -> None:
    """Who would add a medium is told the choices in force for it, and no account."""
    owner, other = _two(v1_client)
    _followed(owner)

    response = other.get(f"/acquisition/followed/{_KEY}/profile", params={"kind": "show"})

    assert response.status_code == 200, response.text
    assert set(response.json()) <= {"joins", "subtitlesAccepted", "override"}
    assert _account_id(owner) not in response.text


@pytest.mark.parametrize("operation_id", sorted(_JOURNEY_ACTS))
def test_another_account_s_journey_is_answered_as_none(
    v1_client: ClientFactory, test_config: Config, operation_id: str
) -> None:
    """The other account is told what an id no journey holds is told, and the journey does not move."""
    test_config.pipeline.tunnels.enabled = True
    owner, other = _two(v1_client)
    row, wanted, _release = _followed(owner)
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"),
        created_at=1000,
        updated_at=1000,
        info_hash="b" * 40,
        followed_id=row,
        wanted_id=wanted,
    )
    tunnel.advance(Rung.SCRAPE, 1100)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
    tunnels = _services(owner).app_store.tunnels
    tunnels.save(tunnel)
    act = _JOURNEY_ACTS[operation_id]
    before = (tunnels.get(tunnel.id), _services(owner).runs.queue_view())

    theirs = _answer(other, act, "tunnel-1")
    nobodys = _answer(other, act, "tunnel-9")

    assert theirs == nobodys
    assert (tunnels.get(tunnel.id), _services(owner).runs.queue_view()) == before
    assert _answer(owner, act, "tunnel-1") != _answer(owner, act, "tunnel-9")


def test_another_account_s_staged_files_are_answered_as_none(v1_client: ClientFactory, test_config: Config) -> None:
    """The files of a medium whose card the account does not read are a medium nothing holds."""
    owner, other = _two(v1_client)
    row, wanted, _release = _followed(owner)
    folder, media_id = _folder(test_config, "001-MOVIES", "Invented Film (2031)")
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"),
        created_at=1000,
        updated_at=1000,
        info_hash="b" * 40,
        followed_id=row,
        wanted_id=wanted,
        staging_path=str(folder),
    )
    tunnel.advance(Rung.SCRAPE, 1100)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
    _services(owner).app_store.tunnels.save(tunnel)

    for query in ("", "?journeyId=tunnel-1"):
        act = _Act("GET", "/staging/media/{id}/copies" + query)
        assert _answer(other, act, media_id) == _answer(other, act, "nothing-here")
        assert _answer(owner, act, media_id)[0] == 200


def test_another_account_s_run_is_answered_as_none(v1_client: ClientFactory) -> None:
    """A run asked by another says nothing of its state."""
    owner, other = _two(v1_client)
    _row, _wanted, release = _followed(owner)
    uid = owner.post(f"/acquisition/followed/{_KEY}/grab", json={"releaseId": release}).json()["runUid"]
    act = _Act("GET", "/acquisition/status?runUid={id}")
    nothing = "0" * len(uid)

    assert _answer(other, act, uid) == _answer(other, act, nothing)
    assert _answer(owner, act, uid) != _answer(owner, act, nothing)


def test_another_account_s_session_is_answered_as_none(v1_client: ClientFactory) -> None:
    """A session of another account is ended by nobody else."""
    owner, other = _two(v1_client)
    (session,) = [one["id"] for one in owner.get("/auth/sessions").json()["sessions"]]
    act = _Act("DELETE", "/auth/sessions/{id}")

    assert _answer(other, act, str(session)) == _answer(other, act, "999999")
    assert owner.get("/auth/me").status_code == 200
    assert str(session) not in [str(one["id"]) for one in other.get("/auth/sessions").json()["sessions"]]
    assert owner.cookies[SESSION_COOKIE] != other.cookies[SESSION_COOKIE]


def test_another_account_s_device_is_answered_as_none(v1_client: ClientFactory) -> None:
    """A device of another account is unregistered by nobody else."""
    owner, other = _two(v1_client)
    token = "invented-token-of-the-owner"
    body = {"token": token, "platform": "android"}
    assert owner.post("/notifications/devices", json=body).status_code == 200
    act = _Act("DELETE", "/notifications/devices/{id}")

    assert _answer(other, act, token) == _answer(other, act, "invented-token-of-nobody")
    assert owner.delete(f"/notifications/devices/{token}").status_code == 200
