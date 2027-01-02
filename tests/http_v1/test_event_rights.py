"""The v1 relay's table against the interface's live rules (``features/*/live.ts``) and the engine's events.

The rules are read from the interface's own sources: a rule naming a type the table does not
map, with no written reason, fails here.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final, get_args, get_type_hints

import personalscraper.app.accounts.events
import personalscraper.app.configuration.events
import personalscraper.app.owed.events
import personalscraper.app.supervisor.events
import personalscraper.app.system.events
import personalscraper.app.tunnels.events
import personalscraper.events  # noqa: F401 — registers the engine's events
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import AnyOf, Right, SignedIn, holds
from personalscraper.core.event_bus import _EVENT_CLASS_REGISTRY
from personalscraper.http_v1.event_rights import (
    EVENT_FIELDS,
    EVENT_OPERATIONS,
    EVENT_RIGHTS,
    UNRELAYED_LIVE_TYPES,
    Addressed,
    admit,
)
from personalscraper.pipeline_events import StepItemStatus

_FEATURES: Final = Path(__file__).resolve().parents[2] / "webui" / "design" / "src" / "features"
#: The keys the interface reads and refreshes from several files.
_KEYS: Final = _FEATURES.parent / "lib" / "query-keys.ts"

#: The one list of what moves a show's figures.
_FIGURES: Final = _FEATURES.parent / "lib" / "live-rule.ts"

#: The address each live key opens with, and the contract operations that read it.
_KEY_OPERATIONS: Final[dict[str, tuple[str, ...]]] = {
    "/api/v1/acquisition/suggestions": ("readSuggestions",),
    "/api/v1/acquisition/followed": ("readFollows",),
    "/api/v1/acquisition/to-handle": ("readAcquisitionQueue",),
    "/api/v1/acquisition/journeys": ("readJourney",),
    "/api/v1/acquisition/downloads": ("readDownloads",),
    "/api/v1/acquisition/obligations": ("readObligations",),
    "/api/v1/staging/media": ("readStaging",),
    "/api/v1/staging/quarantine": ("readQuarantine",),
    "/api/v1/decisions/": ("readDecisions",),
    "/api/v1/library/items": ("readLibraryItems",),
    "/api/v1/library/index": ("readLibraryIndex",),
    "/api/v1/library/categories": ("readLibraryCategories",),
    "/api/v1/library/incomplete": ("readLibraryIncomplete",),
    "/api/v1/library/membership": ("readLibraryMembership",),
    "/api/v1/library/duplicates": ("readLibraryDuplicates",),
    "/api/v1/library/off-catalogue": ("readOffCatalogue",),
    "/api/v1/media": ("readMediaSheet", "readMediaFiles"),
    "/api/v1/media/seasons": ("readMediaSeasons",),
    "/api/v1/acquisition/releases": ("readReleases",),
    "/api/v1/config/secrets": ("readSecrets",),
    "/api/v1/notifications/preferences": ("readNotificationPreferences",),
    "/api/v1/trackers/yields": ("readTorrentYields",),
    "/api/v1/media/cross-seed": ("readMediaCrossSeed",),
    "/api/v1/maintenance/actions": ("readMaintenanceActions",),
    "/api/v1/maintenance/destructive-log": ("readDeletionJournal",),
    "/api/v1/maintenance/schedulers": ("readSchedulers",),
    "/api/v1/maintenance/disks": ("readDisks",),
    "/api/v1/maintenance/index-health": ("readIndexHealth",),
    "/api/v1/maintenance/locks": ("readLocks",),
    "/api/v1/maintenance/owed": ("readOwedMedia",),
    "/api/v1/system/dependencies": ("readDependencies",),
    "/api/v1/system/services": ("readServices",),
    "/api/v1/acquisition/recommendation-sources": ("readRecommendationSources",),
    "/api/v1/system/errors": ("readErrors",),
    "/api/v1/pipeline/history": ("readPipelineHistory",),
    "/api/v1/pipeline/status": ("readPipeline",),
    "/api/v1/config/schema": ("readSettings",),
    "/api/v1/config/status": ("readConfigurationStatus",),
    "/api/v1/config/files/ranking.json5": ("readConfigurationFile",),
    "/api/v1/acquisition/general-profile": ("readGeneralProfile",),
    "/api/v1/trackers": ("readTrackers",),
    "/api/v1/trackers/ledger": ("readTrackerLedger",),
    "/api/v1/trackers/ratio-costs": ("readRatioCosts",),
    "/api/v1/trackers/ratio-keeper": ("readRatioKeeper",),
    "/api/v1/trackers/ratio-keeper/pass": ("readRatioPass",),
    "/api/v1/auth/me": ("readAccount",),
    "/api/v1/auth/sessions": ("readOwnSessions",),
    "/api/v1/auth/assistant-accesses": ("readAssistantAccesses",),
    "/api/v1/notices": ("readNotices",),
    "/api/v1/acquisition/status": ("readAcquisitionStatus",),
    "/api/v1/accounts": ("readAccounts",),
    "/api/v1/acts": ("readQueuedActs",),
    "/api/v1/playback/now": ("readPlaybacks",),
    "/api/v1/remote/devices": ("readRemoteDevices", "readRemote"),
    "/api/v1/playback/viewings": ("readViewings", "readViewingChoices"),
    "/api/v1/media/viewings": ("readMediumViewings",),
    "/api/v1/people": ("readPerson", "readPersonTitles"),
    "/api/v1/studios": ("readStudio", "readStudioTitles"),
    "/api/v1/sagas": ("readSagaTitles",),
}

#: The reads the interface refreshes on a type delivered to the accounts it lists. No right is
#: derived from them, so they stand apart from the table of rights.
_ADDRESSED_OPERATIONS: Final[dict[str, set[str]]] = {
    # A right moved: who is signed in, and every read the server cuts by right.
    "AccountRightsChanged": {
        "readAccount",
        "readAcquisitionQueue",
        "readStaging",
        "readDecisions",
        "readJourney",
        "readFollows",
        "readSuggestions",
        "readQueuedActs",
        "readReleases",
    },
    "OwnAccountMoved": {
        "readAccount",
        "readNotificationPreferences",
        "readOwnSessions",
        "readNotices",
        "readAssistantAccesses",
    },
    "SuggestionsChanged": {"readSuggestions"},
}


@dataclass(frozen=True)
class _Rule:
    """One live rule as the interface writes it.

    Attributes:
        feature: The feature whose ``live.ts`` holds it.
        types: The event types it names.
        addresses: The address each of its keys opens with.
        reads: The payload fields its predicate reads.
    """

    feature: str
    types: tuple[str, ...]
    addresses: tuple[str, ...]
    reads: tuple[str, ...]


def _rules_of(feature: str, source: str) -> list[_Rule]:
    """Read the rules one ``live.ts`` declares, its keys written there or named by ``lib/query-keys.ts``.

    Args:
        feature: The feature's name.
        source: The file's text.

    Returns:
        Its rules, comments left aside.
    """
    code = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    code = re.sub(r"^\s*//.*$", "", code, flags=re.MULTILINE)
    constants = dict(
        re.findall(r'^export const (\w+) = \["([^"]+)"\]', _KEYS.read_text(encoding="utf-8"), re.MULTILINE)
    )
    own = re.findall(r'^const (\w+) = \[\s*(?:"([^"]+)"|\.\.\.(\w+))[^\]]*\];', code, flags=re.MULTILINE)
    constants |= {name: address or constants[opened] for name, address, opened in own}
    # The rules shared by the features that say a show's figures, written once in ``lib/live-rule.ts``.
    shared = re.search(
        r"function showFiguresRules\(key.*?return \[(.*?)\n  \];", _FIGURES.read_text("utf-8"), re.DOTALL
    )
    assert shared is not None, "lib/live-rule.ts declares no showFiguresRules"
    code = re.sub(
        r"\.\.\.showFiguresRules\((\w+)\),", lambda used: shared.group(1).replace("[key]", f"[{used.group(1)}]"), code
    )
    block = re.search(r"LiveRules: readonly LiveRule\[\] = \[(.*?)\];$", code, flags=re.DOTALL | re.MULTILINE)
    assert block is not None, f"{feature}/live.ts declares no rules array"
    rules = []
    for chunk in re.split(r"(?=\btypes:)", block.group(1))[1:]:
        types = re.search(r"types:\s*\[(.*?)\]", chunk, flags=re.DOTALL)
        keys = re.search(r"keys:\s*\[(.*?)\]", chunk, flags=re.DOTALL)
        assert types is not None and keys is not None, f"{feature}/live.ts: a rule with no types or no keys"
        names = [name.strip() for name in keys.group(1).split(",") if name.strip()]
        assert names and all(name in constants for name in names), f"{feature}/live.ts: unread key in {names}"
        rules.append(
            _Rule(
                feature=feature,
                types=tuple(re.findall(r'"(\w+)"', types.group(1))),
                addresses=tuple(constants[name] for name in names),
                reads=tuple(sorted(set(re.findall(r"\bdata\.(\w+)", chunk)))),
            )
        )
    return rules


def _live_rules() -> list[_Rule]:
    """Every rule of every feature.

    Returns:
        The rules, feature by feature.
    """
    return [
        rule
        for path in sorted(_FEATURES.glob("*/live.ts"))
        for rule in _rules_of(path.parent.name, path.read_text(encoding="utf-8"))
    ]


def _undecided(rules: list[_Rule]) -> set[str]:
    """The types a rule reads that the relay neither maps nor says why it does not.

    Args:
        rules: The interface's rules.

    Returns:
        Those types.
    """
    return {name for rule in rules for name in rule.types} - set(EVENT_RIGHTS) - set(UNRELAYED_LIVE_TYPES)


def test_the_rules_are_read() -> None:
    """The reader finds the rules: a reader finding none would hold everything below green."""
    features = {rule.feature for rule in _live_rules()}

    assert features == {
        "account",
        "acquisition",
        "explore",
        "library",
        "maintenance",
        "media",
        "playback",
        "settings",
        "system",
        "trackers",
    }
    assert all(rule.types for rule in _live_rules())
    assert len(_live_rules()) >= 30


def test_every_live_rule_type_is_mapped_or_has_a_written_reason() -> None:
    """No type the interface reads is silently left out of the relay."""
    assert _undecided(_live_rules()) == set()
    assert all(reason.strip() for reason in UNRELAYED_LIVE_TYPES.values())


def test_a_rule_naming_an_unmapped_type_is_caught() -> None:
    """Positive control: a new type in a rule is named as undecided."""
    source = (
        'const A_KEY = ["/api/v1/trackers"];\n'
        "export const xLiveRules: readonly LiveRule[] = [\n"
        '  { types: ["NobodyMappedThis"], keys: [A_KEY], because: "x" },\n'
        "];\n"
    )

    assert _undecided(_rules_of("x", source)) == {"NobodyMappedThis"}


def test_a_written_reason_stands_only_while_the_engine_emits_no_such_event() -> None:
    """A type left out because nothing emits it must be mapped the day something does."""
    assert set(UNRELAYED_LIVE_TYPES) & set(_EVENT_CLASS_REGISTRY) == set()
    assert set(UNRELAYED_LIVE_TYPES) & set(EVENT_RIGHTS) == set()


def test_every_mapped_type_is_an_event_the_engine_emits() -> None:
    """A mapping for a name no event carries would never deliver anything."""
    assert set(EVENT_RIGHTS) - set(_EVENT_CLASS_REGISTRY) == set()


def test_each_mapped_type_names_the_reads_its_live_rules_refresh() -> None:
    """The table's operations are the ones the interface re-reads on the event, no more and no fewer."""
    refreshed: dict[str, set[str]] = {}
    for rule in _live_rules():
        for name in rule.types:
            if name not in UNRELAYED_LIVE_TYPES:
                refreshed.setdefault(name, set()).update(
                    operation for address in rule.addresses for operation in _KEY_OPERATIONS[address]
                )

    addressed = {name for name, requirement in EVENT_RIGHTS.items() if isinstance(requirement, Addressed)}
    assert {name: reads for name, reads in refreshed.items() if name in addressed} == _ADDRESSED_OPERATIONS
    assert {name: set(operations) for name, operations in EVENT_OPERATIONS.items()} == {
        name: reads for name, reads in refreshed.items() if name not in addressed
    }


