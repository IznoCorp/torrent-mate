"""`.github/screen-lane.txt` lists every maquette file that calls a destroying operation.

An operation of `contract/openapi.json` is destroying when it deletes, moves, replaces or
publishes files or data, starts a download, locks an account out, or cuts running work
(the header of the list says so). Every mutating operation of the contract is classified
here, in `DESTROYING` or in `HARMLESS`: a new one fails this test until its author
classifies it. A file of `webui/design/src` (tests, mocks and the
generated contract types left out) calls an operation when it names its `operationId`,
or names its HTTP method and every literal segment of its path, each as a word. Each such file must be
covered by a glob of the list, and each glob must still cover a file.
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "webui" / "design" / "src"
LIST = ROOT / ".github" / "screen-lane.txt"
CONTRACT = ROOT / "contract" / "openapi.json"
MUTATING = ("post", "put", "patch", "delete")

DESTROYING = frozenset(
    {
        "abandonJourney",
        "answerJourneyAudio",
        "askReplacement",
        "continueStagedMedia",
        "correctEpisode",
        "correctFolderIdentity",
        "cutCrossSeed",
        "deleteAccount",
        "deleteFollow",
        "deleteLibraryItems",
        "deleteQuarantined",
        "deleteRole",
        "deleteStagedMedia",
        "discardCrossSeedDraft",
        "discardStagedMedia",
        "dismissEpisodeCorrection",
        "grabForFollow",
        "grabSeasonForFollow",
        "keepLibraryFolder",
        "killPipeline",
        "reclassifyStagedMedia",
        "reidentifyLibraryFolder",
        "removeDownload",
        "requeueJourney",
        "rescrapeJourney",
        "rescrapeMedia",
        "resetAccountPassword",
        "resolveDecision",
        "resolvePlexMatch",
        "restartWeb",
        "restoreReclassifiedMedia",
        "returnQuarantined",
        "runMaintenanceAction",
        "runPipeline",
        "runRatioPass",
        "setAccountAccess",
        "setEpisodeAside",
        "setJourneyYear",
        "takeRatioCandidate",
        "takeSeasonEpisodes",
        "undoEpisodeCorrection",
        "unresolveDecision",
        "updateConfigurationFile",
        "updateSecrets",
        "uploadCrossSeed",
    }
)
# State marks, searches, creations, pauses and the caller's own settings.
HARMLESS = frozenset(
    {
        "acceptOffCatalogue",
        "cancelQueuedAct",
        "changeOwnPassword",
        # A television: nothing is deleted, moved nor downloaded; what it played is played again.
        "changeRemoteQueue",
        "commandRemote",
        "createAccount",
        "createFollow",
        "createFollowRule",
        "createRole",
        "deleteFollowRule",
        "dismissClosure",
        "dismissDecision",
        "enqueueForResolution",
        "markBrokenObligationSeen",
        "markNoticesRead",
        "pausePipeline",
        "playOnDevice",
        "previewRanking",
        "reassignRequester",
        "refuseRuleMatch",
        "registerPushDevice",
        "rejectSuggestion",
        "reopenDecision",
        "requestRuleMatches",
        "restoreFollow",
        "resumePipeline",
        "resumeSeason",
        "revokeOwnSession",
        "runDetection",
        "searchCrossSeed",
        "searchForDecision",
        "searchForFollow",
        "setAcquisitionPause",
        "setAcquisitionProfile",
        "setOwnLanguage",
        "setWatcher",
        "settleCrossSeedUpload",
        "showOtherSuggestions",
        "signIn",
        "signInWithPlex",
        "signOut",
        "startPlexSignIn",
        "stopPlayback",
        "undoCrossSeedExclusion",
        "undoRuleMatchRefusal",
        "undoSuggestionRejection",
        "unregisterPushDevice",
        "updateAccount",
        "updateFollow",
        "updateFollowRule",
        "updateNotificationPreference",
        "updateRole",
        "writeCrossSeedExclusion",
    }
)
# The outbox replays the held writes, destroying ones included.
OUTBOX = ("lib/write-holding.ts", "lib/queue.ts")


def mutating_operations() -> dict[str, tuple[str, str]]:
    """Every mutating operation of the contract.

    Returns:
        operationId to (method, path).
    """
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return {
        operation["operationId"]: (method.upper(), path)
        for path, operations in contract["paths"].items()
        for method, operation in operations.items()
        if method in MUTATING
    }


def _sources() -> list[Path]:
    """The maquette's own source files, tests, mocks and generated types left out.

    Returns:
        The files, sorted.
    """
    files = []
    for path in sorted(SOURCE.rglob("*")):
        relative = path.relative_to(SOURCE).as_posix()
        if path.suffix not in (".ts", ".tsx") or not path.is_file():
            continue
        if ".test." in path.name or relative.startswith(("mocks/", "contract/")):
            continue
        files.append(path)
    return files


def callers() -> dict[str, set[str]]:
    """The files that call a destroying operation, with the operations each calls.

    Returns:
        Path relative to `webui/design/src` to operationIds.
    """
    operations = mutating_operations()
    found: dict[str, set[str]] = {name: {"outbox"} for name in OUTBOX}
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(SOURCE).as_posix()
        for name in DESTROYING:
            method, route = operations[name]
            # The path's literal segments, each as a word: an address may be built by a helper
            # (`stagedMediaAddress(id, "discard")`) rather than written whole.
            segments = [segment for segment in route.split("/") if segment and not segment.startswith("{")]
            named = re.search(rf"\b{name}\b", text) is not None
            called = f'"{method}"' in text and all(
                re.search(rf"(?<![\w-]){re.escape(segment)}(?![\w-])", text) for segment in segments
            )
            if named or called:
                found.setdefault(relative, set()).add(name)
    return found


def listed() -> list[str]:
    """The globs of the list, comments and blank lines left out.

    Returns:
        The globs.
    """
    lines = LIST.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def test_every_mutating_operation_is_classified() -> None:
    """A new mutating operation fails until its author puts it in one list."""
    operations = set(mutating_operations())
    assert not DESTROYING & HARMLESS
    assert sorted(operations - DESTROYING - HARMLESS) == []
    assert sorted((DESTROYING | HARMLESS) - operations) == []


def test_every_caller_of_a_destroying_operation_is_listed() -> None:
    """A file calling one is covered by a glob of the list."""
    globs = listed()
    missing = {
        path: sorted(names)
        for path, names in callers().items()
        if not any(fnmatch.fnmatch(f"webui/design/src/{path}", glob) for glob in globs)
    }
    assert missing == {}


def test_every_listed_glob_still_covers_a_file() -> None:
    """A glob whose files are gone is a stale entry."""
    files = [path.relative_to(ROOT).as_posix() for path in SOURCE.rglob("*") if path.is_file()]
    stale = [glob for glob in listed() if not any(fnmatch.fnmatch(path, glob) for path in files)]
    assert stale == []


def test_the_list_states_its_rule() -> None:
    """The header says what makes an operation destroying, so the next reader can classify one."""
    header = LIST.read_text(encoding="utf-8").splitlines()[:6]
    text = " ".join(line.lstrip("# ") for line in header)
    assert "delete, move, replace or publish files or data, start a download" in text
    assert "lock an account out, or cut running work" in text
