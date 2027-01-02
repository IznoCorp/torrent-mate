"""What a destructive tool destroys, by name: read through the API, with the caller's own rights.

Where the interface asks a person to confirm, the tool asks for the same names. Each is read at
the time of the call through the operation the interface reads it with; one the account cannot
read, or that is not found, is named by its identifier, and the act's own refusal still applies.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final

#: Reads one tool as the caller: its name and arguments, the answer's body or ``None`` when refused.
type Read = Callable[[str, dict[str, Any]], Awaitable[Any]]


def _entries(value: Any) -> list[Mapping[str, Any]]:
    """The objects of a value that should be a list of them.

    Args:
        value: Anything a caller or an answer holds.

    Returns:
        Its objects; none when it is no list.
    """
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


async def _medium(read: Read, provider: Any, provider_id: Any) -> str:
    """A medium's title.

    Args:
        read: Reads as the caller.
        provider: The provider.
        provider_id: Its identifier there.

    Returns:
        The sheet's title, else ``provider:id``.
    """
    sheet = await read("readMediaSheet", {"provider": str(provider), "providerId": str(provider_id)})
    title = sheet.get("title") if isinstance(sheet, dict) else None
    return title or f"{provider}:{provider_id}"


def _named(entries: list[Mapping[str, Any]], keys: tuple[str, ...], wanted: Any, fields: tuple[str, ...]) -> str:
    """The name of the entry an identifier names.

    Args:
        entries: The entries read.
        keys: The fields that may hold the identifier.
        wanted: The identifier asked for.
        fields: The fields that may hold the name, the first filled one winning.

    Returns:
        The name, else the identifier itself.
    """
    for entry in entries:
        if any(entry.get(key) == wanted for key in keys):
            for field in fields:
                if entry.get(field):
                    return str(entry[field])
    return str(wanted)


async def _library_items(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The titles ``deleteLibraryItems`` destroys."""
    return [await _medium(read, m.get("provider"), m.get("providerId")) for m in _entries(arguments.get("media"))]


async def _follow(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The title ``deleteFollow`` stops following."""
    provider, _, provider_id = str(arguments.get("followedId")).partition(":")
    return [await _medium(read, provider, provider_id)]


async def _replacement(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The title whose copy ``askReplacement`` replaces."""
    return [await _medium(read, arguments.get("provider"), arguments.get("providerId"))]


async def _staged(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The staged folder ``deleteStagedMedia`` and ``discardStagedMedia`` take."""
    staging = await read("readStaging", {})
    buckets = staging.values() if isinstance(staging, dict) else ()
    entries = [entry for bucket in buckets for entry in _entries(bucket)]
    return [_named(entries, ("mediaId", "removalMediaId"), arguments.get("mediaId"), ("title",))]


async def _quarantined(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The quarantine entries ``deleteQuarantined`` deletes for good."""
    answer = await read("readQuarantine", {})
    entries = _entries(answer.get("entries") if isinstance(answer, dict) else None)
    return [_named(entries, ("id",), asked.get("id"), ("title",)) for asked in _entries(arguments.get("entries"))]


async def _download(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The download client's entry an act removes."""
    answer = await read("readDownloads", {})
    entries = _entries(answer.get("downloads") if isinstance(answer, dict) else None)
    return [_named(entries, ("infoHash",), arguments.get("infoHash"), ("name", "title"))]


async def _account(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The account ``deleteAccount`` deletes."""
    answer = await read("readAccounts", {})
    entries = _entries(answer.get("accounts") if isinstance(answer, dict) else None)
    return [_named(entries, ("id",), arguments.get("accountId"), ("name",))]


async def _role(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The role ``deleteRole`` deletes."""
    answer = await read("readAccounts", {})
    entries = _entries(answer.get("roles") if isinstance(answer, dict) else None)
    return [_named(entries, ("id",), arguments.get("roleId"), ("name",))]


async def _duplicates(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The medium whose other folders ``keepLibraryFolder`` deletes."""
    ref = arguments.get("ref")
    ref = ref if isinstance(ref, dict) else {}
    return [await _medium(read, ref.get("provider"), ref.get("providerId"))]


async def _identity(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The folder or medium ``correctFolderIdentity`` renames and writes over."""
    if arguments.get("folder"):
        return [str(arguments["folder"])]
    ref = arguments.get("ref")
    if isinstance(ref, dict):
        return [await _medium(read, ref.get("provider"), ref.get("providerId"))]
    return [str(arguments.get("decisionId"))]


async def _maintenance(arguments: Mapping[str, Any], read: Read) -> list[str]:
    """The destructive maintenance action a real run starts; none for a preview or a harmless one."""
    if arguments.get("dryRun") is not False:
        return []
    actions = _entries(await read("readMaintenanceActions", {}))
    wanted = arguments.get("actionId")
    # An action that cannot be read is taken as destructive.
    harmless = any(a.get("id") == wanted and a.get("risk") != "destructive" for a in actions)
    return [] if harmless else [str(wanted)]


#: Each confirmed tool → what reads the names of what it destroys.
NAMERS: Final[Mapping[str, Callable[[Mapping[str, Any], Read], Awaitable[list[str]]]]] = {
    "askReplacement": _replacement,
    "correctFolderIdentity": _identity,
    "cutCrossSeed": _download,
    "deleteAccount": _account,
    "deleteFollow": _follow,
    "deleteLibraryItems": _library_items,
    "deleteQuarantined": _quarantined,
    "deleteRole": _role,
    "deleteStagedMedia": _staged,
    "discardCrossSeedDraft": _download,
    "discardStagedMedia": _staged,
    "keepLibraryFolder": _duplicates,
    "removeDownload": _download,
    "runMaintenanceAction": _maintenance,
}


def confirmed(given: Any, names: list[str]) -> bool:
    """Whether ``confirm`` carries exactly the names.

    Args:
        given: The argument as sent.
        names: What the act destroys.

    Returns:
        True for the same names, in any order.
    """
    return isinstance(given, list) and all(isinstance(item, str) for item in given) and sorted(given) == sorted(names)
