"""What runs around an acquisition pass, for the commands and for the supervisor's worker.

A ``search`` closes what the library already owns before it queries a tracker; a ``grab`` reconciles the
open rows against the torrent client and switches the dead-stalled grabs. The ``grab`` and ``search``
commands run these on their direct path; the worker runs the same ones around a queued pass
(:func:`personalscraper.app.supervisor.worker.open_engine`). They log under the command's own logger
(``cli.grab``, ``cli.search``), whoever calls them.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from rich.console import Console

from personalscraper.api.torrent._base import lookup_scoped, whole_hashes
from personalscraper.core.ownership import OWNERSHIP_UNKNOWN
from personalscraper.i18n import t
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.acquire._reswitch import KeptBecause, ReplacedDownload, SwitchedDownload, WithheldBecause
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.acquire.reconcile import ReconcileSummary, VanishedReleases
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.api_config import ClientScope
    from personalscraper.core.event_bus import EventBus

grab_log = get_logger("cli.grab")
search_log = get_logger("cli.search")

#: The destruction journal's actor for the files a reswitch deletes.
_RESWITCH_ACTOR = "reswitch"
_RESWITCH_DETAIL = "Stalled grab switched: removed from the download client with its files"


#: Each reason an ownership answer can be unknown for, with the call that words it (literal keys, so the catalogue
#: test sees each one read).
_REASON_WORDS: dict[str, Callable[[str], str]] = {
    "no_index_configured": lambda _detail: t("cli_acquisition.ownership_reason.no_index_configured"),
    "index_missing": lambda _detail: t("cli_acquisition.ownership_reason.index_missing"),
    "never_scanned": lambda _detail: t("cli_acquisition.ownership_reason.never_scanned"),
    "scan_running": lambda _detail: t("cli_acquisition.ownership_reason.scan_running"),
    "disks_unfinished": lambda detail: t("cli_acquisition.ownership_reason.disks_unfinished", disks=detail),
    "unreadable": lambda _detail: t("cli_acquisition.ownership_reason.unreadable"),
    "reconcile_failed": lambda _detail: t("cli_acquisition.ownership_reason.reconcile_failed"),
}


def reason_words(reason: str) -> str:
    """Word why the library could not answer, in the operator's language.

    Args:
        reason: An ``OwnershipUnknown`` reason with its detail after a colon (``reason_of``'s form), or
            ``reconcile_failed``.

    Returns:
        The reason's sentence from the ``cli_acquisition.ownership_reason`` catalogue, the detail worked into
        it where the reason has one (``unreadable`` for a reason the catalogue does not know).
    """
    code, _, detail = reason.partition(": ")
    return _REASON_WORDS.get(code, _REASON_WORDS["unreadable"])(detail)


def _reason_words(summary: ReconcileSummary) -> str:
    """Word why a sweep was blind.

    Args:
        summary: A blind sweep.

    Returns:
        The sentence of its reason.
    """
    return reason_words(summary.blind_reason)


def blind_error(summary: ReconcileSummary) -> str:
    """The error a run row carries when its pass was refused for a blind sweep.

    Args:
        summary: A blind sweep.

    Returns:
        ``ownership_unknown (<reason>)``: the code and its detail, never a bare exit code.
    """
    return f"{OWNERSHIP_UNKNOWN} ({summary.blind_reason})"


def reconcile_before_run(
    acquire: AcquireContext,
    event_bus: EventBus,
    console: Console,
    *,
    scope: ClientScope | None,
    vanished: VanishedReleases | None = None,
) -> ReconcileSummary:
    """Run the B.3 reconciliation pass ahead of a real grab run (fail-soft).

    Gathers the torrent client's live items once for every OPEN row carrying a
    hash (``None`` on any client error — the vanished-torrent requeue, the
    intent confirmation and the download-event emission are then skipped
    rather than firing blind) and sweeps the open rows via
    :func:`personalscraper.acquire.reconcile.reconcile_wanted`.

    Args:
        acquire: The live :class:`AcquireContext` (store + ownership + client).
        event_bus: The app event bus (download events fire from the sweep).
        console: Rich console for the operator summary line.
        scope: What this instance owns in a shared client, or ``None`` (the whole
            client). Under a scope a stored hash held in another category is left
            out of the client view, so the sweep never settles it as ours.
        vanished: The tunnels a vanished torrent closes, handed with
            ``pipeline.tunnels.enabled`` (``VanishedTunnels.for_environment``);
            ``None`` keeps today's sweep.

    Returns:
        The pass summary: zeroes when the store is unavailable; ``failed`` when the sweep raised and
        ``unknown`` when the library could not be read (``blind``: the caller must grab nothing).
        A reconciliation problem never aborts the run by itself — the caller decides.
    """
    from personalscraper.acquire.reconcile import ReconcileSummary, reconcile_wanted  # noqa: PLC0415

    store = acquire.store
    if store is None:
        return ReconcileSummary()

    client_items: dict[str, TorrentItem] | None = None
    foreign: set[str] = set()
    torrent_client = acquire.torrent_client
    if torrent_client is not None:
        try:
            # Probe EVERY open row carrying a hash, not just the grabbed ones:
            # since D2 a 'searching' row can hold a pre-add intent, and a hash
            # the client is never asked about would read as « vanished » — the
            # sweep would requeue a row whose torrent is alive and downloading.
            # Full items, not bare hashes: the sweep reads ``progress`` to emit
            # the download lifecycle events (seed-caps D9).
            in_flight = store.wanted.hashes_in_flight()
            own, foreign = lookup_scoped(torrent_client, in_flight, scope)
            client_items = {t.hash.lower(): t for t in own}
        except Exception as exc:  # noqa: BLE001 — fail-soft: skip the requeue half
            grab_log.warning("cli.grab.reconcile_client_unavailable", error=str(exc))
            client_items = None

    # D2 — a grab confirmed out of the add→confirm crash window never ran the
    # grab-time obligation writer; record it now, from the torrent's own tracker
    # tag. Absent authority (no store) → no recorder, the confirmation still runs.
    authority = acquire.delete_authority
    recorder = authority.record_grab_obligation if authority is not None else None
    ownership = acquire.ownership

    try:
        summary = reconcile_wanted(
            store,
            ownership,
            client_items,
            event_bus=event_bus,
            record_obligation=recorder,
            foreign=foreign,
            vanished=vanished,
        )
    except Exception as exc:  # noqa: BLE001 — reconciliation must never abort the grab
        grab_log.warning("cli.grab.reconcile_failed", error=str(exc))
        summary = ReconcileSummary(failed=True)
    if summary.blind:
        # A sweep that read nothing says nothing: the grab that follows would act on a library it could not read.
        console.print("[red]" + t("cli_acquisition.grab.reconcile_blind", reason=_reason_words(summary)) + "[/red]")
        return summary
    if summary.closed_owned or summary.requeued_missing or summary.confirmed_grabbed:
        reconciled = t(
            "cli_acquisition.grab.reconcile_summary",
            closed=summary.closed_owned,
            requeued=summary.requeued_missing,
            confirmed=summary.confirmed_grabbed,
        )
        console.print("[cyan]" + t("cli_acquisition.grab.reconcile_label") + "[/cyan] " + reconciled)
    # Its own line, and only when it happened — see the twin site in search.py.
    if summary.fell_back_to_episodes:
        fell_back = t("cli_acquisition.grab.reconcile_fell_back", seasons=summary.fell_back_to_episodes)
        console.print("[cyan]" + t("cli_acquisition.grab.reconcile_label") + "[/cyan] " + fell_back)
    return summary


class _ReswitchJournal:
    """The reswitch's destruction journal over the ``app`` store (R-5: intent, then the act or ``failed:``)."""

    def __init__(self, app_db: Path) -> None:
        """Name the store.

        Args:
            app_db: The environment's ``app`` store (``Config.app_db_path``).
        """
        from personalscraper.core.event_bus import current_run_uid
        from personalscraper.indexer.destructive_journal import AppDestructionJournal

        self._journal = AppDestructionJournal(app_db)
        self._run_uid = current_run_uid()

    def reachable(self) -> bool:
        """Say whether the store answers (an absent store is a journal that cannot trace the act).

        Returns:
            True when ``destructive_op`` answers a read.
        """
        return self._journal.reachable()

    def intent(self, path: Path) -> None:
        """Write the intent to delete *path*, before the act; raises when the row could not be written.

        Args:
            path: The content path the client is about to delete.
        """
        self._row(path, "intent")

    def close(self, path: Path, *, unknown: bool) -> None:
        """Close the intent: the act's own row, or the ``unknown:`` row when the delete raised (row 717, R3).

        Args:
            path: The content path the intent named.
            unknown: Whether the delete raised: what it destroyed is not known.
        """
        self._row(path, "unknown" if unknown else "done")

    def _row(self, path: Path, stage: Literal["intent", "unknown", "done"]) -> None:
        """Append one ``delete`` row, actor ``reswitch``.

        Args:
            path: The content path.
            stage: ``intent`` (before the act), ``unknown`` (the act raised), or ``done`` (the act's own row).
        """
        from personalscraper.indexer.destructive_journal import INTENT_PREFIX, OP_DELETE, UNKNOWN_PREFIX

        prefix = {"intent": INTENT_PREFIX, "unknown": UNKNOWN_PREFIX, "done": ""}[stage]
        detail = f"{prefix}{_RESWITCH_DETAIL}"
        if stage == "intent":
            # The intent must be able to fail loudly: an act whose intent was not written is not done.
            self._journal.record_strict(
                op=OP_DELETE, path=path, actor=_RESWITCH_ACTOR, detail=detail, run_uid=self._run_uid
            )
        else:
            # The closing row is best-effort: an intent no row closes reads as an act stopped part-way.
            self._journal.record(op=OP_DELETE, path=path, actor=_RESWITCH_ACTOR, detail=detail, run_uid=self._run_uid)


def _withheld_words(reason: WithheldBecause, downloads: int) -> str:
    """Say in the operator's words why a pass switched nothing.

    Args:
        reason: The pass's ``withheld`` code.
        downloads: How many downloads the pass read.

    Returns:
        The sentence, in the active language.
    """
    match reason:
        case "all_broken":
            return t("cli_acquisition.grab.reswitch_withheld_all_broken", downloads=downloads)
        case "all_stalled":
            return t("cli_acquisition.grab.reswitch_withheld_all_stalled", downloads=downloads)
        case "marks_unreadable":
            return t("cli_acquisition.grab.reswitch_withheld_marks_unreadable", downloads=downloads)
        case "download_root_absent":
            return t("cli_acquisition.grab.reswitch_withheld_download_root_absent", downloads=downloads)
        case "download_root_unknown":
            return t("cli_acquisition.grab.reswitch_withheld_download_root_unknown", downloads=downloads)
        case "download_root_unmounted":
            return t("cli_acquisition.grab.reswitch_withheld_download_root_unmounted", downloads=downloads)
        case "free_space_unreadable":
            return t("cli_acquisition.grab.reswitch_withheld_free_space_unreadable", downloads=downloads)
        case "disk_full":
            return t("cli_acquisition.grab.reswitch_withheld_disk_full", downloads=downloads)
        case "client_unavailable":
            return t("cli_acquisition.grab.reswitch_withheld_client_unavailable", downloads=downloads)
        case "client_disconnected":
            return t("cli_acquisition.grab.reswitch_withheld_client_disconnected", downloads=downloads)
        case "connection_unreadable":
            return t("cli_acquisition.grab.reswitch_withheld_connection_unreadable", downloads=downloads)
        case "connection_unknown":
            return t("cli_acquisition.grab.reswitch_withheld_connection_unknown", downloads=downloads)
        case "client_idle":
            return t("cli_acquisition.grab.reswitch_withheld_client_idle", downloads=downloads)
        case "transfer_unreadable":
            return t("cli_acquisition.grab.reswitch_withheld_transfer_unreadable", downloads=downloads)
        case "pass_gap":
            return t("cli_acquisition.grab.reswitch_withheld_pass_gap", downloads=downloads)
        case "connection_recent":
            return t("cli_acquisition.grab.reswitch_withheld_connection_recent", downloads=downloads)


def _kept_words(reason: KeptBecause) -> str:
    """Say in the operator's words why a switch kept the files of the torrent it removed.

    Args:
        reason: The ``kept`` code of one switch.

    Returns:
        The reason, in the active language.
    """
    match reason:
        case "shared":
            return t("cli_acquisition.grab.reswitch_kept_shared")
        case "held_elsewhere":
            return t("cli_acquisition.grab.reswitch_kept_held_elsewhere")
        case "listing_failed":
            return t("cli_acquisition.grab.reswitch_kept_listing_failed")
        case "obligation_unknown":
            return t("cli_acquisition.grab.reswitch_kept_obligation_unknown")
        case "journal_unavailable":
            return t("cli_acquisition.grab.reswitch_kept_journal_unavailable")
        case "no_content_path":
            return t("cli_acquisition.grab.reswitch_kept_no_content_path")


def reswitch_before_run(
    acquire: AcquireContext,
    event_bus: EventBus,
    console: Console,
    app_db: Path,
    *,
    scope: ClientScope | None,
) -> tuple[SwitchedDownload, ...]:
    """Switch every dead-stalled grabbed release to another one before grabbing (reswitch #342).

    A grabbed torrent whose swarm is dead / that broke / that is stuck past the
    deadline is removed and its row requeued (the failed hash remembered) so the
    next search+grab picks a DIFFERENT release. A download is switched only when
    another release is offered, and its row is searched at once so the grab that
    follows takes it. Requires the torrent client (only
    built for a real run), so a dry-run / clientless config is a silent no-op.
    Fail-soft: a reswitch error never aborts the grab.

    Args:
        acquire: The live :class:`AcquireContext` (store + client).
        event_bus: The app event bus (a ``GrabReswitched`` is a visible trace).
        console: Rich console for the operator line: what was switched, or why
            nothing was (an absent or full download volume, [d95a32] point 2).
        app_db: REQUIRED — the environment's ``app`` store (``Config.app_db_path``):
            the files a switch deletes are journaled there (§ 7, audit A3).
        scope: What this instance owns in a shared client, or ``None``; a hash held
            in another category is never switched nor deleted.

    Returns:
        The dead downloads removed; :func:`tell_replaced` tells of them once the grab has run.
    """
    from personalscraper.acquire._reswitch import reswitch_stalled

    store = acquire.store
    torrent_client = acquire.torrent_client
    if store is None or torrent_client is None:
        return ()
    # The files of a dead grab are judged with the delete permit's own economies and tracker resolver.
    authority = acquire.delete_authority
    grab = getattr(acquire, "grab", None)
    try:
        summary = reswitch_stalled(
            store,
            torrent_client,
            time.time(),
            event_bus=event_bus,
            scope=scope,
            journal=_ReswitchJournal(app_db),
            files_reading=authority.files_reading if authority is not None else None,
            # A dead download is removed only once another release is offered.
            other_release=grab.service.offers_other_release if grab is not None else None,
            # A download that received data leaves the client only when its tracker is owed nothing.
            seed_hold=authority.seed_hold if authority is not None else None,
        )
    except Exception as exc:  # noqa: BLE001 — reswitch must never abort the grab
        grab_log.warning("cli.grab.reswitch_failed", error=str(exc))
        return ()
    _close_gone_journeys(acquire, app_db)
    if summary.withheld is not None:
        # The operator reads the cause in plain words; the machine code stays in the log line.
        withheld = _withheld_words(summary.withheld, summary.checked)
        console.print("[yellow]" + t("cli_acquisition.grab.reswitch_label") + "[/yellow] " + withheld)
    for reason in dict.fromkeys(summary.kept):
        # A switch that kept its files says why, in the operator's words.
        because = _kept_words(reason)
        kept = t("cli_acquisition.grab.reswitch_files_kept", switched=summary.kept.count(reason), because=because)
        console.print("[yellow]" + t("cli_acquisition.grab.reswitch_label") + "[/yellow] " + kept)
    if summary.stopped is not None:
        # A switch that raised stopped the pass: the operator reads on which grab, why, whether that grab was
        # replaced before the error, and that the rest waits.
        name, error, where = summary.stopped
        if where == "before_switch":
            stopped = t("cli_acquisition.grab.reswitch_stopped", name=name, error=error)
        else:
            stopped = t("cli_acquisition.grab.reswitch_stopped_after_switch", name=name, error=error)
        console.print("[red]" + t("cli_acquisition.grab.reswitch_label") + "[/red] " + stopped)
    label = "[yellow]" + t("cli_acquisition.grab.reswitch_label") + "[/yellow] "
    for name in summary.no_other_release:
        console.print(label + t("cli_acquisition.grab.reswitch_no_other_release", name=name))
    for name in summary.search_unanswered:
        console.print(label + t("cli_acquisition.grab.reswitch_search_unanswered", name=name))
    for name in summary.seeding_owed:
        console.print(label + t("cli_acquisition.grab.reswitch_seeding_owed", name=name))
    for name in summary.rules_unknown:
        console.print(label + t("cli_acquisition.grab.reswitch_rules_unknown", name=name))
    for name, error in summary.delete_raised:
        # A delete that raised has an outcome no one knows (R3): the operator reads which torrent, and why.
        raised = t("cli_acquisition.grab.reswitch_delete_unknown", name=name, error=error)
        console.print("[red]" + t("cli_acquisition.grab.reswitch_label") + "[/red] " + raised)
    # A grab judged dead whose size or write folder the client does not say stays: the operator reads how
    # many, then which ones (row 717, the auditor's condition).
    if summary.size_unknown:
        console.print(label + t("cli_acquisition.grab.reswitch_size_unknown_count", releases=len(summary.size_unknown)))
    for name in summary.size_unknown:
        console.print(label + t("cli_acquisition.grab.reswitch_size_unknown", name=name))
    if summary.download_path_unknown:
        unstated = len(summary.download_path_unknown)
        console.print(label + t("cli_acquisition.grab.reswitch_download_path_unknown_count", releases=unstated))
    for name in summary.download_path_unknown:
        console.print(label + t("cli_acquisition.grab.reswitch_download_path_unknown", name=name))
    if summary.reswitched:
        switched = t("cli_acquisition.grab.reswitch_summary", reswitched=summary.reswitched, checked=summary.checked)
        console.print("[cyan]" + t("cli_acquisition.grab.reswitch_label") + "[/cyan] " + switched)
    if summary.switched_rows and grab is not None:
        # Searched at once, so the grab that follows takes the other release: the next search pass is hours away.
        try:
            grab.service.run_search(wanted_ids=frozenset(summary.switched_rows))
        except Exception as exc:  # noqa: BLE001 — the next search pass takes them
            grab_log.warning("cli.grab.reswitch_search_failed", error=str(exc))
    return summary.switched


def _close_gone_journeys(acquire: AcquireContext, app_db: Path) -> None:
    """Close the acquisition records of torrents the client no longer holds (fail-soft).

    The switch removes a torrent whose record would otherwise read « grabbed » for ever, as does a torrent removed
    after its journey stopped. Nothing is asked of the client but its list.

    Args:
        acquire: The live :class:`AcquireContext` (store + client).
        app_db: The environment's ``app`` store, whose open journeys keep their records.
    """
    from personalscraper.app.tunnels.film_ending import FilmJourneys  # noqa: PLC0415 — loaded with a real grab only

    store, torrent_client = acquire.store, acquire.torrent_client
    if store is None or torrent_client is None:
        return
    try:
        # EVERY ENTRY OF THE CLIENT, not this instance's category alone: a torrent moved to another is still held.
        held = frozenset(one.lower() for one in whole_hashes(torrent_client))
        carried = FilmJourneys(app_db).torrents_on_their_way()
        closed = store.provenance.prune_gone(held, os.path.exists, carried=carried)
    except Exception as exc:  # noqa: BLE001 — what is not known is kept, and the grab goes on
        grab_log.warning("cli.grab.gone_records_kept", error=type(exc).__name__)
        return
    if closed:
        grab_log.info("cli.grab.gone_records_closed", closed=closed)


def tell_replaced(
    acquire: AcquireContext,
    switched: Sequence[SwitchedDownload],
    tell: Callable[[Sequence[ReplacedDownload]], None],
) -> list[StepReason]:
    """Tell of each dead download switched, once the grab that takes its replacement has run (fail-soft).

    Args:
        acquire: The live :class:`AcquireContext` (store).
        switched: The downloads the switch removed.
        tell: Tells the people who follow each title.

    Returns:
        What the run's page says of each: the title, what stopped, and what replaced it when it was taken.
    """
    from personalscraper.acquire._reswitch import ReplacedDownload  # noqa: PLC0415 — with a switch only
    from personalscraper.app.trackers.media import numbered  # noqa: PLC0415 — idem

    store = acquire.store
    if store is None or not switched:
        return []
    replaced: list[ReplacedDownload] = []
    try:
        # One notice for a torrent, whatever the number of requests it held.
        for one in {each.old_hash: each for each in switched}.values():
            row = store.wanted.get(one.wanted_id)
            if row is None:
                continue
            follow = store.follow.get(row.followed_id)
            taken = None if row.grabbed_hash is None else store.provenance.by_hash(row.grabbed_hash)
            replaced.append(
                ReplacedDownload(
                    media_ref=row.media_ref,
                    kind="movie" if row.kind == "movie" else "show",
                    title=one.name if follow is None else numbered(follow.shown_title, row.season, row.episode),
                    old_hash=one.old_hash,
                    stopped=one.name,
                    release=None if taken is None else taken.release_name,
                )
            )
        tell(replaced)
    except Exception as exc:  # noqa: BLE001 — the switch is done and logged: telling of it stops nothing
        grab_log.warning("cli.grab.replaced_untold", error=type(exc).__name__, exc_info=True)
    reasons: list[StepReason] = []
    for each in replaced:
        params: dict[str, ReasonParam] = {"name": each.title, "stopped": each.stopped}
        if each.release is not None:
            reasons.append(StepReason(StepReasonCode.GRAB_REPLACED, {**params, "release": each.release}))
        else:
            reasons.append(StepReason(StepReasonCode.GRAB_STOPPED, params))
    return reasons


def reconcile_before_search(acquire: AcquireContext, event_bus: EventBus, console: Console) -> ReconcileSummary:
    """Run the ownership reconcile sweep ahead of a real search run (fail-soft).

    Mirrors :func:`reconcile_before_run`'s guard choice.  That sweep has
    two halves: close the rows whose media the library already owns, and requeue a
    row whose torrent vanished from the client — the second half firing ONLY when
    the client's live items could actually be read (``client_items=None`` means
    « blind spot », and grab never requeues on a blind spot).

    On a search the blind spot is structural, not accidental: the search
    boundary is opened with ``build_torrent_client=False``, so there is no client
    to interrogate and ``client_items`` is always ``None``.  The ownership half
    therefore runs and the requeue half — like the download-event emission — is
    skipped by construction, the same behaviour grab falls back to, reached
    without ever contacting the daemon (NE-DOIT-PAS-8).  ``follow.py``'s detect
    sweep passes ``None`` for the same reason.

    Args:
        acquire: The live ``AcquireContext`` (store + ownership).
        event_bus: The app event bus (REQUIRED by the sweep; zero download
            events fire here — no client items, no observation).
        console: Rich console for the operator summary line.

    Returns:
        The sweep summary: zeroes when the store is unavailable; ``failed`` when the sweep raised and
        ``unknown`` when the library could not be read (``blind``: the caller must search nothing).
    """
    from personalscraper.acquire.reconcile import ReconcileSummary, reconcile_wanted  # noqa: PLC0415

    store = acquire.store
    if store is None:
        return ReconcileSummary()

    try:
        # client_items=None → ownership half only (see docstring): the sweep still closes by
        # ownership (mark_done) and does the season fallback, but never decides on the client's
        # view, so it cannot misread another instance's torrent.
        summary = reconcile_wanted(store, acquire.ownership, client_items=None, event_bus=event_bus)
    except Exception as exc:  # noqa: BLE001 — reconciliation must never abort the search
        search_log.warning("cli.search.reconcile_failed", error=str(exc))
        summary = ReconcileSummary(failed=True)
    if summary.blind:
        console.print("[red]" + t("cli_acquisition.search.reconcile_blind", reason=_reason_words(summary)) + "[/red]")
        return summary
    if summary.closed_owned:
        closed = t("cli_acquisition.search.reconcile_closed", closed=summary.closed_owned)
        console.print("[cyan]" + t("cli_acquisition.search.reconcile_label") + "[/cyan] " + closed)
    # Announced on its OWN line, and only when it happened: appending « 0 saisons »
    # to the line above would have printed a zero on every ordinary run — a number
    # nobody reads, which is how a number nobody compares gets there in the first place.
    if summary.fell_back_to_episodes:
        fell_back = t("cli_acquisition.search.reconcile_fell_back", seasons=summary.fell_back_to_episodes)
        console.print("[cyan]" + t("cli_acquisition.search.reconcile_label") + "[/cyan] " + fell_back)
    return summary
