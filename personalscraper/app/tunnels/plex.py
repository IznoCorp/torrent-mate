"""The Plex rung, a tunnel's last: Plex's match on the filed folder, compared with the identity filed.

K4b DESIGN § 2.11, ruling O-4 A. The folder the dispatch filed (``Tunnel.filed_path``) names the
identity held in its NFO. The rung asks Plex to scan it — nothing else does on the tunnel path, and
the disks send Plex no event — then compares Plex's match by the coherence guard's own comparison
(:func:`~personalscraper.maintenance.plex_guard.check_folder`):

- the same guid, under the held title: the rung passes, the tunnel is done, no one asked;
- another guid, or none: Plex matches by title and year, and its film agent reads neither the NFO nor the
  ``.plexmatch``. The rung gives the item the one candidate Plex resolves the held id to
  (:meth:`PlexMatchRung._put_right`) and waits as below for it to show, sent again at each look: a scan still
  matching may undo it. No single candidate, or the bound past: ``plex_match``, which waits for the operator
  (``TunnelService.resolve_plex``);
- A PERSON'S CHOICE WINS: a match confirmed on the card (« Confirmer ») for the same medium passes at every later
  filing (:func:`_confirmed`), and no match is sent over one that may be a person's, made in Plex: an item that was in
  the library before this filing, one checked again by hand, or one whose match changed since the first Plex showed
  without a match sent from here (:func:`_may_put_right`). That one is asked about;
- a title Plex displays that is neither the held one nor the original one, under the same guid: ``plex_match`` at
  once, there is no better match to give;
- an item Plex lists with no provider guid waits as below, its match not shown yet; then it is ``plex_match``:
  ``unrecognised`` when its own guid is absent or ``local://`` (there is no match to confirm, only the held one to
  give it), else a match to a medium of Plex's own (``plex://…``), confirmed or corrected as any other;
- for a show, the match is the show's, which Plex knew before this filing: the file of each episode the
  tunnel carries must be among the files Plex lists for it, by its path: the file it replaced, or a copy in
  another folder, is not it. One not listed is waited for as an unknown folder is; what Plex titles it is not compared;
- Plex does not know the folder yet: the tunnel waits on the rung
  (:class:`~personalscraper.app.tunnels.steps.RungWaiting`), asked again by the lift watch, for
  :data:`PLEX_WAIT_S` from its entry; then ``plex_match``;
- no section of Plex covers the folder: ``plex_match`` at once, ``no_section`` — no scan will ever show it;
- Plex does not answer: ``plex_unreachable``, which lifts on its own;
- the filed folder is gone (the medium was deleted from the library before the check): the tunnel
  closes ``files_absent`` — nothing is left to verify, and a refusal there would leave a card asking
  the operator to resolve a medium no longer held; the folder's volume unmounted is the
  ``content_missing`` block instead, which lifts at the remount.

Plex applies a match late: after a ``plex_match`` block was lifted by a correction, a disagreement waits the
same bound before it blocks again, whatever ``plex_unreachable`` blocks came between
(:attr:`~personalscraper.app.tunnels.model.Tunnel.lifted_match`). Lifted by a relaunch alone, on the item it was
blocked on, which Plex is not changing, it is read once more and blocks again
(:data:`~personalscraper.app.tunnels.plex_wait.RECHECK_WAIT_S`).

A medium corrected in its library folder was in Plex under its former identity, and the check runs as soon as the
scan is asked: a disagreement waits the same bound too, until Plex has read the folder again, or has nothing in it
to read (:meth:`PlexMatchRung._read_again`).

A ``plex_match`` block names what Plex matched (``match_title``, ``match_key``, ``rating_key``,
read by the card and the correction; ``match_guid``, Plex's own guid, read by a later filing),
what is held (``held_title``, ``held_key``) and its ``cause``.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.library.facts import https_url
from personalscraper.app.staging.nfo import NfoMetadata, nfo_path_for, read_nfo_metadata
from personalscraper.app.tunnels.blocks import RungBlocked, RungRefused, RungVanished, volume_of
from personalscraper.app.tunnels.model import (
    BlockDetails,
    BlockReason,
    ClosureReason,
    Rung,
    RungState,
    Tunnel,
    TunnelState,
)
from personalscraper.app.tunnels.plex_wait import (
    CAUSE_NOT_FOUND,
    DETAIL_CAUSE,
    DETAIL_MATCH_SENT,
    DETAIL_RATING_KEY,
    PLEX_WAIT_S,
    RECHECK_WAIT_S,
    asked_again_only,
)
from personalscraper.app.tunnels.read_model import SheetMedium, identified_otherwise
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.app.tunnels.steps import RungWaiting
from personalscraper.conf.sandbox_guard import under_own_root
from personalscraper.core.identity import keys_of
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.core.sqlite import connect_read_only, is_mounted
from personalscraper.episode_names import covered_episodes
from personalscraper.indexer.external_ids import ExternalIds, ProviderIds
from personalscraper.logger import get_logger
from personalscraper.maintenance.plex_guard import (
    STATE_ALIGNED,
    STATE_NO_IDS,
    STATE_NOT_FOUND,
    STATE_PLEX_ERROR,
    PlexGuardFinding,
    brought_since,
    check_folder,
    is_recognised,
    norm_path,
    provider_guids,
)
from personalscraper.nfo_utils import glob_nfo_candidates
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexClient
    from personalscraper.core.identity import MediaRef

__all__ = [
    "CAUSE_NOT_FOUND",
    "CAUSE_NO_SECTION",
    "CAUSE_UNRECOGNISED",
    "DETAIL_CAUSE",
    "DETAIL_HELD_KEY",
    "DETAIL_RATING_KEY",
    "PLEX_WAIT_S",
    "ConfirmedMatches",
    "PlexMatchRung",
    "find_filed_item",
    "held_key",
    "held_keys",
    "held_title",
    "sheet_medium",
]

log = get_logger("app.tunnels.plex")

#: How long an item must have been left alone by Plex for its match to be its answer, in seconds: the matching
#: follows the scan, and the metadata of a show read back some 20 s after its match (``plex_guard``).
_SETTLED_S: Final = 30

#: The block detail naming the identity held, ``"<provider>:<id>"``.
DETAIL_HELD_KEY: Final = "held_key"

#: The detail naming what Plex matched by Plex's own guid, the one identity of a medium it lists no provider id for.
_MATCH_GUID: Final = "match_guid"

#: The cause of a folder no section of Plex covers: no scan will ever show it.
CAUSE_NO_SECTION: Final = "no_section"

#: The cause of an item Plex lists and matched to nothing: what it displays is the file's own name.
CAUSE_UNRECOGNISED: Final = "unrecognised"

_GUID_MISMATCH: Final = "guid_mismatch"


class _Right(Enum):
    """What giving Plex's item the identity held came to."""

    #: Plex holds the item under the medium it resolves the held id to: nothing to give.
    HELD = auto()
    #: The match was sent, or could not be this time: the next look says.
    LATER = auto()
    #: Plex resolves the held id to no single medium, or the item is not this environment's: a person is asked.
    ASK = auto()


