"""Every act of the application against what it changes in the library, and the reads the pages make again for it.

The table names EVERY write of the contract, every kind of run and every scheduled job: one added later without its
line fails here, and one whose line names an event that refreshes too little, or that nothing emits, fails too.
"""

from __future__ import annotations

import importlib
import inspect
import json
import re
from functools import reduce
from pathlib import Path
from typing import Final

import pytest

from personalscraper.app.supervisor.model import RunKind
from personalscraper.conf.models.schedules import JobId
from personalscraper.http_v1.event_rights import EVENT_OPERATIONS

_ROOT: Final = Path(__file__).resolve().parents[2]

#: What draws the library: the list with its search and « recent » order, its landmarks and counts, what is held,
#: « incomplete », the folders of one id, and a medium's sheet. ``readLibraryRecent`` is drawn by no page.
_DRAWN: Final = {
    "readLibraryItems",
    "readLibraryIndex",
    "readLibraryCategories",
    "readLibraryIncomplete",
    "readLibraryMembership",
    "readLibraryDuplicates",
    "readMediaSheet",
    "readMediaSeasons",
    "readMediaFiles",
}

type _Said = tuple[str, str]
"""An event, and the function that emits it once the index holds the change."""

_TOLD: Final = "LibraryEpisodesCorrected"
_TUNNELS: Final = "personalscraper.app.tunnels"
_CORRECTED: Final[_Said] = (_TOLD, f"{_TUNNELS}.corrected_index:_tell")
_FILED: Final[_Said] = (_TOLD, "personalscraper.dispatch.post_maintenance:run_post_dispatch_maintenance")
_FILED_LATER: Final[_Said] = (_TOLD, f"{_TUNNELS}.filed_index:_index_folder")
_CATALOGUED: Final[_Said] = (_TOLD, f"{_TUNNELS}.filed_index:_filled")
_QUALITY_READ: Final[_Said] = (_TOLD, "personalscraper.dispatch.post_maintenance:_read_and_tell")
_SETTLED: Final[_Said] = ("RunSettled", "personalscraper.app.supervisor.supervisor:Supervisor._save_settled")
_SCANNED: Final[_Said] = (
    "LibraryScanCompleted",
    "personalscraper.indexer.scanner._scan_orchestrator:_emit_completion",
)
_EPISODES: Final = "personalscraper.app.library.episode_correction:EpisodeCorrections"
_DELETION: Final = "personalscraper.app.library.deleting:LibraryDeletion"
_FILING: Final = (_FILED, _FILED_LATER, _CATALOGUED, _QUALITY_READ)

#: The writes of the contract that change what these pages draw, at once or once the run they ask for ends.
_ACTS: Final[dict[str, tuple[_Said, ...]]] = {
    # A correction, its own correction, and a folder of a duplicate said to be another medium.
    "correctFolderIdentity": (_CORRECTED,),
    "reidentifyLibraryFolder": (_CORRECTED,),
    "resolveDecision": (_CORRECTED, *_FILING),
    "rescrapeJourney": (_CORRECTED, *_FILING),
    # « Rendre au dossier »: the sheet, which reads the folder, at once; the list once the index holds the files.
    "returnQuarantined": ((_TOLD, f"{_TUNNELS}.quarantine:Quarantine.give_back"), _FILED_LATER, _QUALITY_READ),
    "correctEpisode": ((_TOLD, f"{_EPISODES}._told"),),
    "undoEpisodeCorrection": ((_TOLD, f"{_EPISODES}._told"),),
    "dismissEpisodeCorrection": ((_TOLD, f"{_EPISODES}.dismiss"),),
    "deleteLibraryItems": (
        ("LibraryItemsDeleted", f"{_DELETION}.delete_media"),
        ("LibraryItemsDeleted", f"{_DELETION}.delete_confirmed"),
    ),
    # The copy kept: the others are deleted.
    "keepLibraryFolder": (("LibraryItemsDeleted", f"{_DELETION}._delete_together"),),
    "rescrapeMedia": (_SETTLED, _FILED_LATER, _QUALITY_READ),
    "runMaintenanceAction": (_SETTLED,),
    # What files a medium, now or once it is downloaded: a replacement is filed over the one it replaces.
    "askReplacement": _FILING,
    "runPipeline": _FILING,
    "continueStagedMedia": _FILING,
}

#: The writes of the contract that change nothing of it.
_LEAVE_IT: Final = frozenset(
    # The accounts, the notices, the configuration, the engine's levers.
    "signIn signOut changeOwnPassword setOwnLanguage revokeOwnSession updateNotificationPreference registerPushDevice "
    "unregisterPushDevice markNoticesRead signInWithPlex startPlexSignIn reassignRequester createAccount updateAccount "
    "deleteAccount createRole updateRole deleteRole resetAccountPassword setAccountAccess updateSecrets "
    "updateConfigurationFile restartWeb pausePipeline resumePipeline killPipeline setWatcher "
    # The remote acts on players, never on the library.
    "commandRemote playOnDevice changeRemoteQueue stopPlayback "
    # The follows, the searches and the downloads: what they bring is filed by a journey.
    "createFollow updateFollow deleteFollow restoreFollow searchForFollow setEpisodeAside resumeSeason "
    "grabSeasonForFollow takeSeasonEpisodes grabForFollow rejectSuggestion undoSuggestionRejection "
    "showOtherSuggestions runDetection "
    "requeueJourney setJourneyYear answerJourneyAudio resolvePlexMatch abandonJourney dismissClosure removeDownload "
    "previewRanking setAcquisitionProfile setAcquisitionPause createFollowRule updateFollowRule deleteFollowRule "
    "requestRuleMatches refuseRuleMatch undoRuleMatchRefusal "
    # RWK keeps its torrents for the ratio alone: none is ever filed.
    "runRatioPass takeRatioCandidate "
    # The trackers.
    "markBrokenObligationSeen cutCrossSeed searchCrossSeed writeCrossSeedExclusion undoCrossSeedExclusion "
    "uploadCrossSeed settleCrossSeedUpload discardCrossSeedDraft "
    # The staging: nothing of it is in the library. « Ce n'est pas un média » and its way back move a staged folder.
    "deleteStagedMedia discardStagedMedia reclassifyStagedMedia restoreReclassifiedMedia enqueueForResolution "
    "deleteQuarantined dismissDecision searchForDecision reopenDecision unresolveDecision "
    # An act cancelled before it ran, and an episode said right: the maintenance page alone lists it.
    "cancelQueuedAct acceptOffCatalogue".split()
)

