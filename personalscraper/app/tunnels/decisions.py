"""``DecisionService``: the scrape decisions on the tunnel path (K4b DESIGN § 2.10, rulings O-3, O-11, O-14).

A decision settles the identity of the medium its folder holds; the folder's tunnel waits on its
scrape (``identity_pending``) while it is pending. The service reads the decisions, pending and
settled, with who settled each (``settledBy``), and acts on them:

- **resolve**: the operator's choice is written (:meth:`DecisionWriter.resolve`, ``operator``), then
  the folder's tunnel is sent on (:meth:`TunnelService.settle_identity`) — its scrape scrapes the
  folder with that identity — or one is opened for a staged folder no tunnel carries. Nothing is
  spawned: the #287 runner, its reservation and its spawn are v0's;
- **unresolve**, the resolve's inverse (« remettre en attente », ruling O-14 A): the decision back to
  ``pending`` and its tunnel back to ``identity_pending``, until the resumed tunnel begins its scrape;
  after, it is refused ``decision.started`` and the decision is corrected by a reopen;
- **reopen**, « Corriger » (ruling O-11 A): a settled decision back to ``pending`` with fresh
  candidates, its choice kept and marked among them (``kept``). A medium its tunnel has filed is
  corrected on its library folder: a new tunnel waits there on its scrape, which scrapes the folder in
  place with the identity chosen, then refreshes and checks Plex again;
- **dismiss** (the folder left as it is) and **search** (the providers searched by hand).

The decisions live in ``app.db`` (``scrape_decision``, ruling O-9 A, moved there by k9 P17a), written by the scraper's
:class:`~personalscraper.scraper.decision_writer.DecisionWriter` and read here, read-only. A decision is
tied to its tunnel by its folder: the tunnel's scrape moves the decision with the folder it renames
(:meth:`DecisionWriter.follow`), so the folder a tunnel holds names its decision. The engine's own clean
match, on the tunnel path only (ruling O-3 A), is a decision ``settledBy`` ``engine``, whose route is
answered ``auto_match``: nobody picked it in a list.
"""

from __future__ import annotations

import json
import sqlite3
import time
import unicodedata
import uuid
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePath
from typing import Final, Literal

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.decisions.search import BoundSearch, ProviderSearchError
from personalscraper.app.errors import AppBadRequest, AppConflict, AppNotFound, AppRefusal, AppUnavailable, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.service import RunAsked
from personalscraper.app.tunnels.events import DecisionsChanged
from personalscraper.app.tunnels.folder_mark import find_marked
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.service import MediumFiling, TunnelService, climbs, is_filing, runs, scrape_begun
from personalscraper.core.decision_port import ReleasedFolder
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import connect_read_only
from personalscraper.former_files import FormerListing, FormerOrder, read_former
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.decision_writer import (
    MANUAL_TRIGGER,
    DecisionWriteError,
    DecisionWriter,
    SettledRow,
    seen_gone,
)
from personalscraper.scraper.decision_writer import (
    DecisionFolderTaken as FolderTakenWrite,
)
from personalscraper.written_files import WrittenFiles

__all__ = [
    "DecisionChoice",
    "DecisionFolderTaken",
    "DecisionMediumGone",
    "DecisionNotFound",
    "DecisionNotPending",
    "DecisionNotSettled",
    "DecisionRecords",
    "DecisionRow",
    "DecisionService",
    "DecisionStarted",
    "Decisions",
    "OperatorChoice",
    "PendingDecision",
    "Reopened",
    "SettledDecision",
]

log = get_logger("app.tunnels.decisions")

#: The longest title kept with a choice.
_TITLE_CHARS: Final = 500

#: The engine's route of a match it made alone (``DecisionWriter.record_engine_match``).
_ENGINE_VIA: Final = "auto_match"

#: The route of an operator's choice whose own is not held: a candidate of the list.
_PICKED: Final = "pick"

#: The providers a resolve names, and the one a film is scraped from.
_PROVIDERS: Final = frozenset({"tmdb", "tvdb"})
_MOVIE_PROVIDER: Final = "tmdb"

#: The settled states a reopen takes back: a verdict the operator gave.
_REOPENABLE: Final = frozenset({"resolved", "dismissed"})

#: How long a filed medium's re-opened decision waits for a choice before its verdict is given back.
LEFT_CORRECTION_S: Final = 600.0

#: The decision's columns, in :class:`DecisionRow`'s order.
_COLUMNS: Final = (
    'id, staging_path, media_kind, extracted_title, extracted_year, "trigger", candidates_json, status, '
    "resolution_json, created_at, updated_at, resolved_at, settled_by"
)

#: The states a tunnel never leaves.
_ENDED: Final = frozenset({TunnelState.DONE, TunnelState.CLOSED})

#: The read of every decision column.
_SELECT: Final = f"SELECT {_COLUMNS} FROM scrape_decision"  # noqa: S608 — fixed names


class DecisionNotFound(AppNotFound):
    """No decision has the id asked."""

    def __init__(self, decision_id: str) -> None:
        """Name it.

        Args:
            decision_id: The id asked.
        """
        super().__init__(f"no decision {decision_id}", code=RefusalCode.DECISION_NOT_FOUND)


class DecisionNotPending(AppConflict):
    """The decision is settled: it is resolved or dismissed no more (a reopen takes it back)."""

    def __init__(self, decision_id: int) -> None:
        """Name it.

        Args:
            decision_id: The decision.
        """
        super().__init__(f"decision {decision_id} is not pending", code=RefusalCode.DECISION_NOT_PENDING)


class DecisionNotSettled(AppConflict):
    """The decision is not settled as the act needs: no operator resolved it, or nothing settled it."""

    def __init__(self, decision_id: int) -> None:
        """Name it.

        Args:
            decision_id: The decision.
        """
        super().__init__(f"decision {decision_id} is not settled so", code=RefusalCode.DECISION_NOT_SETTLED)


class DecisionStarted(AppConflict):
    """The tunnel carrying the decision's medium has begun what the act would undo (O-14 A).

    Its resumed scrape began (the resolve's inverse is « Corriger » from then on), or, for a reopen,
    the tunnel that filed the medium runs.
    """

    def __init__(self, decision_id: int) -> None:
        """Name it.

        Args:
            decision_id: The decision.
        """
        super().__init__(f"decision {decision_id}: its tunnel has started", code=RefusalCode.DECISION_STARTED)


class DecisionFolderTaken(AppConflict):
    """« Corriger » would move the decision onto the medium's library folder, which another decision holds."""

    def __init__(self, decision_id: int) -> None:
        """Name it.

        Args:
            decision_id: The decision.
        """
        super().__init__(
            f"decision {decision_id}: its library folder is another decision's", code=RefusalCode.DECISION_FOLDER_TAKEN
        )


class DecisionMediumGone(AppConflict):
    """No tunnel and no staged folder carries the decision's medium: the act would settle nothing."""

    def __init__(self, decision_id: int) -> None:
        """Name it.

        Args:
            decision_id: The decision.
        """
        super().__init__(f"decision {decision_id}: no tunnel carries its medium", code=RefusalCode.DECISION_MEDIUM_GONE)