@dataclass(frozen=True)
class _Held:
    """The identity a filed folder's NFO names.

    Attributes:
        kind: ``"movie"`` or ``"show"``.
        metadata: What the NFO holds.
    """

    kind: str
    metadata: NfoMetadata

    @property
    def external_ids(self) -> ExternalIds:
        """The NFO's provider ids, as the comparison reads them."""
        ids = self.metadata.provider_ids
        return ExternalIds(
            tvdb=ProviderIds(series_id=ids.get("tvdb")),
            tmdb=ProviderIds(series_id=ids.get("tmdb")),
            imdb=ProviderIds(series_id=ids.get("imdb")),
        )


def _held(folder: Path) -> _Held:
    """Read the identity a filed folder's NFO names: a show's ``tvshow.nfo``, else the film's NFO.

    Args:
        folder: The filed media folder.

    Returns:
        The identity; empty when the folder has no readable NFO with a provider id.
    """
    show = nfo_path_for(folder, "tvshow")
    if show is not None and show.is_file():
        return _Held("show", read_nfo_metadata(show))
    for path in glob_nfo_candidates(folder):
        metadata = read_nfo_metadata(path)
        if metadata.provider_ids:
            return _Held("movie", metadata)
    return _Held("movie", NfoMetadata())


def _match_key(finding: PlexGuardFinding) -> str | None:
    """The key of the medium Plex matched, at the provider compared, when its guids name one.

    Args:
        finding: The comparison.

    Returns:
        ``"<provider>:<id>"``, or ``None``.
    """
    prefix = f"{finding.canonical_provider}://"
    guid = next((guid for guid in finding.plex_guids if guid.startswith(prefix)), None)
    return None if guid is None else f"{finding.canonical_provider}:{guid.removeprefix(prefix)}"