#: What each kind of run changes. « act » ends as the act of the contract it carries.
_RUNS: Final[dict[RunKind, tuple[_Said, ...]]] = {
    RunKind.PIPELINE: _FILING,
    RunKind.TUNNEL: (_CORRECTED, *_FILING),
    RunKind.RESCRAPE: (_SETTLED, _FILED_LATER, _QUALITY_READ),
    RunKind.MAINTENANCE: (_SETTLED,),
    RunKind.ACT: (),
    RunKind.ACQUISITION: (),
    RunKind.JOB: (),
    RunKind.CROSS_SEED: (),
}

#: What each scheduled job changes.
_JOBS: Final[dict[JobId, tuple[_Said, ...]]] = {
    JobId.INDEX_FULL: (_SCANNED,),
    JobId.INDEX_ENRICH: (_SCANNED,),
    JobId.BACKFILL_IDS: (
        ("BackfillCompleted", "personalscraper.indexer.scanner._modes.backfill_ids:run_backfill_ids"),
    ),
    JobId.CATALOGUE_REFRESH: ((_TOLD, "personalscraper.app.jobs.catalogue:run"),),
    # The images and the trailer obtained, once the index holds them; the supervisor's hourly look for the others.
    JobId.OWED_RETRY: (
        (_TOLD, "personalscraper.app.jobs.owed_retry:_tell_the_pages"),
        (_TOLD, "personalscraper.dispatch.post_maintenance:drain_and_tell"),
        _FILED_LATER,
        _QUALITY_READ,
    ),
    JobId.SUGGESTIONS_REFRESH: (),
    JobId.PLEX_WATCHLIST: (),
    JobId.FOLLOW_DETECT: (),
    JobId.SEARCH: (),
    JobId.GRAB: (),
    JobId.HEALTH_CHECK: (),
    JobId.SEED_SWEEP: (),
    JobId.SEED_PURGE: (),
    JobId.CROSS_SEED_SWEEP: (),
    JobId.RWK: (),
}

_SAID: Final = sorted({one for table in (_ACTS, _RUNS, _JOBS) for said in table.values() for one in said})


def _writes() -> set[str]:
    """The contract's operations that are no read.

    Returns:
        Their ids.
    """
    contract = json.loads((_ROOT / "contract" / "openapi.json").read_text(encoding="utf-8"))
    return {
        operation["operationId"]
        for path in contract["paths"].values()
        for method, operation in path.items()
        if method in {"post", "put", "patch", "delete"}
    }


def test_every_act_says_what_it_changes_in_the_library() -> None:
    """A write, a kind of run or a job added without its line fails here."""
    assert set(_ACTS) | _LEAVE_IT == _writes()
    assert not set(_ACTS) & _LEAVE_IT
    assert set(_RUNS) == set(RunKind)
    assert set(_JOBS) == set(JobId)


@pytest.mark.parametrize("event", sorted({event for event, _by in _SAID}))
def test_what_an_act_says_has_every_page_of_the_library_read_again(event: str) -> None:
    """The list, its counts, « incomplete », what is held, the copies and the sheet: none keeps the former state.

    ``test_event_rights`` holds this table equal to the interface's own rules.
    """
    assert _DRAWN - set(EVENT_OPERATIONS[event]) == set()


@pytest.mark.parametrize(("event", "by"), _SAID, ids=[f"{by.rsplit('.', 1)[-1]}-{event}" for event, by in _SAID])
def test_it_is_said_where_the_table_reads_it(event: str, by: str) -> None:
    """The function named emits the event."""
    module, name = by.split(":")
    function = reduce(getattr, name.split("."), importlib.import_module(module))

    assert re.search(rf"\bemit\(\s*{event}\(", inspect.getsource(function)), f"{by} emits no {event}"


@pytest.mark.parametrize("feature", ["library", "media"])
def test_the_runs_whose_end_says_it_are_those_the_interface_reads(feature: str) -> None:
    """``RunSettled`` carries every kind: the page reads again on those of the table alone."""
    source = (_ROOT / "webui" / "design" / "src" / "features" / feature / "live.ts").read_text(encoding="utf-8")

    assert set(re.findall(r'data\.kind === "(\w+)"', source)) == {
        kind.value for kind, said in _RUNS.items() if _SETTLED in said
    }


def test_a_medium_filed_is_not_read_before_the_index_holds_it() -> None:
    """``ItemDispatched`` comes before the index is told: a list read then keeps the former state."""
    assert not {name for name in EVENT_OPERATIONS["ItemDispatched"] if name.startswith("readLibrary")}
