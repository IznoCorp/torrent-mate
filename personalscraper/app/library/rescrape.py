"""``LibraryRescrape``: a medium's rescrape, asked through the run queue.

The rescrape is ``library.rescrape``: the method is authorised by ``@requires`` before it
asks anything. It starts nothing itself: the request is queued, and the supervisor's lease
is the only authority that runs it.

In a sandbox, a medium whose folders lie outside the sandbox's own marked roots (prod's
library, copied into the preprod's index) is refused at the ask, ``media.outside_sandbox``:
the run would refuse it anyway, item by item, in its error branch, and the screen would
have said « asked » of a rescrape that can never happen (row 718).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppForbidden, RefusalCode
from personalscraper.app.library.facts import refuse_not_found
from personalscraper.app.library.identity import MediaKind, Provider, ref_key
from personalscraper.app.library.listing import held_of, open_reader
from personalscraper.app.supervisor.service import RunAsked, RunService
from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.core.identity import ItemId, MediaRef
from personalscraper.indexer.library_view import LibraryIndex, LibraryReader
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("app.library.rescrape")

__all__ = ["LibraryRescrape", "RescrapeAccepted"]


@dataclass(frozen=True)
class RescrapeAccepted:
    """A medium's rescrape, accepted: waiting in the queue, or already running.

    Attributes:
        provider: The provider the medium was named at.
        provider_id: Its id there, as the wire named it.
        queued: Whether a request WAITS FOR SOMETHING (:meth:`RunService.held_back`). An ask alone in the
            queue starts at the supervisor's next look, and « en file — pipeline en cours » was said of it
            with nothing running (played on dev, 2026-12-26).
        run_uid: The uid of the lowest holding row's request (one request per row holding
            live files): the one queued now, or the equal one already waiting or running.
            Always the request's uid.
    """

    provider: Provider
    provider_id: str
    queued: bool
    run_uid: str | None


class LibraryRescrape:
    """Rescrapes one medium through the run queue."""

    def __init__(self, *, index: LibraryIndex, runs: RunService, config: Config | None = None) -> None:
        """Hold the index and the run service; nothing is opened yet.

        Args:
            index: ``library.db``, read-only.
            runs: The in-process enqueue every starter of a run converges on.
            config: The loaded configuration, naming a sandbox's roots; only read in a sandbox,
                where without it every ask is refused (its roots are unknown).
        """
        self._index = index
        self._runs = runs
        self._config = config

    @requires("rescrapeMedia")
    def request_rescrape(self, actor: Actor, ref: MediaRef, kind: MediaKind | None = None) -> RescrapeAccepted:
        """Rescrape one medium: a queued request per holding row with live files.

        One rescrape request is asked per holding row with live files (a duplicate with
        files in both rows rescrapes both). An ask is never refused: an equal request
        already waiting or running answers it.

        Args:
            actor: Who asks; authorised by ``@requires`` (``library.rescrape``).
            ref: The medium, by the one id the wire names.
            kind: ``"movie"`` or ``"show"`` when the caller knows it: only a row of that kind is rescraped.

        Returns:
            The acceptance, naming the lowest holding row's request; queued when any of
            the requests waits for something.

        Raises:
            AppNotFound: ``media.not_found`` when no row holding the id (as that kind) has a live file.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``;
                ``media.outside_sandbox`` when, in a sandbox, a media folder of a live row lies outside
                its own marked roots: nothing is asked, for any row.
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        provider, provider_id = ref_key(ref)
        with open_reader(self._index) as reader:
            holders, folders = held_of(reader, ref, kind)
            live = sorted(row.item_id for row in holders if row.item_id in folders)
            if not live:
                raise refuse_not_found(provider.value)
            self._refuse_outside_sandbox(reader, live, provider, provider_id)
        answers: list[RunAsked] = [self._runs.ask_rescrape(actor, item_id=ItemId(item_id)) for item_id in live]
        log.info("app.library.rescrape_asked", provider=provider.value, item_ids=live)
        return RescrapeAccepted(
            provider=provider,
            provider_id=provider_id,
            queued=any(answer.state == "queued" for answer in answers)
            and self._runs.held_back([answer.uid for answer in answers]),
            run_uid=answers[0].uid,
        )

    def _refuse_outside_sandbox(
        self, reader: LibraryReader, live: list[ItemId], provider: Provider, provider_id: str
    ) -> None:
        """Refuse the ask when, in a sandbox, a mounted media folder of a live row lies outside its roots.

        The same guard the run consults before it rescrapes a folder (``assert_within_sandbox``), asked
        once here so the refusal is answered with its own reason instead of an item in the run's error
        branch. Only the guard's refusal is read as one: any other error (an ``OSError`` reading the
        folder) rises as it is. A no-op in prod.

        Args:
            reader: The open index.
            live: The rows about to be asked.
            provider: The provider the medium was named at.
            provider_id: Its id there, as the wire named it.

        Raises:
            AppForbidden: ``media.outside_sandbox``, naming the medium.
        """
        if not is_sandboxed():
            return
        try:
            if self._config is None:
                raise SandboxGuardError("a sandbox needs the config to know its roots")
            for item_id in live:
                for mount_path, folder in reader.mounted_media_folders(item_id):
                    assert_within_sandbox(self._config, Path(mount_path) / folder)
        except SandboxGuardError as exc:
            log.warning("app.library.rescrape_outside_sandbox", provider=provider.value, item_ids=live, error=str(exc))
            raise AppForbidden(
                "The medium's folders lie outside this sandbox's own roots: it never rescrapes them.",
                code=RefusalCode.MEDIA_OUTSIDE_SANDBOX,
                params={"provider": provider.value, "providerId": provider_id},
            ) from exc