def _compare(client: PlexClient, folder: Path, held: _Held) -> PlexGuardFinding:
    """Compare Plex's match on a filed folder with the identity held, writing nothing.

    Args:
        client: The Plex client.
        folder: The filed folder.
        held: The identity its NFO names.

    Returns:
        The guard's finding.
    """
    return check_folder(
        client,
        folder=folder,
        kind=held.kind,
        title=held.metadata.title or folder.name,
        original_title=held.metadata.original_title,
        external_ids=held.external_ids,
    )


def held_keys(folder: Path) -> frozenset[str]:
    """The keys a filed folder's NFO names the medium held by, one per provider.

    Args:
        folder: The filed folder.

    Returns:
        ``"<provider>:<id>"`` for each provider id; empty without a readable NFO.
    """
    return frozenset(f"{provider}:{value}" for provider, value in _held(folder).metadata.provider_ids.items())


def held_key(folder: Path, former: str | None) -> str | None:
    """The key of the medium a filed folder's NFO names now.

    A correction may stop past its new sheet, the former film's files not removed: its journey keeps the former key,
    which the relaunch compares, while the folder and the library hold the medium chosen.

    Args:
        folder: The filed folder.
        former: The key the journey carries, ``"<provider>:<id>"``; ``None`` when it carries none.

    Returns:
        It, a show's by TVDB and a film's by TMDB first; ``former`` where the NFO still names it, or names nothing.
    """
    held = _held(folder)
    ids = held.metadata.provider_ids
    provider, _, number = (former or "").partition(":")
    if number and ids.get(provider) == number:
        return former
    order = ("tvdb", "tmdb", "imdb") if held.kind == "show" else ("tmdb", "tvdb", "imdb")
    return next((f"{one}:{ids[one]}" for one in order if ids.get(one)), former)


def held_title(folder: Path, key: str) -> str | None:
    """The title a filed folder's NFO gives a medium.

    Args:
        folder: The filed folder.
        key: The medium, ``"<provider>:<id>"``.

    Returns:
        It; ``None`` without a readable NFO, or for one that names another medium.
    """
    metadata = _held(folder).metadata
    provider, _, held = key.partition(":")
    return metadata.title if metadata.provider_ids.get(provider) == held else None


def sheet_medium(folder: Path) -> SheetMedium:
    """The medium a folder's NFO names, as a card draws it.

    Args:
        folder: The folder, staged or filed.

    Returns:
        It; one with no key without a readable NFO. Its poster is addressed over HTTPS, as the library's is.
    """
    metadata = _held(folder).metadata
    keys = frozenset(f"{provider}:{value}" for provider, value in metadata.provider_ids.items())
    return SheetMedium(keys, metadata.title, https_url(metadata.poster_url))


