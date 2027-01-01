"""``readObligations``: every seed obligation the engine holds, newest first (K5 DESIGN § 2.3, O-12 A).

The observed ratio and seed time are the TORRENT's own client figures as the sweep last judged them,
the figures that decide « met »; the hit-and-run count is the tracker ACCOUNT's, from its latest
reading, unknown when none was published.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from personalscraper.acquire.obligation_backfill import UNRESOLVED_TRACKER
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, RuleShown, RuleTerms, Verdict, judge
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS
from personalscraper.app.trackers.media import HeldMedium, composed_title, follow_title, wanted_by_hash
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import (
        ObligationRecord,
        ReleasedBy,
        SatisfiedBy,
        SeedObligation,
        SeedRuleName,
        WantedItem,
    )
    from personalscraper.app.trackers.corrected import CorrectedMediaRead
    from personalscraper.app.trackers.entries import ClientSession
    from personalscraper.conf.models.api_config import TorrentConfig, TrackerEconomyConfig
    from personalscraper.core.identity import MediaRef

log = get_logger("app.trackers.obligations")

__all__ = ["CrossSeedOrigin", "Obligation", "ObligationRule", "ObligationsRead"]


@dataclass(frozen=True)
class CrossSeedOrigin:
    """The torrent a cross-seed's obligation is the copy of (the contract's ``CrossSeedOrigin``).

    Attributes:
        info_hash: The origin's hash, lower-case.
        title: The origin's medium title; its hash when the engine knows none.
        media: The origin's provider ids, ``None`` when unidentified.
        tracker: The tracker the origin's obligation names, ``None`` when none is known.
    """

    info_hash: str
    title: str
    media: MediaRef | None
    tracker: str | None


@dataclass(frozen=True)
class ObligationRule:
    """One rule an obligation may be judged under (the contract's ``ObligationRule``, row 960).

    Attributes:
        seed_rule: What meets it.
        minimum_ratio: Its per-torrent ratio floor, the margin not added.
        minimum_seed_time_seconds: Its seed-time floor.
    """

    seed_rule: SeedRuleName
    minimum_ratio: float
    minimum_seed_time_seconds: int

    @classmethod
    def of(cls, terms: RuleTerms) -> ObligationRule:
        """Say one of the judge's rules.

        Args:
            terms: The rule.

        Returns:
            The rule as the read model serves it.
        """
        return cls(terms.seed_rule, terms.min_ratio, terms.min_seed_time_s)


@dataclass(frozen=True)
class Obligation:
    """One seeding obligation (the contract's ``Obligation``).

    Attributes:
        info_hash: The torrent it is owed on.
        source_tracker: Who it is owed to.
        title: The composed title, ``None`` when the engine resolves none.
        dispatched_path: Where the dispatch put the files.
        minimum_ratio: The ratio floor owed: the binding one, the higher of the row's written floor and its
            tracker's today (``acquire.obligations.judge``, row 960).
        required_ratio: The ratio that meets it: the binding floor plus the sweep's margin; ``None`` for a
            row whose binding rule is not ``time_or_ratio``, which no ratio meets (row 907).
        seed_rule: The binding rule (the stricter of the written one and today's): ``time_or_ratio``,
            ``time_only``, or ``unknown`` (its tracker's rules are not written: nothing meets it until they are).
        minimum_seed_time_seconds: The binding seed time owed.
        rule_shown: Which rule the floors above are: ``same`` (written as today), ``today``, ``written`` or
            ``mixed`` (each stricter on one floor).
        written_rule: The rule written on the row when it was added.
        today_rule: Its tracker's rule today; ``None`` when none is read beside it (no economy, a done row).
        met_earlier_at: When the sweep stamped it met under the written rule, for a row the binding rule owes
            again; ``None`` otherwise.
        observed_ratio: The torrent's own ratio at the last sweep.
        accumulated_seed_time_s: The torrent's own seed time at the last sweep.
        hit_and_run_count: The tracker account's count, ``None`` when unknown.
        added_at: When it began.
        satisfied_at: When it was met, while the sweep's stamp holds under the binding rule; ``None`` for a row
            met only since (its stamp dated a looser rule), for a row owed again, and for an open row whose
            rules are not written (nothing is known to meet it, whatever stamp it carries).
        satisfied_by: Which arm meets it: the stamp's, or the one the binding rule is met by now; ``elapsed``
            for a row no sweep ever read whose seed-time floor has elapsed since its writing (what the delete
            permit frees it on, K5 O-13: no arm was observed); ``None`` when unmet, for an open row whose
            rules are not written, and for a row met before migration 029 as well.
        breached_at: When it was broken.
        released_at: When it ended early.
        released_by: How it ended; ``None`` for a release that recorded no cause as well.
        cross_seed_of: The origin, when a cross-seed created it.
    """

    info_hash: str
    source_tracker: str
    title: str | None
    dispatched_path: str | None
    minimum_ratio: float
    required_ratio: float | None
    seed_rule: SeedRuleName
    minimum_seed_time_seconds: int
    rule_shown: RuleShown
    written_rule: ObligationRule
    today_rule: ObligationRule | None
    met_earlier_at: int | None
    observed_ratio: float | None
    accumulated_seed_time_s: int | None
    hit_and_run_count: int | None
    added_at: int
    satisfied_at: int | None
    satisfied_by: SatisfiedBy | Literal["elapsed"] | None
    breached_at: int | None
    released_at: int | None
    released_by: ReleasedBy | None
    cross_seed_of: CrossSeedOrigin | None


class ObligationsRead:
    """Every obligation, with why it was met and ended and whose copy it is."""

    def __init__(
        self,
        open_store: Callable[[], AcquireStore],
        *,
        economies: Mapping[str, TrackerEconomyConfig],
        torrent: TorrentConfig | None = None,
        session: ClientSession | None = None,
        corrected: CorrectedMediaRead | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold how ``acquire.db`` is opened, and how the download client is borrowed to name an origin.

        Args:
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
            economies: Each tracker's economy now (``acquire.standing.tracker_economies``), to judge a
                row as the sweep and the delete authority judge it (``acquire.obligations.judge``).
            torrent: The ``torrent`` section; with *session*, the client is read for an origin's name.
            session: Borrows the download client; ``None`` when no client is read.
            corrected: Reads the medium a torrent holds when its request does not say it; ``None`` knows of none.
            clock: Unix epoch seconds now, for the row no sweep ever read: the delete permit frees it on
                the wall clock, and this read judges it at the same instant's rule (row 976).
        """
        self._clock = clock
        self._corrected = corrected
        self._open_store = open_store
        self._economies = economies
        self._torrent = torrent
        self._session = session

    def read(self) -> tuple[Obligation, ...]:
        """Read every obligation, released ones included.

        Returns:
            The obligations, newest first.
        """
        with closing(self._open_store()) as store:
            records = store.seed.list_records()
            hashes = {record.obligation.info_hash for record in records}
            hashes |= {record.obligation.cross_seed_of for record in records if record.obligation.cross_seed_of}
            wanted = wanted_by_hash(store, hashes)
            held = {} if self._corrected is None else self._corrected.held(store, wanted, hashes)
            by_hash = {record.obligation.info_hash.lower(): record.obligation for record in records}
            origins = {record.obligation.cross_seed_of.lower() for record in records if record.obligation.cross_seed_of}
            names = self._client_names(origins)
            counts: dict[str, int | None] = {}
            rows = []
            # The permit's own instant rule: a row no sweep ever read is met by the wall clock (row 976).
            now = int(self._clock())
            for record in records:
                tracker = record.obligation.source_tracker
                if tracker not in counts:
                    latest = store.tracker_observations.latest(tracker)
                    counts[tracker] = None if latest is None else latest.hnr_count
                verdict = judge(record.obligation, self._economies, now=now)
                rows.append(_obligation(store, record, wanted, held, by_hash, names, counts[tracker], verdict))
        return tuple(rows)

    def _client_names(self, hashes: set[str]) -> dict[str, str]:
        """Read the client's torrent name of each hash it holds, fail-soft.

        The client is asked by hash, whatever its scope: an origin may be a torrent of no tracker of ours.
        A client that does not answer, or none configured, names nothing and the hash stands.

        Args:
            hashes: The hashes to name; origins only.

        Returns:
            Lower-case hash to the client's torrent name, empty when no client answers.
        """
        if self._session is None or self._torrent is None or not hashes:
            return {}
        try:
            with self._session() as client:
                if client is None:
                    return {}
                items = client.get_by_hashes(hashes)
        except TORRENT_LISTING_ERRORS as exc:
            # The type only: a connection error's text carries the client's URL.
            log.warning("app.trackers.obligations.client_unavailable", error=type(exc).__name__)
            return {}
        return {item.hash.lower(): item.name for item in items}


def _origin_tracker(origin: SeedObligation | None) -> str | None:
    """Name the tracker a cross-seed was made from.

    Args:
        origin: The origin's own obligation, if it has one.

    Returns:
        Its tracker, ``None`` with no row or one whose tracker was never read.
    """
    if origin is None or origin.source_tracker == UNRESOLVED_TRACKER:
        return None
    return origin.source_tracker


def _obligation(
    store: AcquireStore,
    record: ObligationRecord,
    wanted: dict[str, WantedItem],
    held: Mapping[str, HeldMedium],
    obligations: dict[str, SeedObligation],
    client_names: dict[str, str],
    hit_and_run_count: int | None,
    verdict: Verdict,
) -> Obligation:
    """Build one obligation's row.

    Args:
        store: The open store.
        record: The stored row with its facts.
        wanted: The acquisitions by grabbed hash.
        held: The medium each torrent holds, by lower-case hash, where its request does not say it.
        obligations: The stored obligations by lower-case hash, for an origin's own name.
        client_names: The client's torrent name by lower-case hash, for an origin nothing else names.
        hit_and_run_count: The tracker account's count.
        verdict: The row's judgement (``acquire.obligations.judge``): the binding rule and whether it is met.

    Returns:
        The row.
    """
    stored = record.obligation
    binding = verdict.rule.binding
    # An open row whose rules are not written is met by nothing: the judge says its stamp as it is and each
    # reader keeps on ``unwritten``. Served with no meeting, the screen's one derivation reads it unknown,
    # never « met ». A released or broken row is a done act: its stamp stays said.
    unknown = verdict.unwritten and stored.released_at is None and stored.breached_at is None
    # Met with no stamp and by no observed arm is the wall-clock meeting of a row no sweep ever read.
    by: SatisfiedBy | Literal["elapsed"] | None = verdict.by
    if verdict.met and by is None and not verdict.stamp_holds:
        by = "elapsed"
    origin = None
    if stored.cross_seed_of:
        origin_hash = stored.cross_seed_of.lower()
        acquisition = wanted.get(origin_hash)
        # A torrent is what it holds, as its own card says.
        medium = held.get(origin_hash)
        if medium is not None:
            title = medium.title
        else:
            title = follow_title(store, acquisition.followed_id) if acquisition is not None else None
        if title is None and origin_hash in obligations:
            # The origin is held by an obligation of its own: name it as that obligation is named.
            origin_stored = obligations[origin_hash]
            title = composed_title(store, acquisition, origin_stored.dispatched_path, medium)
        if title is None:
            # Held by no grab, follow or obligation of ours: the client's torrent name is all there is.
            title = client_names.get(origin_hash)
        origin = CrossSeedOrigin(
            info_hash=origin_hash,
            title=title or origin_hash,
            media=medium.ids if medium is not None else None if acquisition is None else acquisition.media_ref,
            tracker=_origin_tracker(obligations.get(origin_hash)),
        )
    # A cross-seed owes nothing (``verdict.nothing_owed``): whatever its row was stamped, no meeting, breach
    # or ratio that frees is said of it.
    owes = not verdict.nothing_owed
    return Obligation(
        info_hash=stored.info_hash.lower(),
        source_tracker=stored.source_tracker,
        title=composed_title(
            store, wanted.get(stored.info_hash.lower()), stored.dispatched_path, held.get(stored.info_hash.lower())
        ),
        dispatched_path=stored.dispatched_path,
        minimum_ratio=binding.min_ratio,
        # Rounded so that 0.7 + 0.1 reads 0.8, not a float's 0.7999999999999999. A time-only or unknown
        # rule is met by no ratio: none is served, never a figure that frees nothing (row 907).
        required_ratio=(
            round(binding.min_ratio + DEFAULT_SEED_RULE.ratio_margin, 9)
            if owes and binding.seed_rule == "time_or_ratio"
            else None
        ),
        seed_rule=binding.seed_rule,
        minimum_seed_time_seconds=binding.min_seed_time_s,
        rule_shown=verdict.rule.shown,
        written_rule=ObligationRule.of(verdict.rule.written),
        today_rule=None if verdict.rule.today is None else ObligationRule.of(verdict.rule.today),
        met_earlier_at=stored.satisfied_at if verdict.met_earlier else None,
        observed_ratio=record.observed_ratio,
        accumulated_seed_time_s=record.observed_seed_time_s,
        hit_and_run_count=hit_and_run_count,
        added_at=stored.added_at,
        # The stamp is the moment it was met only while it holds: a row met since says no old date (row 960).
        satisfied_at=stored.satisfied_at if verdict.stamp_holds and not unknown else None,
        satisfied_by=by if owes and verdict.met and not unknown else None,
        breached_at=stored.breached_at if owes else None,
        released_at=stored.released_at,
        released_by=record.released_by,
        cross_seed_of=origin,
    )