@dataclass(frozen=True, slots=True)
class DecisionRow:
    """One ``scrape_decision`` row, as stored.

    Attributes:
        id: Its key.
        staging_path: The folder it settles (NFC).
        media_kind: ``movie`` or ``tvshow``.
        extracted_title: The title read from the folder's name.
        extracted_year: The year read from it, if any.
        trigger: Why the scrape could not decide alone.
        candidates_json: The candidates it offers, a JSON array.
        status: ``pending``, ``resolved``, ``dismissed`` or ``superseded``.
        resolution_json: The choice: the resolved one, or on a pending row the one it kept.
        created_at: When it was filed.
        updated_at: When it last changed.
        resolved_at: When it was resolved.
        settled_by: ``operator``, ``engine``, or ``None`` (pending, or written before the column).
    """

    id: int
    staging_path: str
    media_kind: str
    extracted_title: str
    extracted_year: int | None
    trigger: str
    candidates_json: str
    status: str
    resolution_json: str | None
    created_at: float
    updated_at: float
    resolved_at: float | None
    settled_by: str | None

    @property
    def resolution(self) -> dict[str, object] | None:
        """The choice it holds, parsed.

        Returns:
            ``{provider, provider_id, via}``, and its ``title`` when kept; ``None`` when it holds none or an
            unreadable one.
        """
        if not self.resolution_json:
            return None
        try:
            parsed = json.loads(self.resolution_json)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    @property
    def awaits_a_person(self) -> bool:
        """Whether a person sent the folder to arbitration, and no one answered yet.

        Returns:
            Whether they did: no match of the engine's answers it.
        """
        return self.status == "pending" and self.trigger == MANUAL_TRIGGER

    @property
    def operator_resolved(self) -> bool:
        """Whether an operator resolved it (a row written before ``settled_by`` was the operator's).

        Returns:
            Whether it did.
        """
        return self.status == "resolved" and self.settled_by != "engine"


@dataclass(frozen=True, slots=True)
class OperatorChoice:
    """The identity an operator resolved a folder's decision with: what its scrape is forced to.

    Attributes:
        media_kind: ``movie`` or ``tvshow``.
        provider: ``tmdb`` or ``tvdb``.
        provider_id: The provider's id.
        decision_id: The decision.
        former: What the operator confirmed is moved out of a filed medium's folder; ``None`` for nothing.
    """

    media_kind: str
    provider: str
    provider_id: int
    decision_id: int = 0
    former: FormerOrder | None = None


def _nfc(path: str | PurePath) -> str:
    """A folder as the decisions store it.

    Args:
        path: The folder.

    Returns:
        Its NFC form.
    """
    return unicodedata.normalize("NFC", str(path))