def identification_under(staging_root: Path) -> Callable[[Tunnel, Sequence[MediaRef]], SheetMedium | None]:
    """Give the reading of « identified otherwise than asked », bound to the folders' own sheets.

    Args:
        staging_root: The staging root a tunnel's folder is relative to.

    Returns:
        Reads the medium a journey was identified as when it is none of those asked for (:func:`identified_otherwise`).
    """

    def read(tunnel: Tunnel, asked: Sequence[MediaRef]) -> SheetMedium | None:
        """Read it.

        Args:
            tunnel: The journey.
            asked: The medium asked for, as each record of the request names it.

        Returns:
            The medium identified; ``None`` when it is the one asked for, or nothing tells them apart.
        """
        return identified_otherwise(
            tunnel,
            frozenset().union(*map(keys_of, asked)),
            staging_root=staging_root,
            sheet_medium=sheet_medium,
            held_key=held_key,
        )

    return read


def find_filed_item(client: PlexClient, folder: Path) -> tuple[bool, str | None]:
    """Look up the Plex item of a filed folder, as the rung finds it.

    Args:
        client: The Plex client.
        folder: The filed folder.

    Returns:
        Whether Plex answered, and the item's rating key, ``None`` when Plex shows none.
    """
    finding = _compare(client, folder, _held(folder))
    return finding.state != STATE_PLEX_ERROR, finding.rating_key


def _episodes_unseen(tunnel: Tunnel, folder: Path, finding: PlexGuardFinding) -> list[tuple[int, int]]:
    """Find the episodes a tunnel filed that Plex does not list for the show it matched.

    Args:
        tunnel: The tunnel.
        folder: The show's filed folder.
        finding: The comparison, with the files Plex lists.

    Returns:
        The episodes the tunnel carries, that the folder holds and Plex does not list, in order. One the folder
        no longer holds has nothing left to check.
    """
    carried = set(tunnel.carried)
    if not carried and tunnel.season is not None and tunnel.episode is not None:
        carried = {(tunnel.season, tunnel.episode)}
    if not carried:
        return []
    # THE FILE ITSELF, not its number: Plex may still list the file this one replaced, or a copy in another folder.
    listed = {norm_path(name) for name in finding.plex_files}
    unseen: set[tuple[int, int]] = set()
    for path in folder.rglob("*"):
        video = path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and path.is_file()
        if video and norm_path(str(path)) not in listed:
            unseen |= carried & set(covered_episodes(path.name, marked_only=True))
    return sorted(unseen)


def _require_episodes(tunnel: Tunnel, folder: Path, finding: PlexGuardFinding, held: _Held, *, within: bool) -> None:
    """Require that Plex lists the episodes a tunnel filed, once their show agrees; a film has none.

    Args:
        tunnel: The tunnel.
        folder: The show's filed folder.
        finding: The comparison, with the files Plex lists.
        held: The identity held.
        within: Whether the rung still waits for Plex's scan.

    Raises:
        RungWaiting: Plex does not list one yet, within the bound.
        RungBlocked: ``plex_match``, not found, past the bound: the title looked for names the episodes.
    """
    unseen = _episodes_unseen(tunnel, folder, finding) if held.kind == "show" else []
    if not unseen:
        return
    named = ", ".join(f"S{season:02d}E{episode:02d}" for season, episode in unseen)
    if within:
        raise RungWaiting(f"Plex has not scanned the filed episode yet: {named}")
    details = _details(CAUSE_NOT_FOUND, finding, held, folder)
    details["held_title"] = f"{details['held_title']} {named}"
    raise RungBlocked(BlockReason.PLEX_MATCH, details, f"plex_match: {CAUSE_NOT_FOUND}")


def _confirmed(earlier: Tunnel, finding: PlexGuardFinding) -> bool:
    """Whether a person confirmed, on an earlier journey, the match Plex still shows for the medium held.

    Args:
        earlier: A journey that filed into the folder.
        finding: The comparison of now.

    Returns:
        Whether it was: its check passed at the very instant its block was lifted, which only the confirmation
        does (a check run again comes after a worker started), for the same held id and the same match.
    """
    lifted, stay = earlier.lifted_match, earlier.rungs[-1] if earlier.rungs else None
    if earlier.state is not TunnelState.DONE or lifted is None or lifted.details.get(DETAIL_MATCH_SENT) or stay is None:
        return False
    if (stay.rung, stay.state, stay.entered_at) != (Rung.PLEX, RungState.DONE, lifted.resumed_at):
        return False
    if stay.left_at != stay.entered_at:
        return False
    said, key = lifted.details, _match_key(finding)
    held = f"{finding.canonical_provider}:{finding.canonical_id}"
    if said.get(DETAIL_HELD_KEY) != held or said.get("match_key") != key:
        return False
    # NO ID OF THE PROVIDER COMPARED: Plex's own guid names the medium. Its title may be another's, or have changed.
    return key is not None or bool(finding.plex_own_guid) and said.get(_MATCH_GUID) == finding.plex_own_guid


