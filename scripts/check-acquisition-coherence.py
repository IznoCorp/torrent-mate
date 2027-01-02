#!/usr/bin/env python3
"""§5 acquisition coherence guardrail (P0-B.5, product-intent.md « §méthode »).

Cross-checks, for every followed series/movie, the four sources of truth the
acquisition lobe relies on and prints one loud line per incoherence:

1. ``acquire.db``  — the follow list, the wanted queue and the aired catalogue
   (tables ``followed_series``, ``wanted``, ``catalogue_show``, ``catalogue_episode``), opened READ-ONLY.
2. ``library.db``  — what the library actually owns, via the indexer ownership
   predicate (:func:`personalscraper.indexer.ownership.is_owned` +
   :func:`~personalscraper.indexer.ownership.owned_episode_pairs`), READ-ONLY.
3. The torrent client — the set of info-hashes it actually knows
   (``get_all_hashes``). If the client is unreachable, the client-side checks
   are SKIPPED (announced loudly) — never a hard failure.
4. The wanted rows' own ``media_ref_json`` provider IDs.

Anomaly rules (each printed as ``[RULE] title SxxEyy (wanted #id): explanation``):

Ownership and queue shape:

- GRABBED_OWNED       — wanted 'grabbed' whose work IS owned (phantom in-flight;
  reconciliation should have closed it).
- UI_ACQUIRING_NO_TORRENT — an episode the INTERFACE reports « En cours d'acquisition »
  with no live torrent behind it. This rule runs the SAME derivation the web read
  model runs, then confronts it with the torrent client: it is the executable form
  of §13 (« l'interface reflète l'état réel des données »). It is what would have
  caught the 2026-08-04 incident, where four absorbed American Dad episodes kept
  reading « En cours d'acquisition » after the reswitch had emptied the client.
- GRABBED_HASH_MISSING — wanted 'grabbed' whose grabbed_hash the torrent client
  does not know AND not owned (lost grab; should be requeued).
- PENDING_OWNED       — wanted 'pending'/'searching' whose work IS owned
  (needless future grab).
- ABANDONED_MISSING   — wanted 'abandoned' episode, listed by the aired
  catalogue, NOT owned (an aired episode nobody will ever fetch). Not under a removed
  follow, whose asks end abandoned, nor while its season is asked whole: the season
  brings it, or falls back to its missing episodes.
- QUEUE_ABSORBED_DANGLING — an ``absorbed`` row whose ``absorbed_by`` is NULL or names
  a row that does not exist. ``absorbed`` is a POINTER to the season wanted carrying the
  acquisition, and the queue follows it (#411); a pointer it cannot follow leaves the row
  reading « En cours d'acquisition » on an ignorance. Severity ``warning``: the carrying
  season might genuinely be in flight, so this is an unsupported claim, not a proven lie.
  The column carries no FK — the table is advisory — so dangling is a real possibility.
  NOTE the deliberate absence of a « the queue claims an acquisition with no torrent »
  rule: once the pointer is followed, the only in-flight readings left are ``grabbed``
  (already GRABBED_HASH_MISSING) and this one. A rule that can only ever duplicate another
  is a false witness — it suggests coverage it does not provide.
- DUPLICATE_WANTED    — two or more OPEN wanted rows sharing
  (followed_id, kind, season, episode) — NULL-safe grouping. A closed row beside an open
  one is the history of a request asked again, never a duplicate.
- OPEN_UNDER_REMOVED  — a want still waiting (or absorbed by a season open no more) whose
  follow was removed: no pass takes it, no screen shows it, and the same season asked
  again is said « already asked ». The watch cycle ends such rows.
- GRABBED_NEVER_FILED — a grabbed want under a removed follow whose complete torrent the
  arrival watch will never take (kept for seeding only, taken once already): its card
  waits for ever. Read with the client and the journeys; skipped without the client.
- SCOPE_VIA_MISMATCH  — a standing follow all its requesters « requested » once, or a
  one-off somebody « follows »: its cards offer to abandon a request where the act
  would end the follow. Readers correct the first; the watch cycle writes it.
- SEASON_AND_EPISODES_OPEN — a season's ask and its episodes' asks waiting side by side:
  each release would be asked for twice. One transaction writes both, so a run under way
  never shows it. An episode holding a torrent, or held for a person's choice, is right.
- FOLLOW_NO_REF       — a follow whose media_ref_json has no tvdb/tmdb/imdb id
  (detect silently skips it).
- SHOW_NO_CATALOG     — an ACTIVE show follow the aired catalogue lists no episode of
  — severity ``info``, not
  counted in the exit code.

The provenance spine (spine-truth) — every grab owes a journey. The spine's writes
are ADVISORY and swallow their errors, so both halves of the invariant broke in
silence for four days and the « Dispatchés » tile read 1 while dozens of items had
landed. One rule per failure mode; they never report the same row:

- SPINE_ROW_MISSING   — a wanted row carrying a ``grabbed_hash`` with NO
  ``staging_provenance`` row at all: the grab's provenance write never landed (the
  shape a rejected INSERT produces, e.g. a ``kind`` the table's CHECK refused).
  A CLOSED row the take-over wrote from v0 is expected to have none: v0's filed journeys
  are not carried, by design. It is said as a note (``info``), not counted; one still
  open, one v0 left open that v1 took a release for or closed (its ``carried`` mark goes
  then), or one v1 wrote, stays an error.
- SPINE_DISPATCH_MISSING — a wanted row closed ``done`` with a ``grabbed_hash``
  whose spine row exists but never reached ``dispatched``/``reconciled``: the media
  is in the library but the journey stopped mid-pipeline.

The five states (acq-states phase 9) — every rule below audits the columns the
state derivation reads, on OPEN wanted rows only (a closed row is history, and
:func:`~personalscraper.app.acquisition.states.select_wanted_facts` ignores it):

- INCONCLUSIVE_WITH_FOUND — OPEN row whose last_search_outcome did not conclude
  (it is in ``INCONCLUSIVE_OUTCOMES``) yet stored a last_search_found instead of
  NULL. Storing 0 there claims « I looked, there is nothing » about trackers
  that were never reached — panne ≠ absence.
- SEARCHED_WITHOUT_VERDICT — OPEN row with last_search_at set but
  last_search_outcome NULL: a search exit path forgot to record its verdict, so
  the item reads « Non vérifié » forever (a lie by omission).
- AVAILABLE_VERDICT_DESYNC — 'available' row whose last_search_outcome is not
  'available': the status and the verdict that produced it disagree.
- AVAILABLE_STALE — 'available' for more than 24h against last_search_at. That
  status is a hand-off to the grab pass, not a resting state — severity
  ``warning`` (an operator fixes it, not a code change).
- ACTIVE_A_JOUR_NO_CATALOG — active show follow with an empty aired catalog, for
  which the SHARED card derivation reads « À jour ». The founding incident made
  executable: Furious was followed at 09:18, detect had last run at 03:00, and
  its card declared « À jour » with three aired episodes missing.
- FOLLOW_MISSING_POSTER — active follow with poster_url NULL: its card renders
  without artwork — severity ``warning``.

The replacement flag (row 1012) — ``replace_owned`` lives exactly as long as the
replacement it authorises:

- REPLACE_FLAG_ORPHAN — ``replace_owned = 1`` on a follow that is not a film, or on a
  film follow with no film want open and one of: the follow is removed; its film want is
  done or absent; its film want has been abandoned for more than
  ``_REPLACE_ABANDONED_GRACE_S`` under a standing follow (detect has had its passes by
  then). No replacement runs behind the flag, and the card still announces one. An
  abandoned want younger than the bound under a standing follow is silent: the cutoff's
  abandon does not end a replacement, detect reopens it. A film under a replacement reads owned,
  in every rule above, only once its own want's release reached the library (the one
  predicate, ``acquire.reconcile.owned_for``): its pending want is no PENDING_OWNED.

Severity: ``error`` (broken invariant) and ``warning`` (degraded state needing
an operator) are counted; ``info`` is printed but never counted.

Exit code = number of counted anomalies; 0 = coherent.

Usage:
    python scripts/check-acquisition-coherence.py          # human-readable
    python scripts/check-acquisition-coherence.py --json   # JSON anomaly dump
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sqlite3
import sys
import time
from collections.abc import Collection
from contextlib import closing
from dataclasses import asdict, dataclass, field

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire._provenance_store import LANDED_JOURNEY_STATUSES
from personalscraper.acquire.domain import HOLD_REASONS, OPEN_WANTED_STATUSES
from personalscraper.acquire.orchestrator import INCONCLUSIVE_OUTCOMES
from personalscraper.indexer.ownership import is_owned, owned_episode_pairs
from personalscraper.app.acquisition.states import (
    derive_episode_state,
    governing_facts_by_episode,
)

#: The tokens of a standing follow, on ``followed_series.scope`` and on ``acquisition_requester.via``.
_FOLLOW = "follow"
#: A row a removed follow no longer waits with: only one holding a torrent goes on.
_WAITING_STATUSES = ("pending", "searching", "available")
#: A row whose torrent is on its way: a season fallen back to its episodes still holds its pack.
_HOLDING_STATUSES = ("grabbed", "fallback_episodes")

# Statuses that mean "the queue still intends to fetch this in the future".
_FUTURE_STATUSES = ("pending", "searching")

#: Stale-available threshold: 'available' hands an item to the grab pass, so a
#: row still waiting a day later means that pass is dead or its cron is gone.
_STALE_AVAILABLE_S = 24 * 3600
#: How long a replacement's film want may stay abandoned under a standing follow before its raised flag is an
#: orphan (row 1012, the auditor's bound): detect reopens an abandoned want at its next passes, so a marker
#: still unanswered past this is one nothing will ever end.
_REPLACE_ABANDONED_GRACE_S = 24 * 3600

#: Printed marker per severity. The exit code derives from that SAME severity
#: (see :class:`Anomaly`), so the marker and the code can never disagree.
_MARKERS = {"error": "❌", "warning": "⚠️", "info": "ℹ️"}


@dataclass
class Anomaly:
    """One acquisition-coherence anomaly.

    Attributes:
        rule: Short rule tag, e.g. ``GRABBED_OWNED``.
        title: Followed title the row belongs to (``(no follow)`` when the
            wanted row has a NULL ``followed_id``).
        kind: ``movie`` / ``episode`` / ``show`` (or ``None`` when unknown).
        season: Season number when the anomaly targets an episode, else None.
        episode: Episode number when the anomaly targets an episode, else None.
        wanted_ids: The wanted row id(s) involved (empty for follow-level rules).
        followed_id: The followed_series row id involved, when known.
        explanation: Human-readable one-line explanation.
        severity: ``"error"`` (a broken invariant), ``"warning"`` (a degraded
            state that needs an operator, not a code fix) or ``"info"`` (a
            note). Set at construction — it is the ONLY knob.
        counted: Whether the anomaly counts toward the exit code. Derived from
            :attr:`severity`, never passed: ``error`` and ``warning`` count,
            ``info`` does not. A single source keeps the printed marker and
            the exit code from ever disagreeing.
    """

    rule: str
    title: str
    kind: str | None
    season: int | None
    episode: int | None
    wanted_ids: list[int] = field(default_factory=list)
    followed_id: int | None = None
    explanation: str = ""
    severity: str = "error"
    counted: bool = field(init=False, default=True)

    def __post_init__(self) -> None:
        """Derive :attr:`counted` from :attr:`severity`.

        Kept a real field rather than a property so ``asdict`` (and therefore
        the ``--json`` dump, a stable consumer contract) still carries it.
        """
        self.counted = self.severity != "info"

    def line(self) -> str:
        """Render the anomaly as the canonical one-line report.

        Returns:
            ``[RULE] title SxxEyy (wanted #id): explanation`` — the SxxEyy
            locus appears only for episode-scoped anomalies, and the ref part
            says ``follow #id`` for follow-level rules.
        """
        parts = [f"[{self.rule}]", self.title]
        if self.kind == "episode":
            sxx = f"{self.season:02d}" if self.season is not None else "??"
            eyy = f"{self.episode:02d}" if self.episode is not None else "??"
            parts.append(f"S{sxx}E{eyy}")
        elif self.kind:
            parts.append(f"({self.kind})")
        if self.wanted_ids:
            parts.append(f"(wanted {', '.join(f'#{i}' for i in self.wanted_ids)})")
        elif self.followed_id is not None:
            parts.append(f"(follow #{self.followed_id})")
        return f"{' '.join(parts)}: {self.explanation}"


def _parse_ref(raw: str | None) -> tuple[int | None, int | None, str | None]:
    """Parse a ``media_ref_json`` payload into ``(tvdb_id, tmdb_id, imdb_id)``.

    Args:
        raw: The JSON text stored in ``media_ref_json`` (``{"tvdb_id": ..,
            "tmdb_id": .., "imdb_id": ..}``), possibly None or malformed.

    Returns:
        The provider-id triple; a missing/malformed payload yields all-None.
    """
    try:
        data = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}

    def _as_int(value: object) -> int | None:
        try:
            return int(value) if value is not None else None  # type: ignore[call-overload]
        except (TypeError, ValueError):
            return None

    imdb = data.get("imdb_id")
    return (
        _as_int(data.get("tvdb_id")),
        _as_int(data.get("tmdb_id")),
        str(imdb) if imdb else None,
    )


class _OwnershipIndex:
    """Ownership lookups over ``library.db`` with a per-series pair cache.

    Movies go through the per-work :func:`is_owned` predicate; episodes go
    through :func:`owned_episode_pairs` (one bulk query per distinct series
    ref, cached) so a long wanted queue costs one round-trip per series
    instead of one per episode.

    Attributes:
        _conn: Open read-only connection to ``library.db``.
        _pairs_cache: ``(tvdb, tmdb, imdb) → owned (season, episode) set``.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Initialise the index over an open ``library.db`` connection.

        Args:
            conn: Open (read-only) connection to the indexer database.
        """
        self._conn = conn
        self._pairs_cache: dict[tuple[int | None, int | None, str | None], set[tuple[int, int]]] = {}

    def owned(
        self,
        kind: str,
        ref: tuple[int | None, int | None, str | None],
        season: int | None,
        episode: int | None,
    ) -> bool:
        """Return True iff the library owns a live file for this work.

        Args:
            kind: ``"movie"`` or ``"episode"`` (the wanted row's kind).
            ref: ``(tvdb_id, tmdb_id, imdb_id)`` provider-id triple.
            season: Season number (episodes only).
            episode: Episode number (episodes only).

        Returns:
            The ownership verdict; an all-None ref or a NULL season/episode
            on an episode row can never match and returns False.
        """
        tvdb_id, tmdb_id, imdb_id = ref
        if tvdb_id is None and tmdb_id is None and imdb_id is None:
            return False
        if kind == "movie":
            return is_owned(self._conn, kind="movie", tvdb_id=tvdb_id, tmdb_id=tmdb_id, imdb_id=imdb_id)
        if season is None or episode is None:
            return False
        if ref not in self._pairs_cache:
            self._pairs_cache[ref] = owned_episode_pairs(self._conn, tvdb_id=tvdb_id, tmdb_id=tmdb_id, imdb_id=imdb_id)
        return (season, episode) in self._pairs_cache[ref]


def _season_owned(
    ownership: _OwnershipIndex,
    ref: tuple[int | None, int | None, str | None],
    followed_id: int | None,
    season: int | None,
    aired_keys: set[tuple[int, int, int]],
) -> bool:
    """Return True iff EVERY aired episode of *season* is owned (the season-level answer).

    Mirrors :func:`personalscraper.acquire.reconcile._season_fully_owned` — same rule,
    two readers, so the guard can never disagree with the engine about what closes a
    season row. Every blind spot answers ``False``: a missing ``followed_id``/``season``,
    an empty catalog for that season, or partial ownership. Declaring a season owned on
    zero knowledge would be the mirror-image lie.

    Args:
        ownership: The per-work ownership index over ``library.db``.
        ref: The wanted row's ``(tvdb_id, tmdb_id, imdb_id)`` triple.
        followed_id: The follow the row belongs to, or None.
        season: The season number, or None.
        aired_keys: The ``(followed_id, season, episode)`` set from the aired catalogue.

    Returns:
        ``True`` iff the catalog is non-empty for the season and every episode is owned.
    """
    if followed_id is None or season is None:
        return False
    episodes = [e for (f, s, e) in aired_keys if f == followed_id and s == season]
    if not episodes:
        return False
    return all(ownership.owned("episode", ref, season, episode) for episode in episodes)


def _replacement_orphan(follow: sqlite3.Row, wants: list[sqlite3.Row], now: int) -> str | None:
    """Say why a raised replacement flag has no replacement behind it (row 1012), if it has none.

    Bounded so a marker cannot live for ever unseen (the auditor, 2026-12-25): with no film want open, the
    flag is an orphan once the follow is removed, its film want is done or absent, or its film want has been
    abandoned for more than :data:`_REPLACE_ABANDONED_GRACE_S` under a standing follow. The abandon's instant
    is the want's last touch (the latest of its enqueue, its last search and its last grab): the store keeps
    no separate stamp, and an abandon is written by a search or a grab pass.

    Args:
        follow: The ``followed_series`` row, its ``replace_owned`` raised.
        wants: Its wanted rows, ordered by id.
        now: The report's clock, epoch seconds.

    Returns:
        The explanation; ``None`` when a film want is open, or was abandoned less than the bound ago under a
        standing follow.
    """
    if follow["kind"] != "movie":
        return f"replace_owned=1 on a {follow['kind']} follow — only a film is replaced"
    films = [want for want in wants if want["kind"] == "movie"]
    if any(want["status"] in OPEN_WANTED_STATUSES for want in films):
        return None
    if follow["removed_at"] is not None:
        return "replace_owned=1 on a removed follow with no film want open — the replacement has ended"
    if not films:
        return "replace_owned=1 with no film want — no replacement runs behind the flag, yet the card announces one"
    latest = films[-1]
    if latest["status"] != "abandoned":
        return (
            f"replace_owned=1 with its film want {latest['status']} — no replacement runs behind the flag, "
            "yet the card announces one"
        )
    abandoned_at = max(latest["enqueued_at"] or 0, latest["last_search_at"] or 0, latest["last_grab_at"] or 0)
    if now - abandoned_at <= _REPLACE_ABANDONED_GRACE_S:
        return None
    return (
        f"replace_owned=1 with its film want abandoned for more than {_REPLACE_ABANDONED_GRACE_S // 3600} h "
        "under a standing follow — detect did not reopen it, and the card still announces a replacement"
    )


def collect_anomalies(
    acquire_conn: sqlite3.Connection,
    indexer_conn: sqlite3.Connection,
    client_hashes: set[str] | None,
    never_filed: Collection[str] = (),
) -> list[Anomaly]:
    """Cross-check acquire.db, library.db and the torrent client hash set.

    Pure core of the guardrail — no config loading, no I/O beyond the two
    open connections, so tests can call it directly against temp databases.

    Args:
        acquire_conn: Open connection to ``acquire.db`` (read access only is
            used; callers should open it read-only).
        indexer_conn: Open connection to ``library.db`` (idem).
        client_hashes: The torrent client's known info-hashes (lowercase),
            or ``None`` when the client is unavailable — the client-side rule
            (GRABBED_HASH_MISSING) is then skipped entirely.
        never_filed: The client's complete torrents (lowercase) the arrival watch will never take; empty
            when the client did not answer.

    Returns:
        The anomaly list, in rule-evaluation order (per-wanted rules first,
        then duplicates, then follow-level rules).
    """
    followed: dict[int, sqlite3.Row] = {}
    acquire_conn.row_factory = sqlite3.Row
    for row in acquire_conn.execute(
        "SELECT id, title, active, kind, media_ref_json, poster_url, replace_owned, removed_at, scope FROM followed_series"
    ):
        followed[row["id"]] = row
    #: The hashes whose journey reached the library: a replacement's film reads owned on these alone (row 1012).
    landed = {
        (row[0] or "").lower()
        for row in acquire_conn.execute(
            "SELECT info_hash FROM staging_provenance WHERE status IN ("
            + ", ".join("?" for _ in LANDED_JOURNEY_STATUSES)
            + ")",
            tuple(sorted(LANDED_JOURNEY_STATUSES)),
        )
    }

    wanted_rows = acquire_conn.execute(
        "SELECT id, followed_id, media_ref_json, kind, season, episode, status, grabbed_hash, "
        "last_search_at, last_search_outcome, last_search_found, absorbed_by, enqueued_at, last_grab_at, last_grab_reason "
        "FROM wanted ORDER BY id"
    ).fetchall()
    #: Every wanted id that EXISTS — the referent set an ``absorbed_by`` pointer is
    #: checked against (the column carries no FK; the table is advisory).
    known_wanted_ids = {row["id"] for row in wanted_rows}
    open_wanted_ids = {row["id"] for row in wanted_rows if row["status"] in OPEN_WANTED_STATUSES}

    aired_keys: set[tuple[int, int, int]] = set()
    aired_count: dict[int, int] = {}
    catalogue = CatalogueStore.over(acquire_conn)
    for fid, follow in followed.items():
        ids = json.loads(follow["media_ref_json"])
        numbered = follow["kind"] == "show" and (ids.get("tvdb_id") or ids.get("tmdb_id"))
        for one in catalogue.followed(fid).episodes if numbered else ():
            aired_keys.add((fid, one.season, one.episode))
            aired_count[fid] = aired_count.get(fid, 0) + 1

    ownership = _OwnershipIndex(indexer_conn)
    anomalies: list[Anomaly] = []
    # Sampled once so every staleness verdict in one report shares a clock.
    now = int(time.time())

    def _title_of(followed_id: int | None) -> str:
        row = followed.get(followed_id) if followed_id is not None else None
        return row["title"] if row is not None else "(no follow)"

    # ------------------------------------------------------------------
    # Rule 0 — §13: what the INTERFACE says, confronted with the torrent client
    # ------------------------------------------------------------------
    # Runs the read model's OWN derivation (same seam the card and the matrix use)
    # and asks the only question a screen cannot answer for itself: is there really
    # a torrent behind « En cours d'acquisition »? A UI state is a claim about
    # reality; this is where the claim is checked against it.
    if client_hashes is not None:
        by_follow_ep: dict[int, list] = {}
        by_follow_se: dict[int, list] = {}
        hash_of_row: dict[int, str | None] = {}
        for w in wanted_rows:
            hash_of_row[w["id"]] = (w["grabbed_hash"] or "").lower() or None
            if w["kind"] == "episode" and w["season"] is not None and w["episode"] is not None:
                by_follow_ep.setdefault(w["followed_id"], []).append(
                    (
                        w["id"],
                        w["season"],
                        w["episode"],
                        w["status"],
                        w["last_search_outcome"],
                        w["last_search_found"],
                        w["absorbed_by"],
                    )
                )
            elif w["kind"] == "season":
                by_follow_se.setdefault(w["followed_id"], []).append(
                    (w["id"], w["status"], w["last_search_outcome"], w["last_search_found"])
                )
        for followed_id, eps in by_follow_ep.items():
            facts = governing_facts_by_episode(eps, by_follow_se.get(followed_id, []))
            fref = _parse_ref(followed[followed_id]["media_ref_json"]) if followed_id in followed else None
            # Which row ends up governing decides which hash must back the claim.
            season_hash = {sid: hash_of_row.get(sid) for sid, *_ in by_follow_se.get(followed_id, [])}
            for (season, episode), (status, outcome, found) in facts.items():
                owned_ep = ownership.owned("episode", fref, season, episode) if fref else False
                state = derive_episode_state(
                    owned=owned_ep,
                    wanted_status=status,
                    last_search_outcome=outcome,
                    last_search_found=found,
                )
                # BOTH states read « En cours d'acquisition » on screen: ``absorbed``
                # is the season-carried variant, and the card sums the two
                # (truth.py: acquiring + absorbed). Checking only the literal
                # ``acquiring`` would leave the exact shape of the 2026-08-04
                # incident invisible — the rule must read what the OPERATOR reads.
                if state not in ("acquiring", "absorbed"):
                    continue
                live = [
                    h
                    for h in (
                        *season_hash.values(),
                        *(hash_of_row[e[0]] for e in eps if e[1] == season and e[2] == episode),
                    )
                    if h
                ]
                # A row that HAS a hash the client lost is GRABBED_HASH_MISSING's
                # failure mode — one rule per mode, no double-reporting. What only
                # THIS rule can see is the screen claiming an acquisition with NO
                # hash anywhere behind it: the absorbed episode whose season row was
                # requeued and now carries nothing at all (the 2026-08-04 shape).
                if not live:
                    anomalies.append(
                        Anomaly(
                            rule="UI_ACQUIRING_NO_TORRENT",
                            severity="error",
                            title=_title_of(followed_id),
                            kind="episode",
                            season=season,
                            episode=episode,
                            explanation=(
                                "the interface reports « En cours d'acquisition » but no live "
                                "torrent backs it (§13: the UI must reflect the real data)"
                            ),
                        )
                    )

    open_seasons = {
        (w["followed_id"], w["season"]): w["id"]
        for w in wanted_rows
        if w["kind"] == "season" and w["status"] in OPEN_WANTED_STATUSES
    }

    # ------------------------------------------------------------------
    # Rules 1-4 — per wanted row
    # ------------------------------------------------------------------
    for w in wanted_rows:
        ref = _parse_ref(w["media_ref_json"])
        title = _title_of(w["followed_id"])
        # §14.3 — la possession doit avoir une réponse pour CHAQUE genre de ligne. Une
        # ligne `season` n'a pas de numéro d'épisode, donc la voie épisode ne peut rien en
        # dire : sa possession se lit sur le catalogue diffusé, exactement comme le fait
        # ``reconcile._season_fully_owned`` (une seule règle, deux lecteurs). Sans ça, deux
        # packs American Dad atterris en médiathèque ont affiché « récupéré » huit heures
        # sans qu'aucune règle ne crie.
        if w["kind"] == "season":
            owned = _season_owned(ownership, ref, w["followed_id"], w["season"], aired_keys)
        else:
            owned = ownership.owned(w["kind"], ref, w["season"], w["episode"])
        follow_row = followed.get(w["followed_id"]) if w["followed_id"] is not None else None
        if owned and w["kind"] == "movie" and follow_row is not None and follow_row["replace_owned"]:
            # The one predicate (row 1012): the copy held is what the replacement replaces.
            owned = (w["grabbed_hash"] or "").lower() in landed
        common = {
            "title": title,
            "kind": w["kind"],
            "season": w["season"],
            "episode": w["episode"],
            "wanted_ids": [w["id"]],
            "followed_id": w["followed_id"],
        }

        removed = follow_row is not None and follow_row["removed_at"] is not None
        absorbed_by_none = w["status"] == "absorbed" and w["absorbed_by"] not in open_wanted_ids
        if removed and (w["status"] in _WAITING_STATUSES or absorbed_by_none):
            anomalies.append(
                Anomaly(
                    rule="OPEN_UNDER_REMOVED",
                    explanation=f"status='{w['status']}' under a removed follow — no pass takes it and no screen "
                    "shows it, yet the same season asked again would be said already asked",
                    **common,
                )
            )

        if (
            removed
            and not owned
            and w["status"] in _HOLDING_STATUSES
            and (w["grabbed_hash"] or "").lower() in never_filed
        ):
            anomalies.append(
                Anomaly(
                    rule="GRABBED_NEVER_FILED",
                    explanation="its follow was removed and its complete torrent will never be filed "
                    "— the card waits for ever; the ask should be closed",
                    **common,
                )
            )

        if w["status"] == "grabbed":
            if owned:
                anomalies.append(
                    Anomaly(
                        rule="GRABBED_OWNED",
                        explanation="status='grabbed' but the library already owns it "
                        "(phantom in-flight; reconciliation should have closed it)",
                        **common,
                    )
                )
            elif client_hashes is not None:
                grabbed_hash = (w["grabbed_hash"] or "").lower()
                if grabbed_hash not in client_hashes:
                    shown = grabbed_hash or "<NULL>"
                    anomalies.append(
                        Anomaly(
                            rule="GRABBED_HASH_MISSING",
                            explanation=f"grabbed_hash {shown} unknown to the torrent client and not owned "
                            f"(lost grab; should be {'closed, its follow was removed' if removed else 'requeued'})",
                            **common,
                        )
                    )
        elif w["status"] in _FUTURE_STATUSES and owned:
            anomalies.append(
                Anomaly(
                    rule="PENDING_OWNED",
                    explanation=f"status='{w['status']}' but the library already owns it (needless future grab)",
                    **common,
                )
            )
        elif (
            w["status"] == "abandoned"
            and not removed
            and w["kind"] == "episode"
            and w["followed_id"] is not None
            and (w["followed_id"], w["season"], w["episode"]) in aired_keys
            and (w["followed_id"], w["season"]) not in open_seasons
            and not owned
        ):
            anomalies.append(
                Anomaly(
                    rule="ABANDONED_MISSING",
                    explanation="abandoned but aired (in the catalogue) and not owned "
                    "— an aired episode nobody will ever fetch",
                    **common,
                )
            )

        # The absorption pointer must be FOLLOWABLE. The queue resolves an
        # absorbed row onto the season wanted that carries its acquisition
        # (#411); when the pointer leads nowhere, the resolution cannot happen
        # and the row goes on reading « En cours d'acquisition » — a claim with
        # nothing behind it. Checked here, outside the OPEN-rows section below,
        # because `absorbed` is precisely NOT an open status.
        if w["status"] == "absorbed":
            carrier = w["absorbed_by"]
            if carrier is None or carrier not in known_wanted_ids:
                shown = "NULL" if carrier is None else f"#{carrier} (absent)"
                anomalies.append(
                    Anomaly(
                        rule="QUEUE_ABSORBED_DANGLING",
                        severity="warning",
                        explanation=f"absorbed_by={shown}: the absorption pointer cannot be followed, "
                        "so the queue reports « En cours d'acquisition » on an ignorance "
                        "(§13: follow the pointer, never report it)",
                        **common,
                    )
                )

        # --------------------------------------------------------------
        # Rules 8-11 — the search-verdict columns (acq-states phase 9).
        # Independent of the status chain above: those rules audit
        # ownership, these audit what the last search pass persisted.
        # --------------------------------------------------------------
        if w["status"] not in OPEN_WANTED_STATUSES:
            # A 'done'/'abandoned' row is HISTORY, not state: no surface
            # reads its verdict (select_wanted_facts skips it), so a stale
            # verdict there is noise rather than an incoherence.
            continue

        outcome = w["last_search_outcome"]
        found = w["last_search_found"]
        searched_at = w["last_search_at"]

        # Rule 8 — the search did not conclude, yet it stored a count.
        # ``record_search_outcome`` contracts ``found=None`` for every
        # inconclusive exit: storing 0 claims « I looked, there is
        # nothing » about trackers we never reached (panne ≠ absence).
        if outcome in INCONCLUSIVE_OUTCOMES and found is not None:
            anomalies.append(
                Anomaly(
                    rule="INCONCLUSIVE_WITH_FOUND",
                    explanation=f"last_search_outcome='{outcome}' did not conclude but "
                    f"last_search_found={found} is stored (must be NULL — panne ≠ absence)",
                    **common,
                )
            )

        # Rule 9 — a search ran and no exit path recorded its verdict, so
        # the item reads « Non vérifié » forever: a lie by omission.
        if searched_at is not None and outcome is None:
            anomalies.append(
                Anomaly(
                    rule="SEARCHED_WITHOUT_VERDICT",
                    explanation=f"status='{w['status']}' with last_search_at set but no "
                    "last_search_outcome — a search exit path forgot to record its verdict",
                    **common,
                )
            )

        if w["status"] == "available":
            # Rule 10 — 'available' is written by the very pass that
            # produced the verdict, so the two can only disagree if one
            # of the two writes was lost.
            if outcome != "available":
                shown = f"'{outcome}'" if outcome is not None else "NULL"
                anomalies.append(
                    Anomaly(
                        rule="AVAILABLE_VERDICT_DESYNC",
                        explanation=f"status='available' but last_search_outcome={shown} "
                        "— the status and the verdict that produced it disagree",
                        **common,
                    )
                )
            # Rule 11 — 'available' is a hand-off, not a resting state:
            # the grab pass is the only consumer, so a row still waiting
            # a day later means that pass is dead or its cron is gone.
            if searched_at is not None and (now - searched_at) > _STALE_AVAILABLE_S:
                anomalies.append(
                    Anomaly(
                        rule="AVAILABLE_STALE",
                        explanation=f"status='available' and last_search_at is "
                        f"{(now - searched_at) // 3600}h old — the grab pass is not "
                        "consuming it (dead pass or missing cron)",
                        severity="warning",
                        **common,
                    )
                )

    # ------------------------------------------------------------------
    # Rule 5 — DUPLICATE_WANTED (NULL-safe grouping in Python: None is a
    # perfectly good dict-key component, unlike SQL NULL equality). OPEN rows
    # only: a request asked again after it closed keeps its closed row, which is
    # history (an episode queued again after its season's release failed).
    # ------------------------------------------------------------------
    groups: dict[tuple[int | None, str, int | None, int | None], list[int]] = {}
    for w in wanted_rows:
        if w["status"] not in OPEN_WANTED_STATUSES:
            continue
        groups.setdefault((w["followed_id"], w["kind"], w["season"], w["episode"]), []).append(w["id"])
    for (followed_id, kind, season, episode), ids in groups.items():
        if len(ids) >= 2:
            anomalies.append(
                Anomaly(
                    rule="DUPLICATE_WANTED",
                    title=_title_of(followed_id),
                    kind=kind,
                    season=season,
                    episode=episode,
                    wanted_ids=sorted(ids),
                    followed_id=followed_id,
                    explanation=f"{len(ids)} open wanted rows share (followed_id, kind, season, episode)",
                )
            )

    # ------------------------------------------------------------------
    # SEASON_AND_EPISODES_OPEN — a season asked for beside its own episodes
    # ------------------------------------------------------------------
    beside: dict[tuple[int | None, int | None], list[int]] = {}
    for w in wanted_rows:
        season_key = (w["followed_id"], w["season"])
        if (
            w["kind"] == "episode"
            and w["status"] in _WAITING_STATUSES
            and w["grabbed_hash"] is None
            and w["last_grab_reason"] not in HOLD_REASONS
            and season_key in open_seasons
        ):
            beside.setdefault(season_key, []).append(w["id"])
    for (followed_id, season), episode_ids in beside.items():
        anomalies.append(
            Anomaly(
                rule="SEASON_AND_EPISODES_OPEN",
                title=_title_of(followed_id),
                kind="season",
                season=season,
                episode=None,
                wanted_ids=[open_seasons[followed_id, season], *episode_ids],
                followed_id=followed_id,
                explanation=f"season {season} is asked for and so are {len(episode_ids)} of its episodes "
                "— the season should have absorbed them",
            )
        )

    # ------------------------------------------------------------------
    # Rules 14-15 — the provenance spine: every grab must have a journey
    # ------------------------------------------------------------------
    # ``_grab_pass`` writes a ``staging_provenance`` row for every FOLLOW-DRIVEN grab,
    # which is exactly the population of ``wanted``. So the invariant is total: a wanted
    # row carrying a ``grabbed_hash`` HAS a spine row, and once that acquisition closes
    # ``done`` the row HAS reached ``dispatched``. Both halves were broken in silence
    # until 0.80.0 — the writes are advisory and swallow their errors — and the « Vue
    # d'ensemble » tile read 1 while dozens of items had landed.
    #
    # Two rules, two failure modes, never both on the same row:
    #   SPINE_ROW_MISSING     — the grab's write never landed (a rejected INSERT).
    #   SPINE_DISPATCH_MISSING — it landed but the journey stopped mid-pipeline
    #                            (the dispatch could not correlate the folder back).
    spine_status: dict[str, str | None] = {}
    try:
        for row in acquire_conn.execute("SELECT info_hash, status FROM staging_provenance"):
            spine_status[(row["info_hash"] or "").lower()] = row["status"]
    except sqlite3.Error:
        # A database predating migration 010 has no spine at all — skip both rules
        # rather than report every grab ever made as an anomaly.
        spine_status = {}
        spine_available = False
    else:
        spine_available = True

    #: The rows that are v0's still: v1 took no release for them and closed none; none in a database that predates the mark.
    carried_ids: set[int] = set()
    with contextlib.suppress(sqlite3.Error):
        carried_ids = {row["id"] for row in acquire_conn.execute("SELECT id FROM wanted WHERE carried = 1")}

    if spine_available:
        for w in wanted_rows:
            grabbed_hash = (w["grabbed_hash"] or "").lower()
            if not grabbed_hash:
                continue
            common = {
                "title": _title_of(w["followed_id"]),
                "kind": w["kind"],
                "season": w["season"],
                "episode": w["episode"],
                "wanted_ids": [w["id"]],
                "followed_id": w["followed_id"],
            }
            if grabbed_hash not in spine_status and w["id"] in carried_ids and w["id"] not in open_wanted_ids:
                anomalies.append(
                    Anomaly(
                        rule="SPINE_ROW_MISSING",
                        severity="info",
                        explanation=f"closed under v0 ('{w['status']}'), carried without its journey: the take-over "
                        "leaves v0's filed journeys behind, by design",
                        **common,
                    )
                )
            elif grabbed_hash not in spine_status:
                anomalies.append(
                    Anomaly(
                        rule="SPINE_ROW_MISSING",
                        explanation=f"grabbed_hash {grabbed_hash[:12]}… has no staging_provenance row — "
                        "the grab's provenance write never landed (advisory writes swallow their "
                        "errors, so a rejected INSERT is invisible without this rule)",
                        **common,
                    )
                )
            elif w["status"] == "done" and spine_status[grabbed_hash] not in ("dispatched", "reconciled"):
                anomalies.append(
                    Anomaly(
                        rule="SPINE_DISPATCH_MISSING",
                        explanation=f"the acquisition closed 'done' but its spine row is "
                        f"'{spine_status[grabbed_hash]}' — the journey never reached the "
                        "library, so « Dispatchés » under-counts it (§13)",
                        **common,
                    )
                )

    # ------------------------------------------------------------------
    # Rules 6-7 + 12-13 — per followed row
    # ------------------------------------------------------------------
    # Imported here, not at module scope, like ``load_config`` below: the
    # derivation lives in the application layer, whose package imports nothing
    # at import time, so the guard stays runnable as a plain CLI script.
    from personalscraper.app.acquisition.states import derive_follow_status  # noqa: PLC0415

    # Would the SHARED card derivation say « À jour » about a follow whose
    # aired catalog is empty? The question is ASKED, never assumed, with what
    # the card passes for such a follow: no aired count at all (``None``), never
    # a zero. Today the answer is « Non vérifié », which is true, and a follow
    # the detection has not read yet is only a note (SHOW_NO_CATALOG).
    # The two facts that split « À jour » from « Terminé » are pinned to the
    # values that CANNOT produce « Terminé » (nothing announced, no provider
    # verdict): this probe asks about the empty-catalog fallthrough, and a
    # « Terminé » answer would silence the guard for the wrong reason.
    empty_catalog_reads_up_to_date = (
        derive_follow_status(
            active=True,
            aired_count=None,
            to_grab_count=0,
            acquiring_count=0,
            pending_count=0,
            unverified_count=0,
            announced_count=0,
            series_status=None,
        )
        == "up_to_date"
    )

    vias: dict[int, set[str]] = {}
    for row in acquire_conn.execute("SELECT followed_id, via FROM acquisition_requester"):
        vias.setdefault(row["followed_id"], set()).add(row["via"])

    for fid, f in followed.items():
        asked_via = vias.get(fid)
        if f["removed_at"] is None and asked_via and (f["scope"] == _FOLLOW) != (_FOLLOW in asked_via):
            anomalies.append(
                Anomaly(
                    rule="SCOPE_VIA_MISMATCH",
                    title=f["title"],
                    kind=f["kind"],
                    season=None,
                    episode=None,
                    followed_id=fid,
                    explanation=f"scope='{f['scope']}' while its requesters asked via "
                    f"{', '.join(sorted(asked_via))} — its cards offer an act that does not match the follow",
                )
            )
        if f["replace_owned"]:
            orphan = _replacement_orphan(f, [w for w in wanted_rows if w["followed_id"] == fid], now)
            if orphan is not None:
                anomalies.append(
                    Anomaly(
                        rule="REPLACE_FLAG_ORPHAN",
                        title=f["title"],
                        kind=f["kind"],
                        season=None,
                        episode=None,
                        followed_id=fid,
                        explanation=orphan,
                    )
                )
        ref = _parse_ref(f["media_ref_json"])
        if ref == (None, None, None):
            anomalies.append(
                Anomaly(
                    rule="FOLLOW_NO_REF",
                    title=f["title"],
                    kind=f["kind"],
                    season=None,
                    episode=None,
                    followed_id=fid,
                    explanation="media_ref_json has no tvdb_id/tmdb_id/imdb_id — detect silently skips this follow",
                )
            )
        if f["active"] and f["kind"] == "show" and aired_count.get(fid, 0) == 0:
            anomalies.append(
                Anomaly(
                    rule="SHOW_NO_CATALOG",
                    title=f["title"],
                    kind=f["kind"],
                    season=None,
                    episode=None,
                    followed_id=fid,
                    explanation="active show follow the aired catalogue lists no episode of "
                    "(the detection has not read it yet)",
                    severity="info",
                )
            )
            # Rule 12 — the founding incident, made executable: Furious was
            # followed at 09:18, detect had last run at 03:00, and the card
            # declared « À jour » with three aired episodes missing. Priming
            # (phase 6) is supposed to fill the catalog at follow time, so an
            # active show still without one is a failure, not a note.
            if empty_catalog_reads_up_to_date:
                anomalies.append(
                    Anomaly(
                        rule="ACTIVE_A_JOUR_NO_CATALOG",
                        title=f["title"],
                        kind=f["kind"],
                        season=None,
                        episode=None,
                        followed_id=fid,
                        explanation="active show follow with an empty aired catalog — the shared card "
                        "derivation reads « À jour » on no knowledge at all (founding incident); "
                        "priming should have written the catalog at follow time",
                    )
                )

        # Rule 13 — a card with no poster is a card the operator has to read
        # instead of recognise. The provider exposes one; a NULL here means
        # the follow-time metadata fetch failed and was never retried.
        if f["active"] and f["poster_url"] is None:
            anomalies.append(
                Anomaly(
                    rule="FOLLOW_MISSING_POSTER",
                    title=f["title"],
                    kind=f["kind"],
                    season=None,
                    episode=None,
                    followed_id=fid,
                    explanation="active follow with poster_url NULL — its card renders without artwork "
                    "(the provider exposes one; the follow-time metadata fetch never landed)",
                    severity="warning",
                )
            )

    return anomalies


def _open_ro(path: str) -> sqlite3.Connection:
    """Open a SQLite database strictly read-only (URI ``mode=ro``).

    Args:
        path: Filesystem path to the database file.

    Returns:
        An open read-only connection with dict-style row access.
    """
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _never_filed(config: object, acquire_conn: sqlite3.Connection) -> set[str]:
    """Read which grabbed torrents of removed follows the arrival watch will never take, fail-soft.

    The reading of ``FollowService``'s own housekeeping, over the journeys opened read-only.

    Args:
        config: The loaded configuration.
        acquire_conn: Open connection to ``acquire.db``.

    Returns:
        The lowercase hashes; none when the client or the journeys cannot be read (announced on stderr).
    """
    from personalscraper.app.tunnels.facts import NeverTaken, SharedTorrentClient  # noqa: PLC0415
    from personalscraper.app.tunnels.repository import TunnelRepository  # noqa: PLC0415
    from personalscraper.core.sqlite import connect_read_only  # noqa: PLC0415
    from personalscraper.ingest.tracker import IngestTracker, tracker_file  # noqa: PLC0415

    grabbed_at = {
        (row[0] or "").lower(): int(row[1] or 0)
        for row in acquire_conn.execute(
            "SELECT w.grabbed_hash, s.grabbed_at FROM wanted w JOIN followed_series f ON f.id = w.followed_id "
            "LEFT JOIN staging_provenance s ON lower(s.info_hash) = lower(w.grabbed_hash) "
            "WHERE w.status IN (?, ?) AND w.grabbed_hash IS NOT NULL AND f.removed_at IS NOT NULL",
            _HOLDING_STATUSES,
        )
    }
    try:
        with closing(connect_read_only(config.app_db_path)) as conn:  # type: ignore[attr-defined]
            reading = NeverTaken(
                SharedTorrentClient(config.torrent).downloads_of,  # type: ignore[attr-defined]
                TunnelRepository(conn).by_hash,
                IngestTracker(tracker_file(config.paths.data_dir)).is_ingested,  # type: ignore[attr-defined]
            )(grabbed_at, grabbed_at)
            return set(reading.never_taken)
    except Exception as exc:  # noqa: BLE001 — fail-soft, as the hashes' read is
        print(f"⚠️  journeys or client unreadable ({exc}) — SKIPPING GRABBED_NEVER_FILED", file=sys.stderr)
        return set()


def _fetch_client_hashes(config: object) -> set[str] | None:
    """Fetch the torrent client's known info-hashes, fail-soft.

    Args:
        config: The loaded :class:`~personalscraper.conf.models.config.Config`
            (typed as object to keep the import surface of the core minimal).

    Returns:
        The lowercase hash set, or ``None`` when the client is unavailable
        (announced on stderr) — callers must then skip client-side checks.
    """
    from personalscraper.api.torrent._factory import build_active_torrent_client  # noqa: PLC0415

    try:
        client = build_active_torrent_client(config.torrent)  # type: ignore[attr-defined]
        return {h.lower() for h in client.get_all_hashes()}
    except Exception as exc:  # noqa: BLE001 — fail-soft: the guardrail must run without the client
        print(
            f"⚠️  torrent client unavailable ({exc}) — SKIPPING client checks (GRABBED_HASH_MISSING)",
            file=sys.stderr,
        )
        return None


class StoreUnreadable(Exception):
    """A store the check needs is not there, or is older than what it reads."""


def gather(config: object) -> tuple[list[Anomaly], bool]:
    """Read the environment's stores and its torrent client, and cross-check them.

    Args:
        config: The loaded :class:`~personalscraper.conf.models.config.Config`.

    Returns:
        The anomalies, and whether the torrent client answered: without it the client-side rules are skipped.

    Raises:
        StoreUnreadable: A store is not there, or ``acquire.db`` has no aired catalogue.
    """
    acquire_path = config.acquire.db_path  # type: ignore[attr-defined]
    indexer_path = config.indexer.db_path  # type: ignore[attr-defined]
    assert acquire_path is not None and indexer_path is not None  # auto-derived by Config
    for label, path in (("acquire.db", acquire_path), ("library.db", indexer_path)):
        if not path.exists():
            raise StoreUnreadable(f"{label} not found at {path}")

    client_hashes = _fetch_client_hashes(config)

    with closing(_open_ro(str(acquire_path))) as acquire_conn, closing(_open_ro(str(indexer_path))) as indexer_conn:
        # Rules 4 + 7 read the aired catalogue (acquire migration 062). A
        # read-only connection cannot migrate, so an out-of-date schema is itself
        # a loud finding — not a traceback.
        has_aired = acquire_conn.execute(
            "SELECT 1 FROM pragma_table_info('catalogue_show') WHERE name='undated_seasons'"
        ).fetchone()
        if has_aired is None:
            raise StoreUnreadable(
                f"acquire.db at {acquire_path} has no aired catalogue (schema < 62) — "
                "run any acquire command to apply migrations, then re-run this guardrail"
            )
        never_filed = _never_filed(config, acquire_conn) if client_hashes is not None else set()
        anomalies = collect_anomalies(acquire_conn, indexer_conn, client_hashes, never_filed)
    return anomalies, client_hashes is not None


def main() -> int:
    """Run the guardrail against the config-resolved databases.

    Returns:
        The number of counted anomalies (error + warning severities),
        capped at 255 so the process exit code can never wrap back to a
        false 0.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="Dump the anomaly list as JSON instead of human lines.")
    args = parser.parse_args()

    from personalscraper.conf.loader import load_config  # noqa: PLC0415

    try:
        anomalies, client_read = gather(load_config())
    except StoreUnreadable as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    counted = sum(1 for a in anomalies if a.counted)
    if args.json:
        print(json.dumps([asdict(a) for a in anomalies], indent=2, ensure_ascii=False))
    else:
        for a in anomalies:
            print(f"{_MARKERS.get(a.severity, '❓')} {a.line()}")
        tally = ", ".join(
            f"{sum(1 for a in anomalies if a.severity == level)} {level}" for level in ("error", "warning", "info")
        )
        skipped = "" if client_read else " (client checks SKIPPED)"
        print(f"\n{len(anomalies)} anomalies — {tally} ({counted} counted){skipped}.")
    return min(counted, 255)


if __name__ == "__main__":
    sys.exit(main())