class DecisionRecords:
    """The decisions of ``app.db``, read-only (the scraper's writer writes them)."""

    def __init__(self, db_path: Path) -> None:
        """Hold where they are; nothing is opened until a read.

        Args:
            db_path: ``app.db``.
        """
        self._db_path = db_path

    def get(self, decision_id: int) -> DecisionRow | None:
        """Read one decision.

        Args:
            decision_id: Its key.

        Returns:
            The row, or ``None``.
        """
        rows = self._select(f"{_SELECT} WHERE id = ?", (decision_id,))
        return rows[0] if rows else None

    def of_folder(self, folder: str | PurePath) -> DecisionRow | None:
        """Read the decision of a folder.

        Args:
            folder: The folder.

        Returns:
            Its row, or ``None``.
        """
        rows = self._select(f"{_SELECT} WHERE staging_path = ?", (_nfc(folder),))
        return rows[0] if rows else None

    def operator_choice(self, folder: str | PurePath) -> OperatorChoice | None:
        """Read the identity an operator resolved a folder's decision with.

        Args:
            folder: The folder.

        Returns:
            The choice; ``None`` when no operator resolved its decision, or its choice is unreadable.
        """
        row = self.of_folder(folder)
        if row is None or not row.operator_resolved:
            return None
        resolution = row.resolution or {}
        provider, provider_id = resolution.get("provider"), resolution.get("provider_id")
        if not isinstance(provider, str) or not isinstance(provider_id, int):
            log.warning("app.tunnels.decisions.choice_unreadable", decision_id=row.id)
            return None
        former = FormerOrder.read(resolution.get("former"))
        return OperatorChoice(row.media_kind, provider, provider_id, row.id, former)

    def asked_since(self, tunnel: Tunnel) -> float | None:
        """Say whether a person settled or reopened a staged medium's identity since its tunnel's last scrape.

        A folder sent back by hand waits for a choice, whenever it was sent. A choice counts from the
        second the scrape was entered in: read by that scrape already, it costs one scrape more, never a miss.

        Args:
            tunnel: The tunnel, its scrape behind it.

        Returns:
            When it was asked; ``None`` for nothing asked, a medium filed, or no ``app.db`` (as the scrape reads it).

        Raises:
            sqlite3.Error: The store cannot be read: the climb stops there, and files nothing.
        """
        if tunnel.staging_path is None or tunnel.filed or not self._db_path.exists():
            return None
        row = self.of_folder(tunnel.staging_path)
        if row is None:
            return None
        if row.awaits_a_person:
            return row.updated_at
        if not row.operator_resolved or row.resolved_at is None:
            return None
        scraped = max((stay.entered_at for stay in tunnel.rungs if stay.rung is Rung.SCRAPE), default=0)
        return row.resolved_at if row.resolved_at >= scraped else None

    def listed(self) -> list[DecisionRow]:
        """Read every decision.

        Returns:
            The rows, oldest first.
        """
        return self._select(f"{_SELECT} ORDER BY created_at, id", ())

    def _select(self, sql: str, params: tuple[object, ...]) -> list[DecisionRow]:
        """Run one read on a read-only connection.

        Args:
            sql: The query.
            params: Its parameters.

        Returns:
            The rows.

        Raises:
            sqlite3.Error: The store cannot be read.
        """
        conn = connect_read_only(self._db_path)
        try:
            return [DecisionRow(*row) for row in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()


@dataclass(frozen=True, slots=True)
class DecisionChoice:
    """A decision's choice: the one it was settled with, or the one a re-opened decision kept.

    Attributes:
        provider: ``tmdb`` or ``tvdb``.
        provider_id: The provider's id.
        via: ``pick`` or ``search_override`` for a person's choice, ``auto_match`` for the engine's own match.
        title: The chosen medium's title, from the candidate it names; the folder's when none does.
        poster: The candidate's poster, if any.
    """

    provider: str
    provider_id: int
    via: str
    title: str
    poster: str | None


@dataclass(frozen=True, slots=True)
class PendingDecision:
    """A decision awaiting arbitration.

    Attributes:
        id: Its key.
        folder: The folder it settles.
        kind: ``movie`` or ``show``.
        title: The title read from the folder.
        year: The year read from it.
        reason: Why the scrape could not decide alone.
        at: When it was filed (epoch).
        candidates: What it offers.
        kept: A re-opened decision's earlier choice; ``None`` for one never settled.
    """

    id: int
    folder: str
    kind: Literal["movie", "show"]
    title: str
    year: int | None
    reason: str
    at: float
    candidates: list[DecisionCandidate]
    kept: DecisionChoice | None


@dataclass(frozen=True, slots=True)
class SettledDecision:
    """A decision already settled.

    Attributes:
        id: Its key.
        folder: The folder it settled, or what its row keeps of it once its medium was deleted (``ReleasedFolder``).
        kind: ``movie`` or ``show``.
        title: The title read from the folder.
        year: The year read from it.
        reason: Why the scrape could not decide alone.
        state: ``resolved``, ``dismissed`` or ``superseded``.
        at: When it was settled (epoch).
        candidates: What it offered.
        choice: The identity it was resolved with; ``None`` when dismissed or superseded.
        settled_by: ``operator`` or ``engine``.
    """

    id: int
    folder: str
    kind: Literal["movie", "show"]
    title: str
    year: int | None
    reason: str
    state: str
    at: float
    candidates: list[DecisionCandidate]
    choice: DecisionChoice | None
    settled_by: Literal["operator", "engine"]


@dataclass(frozen=True, slots=True)
class Decisions:
    """Both lists.

    Attributes:
        pending: The decisions awaiting arbitration, oldest first.
        settled: The decisions settled, latest first.
    """

    pending: list[PendingDecision]
    settled: list[SettledDecision]


@dataclass(frozen=True, slots=True)
class Reopened:
    """A decision pending again.

    Attributes:
        decision_id: The decision.
        folder: The folder it settles now (a filed medium's library folder).
        candidates_count: How many candidates it offers.
    """

    decision_id: int
    folder: str
    candidates_count: int


def _candidates(row: DecisionRow) -> list[DecisionCandidate]:
    """The candidates a decision offers, those its JSON holds readably.

    Args:
        row: The decision.

    Returns:
        Its candidates.
    """
    try:
        raw = json.loads(row.candidates_json)
    except ValueError:
        return []
    found: list[DecisionCandidate] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            found.append(DecisionCandidate.model_validate(item))
        except ValueError:
            log.warning("app.tunnels.decisions.candidate_unreadable", decision_id=row.id)
    return found


def _choice(row: DecisionRow, candidates: list[DecisionCandidate]) -> DecisionChoice | None:
    """The choice a decision holds, named by its own title: the candidate it picks, else the title kept with it.

    A medium a search found is no candidate, and the folder's title is the medium it was taken for: one settled
    before the title was kept is named by its provider and its id.

    Args:
        row: The decision.
        candidates: Its candidates.

    Returns:
        The choice; ``None`` when it holds none.
    """
    resolution = row.resolution
    if resolution is None:
        return None
    provider, provider_id, via = resolution.get("provider"), resolution.get("provider_id"), resolution.get("via")
    if not isinstance(provider, str) or not isinstance(provider_id, int):
        return None
    picked = next((c for c in candidates if c.provider == provider and c.provider_id == provider_id), None)
    return DecisionChoice(
        provider=provider,
        provider_id=provider_id,
        via=via if isinstance(via, str) else _ENGINE_VIA if row.settled_by == "engine" else _PICKED,
        title=picked.title if picked is not None else _kept_title(row) or f"{provider.upper()} {provider_id}",
        poster=picked.poster_url if picked is not None else None,
    )


def _kept_title(row: DecisionRow) -> str | None:
    """The title kept with a decision's choice.

    Args:
        row: The decision.

    Returns:
        It; ``None`` when none was kept.
    """
    title = (row.resolution or {}).get("title")
    return title if isinstance(title, str) and title else None


def _kind(row: DecisionRow) -> Literal["movie", "show"]:
    """A decision's kind in the card's two tokens (K4b-G7).

    Args:
        row: The decision.

    Returns:
        ``movie``, or ``show`` for the engine's ``tvshow``.
    """
    return "movie" if row.media_kind == "movie" else "show"


def _new_tunnel_id() -> TunnelId:
    """A fresh opaque tunnel id.

    Returns:
        A random hex id.
    """
    return TunnelId(uuid.uuid4().hex)


class DecisionService:
    """The decisions' reads and verbs, each authorised by its operation's right."""

    def __init__(
        self,
        *,
        db_path: Path | None,
        store: AppStore,
        tunnels: TunnelService,
        search: BoundSearch,
        staging_root: PurePath,
        bus: EventBus,
        clock: Callable[[], float] = time.time,
        new_id: Callable[[], TunnelId] = _new_tunnel_id,
    ) -> None:
        """Bind the verbs to where they act.

        Args:
            db_path: ``app.db``, the decisions; ``None`` when none is configured (every act refused
                ``library.unavailable``).
            store: The environment's ``app.db`` (the tunnels).
            tunnels: What moves a tunnel.
            search: The provider search, for a reopen's fresh candidates and a search by hand.
            staging_root: The staging: a resolve opens a tunnel only on a folder in it.
            bus: The process's bus, where a decision moved is published, after its write.
            clock: The epoch clock.
            new_id: Names a tunnel the service opens.
        """
        self._db_path = db_path
        self._store = store
        self._tunnels = tunnels
        self._search = search
        self._staging_root = staging_root
        self._bus = bus
        self._clock = clock
        self._new_id = new_id

    @requires("readDecisions")
    def read(self, actor: Actor) -> Decisions:
        """Read the decisions awaiting arbitration and those settled, with who settled each.

        Args:
            actor: Who reads.

        Returns:
            Both lists.

        Raises:
            AppUnavailable: ``library.unavailable``.
            AppForbidden: ``right.missing``.
        """
        pending: list[PendingDecision] = []
        settled: list[SettledDecision] = []
        for row in self._records_read(lambda records: records.listed()):
            candidates = _candidates(row)
            if row.status == "pending":
                pending.append(
                    PendingDecision(
                        id=row.id,
                        folder=row.staging_path,
                        kind=_kind(row),
                        title=row.extracted_title,
                        year=row.extracted_year,
                        reason=row.trigger,
                        at=row.created_at,
                        candidates=candidates,
                        kept=_choice(row, candidates),
                    )
                )
                continue
            settled.append(
                SettledDecision(
                    id=row.id,
                    folder=row.staging_path,
                    kind=_kind(row),
                    title=row.extracted_title,
                    year=row.extracted_year,
                    reason=row.trigger,
                    state=row.status,
                    at=row.resolved_at if row.resolved_at is not None else row.updated_at,
                    candidates=candidates,
                    choice=_choice(row, candidates) if row.status == "resolved" else None,
                    settled_by=_settled_by(row),
                )
            )
        settled.sort(key=lambda decision: decision.at, reverse=True)
        return Decisions(pending=pending, settled=settled)

    @requires("resolveDecision")
    def resolve(
        self,
        actor: Actor,
        decision_id: str,
        provider: str,
        provider_id: int,
        *,
        via: str = "pick",
        title: str | None = None,
        seen: str | None = None,
    ) -> RunAsked | None:
        """Resolve a pending decision with the operator's choice, then send its folder's tunnel on.

        The choice is written first (``settled_by`` ``operator``); the tunnel carrying the folder is then
        resumed from its scrape, which scrapes the folder with that identity — every tunnel on it (the
        episodes of one show share it) — or, the folder staged and carried by no tunnel, one is opened
        on it. No process is spawned.

        A folder left as it is (« Laisser tel quel ») is answered too: it is taken up again
        (:meth:`take_up`), then resolved like any other.

        Args:
            actor: Who resolves.
            decision_id: The decision.
            provider: ``tmdb`` or ``tvdb`` (a film is TMDB's).
            provider_id: The provider's id of the chosen medium.
            via: ``pick`` (a candidate offered) or ``search_override`` (found by hand).
            title: The chosen medium's title, as it was shown: kept with the choice, which it names where no
                candidate does. The scrape reads the id alone.
            seen: For a filed medium, the state of the files the correction moves out of its folder, as they were
                shown (:meth:`former_files`).

        Returns:
            The request the tunnel's run answers; ``None`` when the tunnels carrying the folder need no
            ask (blocked before their scrape, which reads the choice when it comes).

        Raises:
            DecisionNotFound: No such decision.
            DecisionNotPending: It is settled.
            DecisionMediumGone: No tunnel and no staged folder carries the medium: nothing written.
            MediumFiling: A tunnel is filing the medium: the decision still waits.
            AppConflict: ``library.folders_changed`` when a filed medium's folder holds files to move out that were
                not shown so; ``library.folder_unreadable`` when it cannot be read: nothing written.
            AppBadRequest: ``request.invalid``: an unknown provider or route, or a film named by TVDB.
            AppUnavailable: ``library.unavailable``.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        row = self._row(decision_id)
        aside = self._aside(row.staging_path)
        # Left as it is, the folder is answered again while every journey on it is set aside.
        left = row.status == "dismissed" and bool(aside) and not self._on_their_way(row.staging_path)
        # A FILED MEDIUM IS CORRECTED BY THE CHOICE ITSELF: opening « Corriger » wrote nothing.
        corrected = row if not left and row.status in _REOPENABLE and self._filed_only(row) is not None else None
        if row.status != "pending" and not left and corrected is None:
            raise DecisionNotPending(row.id)
        if provider not in _PROVIDERS or via not in ("pick", "search_override"):
            raise AppBadRequest(f"no provider {provider!r} or route {via!r}", code=RefusalCode.REQUEST_INVALID)
        if row.media_kind == "movie" and provider != _MOVIE_PROVIDER:
            raise AppBadRequest("a film is identified by TMDB", code=RefusalCode.REQUEST_INVALID)
        folder = self._library_folder(row)
        former = None if folder is None else self._former(folder, row.media_kind, provider, provider_id, seen)
        if corrected is None:
            return self._settle(actor, row, aside, provider, provider_id, via=via, title=title, former=former)
        self._take_back_to_choose(actor, corrected, _candidates(corrected))
        try:
            return self._settle(
                actor, self._row(decision_id), [], provider, provider_id, via=via, title=title, former=former
            )
        except AppRefusal:
            self._give_back(actor, corrected)
            raise

    def _library_folder(self, row: DecisionRow) -> Path | None:
        """The library folder a decision's choice corrects in place.

        Args:
            row: The decision, waiting or settled.

        Returns:
            It; ``None`` for a medium still staged, or one no journey filed.
        """
        if row.status in _REOPENABLE:
            filed = self._filed_only(row)
        else:
            filed = next((one for one in self._on_their_way(row.staging_path) if one.filed), None)
        return None if filed is None or filed.filed_path is None else Path(filed.filed_path)

    def former_files(self, folder: Path, media_kind: str) -> FormerListing:
        """Read what a correction would move out of a library folder; nothing is written.

        Args:
            folder: The folder.
            media_kind: ``movie`` or ``tvshow``.

        Returns:
            The files, and what a choice is judged against.

        Raises:
            AppConflict: ``library.folder_unreadable``.
        """
        try:
            return read_former(self._where(folder), media_kind, WrittenFiles(self._db_path))
        except OSError as exc:
            log.warning("app.tunnels.decisions.folder_unreadable", folder=str(folder), error=str(exc))
            raise AppConflict(
                "The folder to correct cannot be read whole.", code=RefusalCode.LIBRARY_FOLDER_UNREADABLE
            ) from exc

    def _where(self, folder: Path) -> Path:
        """Where a library folder is: under its new name, when a correction was killed once it had renamed it.

        Args:
            folder: The folder, as its journey records it.

        Returns:
            The folder the disk proves to be it; the one asked when it is there, or when nothing is proved.
        """
        if folder.is_dir():
            return folder
        marks = [one.folder_mark for one in self._store.tunnels.filed_into(str(folder)) if one.folder_mark is not None]
        return find_marked(folder, marks) or folder

    def _former(
        self, folder: Path, media_kind: str, provider: str, provider_id: int, seen: str | None
    ) -> FormerOrder | None:
        """Order what a choice moves out of a library folder, when it is what was shown.

        Args:
            folder: The folder.
            media_kind: ``movie`` or ``tvshow``.
            provider: The provider of the medium chosen.
            provider_id: Its id there.
            seen: The state shown.

        Returns:
            The order; ``None`` when nothing moves: the folder holds no such file, or the medium chosen is the one its
            sheet names already, whose files these are.

        Raises:
            AppConflict: ``library.folders_changed`` or ``library.folder_unreadable``.
        """
        listing = self.former_files(folder, media_kind)
        if not listing.files or f"{media_kind}:{provider}:{provider_id}" in listing.named:
            return None
        if listing.state != seen:
            raise AppConflict("The files changed since they were shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)
        return FormerOrder.of(listing)

    def _settle(
        self,
        actor: Actor,
        row: DecisionRow,
        aside: list[Tunnel],
        provider: str,
        provider_id: int,
        *,
        via: str,
        title: str | None,
        former: FormerOrder | None = None,
    ) -> RunAsked | None:
        """Settle a waiting decision with a choice, and send its journeys on (:meth:`resolve`).

        Args:
            actor: Who resolves.
            row: The decision, pending or left as it is.
            aside: The journeys set aside on its folder.
            provider: The provider of the medium chosen.
            provider_id: Its id there.
            via: How it was reached.
            title: Its title, as it was shown.
            former: What moves out of the filed medium's folder.

        Returns:
            The request the tunnel's run answers, if one is asked.

        Raises:
            DecisionNotPending: It was settled since.
            DecisionMediumGone: No tunnel and no staged folder carries the medium: nothing written.
            MediumFiling: A tunnel is filing the medium: the decision still waits.
        """
        self._take_up_each(row, aside)
        # The tunnels the choice reaches: every one on its way with the folder, its scrape still ahead
        # (a filed medium past its scrape is corrected by a tunnel of its own, O-11 A).
        carriers = [
            tunnel
            for tunnel in self._on_their_way(row.staging_path)
            if not (tunnel.filed and tunnel.rung is not Rung.SCRAPE)
        ]
        if not carriers and not self._staged(row):
            raise DecisionMediumGone(row.id)
        filing = next((tunnel for tunnel in carriers if is_filing(tunnel)), None)
        if filing is not None:
            raise MediumFiling(filing.id)
        named = (title or "").strip()[:_TITLE_CHARS] or None
        told = None if former is None else former.told()
        if not self._write(
            lambda writer: writer.resolve(row.id, provider, provider_id, via=via, title=named, former=told)
        ):
            raise DecisionNotPending(row.id)
        log.info("app.tunnels.decisions.resolved", decision_id=row.id, provider=provider, account_id=actor.account_id)
        if carriers:
            self._announce(row.id)
            try:
                answers = [self._send_on(actor, tunnel) for tunnel in carriers]
            except MediumFiling:  # it began since: the choice may reach nothing, undone
                self._write(lambda writer: writer.unresolve(row.id))
                self._announce(row.id)
                raise
            return next((answer for answer in answers if answer is not None), None)
        opened = self._open_on(actor, row)
        if opened is None:  # the folder left the staging since: the choice reaches nothing, undone
            self._write(lambda writer: writer.unresolve(row.id))
            raise DecisionMediumGone(row.id)
        self._announce(row.id)
        return opened

    def _send_on(self, actor: Actor, tunnel: Tunnel) -> RunAsked | None:
        """Send on a tunnel the choice just written must reach.

        Args:
            actor: Who chose.
            tunnel: The tunnel, as it was before the choice was written.

        Returns:
            The request answering the ask; ``None`` when it is not moved.

        Raises:
            MediumFiling: It is filing the medium, or filed it since: the choice does not reach it.
        """
        answer = self._tunnels.settle_identity(actor, tunnel.id)
        if answer is None and not tunnel.filed:
            now = self._store.tunnels.get(tunnel.id)
            if now is not None and now.filed:
                raise MediumFiling(tunnel.id)
        return answer

    @requires("unresolveDecision")
    def unresolve(self, actor: Actor, decision_id: str) -> None:
        """Undo the operator's resolve (O-14 A): the decision pending, its tunnel back to ``identity_pending``.

        Possible until the resumed tunnel begins its scrape; after, refused ``decision.started``: the
        decision is corrected by :meth:`reopen`.

        Args:
            actor: Who undoes it.
            decision_id: The decision.

        Raises:
            DecisionNotFound: No such decision.
            DecisionNotSettled: No operator resolved it (pending, dismissed, superseded or the engine's).
            DecisionStarted: The resumed tunnel began its scrape: nothing moved.
            AppUnavailable: ``library.unavailable``.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        row = self._row(decision_id)
        if not row.operator_resolved:
            raise DecisionNotSettled(row.id)
        on_their_way = self._on_their_way(row.staging_path)
        if any(scrape_begun(tunnel, self._store.runs.open_for_tunnel(tunnel.id)) for tunnel in on_their_way):
            raise DecisionStarted(row.id)
        # The decision first: it is the write that can refuse, and then nothing has moved.
        if not self._write(lambda writer: writer.unresolve(row.id)):
            raise DecisionNotSettled(row.id)
        withheld: list[TunnelId] = []
        for tunnel in on_their_way:
            if not self._tunnels.withhold_identity(actor, tunnel.id):
                # Its scrape began between the check and the move: the resolve is given back whole.
                self._restore_resolve(actor, row, withheld)
                raise DecisionStarted(row.id)
            withheld.append(tunnel.id)
        self._announce(row.id)
        log.info("app.tunnels.decisions.unresolved", decision_id=row.id, account_id=actor.account_id)

    @requires("reopenDecision")
    def reopen(self, actor: Actor, decision_id: str) -> Reopened:
        """« Corriger » (O-11 A): a settled decision pending again, with fresh candidates, its choice kept.

        The candidates are searched afresh under the folder's title and year; a search that fails keeps
        the ones the decision offered. A medium its tunnel has filed is corrected on its library folder:
        the decision moves there and a new tunnel waits on it for the operator's choice, whose resolve
        scrapes the folder in place, then refreshes and checks Plex again; every tunnel that filed into
        that folder and is still on its rungs ends. A medium still staged keeps its tunnels from filing
        the identity corrected: one past its scrape waits on it again (``identity_pending``). A medium
        is staged while a tunnel still carries its folder, even when an older one filed from that path.

        The decision is written first; a tunnel that began to run between the checks and the moves
        gives the decision back as it stood.

        Args:
            actor: Who corrects.
            decision_id: The decision.

        Returns:
            The decision pending again, the folder it settles now and how many candidates it offers.

        Raises:
            DecisionNotFound: No such decision.
            DecisionNotSettled: It is not resolved nor dismissed.
            MediumFiling: A tunnel is filing the medium: nothing moved.
            DecisionStarted: A tunnel carrying or filing the medium runs: nothing moved.
            DecisionFolderTaken: Another decision holds the medium's library folder: nothing moved.
            DecisionMediumGone: No tunnel and no staged folder carries the medium: nothing moved.
            AppUnavailable: ``library.unavailable``.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        row = self._row(decision_id)
        if row.status not in _REOPENABLE:
            raise DecisionNotSettled(row.id)
        return self._take_back_to_choose(actor, row, None)

    def _filed_only(self, row: DecisionRow) -> Tunnel | None:
        """The tunnel that filed a decision's medium, when nothing of it is staged any more.

        Args:
            row: The decision.

        Returns:
            The newest one; ``None`` for a medium still staged, or never filed.
        """
        tunnels = self._tunnels_of(row.staging_path)
        if any(tunnel.carries_staged_folder for tunnel in tunnels) or self._aside(row.staging_path):
            return None
        return next((tunnel for tunnel in tunnels if tunnel.filed_path is not None), None)

    def _give_back(self, actor: Actor, row: DecisionRow) -> None:
        """Give a filed medium's decision and journey back: its correction was refused after it was re-opened.

        Args:
            actor: Who corrected.
            row: The decision, as it stood settled.
        """
        folder = self._row(str(row.id)).staging_path
        self._undo_reopen(row)
        for tunnel in self._on_their_way(folder):
            self._tunnels.keep_identity(actor, tunnel.id)
        self._announce(row.id)

    def _take_back_to_choose(
        self, actor: Actor, row: DecisionRow, candidates: list[DecisionCandidate] | None
    ) -> Reopened:
        """Put a settled decision back to a choice, and its journeys with it (:meth:`reopen`).

        Args:
            actor: Who corrects.
            row: The decision, settled.
            candidates: What it offers; ``None`` searches the providers afresh.

        Returns:
            The decision pending again, the folder it settles now and how many candidates it offers.

        Raises:
            DecisionNotSettled: It was not settled any more.
            MediumFiling: A tunnel is filing the medium: nothing moved.
            DecisionStarted: A tunnel carrying or filing the medium runs: nothing moved.
            DecisionFolderTaken: Another decision holds the medium's library folder: nothing moved.
            DecisionMediumGone: No tunnel and no staged folder carries the medium: nothing moved.
        """
        tunnels = self._tunnels_of(row.staging_path)
        # A tunnel still carrying the staged folder makes the medium a staged one, whatever older tunnel
        # filed from that path before (a show's earlier episode, a film's previous release): the O-11 A
        # branch is taken only once no tunnel carries the folder.
        carriers = [tunnel for tunnel in tunnels if tunnel.carries_staged_folder]
        # A folder left as it is is staged too: its journeys wait on the decision again, where they stand.
        aside = self._aside(row.staging_path)
        staged_here = bool(carriers or aside)
        filed = None if staged_here else next((tunnel for tunnel in tunnels if tunnel.filed_path is not None), None)
        if staged_here:
            held = carriers
        else:
            held = [tunnel for tunnel in tunnels if tunnel.state not in _ENDED] if filed is None else []
        filing = [] if filed is None else self._filing_into(filed)
        self._refuse_running(row, held, filing)
        if filed is None and not held and not self._staged(row):
            raise DecisionMediumGone(row.id)
        folder = row.staging_path if filed is None or filed.filed_path is None else filed.filed_path
        if candidates is None:
            candidates = self._fresh_candidates(row)
        candidates_json = json.dumps([candidate.model_dump() for candidate in candidates])
        # The decision first: it is the write that can refuse (another decision holds the library
        # folder), and then nothing has moved. A tunnel move refused after it gives the row back.
        try:
            reopened = self._write(
                lambda writer: writer.reopen(row.id, candidates_json, folder if filed is not None else None)
            )
        except AppUnavailable as exc:
            if isinstance(exc.__cause__, FolderTakenWrite):
                raise DecisionFolderTaken(row.id) from exc
            raise
        if not reopened:
            raise DecisionNotSettled(row.id)
        if not self._move_for_reopen(actor, filed, filing, held):
            self._undo_reopen(row)
            raise DecisionStarted(row.id)
        for tunnel in aside:  # left as it is until now: its own journeys wait on the decision again
            self._tunnels.take_up(tunnel.id)
        self._announce(row.id)
        log.info(
            "app.tunnels.decisions.reopened",
            decision_id=row.id,
            in_place=folder != row.staging_path,
            candidates_count=len(candidates),
            account_id=actor.account_id,
        )
        return Reopened(decision_id=row.id, folder=_nfc(folder), candidates_count=len(candidates))

    def _refuse_running(self, row: DecisionRow, held: list[Tunnel], filing: list[Tunnel]) -> None:
        """Refuse a reopen while a worker is on a tunnel it would move; one the pause stopped is moved.

        Args:
            row: The decision.
            held: The tunnels on the staged folder.
            filing: The tunnels that filed into the library folder.

        Raises:
            MediumFiling: One is filing the medium.
            DecisionStarted: One climbs otherwise.
        """
        for tunnel in held:
            if is_filing(tunnel):
                raise MediumFiling(tunnel.id)
        if any(climbs(tunnel, self._store.runs.open_for_tunnel(tunnel.id)) for tunnel in [*held, *filing]):
            raise DecisionStarted(row.id)

    @requires("dismissDecision")
    def dismiss(self, actor: Actor, decision_id: str) -> Literal["resolved", "dismissed"]:
        """Leave the folder as it is: the pending decision dismissed, the automatic result kept, nothing re-scraped.

        A staged tunnel waiting on the decision passes its scrape and goes on with that result when the
        engine identified its medium before; one the engine never identified ends, its folder left in
        the staging. A correction's tunnel (a filed medium's) ends, and the tunnel that filed the medium
        is given its Plex check back: its decision keeps the choice it was filed under, resolved again.

        Args:
            actor: Who dismisses.
            decision_id: The decision.

        Returns:
            The decision's state: ``resolved`` for a filed medium that kept its choice, else ``dismissed``.

        Raises:
            DecisionNotFound: No such decision.
            DecisionNotPending: It is settled.
            DecisionStarted: A tunnel carrying the folder runs: nothing moved.
            AppUnavailable: ``library.unavailable``.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        row = self._row(decision_id)
        if row.status != "pending":
            raise DecisionNotPending(row.id)
        on_their_way = self._on_their_way(row.staging_path)
        if any(runs(tunnel, self._store.runs.open_for_tunnel(tunnel.id)) for tunnel in on_their_way):
            raise DecisionStarted(row.id)
        kept = row.resolution is not None and any(tunnel.filed for tunnel in on_their_way)
        if not self._write(lambda writer: writer.take_back(row.id) if kept else writer.dismiss(row.id)):
            raise DecisionNotPending(row.id)
        self._announce(row.id)
        for tunnel in on_their_way:
            self._tunnels.keep_identity(actor, tunnel.id)
        log.info("app.tunnels.decisions.dismissed", decision_id=row.id, kept=kept, account_id=actor.account_id)
        return "resolved" if kept else "dismissed"

    @requires("dismissDecision")
    def end_left_corrections(self, actor: Actor) -> int:
        """Give their verdict back to the filed media whose decision was re-opened and never answered.

        « Corriger » wrote its re-opening when the page opened: a page left without a choice kept the medium in
        « À traiter », and one left « tel quel » could be corrected no more. The supervisor looks at each watch
        cycle; a decision re-opened less than :data:`LEFT_CORRECTION_S` ago may still be answered.

        A look that fails is logged: the next cycle looks again.

        Args:
            actor: The system.

        Returns:
            How many decisions were given back.

        Raises:
            AppForbidden: ``instance.forbidden_write`` or ``instance.read_only``.
        """
        given = 0
        try:
            for row in self._records_read(lambda records: records.listed()):
                # A re-opened filed medium's decision is on its library folder, its choice kept.
                if row.resolution is None or Path(row.staging_path).is_relative_to(self._staging_root):
                    continue
                if ReleasedFolder.read(row.staging_path) is not None:  # its medium was deleted: nothing to give back
                    continue
                if row.status == "dismissed":
                    given += self._write(partial(DecisionWriter.take_back, decision_id=row.id))
                    self._announce(row.id)
                elif row.status == "pending" and self._clock() - row.created_at >= LEFT_CORRECTION_S:
                    with suppress(DecisionStarted, DecisionNotPending):
                        self.dismiss(actor, str(row.id))
                        given += 1
        except Exception:  # a housekeeping look never stops the supervisor's loop
            log.exception("app.tunnels.decisions.left_corrections_failed")
        if given:
            log.info("app.tunnels.decisions.left_corrections_ended", decisions=given)
        return given

    @requires("dismissDecision")
    def dismiss_waiting_on(self, actor: Actor, folder: Path) -> bool:
        """Dismiss the decision waiting on a folder, if one waits (« Laisser tel quel », :meth:`dismiss`).

        Args:
            actor: Who dismisses.
            folder: The folder.

        Returns:
            Whether one waited.

        Raises:
            DecisionStarted: A tunnel carrying the folder runs: nothing moved.
            AppUnavailable: ``library.unavailable``.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        row = self._records_read(lambda records: records.of_folder(folder))
        if row is None or row.status != "pending":
            return False
        self.dismiss(actor, str(row.id))
        return True

    def ask_again(self, folder: Path) -> None:
        """Ask again what a folder put back is, the answer that sent it away undone and no journey holding it.

        A scrape never asks again a question a person dismissed: the journey the folder is given would stop on it.

        Args:
            folder: The folder, back in the staging.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        row = self._records_read(lambda records: records.of_folder(folder))
        if row is None or row.status != "dismissed" or self._aside(_nfc(folder)):
            return
        self._write(lambda writer: writer.reopen(row.id, row.candidates_json))
        self._announce(row.id)

    def _aside(self, folder: str) -> list[Tunnel]:
        """The tunnels holding a staged folder a person left as it is (« Laisser tel quel »).

        The episodes of one show share its folder: the leave sets every tunnel waiting there aside, and
        each brought its own release. One that ended on an EARLIER folder of that name is none of them: a
        filing, a departure or a reclassification since took that folder away, and is on a newer tunnel.

        Args:
            folder: The folder (NFC).

        Returns:
            Them, newest first; none once the folder is gone.
        """
        aside: list[Tunnel] = []
        for tunnel in self._tunnels_of(folder):
            if tunnel.filed or tunnel.folder_left_at is not None or tunnel.folder_taken_by is not None:
                break
            if tunnel.holds_set_aside:
                aside.append(tunnel)
        return [tunnel for tunnel in aside if tunnel.staging_path is not None and Path(tunnel.staging_path).is_dir()]

    def take_up(self, tunnel: Tunnel) -> bool:
        """Take up again a folder left as it is: its decision waits again, and so does every tunnel on it.

        « Laisser tel quel » dismissed the decision, which the scrape never re-asks on its own: left
        dismissed, a tunnel sent on would stop on an identity nobody is asked for. It waits again with the
        candidates it offered; the scrape that follows, if one does, refreshes them.

        Args:
            tunnel: A tunnel holding the folder set aside.

        Returns:
            Whether it was taken up; ``False`` when it holds no such folder any more, or another tunnel is
            on its way with it (nothing moved).

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        if tunnel.staging_path is None:
            return False
        folder = _nfc(tunnel.staging_path)
        aside = self._aside(folder)
        if all(one.id != tunnel.id for one in aside) or self._on_their_way(folder):
            return False
        row = self._records_read(lambda records: records.of_folder(folder))
        taken = self._take_up_each(row, aside)
        if row is not None:
            self._announce(row.id)
        return tunnel.id in taken

    def _take_up_each(self, row: DecisionRow | None, aside: Sequence[Tunnel]) -> list[TunnelId]:
        """Put every tunnel set aside on a folder back under its decision.

        Each of them: one left ended would never file the episode it brought, and the tunnel that files
        the folder would record it under its own release.

        Args:
            row: The folder's decision, if one is recorded.
            aside: The tunnels set aside on it (:meth:`_aside`).

        Returns:
            Those that wait again.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        # The decision first: it is the write that can refuse, and then the folder is still set aside.
        if aside and row is not None and row.status == "dismissed":
            self._write(lambda writer: writer.reopen(row.id, row.candidates_json))
        return [tunnel.id for tunnel in aside if self._tunnels.take_up(tunnel.id)]

    def take_up_folder(self, folder: Path) -> bool:
        """Take up again a staged folder left as it is, if it is one (:meth:`take_up`).

        Args:
            folder: The folder.

        Returns:
            Whether it was.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        aside = self._aside(_nfc(folder))
        return bool(aside) and self.take_up(aside[0])

    @requires("reidentifyLibraryFolder")
    def identify_anew(
        self, actor: Actor, folder: Path, kind: str, title: str, year: int | None, but: tuple[str, str]
    ) -> Reopened:
        """Ask what a library folder is, the identity it holds now ruled out by the operator.

        The decision waits on the folder with fresh candidates, that identity left out, and a tunnel waits on the
        decision (:meth:`TunnelService.correct_library_folder`): its resolve scrapes the folder in place, dismissing
        it leaves the folder as it was. A provider search that fails offers no candidate: the operator searches by
        hand. A folder that already waits keeps its decision, searched afresh.

        Args:
            actor: Who says it is another medium.
            folder: The library folder, as the index spells it.
            kind: ``"movie"`` or ``"show"``.
            title: The title to search.
            year: Its year, if known.
            but: The provider and the id the folder does not have.

        Returns:
            The decision, its folder and how many candidates it offers.

        Raises:
            DecisionStarted: A tunnel of the folder runs: the decision does not wait.
            AppUnavailable: ``library.unavailable``.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        media_kind = "tvshow" if kind == "show" else "movie"
        try:
            found = list(self._search(media_kind, title, year))
        except ProviderSearchError as exc:
            log.warning("app.tunnels.decisions.identify_search_failed", folder=str(folder), error=str(exc))
            found = []
        candidates = [one for one in found if (one.provider, str(one.provider_id)) != but]
        decision_id = self._wait_on(actor, folder, media_kind, title, year, candidates)
        log.info(
            "app.tunnels.decisions.identify_anew",
            decision_id=decision_id,
            candidates=len(candidates),
            account_id=actor.account_id,
        )
        return Reopened(decision_id=decision_id, folder=_nfc(folder), candidates_count=len(candidates))

    def _wait_on(
        self,
        actor: Actor,
        folder: Path,
        media_kind: str,
        title: str,
        year: int | None,
        candidates: Sequence[DecisionCandidate],
    ) -> int:
        """Open a decision on a library folder, and the tunnel that waits on it.

        Args:
            actor: Who asks.
            folder: The folder, as the index spells it.
            media_kind: ``movie`` or ``tvshow``.
            title: Its title.
            year: Its year, if known.
            candidates: What the decision offers.

        Returns:
            The decision.

        Raises:
            DecisionStarted: A tunnel of the folder runs: the decision does not wait.
            AppUnavailable: ``library.unavailable``.
        """
        # THE TUNNEL FIRST: it is the move that can refuse, and a tunnel waiting on a decision not yet written
        # reads as waiting; a decision with no tunnel would resolve into nothing.
        tunnel = self._tunnels.correct_library_folder(actor, str(folder), self._new_id())
        if tunnel is None:
            raise DecisionStarted(0)
        if self._db_path is None:
            raise AppUnavailable("no app database is configured", code=RefusalCode.LIBRARY_UNAVAILABLE)
        decision_id = DecisionWriter(self._db_path).upsert(
            staging_path=folder,
            media_kind=media_kind,
            extracted_title=title,
            extracted_year=year,
            trigger="manual",
            candidates_json=json.dumps([one.model_dump() for one in candidates]),
            run_uid=None,
            reopen=True,
        )
        if decision_id is None:
            raise AppUnavailable("the decision could not be written", code=RefusalCode.LIBRARY_UNAVAILABLE)
        self._announce(decision_id)
        return decision_id

    def candidates_for(self, media_kind: str, title: str, year: int | None) -> list[DecisionCandidate]:
        """Search what a library folder may be, for a correction not yet asked; nothing is written.

        Args:
            media_kind: ``movie`` or ``tvshow``.
            title: The title to search.
            year: Its year, if known.

        Returns:
            The candidates; none when no provider answers, and the person searches by hand.
        """
        try:
            return list(self._search(media_kind, title, year))
        except ProviderSearchError as exc:
            log.warning("app.tunnels.decisions.correction_search_failed", error=str(exc))
            return []

    def filed_place(self, decision_id: str) -> tuple[Path, str]:
        """The library folder a decision's choice corrects in place, with its kind.

        Args:
            decision_id: The decision.

        Returns:
            The folder and ``movie`` or ``tvshow``.

        Raises:
            DecisionNotFound: No such decision.
            DecisionMediumGone: Its medium is not in the library.
            AppUnavailable: ``library.unavailable``.
        """
        row = self._row(decision_id)
        folder = self._library_folder(row)
        if folder is None:
            raise DecisionMediumGone(row.id)
        return folder, row.media_kind

    def folder_now(self, decision_id: int) -> tuple[Path, str] | None:
        """The folder a decision is on now, which it follows through every rename.

        Args:
            decision_id: The decision.

        Returns:
            The folder and ``movie`` or ``tvshow``; ``None`` when no decision has the id, or its medium was deleted.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        row = self._records_read(partial(DecisionRecords.get, decision_id=decision_id))
        if row is None or ReleasedFolder.read(row.staging_path) is not None:
            return None
        return Path(row.staging_path), row.media_kind

    def runs_on(self, folder: Path) -> bool:
        """Whether a journey works on a library folder now.

        Args:
            folder: The folder.

        Returns:
            Whether one does.
        """
        found = [*self._store.tunnels.filed_into(str(folder)), *self._tunnels_of(_nfc(folder))]
        return any(
            runs(tunnel, self._store.runs.open_for_tunnel(tunnel.id)) for tunnel in found if tunnel.state not in _ENDED
        )

    @requires("correctFolderIdentity")
    def identify(
        self,
        actor: Actor,
        folder: Path,
        media_kind: str,
        provider: str,
        provider_id: int,
        *,
        via: str,
        title: str | None,
        seen: str,
    ) -> RunAsked | None:
        """Say what a library folder is, whether a decision was ever recorded for it or not: opened and settled at once.

        NOTHING WAITS BETWEEN THE TWO: a correction left half-way would keep a medium that has nothing in « À traiter ».
        The folder's own decision is settled again where it has one; else one is opened with its tunnel, and given back
        when the choice is refused.

        Args:
            actor: Who says it.
            folder: The library folder, as the index spells it.
            media_kind: ``movie`` or ``tvshow``.
            provider: The provider of the medium chosen.
            provider_id: Its id there.
            via: How it was reached (:meth:`resolve`).
            title: Its title, as it was shown.
            seen: The state of the files shown (:meth:`former_files`).

        Returns:
            What answers the ask, as :meth:`resolve` does.

        Raises:
            AppConflict: ``library.folders_changed`` or ``library.folder_unreadable``.
            DecisionStarted: A tunnel of the folder runs.
            AppBadRequest: ``request.invalid``.
            AppUnavailable: ``library.unavailable``.
        """
        self._former(folder, media_kind, provider, provider_id, seen)  # judged before anything is opened
        row = self._decision_of(folder)
        opened = row is None
        if row is None:
            named, year = parse_title_year(folder.name)
            row = self._row(str(self._wait_on(actor, folder, media_kind, named, year, [])))
        try:
            return self.resolve(actor, str(row.id), provider, provider_id, via=via, title=title, seen=seen)
        except AppRefusal:
            if opened:
                with suppress(DecisionStarted, DecisionNotPending):
                    self.dismiss(actor, str(row.id))
            raise

    def _decision_of(self, folder: Path) -> DecisionRow | None:
        """The decision a library folder's identity is settled by again.

        Args:
            folder: The folder.

        Returns:
            Its own, or that of the journey that filed it; ``None`` where none can be settled again.
        """
        filed = sorted(self._store.tunnels.filed_into(str(folder)), key=lambda one: one.created_at, reverse=True)
        places = dict.fromkeys([str(folder), *(one.staging_path for one in filed if one.staging_path is not None)])
        for place in places:
            row = self._records_read(partial(DecisionRecords.of_folder, folder=place))
            if row is None:
                continue
            held = self._library_folder(row)
            if held is not None and _nfc(held) == _nfc(folder):
                return row
        return None

    def release_deleted_folders(self) -> None:
        """Take off the settled decisions the library folders of media deleted since, however they were deleted.

        A failure is logged by the writer and leaves the caller whole.
        """
        if self._db_path is None:
            return
        for decision_id in DecisionWriter(self._db_path).release_deleted_folders():
            self._announce(decision_id)

    def library_folders_deleted(self, folders: Sequence[str]) -> None:
        """Close what waits for the operator's word on library folders he just deleted: nothing is left to identify.

        Called by the library's deletion, whatever the screen it came from. A failure is logged and never undoes the
        deletion's answer: the lift watch closes the same tunnels and supersedes the same decisions on its next cycle.

        Args:
            folders: The folders deleted, as the index spells them.
        """
        left = [folder for folder in folders if seen_gone(Path(folder))]
        gone = {unicodedata.normalize("NFC", folder) for folder in left}
        if not gone:
            return
        try:
            waiting = [row for row in self._records_read(lambda records: records.listed()) if row.status == "pending"]
            for folder in left:
                self._tunnels.library_folder_deleted(folder)
            settled = [row.id for row in waiting if unicodedata.normalize("NFC", row.staging_path) in gone]
            if settled and self._db_path is not None:
                DecisionWriter(self._db_path).mark_superseded_orphans()
            self.release_deleted_folders()
        except Exception:  # the folders are gone and answered for; the watch closes what this left
            log.warning("app.tunnels.decisions.deleted_folders_not_followed", exc_info=True)
            return
        for decision_id in settled:
            log.info("app.tunnels.decisions.folder_deleted", decision_id=decision_id)
            self._announce(decision_id)

    def _announce(self, decision_id: int) -> None:
        """Publish that a committed act moved a decision.

        Args:
            decision_id: The decision.
        """
        self._bus.emit(DecisionsChanged(decision_id=str(decision_id)))

    @requires("searchForDecision")
    def search(self, actor: Actor, decision_id: str, query: str) -> list[DecisionCandidate]:
        """Search the providers by hand for one decision.

        Args:
            actor: Who searches.
            decision_id: The decision.
            query: The title searched.

        Returns:
            The candidates found, scored.

        Raises:
            DecisionNotFound: No such decision.
            AppUnavailable: ``provider.unavailable`` (no provider answered) or ``library.unavailable``.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        row = self._row(decision_id)
        try:
            return list(self._search(row.media_kind, query, None))
        except ProviderSearchError as exc:
            raise AppUnavailable("no provider answered the search", code=RefusalCode.PROVIDER_UNAVAILABLE) from exc

    def _fresh_candidates(self, row: DecisionRow) -> list[DecisionCandidate]:
        """Search a decision's candidates afresh, keeping the ones it offered when no provider answers.

        Args:
            row: The decision.

        Returns:
            The candidates.
        """
        try:
            return list(self._search(row.media_kind, row.extracted_title, row.extracted_year))
        except ProviderSearchError:
            log.warning("app.tunnels.decisions.reopen_search_failed", decision_id=row.id)
            return _candidates(row)

    def _open_on(self, actor: Actor, row: DecisionRow) -> RunAsked | None:
        """Open a tunnel on a resolved decision's staged folder that no tunnel carries.

        Args:
            actor: Who resolved.
            row: The decision.

        Returns:
            The request answering the new tunnel's start; ``None`` when the folder is gone or out of
            the staging (nothing opened).
        """
        folder = Path(row.staging_path)
        if not folder.is_dir() or not folder.is_relative_to(self._staging_root):
            log.info("app.tunnels.decisions.no_tunnel_to_open", decision_id=row.id)
            return None
        now = int(self._clock())
        tunnel = Tunnel(
            id=self._new_id(),
            created_at=now,
            updated_at=now,
            release_name=folder.name,
            staging_path=row.staging_path,
        )
        return self._tunnels.start(actor, tunnel)

    def _tunnels_of(self, folder: str) -> list[Tunnel]:
        """Every tunnel opened on a decision's folder, in either Unicode form of its path, newest first.

        Args:
            folder: The decision's folder (NFC).

        Returns:
            The tunnels.
        """
        found: dict[TunnelId, Tunnel] = {}
        for form in dict.fromkeys((folder, unicodedata.normalize("NFD", folder))):
            for tunnel in self._store.tunnels.on_staging_path(form):
                found.setdefault(tunnel.id, tunnel)
        return sorted(found.values(), key=lambda tunnel: tunnel.created_at, reverse=True)

    def _on_their_way(self, folder: str) -> list[Tunnel]:
        """The tunnels on a decision's folder that have not ended.

        Args:
            folder: The decision's folder (NFC).

        Returns:
            The tunnels, newest first.
        """
        return [tunnel for tunnel in self._tunnels_of(folder) if tunnel.state not in _ENDED]

    def _filing_into(self, filed: Tunnel) -> list[Tunnel]:
        """The tunnels on their way that filed into the library folder *filed* filed into, *filed* first.

        Args:
            filed: The tunnel whose filed medium is corrected.

        Returns:
            *filed* and the others still on their rungs.
        """
        assert filed.filed_path is not None  # a tunnel that filed
        others = [
            tunnel
            for tunnel in self._store.tunnels.filed_into(filed.filed_path)
            if tunnel.id != filed.id and tunnel.state not in _ENDED
        ]
        return [filed, *others]

    def _staged(self, row: DecisionRow) -> bool:
        """Whether a decision's folder is a folder of the staging, which a tunnel can be opened on.

        Args:
            row: The decision.

        Returns:
            Whether it is.
        """
        folder = Path(row.staging_path)
        return folder.is_dir() and folder.is_relative_to(self._staging_root)

    def _restore_resolve(self, actor: Actor, row: DecisionRow, withheld: list[TunnelId]) -> None:
        """Give an unresolve's decision and tunnels back as they stood: a tunnel's scrape began meanwhile.

        Args:
            actor: Who undid the resolve.
            row: The decision, as it stood resolved.
            withheld: The tunnels already put back under ``identity_pending``, sent on again.
        """
        resolution = row.resolution or {}
        provider, provider_id = resolution.get("provider"), resolution.get("provider_id")
        via = resolution.get("via")
        if isinstance(provider, str) and isinstance(provider_id, int):
            self._write(
                lambda writer: writer.resolve(
                    row.id,
                    provider,
                    provider_id,
                    via=via if isinstance(via, str) else "pick",
                    title=_kept_title(row),
                    former=former if isinstance(former := resolution.get("former"), dict) else None,
                )
            )
        for tunnel_id in withheld:
            self._tunnels.settle_identity(actor, tunnel_id)
        log.warning("app.tunnels.decisions.unresolve_given_back", decision_id=row.id, withheld=len(withheld))

    def _move_for_reopen(self, actor: Actor, filed: Tunnel | None, filing: list[Tunnel], held: list[Tunnel]) -> bool:
        """Move the tunnels a reopen moves, once its decision is written.

        A filed medium: its correction's tunnel opened, the tunnels that filed into its folder ended.
        A staged one: each tunnel on its folder held from filing the identity corrected. A tunnel that
        began to run meanwhile refuses: the ones held before it are sent on again with the decision's
        old choice, which the caller gives back.

        Args:
            actor: Who corrects.
            filed: The tunnel that filed the medium, if it was filed.
            filing: The tunnels on their way that filed into its folder.
            held: The tunnels on the staged folder, when it was not filed.

        Returns:
            Whether every move was made; ``False`` when one was refused.
        """
        if filed is not None:
            others = tuple(tunnel.id for tunnel in filing if tunnel.id != filed.id)
            return self._tunnels.correct_in_place(actor, filed.id, self._new_id(), also_ending=others) is not None
        moved: list[TunnelId] = []
        for tunnel in held:
            if not self._tunnels.hold_for_correction(actor, tunnel.id):
                for tunnel_id in moved:
                    self._tunnels.settle_identity(actor, tunnel_id)
                return False
            moved.append(tunnel.id)
        return True

    def _undo_reopen(self, row: DecisionRow) -> None:
        """Give a reopened decision back as it stood: a tunnel began to run between the checks and the moves.

        Args:
            row: The decision, as it stood settled.
        """
        settled = SettledRow(
            status=row.status,
            staging_path=row.staging_path,
            candidates_json=row.candidates_json,
            created_at=row.created_at,
            resolved_at=row.resolved_at,
            settled_by=row.settled_by,
            resolution_json=row.resolution_json,
        )
        self._write(lambda writer: writer.undo_reopen(row.id, settled))
        log.warning("app.tunnels.decisions.reopen_given_back", decision_id=row.id)

    def _row(self, decision_id: str) -> DecisionRow:
        """Read a decision that must exist.

        Args:
            decision_id: Its key, as the wire names it.

        Returns:
            The row.

        Raises:
            DecisionNotFound: No such decision (or an id that names none).
            AppUnavailable: ``library.unavailable``.
        """
        try:
            key = int(decision_id)
        except ValueError:
            raise DecisionNotFound(decision_id) from None
        row = self._records_read(lambda records: records.get(key))
        if row is None:
            raise DecisionNotFound(decision_id)
        return row

    def _records_read[T](self, read: Callable[[DecisionRecords], T]) -> T:
        """Run one read of the decisions.

        Args:
            read: The read.

        Returns:
            What it returns.

        Raises:
            AppUnavailable: ``library.unavailable``: none configured, or it cannot be read.
        """
        if self._db_path is None:
            raise AppUnavailable("no library database is configured", code=RefusalCode.LIBRARY_UNAVAILABLE)
        try:
            return read(DecisionRecords(self._db_path))
        except sqlite3.Error as exc:
            raise AppUnavailable("the library database does not answer", code=RefusalCode.LIBRARY_UNAVAILABLE) from exc

    def _write(self, act: Callable[[DecisionWriter], bool]) -> bool:
        """Run one operator's act on the decisions, through the scraper's writer.

        Args:
            act: The act.

        Returns:
            Whether it applied.

        Raises:
            AppUnavailable: ``library.unavailable``: none configured, or the write failed.
        """
        if self._db_path is None:
            raise AppUnavailable("no library database is configured", code=RefusalCode.LIBRARY_UNAVAILABLE)
        try:
            return act(DecisionWriter(self._db_path))
        except DecisionWriteError as exc:
            raise AppUnavailable("the decision could not be written", code=RefusalCode.LIBRARY_UNAVAILABLE) from exc


def _settled_by(row: DecisionRow) -> Literal["operator", "engine"]:
    """Who settled a decision: its own record, else the operator's verdict, or the engine's sweep.

    A row written before ``settled_by`` existed was resolved or dismissed by the operator, or
    superseded by the engine's sweep of the folders gone.

    Args:
        row: The decision, settled.

    Returns:
        ``operator`` or ``engine``.
    """
    if row.settled_by == "engine" or (row.settled_by is None and row.status == "superseded"):
        return "engine"
    return "operator"