def _confirmed_last(earlier: Sequence[Tunnel], finding: PlexGuardFinding) -> bool:
    """Whether the last word a person gave on a folder confirmed the match Plex still shows.

    Args:
        earlier: The journeys that filed into the folder, newest first.
        finding: The comparison of now.

    Returns:
        Whether the newest one a person was asked about ended on that confirmation.
    """
    answered = next((one for one in earlier if one.lifted_match is not None), None)
    return answered is not None and _confirmed(answered, finding)


class ConfirmedMatches:
    """The matches people confirmed on a journey's card, for a dispatch that runs outside the journeys.

    ``app.db`` is read only, at each question. Absent, it holds no journey; one that cannot be read raises, and
    its caller sends no match: an unread answer is no leave to replace one.
    """

    def __init__(self, app_db: Path) -> None:
        """Hold where the journeys are.

        Args:
            app_db: ``app.db``.
        """
        self._app_db = app_db

    def __call__(self, folder: Path, finding: PlexGuardFinding) -> bool:
        """Say whether a person confirmed the match Plex shows on a folder.

        Args:
            folder: The filed folder.
            finding: The comparison of now.

        Returns:
            Whether one did.

        Raises:
            sqlite3.Error: The journeys cannot be read.
        """
        if not self._app_db.is_file():
            return False
        with closing(connect_read_only(self._app_db)) as conn:
            return _confirmed_last(TunnelRepository(conn).filed_into(str(folder)), finding)


#: What stands for the guid of an item Plex matched to nothing.
_UNMATCHED: Final = "unmatched"


def _shown_match(finding: PlexGuardFinding) -> str | None:
    """Name the item Plex lists and the medium it matched it to, as ``Tunnel.plex_first_match`` keeps them.

    Args:
        finding: The comparison.

    Returns:
        ``"<rating key> <guid>"``, ``"<rating key> unmatched"`` for an item matched to nothing; ``None`` for one not
        listed.
    """
    if finding.rating_key is None:
        return None
    guid = (finding.plex_own_guid or _match_key(finding)) if is_recognised(finding) else _UNMATCHED
    return f"{finding.rating_key} {guid}"


def _remember_first_match(tunnel: Tunnel, finding: PlexGuardFinding) -> None:
    """Keep how Plex first showed an item, matched to nothing included: another match since is a person's.

    Args:
        tunnel: The tunnel, which keeps it.
        finding: The comparison.
    """
    shown = _shown_match(finding)
    if shown is not None and (tunnel.plex_first_match or "").partition(" ")[0] != finding.rating_key:
        tunnel.plex_first_match = shown


def _may_put_right(tunnel: Tunnel, finding: PlexGuardFinding, cause: str) -> bool:
    """Whether the match Plex shows can be no person's choice, so that another may be sent over it.

    Args:
        tunnel: The tunnel, on the rung.
        finding: The comparison, of an item Plex lists.
        cause: How it is not the medium held.

    Returns:
        ``True`` for an item matched to nothing, a medium corrected here (the later choice), and an item this filing
        brought; ``False`` for one checked again by hand, for one that was in the library before, and for one whose
        match is no longer the one Plex gave it.
    """
    if cause == CAUSE_UNRECOGNISED:
        return True
    if asked_again_only(tunnel):
        return False
    if tunnel.corrected_in_place:
        return True
    if tunnel.plex_first_match != _shown_match(finding):
        # Plex matches a new item once: neither it nor this check gives a third medium. One it matched late is asked
        # about too: nothing tells it from a person's.
        log.info("tunnel.plex_match_by_a_person", tunnel_id=tunnel.id, rating_key=finding.rating_key)
        return False
    filing = next((stay.entered_at for stay in tunnel.rungs if stay.rung is Rung.DISPATCH), tunnel.created_at)
    return brought_since(finding, filing)