def test_who_watches_what_is_told_to_its_holders_alone() -> None:
    """One who may not see it is told neither that it moved nor that it grew."""
    assert EVENT_RIGHTS["ViewingRecorded"] == AnyOf(frozenset({Right.PLAYBACK_VIEW}))
    assert EVENT_RIGHTS["PlaybackChanged"] == AnyOf(frozenset({Right.PLAYBACK_VIEW}))
    assert EVENT_RIGHTS["RemoteMoved"] == AnyOf(frozenset({Right.PLAYBACK_COMMAND}))


def test_each_right_is_read_from_the_operations_it_follows() -> None:
    """An event asks what one of its reads asks: any signed-in account when one read is open to all."""
    for name, operations in EVENT_OPERATIONS.items():
        asked = [OPERATION_RIGHTS[operation] for operation in operations]
        if any(isinstance(requirement, SignedIn) for requirement in asked):
            assert EVENT_RIGHTS[name] == SignedIn(), name
        else:
            rights = frozenset(right for one in asked if isinstance(one, AnyOf) for right in one.rights)
            assert EVENT_RIGHTS[name] == AnyOf(rights), name


def _fields_heard() -> dict[str, set[str]]:
    """The payload fields the interface's own listeners read, outside the live rules.

    Returns:
        By event type, for each source that names it as a string and takes fields out of ``event.data``.
    """
    heard: dict[str, set[str]] = {}
    for path in sorted(_FEATURES.parent.rglob("*.ts*")):
        source = path.read_text(encoding="utf-8")
        if ".test." in path.name or "relay-events" not in source:
            continue
        fields = set(re.findall(r"\bevent\.data\.(\w+)", source))
        for taken in re.findall(r"\{([^{}]*)\} = event\.data\b", source):
            fields |= {one.split(":")[0].strip() for one in taken.split(",") if one.strip()}
        if not fields:
            continue
        types = set(re.findall(r'"(\w+)"', source)) & set(_EVENT_CLASS_REGISTRY)
        assert types, f"{path.name} reads {sorted(fields)} of an event it does not name"
        for name in types:
            heard.setdefault(name, set()).update(fields)
    return heard


