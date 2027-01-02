"""What a tool that stops or destroys acts on, by name: read through the API, with the caller's own rights.

Such a tool asks for these names. They are computed from the request as the operation validates it, never from
the raw arguments, so a value the operation reads one way cannot be named another. Each name is read at the time
of the call through the operation the interface reads it with; one the account cannot read is named by its
identifier, and a request whose target cannot be named at all is refused.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

#: Reads one tool as the caller: its name and arguments, the answer's body or ``None`` when refused.
type Read = Callable[[str, dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True)
class Asked:
    """One call, as the operation reads it.

    Attributes:
        path: The path arguments, by name, as the URL carries them.
        body: The body's validated model; ``None`` when the operation takes none.
    """

    path: Mapping[str, str]
    body: Any


#: The names, or ``None`` when what is acted on cannot be named.
type Namer = Callable[[Asked, Read], Awaitable[list[str] | None]]


async def _medium(read: Read, provider: object, provider_id: object) -> str | None:
    """A medium's title.

    Args:
        read: Reads as the caller.
        provider: The provider.
        provider_id: Its identifier there.

    Returns:
        The sheet's title, else ``provider:id``; ``None`` when either is missing.
    """
    provider = getattr(provider, "value", provider)
    if not provider or provider_id in (None, ""):
        return None
    sheet = await read("readMediaSheet", {"provider": str(provider), "providerId": str(provider_id)})
    title = sheet.get("title") if isinstance(sheet, dict) else None
    return title or f"{provider}:{provider_id}"


async def _media(read: Read, refs: list[Any]) -> list[str] | None:
    """The titles of several media.

    Args:
        read: Reads as the caller.
        refs: Each with ``provider`` and ``provider_id``.

    Returns:
        The titles; ``None`` when one cannot be named or there is none.
    """
    names = [await _medium(read, ref.provider, ref.provider_id) for ref in refs]
    return [name for name in names if name] if names and all(names) else None


def _entries(value: Any) -> Iterator[Mapping[str, Any]]:
    """Every object an answer holds, at any depth.

    Args:
        value: The answer.

    Yields:
        Each object.
    """
    if isinstance(value, dict):
        yield value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _entries(item)


async def _listed(read: Read, tool: str, keys: tuple[str, ...], wanted: object, fields: tuple[str, ...]) -> str | None:
    """The name of the entry of a read that an identifier names.

    Args:
        read: Reads as the caller.
        tool: The read.
        keys: The fields that may hold the identifier.
        wanted: The identifier asked for.
        fields: The fields that may hold the name, the first filled one winning.

    Returns:
        The name, else the identifier; ``None`` without an identifier.
    """
    if wanted in (None, ""):
        return None
    for entry in _entries(await read(tool, {})):
        if any(str(entry.get(key)) == str(wanted) for key in keys if entry.get(key) is not None):
            for field in fields:
                if entry.get(field):
                    return str(entry[field])
    return str(wanted)


def _listed_by(argument: str, tool: str, keys: tuple[str, ...], fields: tuple[str, ...] = ("title",)) -> Namer:
    """A namer for a path identifier a read lists.

    Args:
        argument: The path argument.
        tool: The read.
        keys: The fields that may hold the identifier.
        fields: The fields that may hold the name.

    Returns:
        The namer.
    """

    async def name(asked: Asked, read: Read) -> list[str] | None:
        found = await _listed(read, tool, keys, asked.path.get(argument), fields)
        return None if found is None else [found]

    return name


def _fixed(word: str) -> Namer:
    """A namer for an act on the one thing there is.

    Args:
        word: What it is.

    Returns:
        The namer.
    """

    async def name(asked: Asked, read: Read) -> list[str]:
        return [word]

    return name


_journey: Final = _listed_by("journeyId", "readAcquisitionQueue", ("journeyId",))
_staged: Final = _listed_by("mediaId", "readStaging", ("mediaId", "removalMediaId"))
_decision: Final = _listed_by("decisionId", "readDecisions", ("id",), ("folder", "title"))
_download: Final = _listed_by("infoHash", "readDownloads", ("infoHash",), ("name", "title"))
_correction: Final = _listed_by("correctionId", "readOffCatalogue", ("id",))
_player: Final = _listed_by("deviceId", "readRemoteDevices", ("deviceId", "id"), ("name",))


async def _published(asked: Asked, read: Read) -> list[str] | None:
    """The torrent and the tracker a publication is about."""
    names = await _download(asked, read)
    tracker = asked.path.get("tracker")
    return None if names is None or not tracker else [*names, tracker]


async def _followed(asked: Asked, read: Read) -> list[str] | None:
    """The title a follow is of."""
    provider, _, provider_id = asked.path.get("followedId", "").partition(":")
    title = await _medium(read, provider, provider_id)
    return None if title is None else [title]


async def _reassigned(asked: Asked, read: Read) -> list[str] | None:
    """The title whose requester moves."""
    provider, _, provider_id = asked.body.acquisition.partition(":")
    title = await _medium(read, provider, provider_id)
    return None if title is None else [title]


async def _replacement(asked: Asked, read: Read) -> list[str] | None:
    """The title whose copy is replaced."""
    title = await _medium(read, asked.body.provider, asked.body.provider_id)
    return None if title is None else [title]


async def _rescraped(asked: Asked, read: Read) -> list[str] | None:
    """The title whose metadata is written over."""
    title = await _medium(read, asked.path.get("provider"), asked.path.get("providerId"))
    return None if title is None else [title]


async def _library_items(asked: Asked, read: Read) -> list[str] | None:
    """The titles ``deleteLibraryItems`` destroys."""
    return await _media(read, list(asked.body.media))


async def _duplicates(asked: Asked, read: Read) -> list[str] | None:
    """The medium whose other folders ``keepLibraryFolder`` deletes."""
    return await _media(read, [asked.body.ref])


async def _reidentified(asked: Asked, read: Read) -> list[str] | None:
    """The folder said to be another medium."""
    return [asked.body.folder] if asked.body.folder else None


async def _identity(asked: Asked, read: Read) -> list[str] | None:
    """The one target ``correctFolderIdentity`` renames and writes over."""
    body = asked.body
    # The service takes a decision before a folder before a medium: only one may be given.
    if sum(value is not None for value in (body.decision_id, body.folder, body.ref)) != 1:
        return None
    if body.decision_id is not None:
        found = await _listed(read, "readDecisions", ("id",), body.decision_id, ("folder", "title"))
        return None if found is None else [found]
    if body.folder is not None:
        return [body.folder] if body.folder else None
    return await _media(read, [body.ref])


async def _quarantined(asked: Asked, read: Read) -> list[str] | None:
    """The quarantine entries deleted for good."""
    names = [await _listed(read, "readQuarantine", ("id",), entry.id, ("title",)) for entry in asked.body.entries]
    return [name for name in names if name] if names and all(names) else None


async def _queued_act(asked: Asked, read: Read) -> list[str] | None:
    """The act taken back."""
    return await _listed_by("uid", "readQueuedActs", ("uid",))(asked, read)


async def _episode(asked: Asked, read: Read) -> list[str] | None:
    """The file renamed."""
    return await _listed_by("fileId", "readOffCatalogue", ("fileId", "id"), ("name", "path"))(asked, read)


async def _playback(asked: Asked, read: Read) -> list[str] | None:
    """The playback stopped."""
    play = asked.path.get("playId")
    return [play] if play else None


async def _configuration(asked: Asked, read: Read) -> list[str]:
    """The keys a save writes."""
    return sorted(asked.body.edits) or ["configuration"]


async def _maintenance(asked: Asked, read: Read) -> list[str] | None:
    """The destructive maintenance action a real run starts; none for a preview or a harmless one."""
    if asked.body.dry_run is not False:
        return []
    wanted = asked.path.get("actionId")
    answer = await read("readMaintenanceActions", {})
    # An action that cannot be read is taken as destructive.
    harmless = any(a.get("id") == wanted and "risk" in a and a["risk"] != "destructive" for a in _entries(answer))
    return [] if harmless else [str(wanted)]


#: Each confirmed tool → what names what it acts on.
NAMERS: Final[Mapping[str, Namer]] = {
    "abandonJourney": _journey,
    "answerJourneyAudio": _journey,
    "askReplacement": _replacement,
    "cancelQueuedAct": _queued_act,
    "changeRemoteQueue": _player,
    "commandRemote": _player,
    "continueStagedMedia": _staged,
    "correctEpisode": _episode,
    "correctFolderIdentity": _identity,
    "cutCrossSeed": _download,
    "deleteFollow": _followed,
    "deleteLibraryItems": _library_items,
    "deleteQuarantined": _quarantined,
    "deleteStagedMedia": _staged,
    "discardCrossSeedDraft": _download,
    "discardStagedMedia": _staged,
    "dismissEpisodeCorrection": _correction,
    "keepLibraryFolder": _duplicates,
    "killPipeline": _fixed("pipeline"),
    "pausePipeline": _fixed("pipeline"),
    "playOnDevice": _player,
    "reassignRequester": _reassigned,
    "reclassifyStagedMedia": _staged,
    "reidentifyLibraryFolder": _reidentified,
    "removeDownload": _download,
    "requeueJourney": _journey,
    "rescrapeJourney": _journey,
    "rescrapeMedia": _rescraped,
    "resolveDecision": _decision,
    "resolvePlexMatch": _journey,
    "restartWeb": _fixed("web"),
    "runMaintenanceAction": _maintenance,
    "runPipeline": _fixed("pipeline"),
    "runRatioPass": _fixed("ratio keeper"),
    "setAcquisitionPause": _followed,
    "setEpisodeAside": _followed,
    "setJourneyYear": _journey,
    "setWatcher": _fixed("watcher"),
    "settleCrossSeedUpload": _published,
    "stopPlayback": _playback,
    "undoEpisodeCorrection": _correction,
    "unresolveDecision": _decision,
    "updateConfigurationFile": _configuration,
    "updateFollow": _followed,
    "uploadCrossSeed": _published,
    "writeCrossSeedExclusion": _download,
}


def confirmed(given: Any, names: list[str]) -> bool:
    """Whether ``confirm`` carries exactly the names.

    Args:
        given: The argument as sent.
        names: What the act acts on.

    Returns:
        True for the same names, in any order.
    """
    return isinstance(given, list) and all(isinstance(item, str) for item in given) and sorted(given) == sorted(names)