class PlexMatchRung:
    """The kernel of the Plex rung: the filed folder scanned, then Plex's match compared."""

    def __init__(
        self,
        client: PlexClient,
        *,
        clock: Callable[[], float] = time.time,
        mounted: Callable[[str], bool] = is_mounted,
        filed_into: Callable[[str], list[Tunnel]] | None = None,
    ) -> None:
        """Hold the Plex client, the clock the wait is read on and the volumes' mount check.

        Args:
            client: The Plex client; a fresh one, whose section listing is not stale.
            clock: The epoch clock, the rung runner's.
            mounted: Whether a volume is mounted: a folder missing from one that is not is waited for.
            filed_into: The journeys that filed into a folder, whose confirmed match stands; ``None`` knows none.
        """
        self._filed_into = filed_into
        self._client = client
        self._clock = clock
        self._mounted = mounted

    def __call__(self, tunnel: Tunnel, medium: Path | None) -> None:
        """Compare Plex's match on the tunnel's filed folder with the identity its NFO names.

        Args:
            tunnel: The tunnel, on the rung.
            medium: Unused: the medium left the staging, ``tunnel.filed_path`` is where it is.

        Returns:
            ``None`` once Plex agrees.

        Raises:
            RungWaiting: Plex does not know the folder yet (or not its match, or does not show the one sent, or has
                not read a corrected folder again), within the bound.
            RungBlocked: ``plex_match`` — a disagreement, or the folder unknown past the bound —
                or ``plex_unreachable``.
            RungBlocked: ``content_missing`` when the filed folder's volume is not mounted.
            RungVanished: ``files_absent`` when the filed folder is gone from a volume that is there.
            RungRefused: No filed folder recorded, or its NFO names no id to compare.
        """
        if tunnel.filed_path is None:
            raise RungRefused("the tunnel has no filed folder to check in Plex", code=RunErrorCode.NO_FILED_FOLDER)
        folder = Path(tunnel.filed_path)
        if not folder.exists():
            volume = volume_of(str(folder))
            if volume is not None and not self._mounted(volume):
                raise RungBlocked(
                    BlockReason.CONTENT_MISSING,
                    {"path": str(folder), "volume": volume},
                    f"the filed folder's volume is not mounted: {volume}",
                )
            raise RungVanished(ClosureReason.FILES_ABSENT, f"the filed folder is gone: {folder}")
        held = _held(folder)
        self._client.refresh(folder)  # fail-soft: a Plex that does not answer shows in the comparison
        finding = _compare(self._client, folder, held)
        if finding.state == STATE_NO_IDS:
            raise RungRefused(
                f"the NFO of {folder.name} names no id to compare with Plex's match",
                code=RunErrorCode.NFO_NO_ID,
                params={"folder": folder.name},
                step_reason=StepReason(StepReasonCode.NFO_NO_ID, {"name": folder.name}),
            )
        if finding.state == STATE_PLEX_ERROR:
            raise RungBlocked(BlockReason.PLEX_UNREACHABLE, {}, "Plex does not answer")
        _remember_first_match(tunnel, finding)
        waited = int(self._clock()) - tunnel.rungs[-1].entered_at
        within = waited < PLEX_WAIT_S
        if finding.state == STATE_NOT_FOUND:
            cause: str | None = self._absent(folder, within=within)
        elif finding.state == STATE_ALIGNED:
            self._under_another_title(tunnel, finding, within=within)
            cause = None
        else:
            cause = self._disagreeing(tunnel, folder, finding, waited)
        if cause is not None:
            raise RungBlocked(BlockReason.PLEX_MATCH, _details(cause, finding, held, folder), f"plex_match: {cause}")
        _require_episodes(tunnel, folder, finding, held, within=within)
        # A scan reads no image of an item Plex already knows: what the journey changed of them is read now.
        if under_own_root(folder):
            self._client.read_again(folder)
        log.info("tunnel.plex_agrees", tunnel_id=tunnel.id, rating_key=finding.rating_key)

    def _under_another_title(self, tunnel: Tunnel, finding: PlexGuardFinding, *, within: bool) -> None:
        """Let an item of the id held through under whatever title Plex shows: the id is the identity.

        One series named two ways stopped its journey and asked a person whether it was itself (2027-01-01).

        Args:
            tunnel: The tunnel, on the rung.
            finding: The comparison, of an item Plex shows under the id held.
            within: Whether the rung still waits for Plex.

        Raises:
            RungWaiting: A corrected folder whose former title Plex still shows: it has not read it again yet.
        """
        if not finding.title_suspect:
            return
        if within and tunnel.corrected_in_place and not self._read_again(tunnel, finding):
            raise RungWaiting("Plex has not read the corrected folder again yet")
        log.info("tunnel.plex_other_title", rating_key=finding.rating_key, shown=finding.plex_title)

    def _disagreeing(self, tunnel: Tunnel, folder: Path, finding: PlexGuardFinding, waited: int) -> str | None:
        """Put right an item Plex does not show as the medium held, and say what is left to ask of a person.

        Args:
            tunnel: The tunnel, on the rung.
            folder: The filed folder.
            finding: The comparison, of an item Plex lists.
            waited: Since how long the check runs, in seconds.

        Returns:
            Why the item is not the medium held; ``None`` when Plex names it as its own of the held id, or a
            person confirmed it before.

        Raises:
            RungWaiting: Plex does not show its match yet, or the one sent, or has not read a corrected folder
                again, within the bound.
        """
        cause = _disagreement(finding)
        earlier = self._filed_into(str(folder)) if self._filed_into is not None else []
        if _confirmed_last([one for one in earlier if one.id != tunnel.id], finding):
            log.info("tunnel.plex_match_confirmed_before", tunnel_id=tunnel.id, rating_key=finding.rating_key)
            return None
        if waited >= (RECHECK_WAIT_S if self._answered_already(tunnel, finding) else PLEX_WAIT_S):
            return cause
        right = self._put_right(folder, finding, send=_may_put_right(tunnel, finding, cause))
        if right is _Right.HELD:
            return None
        unread = tunnel.corrected_in_place and not self._read_again(tunnel, finding)
        if right is _Right.LATER or not provider_guids(finding) or tunnel.lifted_match is not None or unread:
            raise RungWaiting("Plex has not shown its match, or the corrected one, yet")
        return cause

    def _put_right(self, folder: Path, finding: PlexGuardFinding, *, send: bool) -> _Right:
        """Give the item Plex matched to another medium, or to none, the match of the identity held.

        The id is exact where a title is not: two films of one title are told apart by it alone. Only the one
        candidate Plex resolves it to is ever applied.

        Args:
            folder: The filed folder.
            finding: The comparison, of an item Plex lists and does not show under the held id.
            send: Whether a match may be sent over the one it shows (:func:`_may_put_right`).

        Returns:
            What it came to.
        """
        key = finding.rating_key
        # A sandbox shares production's Plex server: it re-matches nothing outside its own roots.
        if key is None or not under_own_root(folder):
            return _Right.ASK
        hint = f"{finding.canonical_provider}-{finding.canonical_id}"
        answered, candidates = self._client.matches(key, hint)
        if not answered:
            return _Right.LATER
        if len(candidates) != 1:
            log.warning("tunnel.plex_match_unresolved", rating_key=key, hint=hint, candidates=len(candidates))
            return _Right.ASK
        if candidates[0].guid == finding.plex_own_guid:
            # ITS PROVIDER IDS READ BACK AFTER ITS OWN GUID, and some media of Plex's have none: only an id of the
            # provider compared can still say another medium, for as long as it stands there.
            return _Right.LATER if _match_key(finding) else _Right.HELD
        if not send:
            return _Right.ASK
        if self._client.match(key, candidates[0]):
            log.info("tunnel.plex_match_sent", rating_key=key, hint=hint, instead_of=finding.plex_title)
        return _Right.LATER

    def _answered_already(self, tunnel: Tunnel, finding: PlexGuardFinding) -> bool:
        """Say whether a check asked again meets the item it was blocked on, which Plex is not changing.

        Args:
            tunnel: The tunnel, on the rung.
            finding: The comparison, of an item Plex lists.

        Returns:
            Whether nothing was asked of Plex about it since the block, and it was left alone for a while. An item
            Plex gives no date for may be changing.
        """
        lifted, changed = tunnel.lifted_match, finding.plex_updated_at
        if lifted is None or changed is None or not asked_again_only(tunnel):
            return False
        same = lifted.details.get(DETAIL_RATING_KEY) == finding.rating_key
        return same and self._clock() - changed >= _SETTLED_S

    def _read_again(self, tunnel: Tunnel, finding: PlexGuardFinding) -> bool:
        """Say whether Plex has read a corrected medium's folder again: its match is then its answer.

        Args:
            tunnel: The correction, on the rung.
            finding: The comparison, of an item Plex lists.

        Returns:
            Whether every file the item lists is there (a correction renames them), Plex has left it alone for a
            while, and it changed since the check began or had time to: a correction to a namesake of the same
            year renames nothing, and Plex has nothing new to read.
        """
        changed, entered, now = finding.plex_updated_at, tunnel.rungs[-1].entered_at, self._clock()
        if changed is None or now - changed < _SETTLED_S or not all(Path(name).exists() for name in finding.plex_files):
            return False
        return changed > entered or now - entered >= RECHECK_WAIT_S

    def _absent(self, folder: Path, *, within: bool) -> str:
        """Say why Plex, which answered, shows no item for a filed folder.

        Args:
            folder: The filed folder.
            within: Whether the rung still waits for Plex's scan.

        Returns:
            ``no_section`` when no section covers it, which no wait changes; else ``not_found``, past the bound.

        Raises:
            RungWaiting: A section covers it, not scanned yet, within the bound.
        """
        if self._client.section_for(folder) is None:
            log.warning("tunnel.plex_no_section", path=str(folder))
            return CAUSE_NO_SECTION
        if within:
            raise RungWaiting("Plex has not scanned the filed folder yet")
        return CAUSE_NOT_FOUND