def test_the_rights_a_few_events_ask() -> None:
    """The table's anchors, so a change of derivation shows."""
    assert EVENT_RIGHTS["RatioMeasured"] == holds(Right.TRACKERS_VIEW)
    # An acquisition run's settlement refreshes the follows and the queue, reads any signed-in account
    # holds: every account receives it, and only its ``kind`` leaves the server (``EVENT_FIELDS``).
    assert EVENT_RIGHTS["RunSettled"] == SignedIn()
    assert EVENT_FIELDS["RunSettled"] == ("kind",)
    # The scan that follows a filing is when a follow's count moves, a read any signed-in account holds.
    assert EVENT_RIGHTS["LibraryScanCompleted"] == SignedIn()
    assert "LibraryScanCompleted" not in EVENT_FIELDS
    # « Suivis » says to every account when the next search runs, a setting: each hears that one was saved, and
    # nothing of which.
    assert EVENT_RIGHTS["ConfigurationChanged"] == SignedIn()
    assert "ConfigurationChanged" not in EVENT_FIELDS
    assert EVENT_RIGHTS["ItemDispatched"] == SignedIn()
    assert EVENT_RIGHTS["AccountRightsChanged"] == Addressed("account_ids")


def test_a_suggestions_change_reaches_its_own_account_alone() -> None:
    """Another account, whatever its rights, never receives it, and the listed ids never leave the server."""
    message = {"id": "1-0", "type": "SuggestionsChanged", "data": {"account_ids": ["account-mine"]}}
    mine, theirs = (
        Actor(
            account_id=AccountId(account),
            name=account,
            role_id="household",
            role_kind=RoleKind.ORDINARY,
            role_rights=frozenset(Right),
            ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
        )
        for account in ("account-mine", "account-theirs")
    )

    assert admit(message, mine) == {"id": "1-0", "type": "SuggestionsChanged", "data": {}}
    assert admit(message, theirs) is None