def _disagreement(finding: PlexGuardFinding) -> str:
    """Name how the item Plex lists for a filed folder is not the medium held.

    Args:
        finding: The comparison, of an item Plex lists.

    Returns:
        The cause.
    """
    return _GUID_MISMATCH if is_recognised(finding) else CAUSE_UNRECOGNISED


def _details(cause: str, finding: PlexGuardFinding, held: _Held, folder: Path) -> BlockDetails:
    """What a ``plex_match`` block names.

    Args:
        cause: Why it waits.
        finding: The comparison.
        held: The identity held.
        folder: The filed folder.

    Returns:
        The details: the cause and the held identity; Plex's item and match when it has one.
    """
    details: BlockDetails = {
        DETAIL_CAUSE: cause,
        "held_title": held.metadata.title or folder.name,
        DETAIL_HELD_KEY: f"{finding.canonical_provider}:{finding.canonical_id}",
    }
    if finding.rating_key is not None:
        details[DETAIL_RATING_KEY] = finding.rating_key
    if finding.plex_title is not None:
        details["match_title"] = finding.plex_title
    # WHAT TELLS TWO MEDIA OF ONE TITLE APART, for the card.
    if held.metadata.year is not None:
        details["held_year"] = held.metadata.year
    if finding.plex_year is not None:
        details["match_year"] = finding.plex_year
    key = _match_key(finding)
    if key is not None:
        details["match_key"] = key
    if finding.plex_own_guid:
        details[_MATCH_GUID] = finding.plex_own_guid
    return details