def test_a_tunnels_end_leaves_with_none_of_its_fields() -> None:
    """No rule reads one: no medium, season, key or path leaves with it."""
    caller = Actor(
        account_id=AccountId("account-a"),
        name="A",
        role_id="role-a",
        role_kind=RoleKind.ADMIN,
        role_rights=frozenset(),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    data = {field.name: "kept-here" for field in dataclasses.fields(_EVENT_CLASS_REGISTRY["TunnelDone"])}

    admitted = admit({"id": "1-0", "type": "TunnelDone", "data": data | {"season": 2, "episode": None}}, caller)

    assert admitted == {"id": "1-0", "type": "TunnelDone", "data": {}}


def test_the_relayed_fields_are_the_ones_the_live_rules_read() -> None:
    """Only what a rule's predicate or a listener reads leaves the server, and the event really carries it.

    A listener reading a field the relay strips never acts, whatever its own test hands it.
    """
    read = _fields_heard()
    for rule in _live_rules():
        for name in rule.types:
            if rule.reads:
                read.setdefault(name, set()).update(rule.reads)

    assert {name: set(fields) for name, fields in EVENT_FIELDS.items()} == read
    for name, fields in EVENT_FIELDS.items():
        carried = {field.name for field in dataclasses.fields(_EVENT_CLASS_REGISTRY[name])}
        assert set(fields) <= carried, name


def test_the_values_the_predicates_compare_are_the_events_values() -> None:
    """The words the rules compare against are words the engine writes."""
    acquisition = (_FEATURES / "acquisition" / "live.ts").read_text(encoding="utf-8")
    maintenance = (_FEATURES / "maintenance" / "live.ts").read_text(encoding="utf-8")
    statuses = set(re.findall(r'data\.status [!=]== "(\w+)"', acquisition))
    actions = set(re.findall(r'data\.action === "(\w+)"', maintenance))
    action_values = set(get_args(get_type_hints(_EVENT_CLASS_REGISTRY["ItemDispatched"])["action"]))

    assert statuses and statuses <= {status.value for status in StepItemStatus}
    assert actions and actions <= action_values
