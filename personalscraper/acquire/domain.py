# personalscraper/acquire/domain.py
"""Frozen domain value objects for the acquisition lobe (RP3).

All objects are keyed on ``core.identity.MediaRef`` (tvdb_id primary).
QualityProfile + source-criteria are deferred to RP3a; the columns are
present in the schema as nullable JSON passthroughs until then.

Import direction: core.identity + stdlib only (acquire/ must never import
indexer/, scraper/, or any triage package).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from enum import IntEnum
from typing import TYPE_CHECKING, Final, Literal

from personalscraper.acquire.ratio_cost import RatioCost
from personalscraper.acquire.refusals import SearchRefusals, WantedKind
from personalscraper.core.identity import MediaRef

if TYPE_CHECKING:
    from personalscraper.acquire.catalogue import CatalogueEpisode

#: Hex digits of a release's digest kept in its handle: 64 bits, far past a collision among the few
#: dozen candidates one row holds.
_HANDLE_DIGEST_LENGTH: Final = 16

#: Separates a handle's wanted row from its digest.
RELEASE_HANDLE_SEPARATOR: Final = ":"

WantedStatus = Literal[
    "pending",
    "searching",
    "available",
    "grabbed",
    "done",
    "abandoned",
    "absorbed",
    "fallback_episodes",
]
FollowKind = Literal["movie", "show"]
#: Why a ``followed_series`` row exists: ``"follow"`` (a standing follow, every row written before
#: migration 027) or ``"request"`` (a one-off request, DESIGN O-2 A).
FollowScope = Literal["follow", "request"]
#: How an account asked for a follow (``acquisition_requester.via``).
RequesterVia = Literal["follow", "request"]
#: What put a ``wanted`` row in the queue: a person's ask, or the engine's own rule.
WantedTrigger = Literal["manual", "automatic"]
#: Why a title is suggested, as the CODE the interface words: it resembles one the reader watched
#: (``viewed_suggestion``), one the library holds, or one an account follows (``suggestion.reason``); or the reader put
#: it on its Plex watchlist, which no row of the deck says (``app.db``'s ``plex_watchlist``); or it is popular now; or
#: it is a show of the library with a new season, which no row of the deck says either. ``for_you`` is what
#: ``similar_to_viewed`` reads for who may not see viewings: no row says it.
SuggestionReason = Literal[
    "similar_to_viewed",
    "similar_to_owned",
    "similar_to_followed",
    "on_plex_watchlist",
    "popular_now",
    "new_season",
    "for_you",
]
#: How the last suggestions refresh's ask of one recommendation source ended (``suggestion_source.outcome``):
#: a call answered; none answered and one was refused (401, 403); none answered and none was refused (an outage).
SourceOutcome = Literal["answered", "refused", "unreachable"]

#: Why a seed obligation is met: the seed-time floor (judged first) or the ratio floor.
SatisfiedBy = Literal["seedTime", "ratio"]

#: Why a seed obligation ended: an application gesture released it at the gesture, or the sweep saw its
#: torrent gone from the client.
ReleasedBy = Literal["removedHere", "goneFromClient"]

#: Why an owed seeding stopped: its torrent left the client (as :data:`ReleasedBy` says it), or its files left the disk.
BreachCause = Literal[ReleasedBy, "filesGone"]

#: Why a tracker is switched off by failure: its identifier was refused, or it stayed unreachable.
TrackerDisabledReason = Literal["identifierRefused", "unreachable"]

#: What an attempt on a cross-seed pair ends in.
CrossSeedOutcome = Literal["active", "error", "noMatch"]
#: The stored state of a cross-seed pair: an attempt's outcome, or stopped after it ran or was attempted.
CrossSeedPairState = Literal[CrossSeedOutcome, "stopped"]
#: Why a pair's candidate was refused or failed: the contract's closed list.
CrossSeedReason = Literal[
    "piece_length_mismatch",
    "file_list_mismatch",
    "root_name_mismatch",
    "v2_hybrid",
    "self_candidate",
    "fetch_failed",
    "verify_timeout",
    "recheck_failed",
    "magnet_not_supported",
    "parse_failed",
    "inject_failed",
    "obligation_write_failed",
    "creation_failed",
    "publish_failed",
]
#: How a pair got its candidate: found on the tracker, or created here and published there.
CrossSeedVia = Literal["search", "upload"]
#: Why a pair was stopped: the tracker's switch, a removal by the application, or its entry gone from the client.
CrossSeedStopCause = Literal["switch", "removed", "gone"]
#: How far a publication went. ``refused``: known not to be online, the tracker refused it, it stopped
#: before the sending, or its draft was deleted. ``draft``: the tracker keeps it, nothing is public.
#: ``draft_missing``: the draft left the tracker's list, published or deleted on the site.
CrossSeedPublicationState = Literal[
    "prepared", "sending", "unanswered", "refused", "sent", "listed", "draft", "draft_missing"
]
#: What was asked of a publication: that the tracker publish it, or keep it as a draft.
CrossSeedPublicationAct = Literal["publication", "draft"]
#: Why TorrentMate itself sent nothing to a tracker: the closed list of the upload's issues.
CrossSeedUploadIssue = Literal[
    "medium_unidentified",
    "correction_unfinished",
    "other_medium_named",
    "kind_unsupported",
    "category_unknown",
    "language_unknown",
    "quality_unknown",
    "audio_codec_unknown",
    "archive_files",
    "forbidden_source",
    "banned_team",
    "several_seasons",
    "file_too_large",
    "upload_key_missing",
    "tracker_unsupported",
    "sheet_changed",
    "rules_unread",
    "already_there",
    "conditions_changed",
    "interrupted",
    "drafts_full",
    "draft_there",
]

#: The ``failure_kind`` of a refusal of the tracker's identifier (HTTP 401/403, Torznab 100-102): the one
#: kind that counts toward ``TrackerHealthRow.auth_failures``.
TRACKER_FAILURE_AUTH: Final = "auth"
#: The ``stats_refusal`` of an account read refused for want of a right while the key itself is good (C411's key
#: without ``profile:read``): not an identifier refusal, so it counts toward no switch-off.
TRACKER_STATS_REFUSAL_SCOPE: Final = "scope"
#: The quality floors a requester can set, as vertical resolutions: 0 asks for every one, ``None`` follows the general
#: profile.
REQUESTER_FLOORS: frozenset[int] = frozenset({0, 720, 1080, 2160})

#: The ``wanted`` statuses that describe an acquisition still in flight — the
#: ONE definition of « open », so no reader can invent its own. ``done`` and
#: ``abandoned`` are deliberately absent: a closed row is history, not state,
#: and letting one speak for its episode is how two surfaces start disagreeing
#: about the same episode (acq-states phase 5).
OPEN_WANTED_STATUSES: frozenset[str] = frozenset({"pending", "searching", "available", "grabbed"})


#: The grab reason a person's named release leaves when it is no longer offered (K3 P9c, DESIGN O-14).
CHOSEN_RELEASE_GONE = "chosen_release_gone"
#: The grab reason a person's named release leaves when its grab ended any other way (an outage, a dead swarm,
#: an add failure, a cost limit that refuses it): the person's choice is still unmet, so the row is held as
#: for a gone release.
CHOSEN_RELEASE_FAILED = "chosen_release_failed"
#: The grab reason of a person's named release that is still offered and that the size ceiling of what is
#: asked refuses (``acquire/cost_limits.py``): it is not gone, the configuration forbids it. The row is held
#: as for any pick that was not taken, and keeps THIS reason: the screens say which limit refused the pick.
CHOSEN_RELEASE_OVER_SIZE = "chosen_release_over_size"
#: The same for a release its tracker, listed freeleech-only (``acquire.freeleech_only_trackers``), does not
#: state freeleech.
CHOSEN_RELEASE_NOT_FREELEECH = "chosen_release_not_freeleech"
#: The same for a release still offered to a replacement that is no better than the copy in place: scored no
#: higher, or the very release that copy was filed from, on another tracker.
CHOSEN_RELEASE_NOT_BETTER = "chosen_release_not_better"
#: The same for a release still offered that the acquisition's quality profile no longer accepts: its floor, its
#: audio or its own override changed since the release was listed.
CHOSEN_RELEASE_OFF_PROFILE = "chosen_release_off_profile"
#: The two reasons of a pick a cost limit refused: the cause is the configuration's, and it is said on screen.
COST_HOLD_REASONS: frozenset[str] = frozenset({CHOSEN_RELEASE_OVER_SIZE, CHOSEN_RELEASE_NOT_FREELEECH})
#: The reasons that HOLD a row (DESIGN O-14: « c'est moi qui dois refaire ce choix, donc on attend »). The
#: engine's own pick never stands in for a held row; only a person's new pick that is grabbed clears the hold
#: (``mark_grabbed``). A claim and a later failure keep it (``claim_for_grab``, ``record_grab_failure``).
HOLD_REASONS: frozenset[str] = (
    frozenset({CHOSEN_RELEASE_GONE, CHOSEN_RELEASE_FAILED, CHOSEN_RELEASE_NOT_BETTER, CHOSEN_RELEASE_OFF_PROFILE})
    | COST_HOLD_REASONS
)

#: What each hold says of the pick, as the reads serve it (the contract's ``HeldPick``).
_HELD_PICK: dict[str, str] = {
    CHOSEN_RELEASE_GONE: "gone",
    CHOSEN_RELEASE_FAILED: "failed",
    CHOSEN_RELEASE_OVER_SIZE: "over_size",
    CHOSEN_RELEASE_NOT_FREELEECH: "not_freeleech",
    CHOSEN_RELEASE_NOT_BETTER: "not_better",
    CHOSEN_RELEASE_OFF_PROFILE: "off_profile",
}


def takes_a_pick(row: WantedItem) -> bool:
    """Tell whether a person can pick a release for a row: one found takeable, or one kept for their choice.

    A search whose releases all leave a doubt only a person can lift (``refusals.PICK_CAUSES``) puts its row back in
    the queue, so the engine goes on looking, and keeps the releases for the pick list.

    Args:
        row: The wanted row.

    Returns:
        ``True`` when a pick of one of its stored releases can be asked.
    """
    refusals = row.last_search_refusals
    return row.status == "available" or (row.status == "pending" and refusals is not None and refusals.leaves_a_pick)


def held_pick_of(grab_reason: str | None) -> str | None:
    """Say why the release a person picked was not taken, from the reason its grab left on the row.

    Args:
        grab_reason: The row's ``last_grab_reason``.

    Returns:
        ``gone`` (no longer offered), ``failed`` (its grab ended another way), ``over_size`` (the size
        ceiling refuses it), ``not_freeleech`` (its tracker is listed freeleech-only), ``not_better`` (no
        better than the copy it would replace) or ``off_profile`` (the acquisition's profile refuses it
        now); ``None`` when the reason is no hold.
    """
    return None if grab_reason is None else _HELD_PICK.get(grab_reason)


#: The reason the reconciliation leaves on a row whose torrent left the client before the library held it.
TORRENT_GONE = "torrent_gone"
#: The reason the reswitch leaves on a row whose stalled download it removed to take another release.
DOWNLOAD_SWITCHED = "download_switched"

#: What each reason of a grab that took nothing, or of a download that ended before its time, says on screen
#: (the contract's ``GrabFailure``). A person's held pick has its own words (:data:`_HELD_PICK`).
_GRAB_FAILURE: dict[str, str] = {
    "fetch_failed": "fetch_failed",
    "add_failed": "client_refused",
    "no_torrent_client": "client_refused",
    "tracker_auth": "key_refused",
    "shared_hash": "already_in_client",
    "sandbox_hash": "already_in_client",
    "ratio_hash": "already_in_client",
    "hash_underivable": "unverifiable",
    "scope_unverifiable": "unverifiable",
    "no_seeders": "no_seeders",
    "circuit_open": "trackers_silent",
    "search_api_error": "trackers_silent",
    "trackers_unavailable": "trackers_silent",
    "trackers_degraded": "trackers_silent",
    TORRENT_GONE: "gone_from_client",
    DOWNLOAD_SWITCHED: "switched",
}


def grab_failure_of(grab_reason: str | None) -> str | None:
    """Say why a request still waits after a grab, from the reason left on its row.

    Args:
        grab_reason: The row's last grab reason, when nothing searched it since.

    Returns:
        The word the reads serve; ``failed`` for a reason no word is written for (said, never silent);
        ``None`` when the grab left none, or when it is the hold of a person's pick.
    """
    if grab_reason is None or grab_reason in HOLD_REASONS:
        return None
    return _GRAB_FAILURE.get(grab_reason, "failed")


#: What begins the name of a release with no hash.
_UNHASHABLE = "nohash:"


def unhashable_token(provider: str, tracker_id: str) -> str:
    """Name a release with no hash at all in a row's ``tried_hashes`` ([reading of torrent-mate#1527]).

    A release whose tracker publishes no hash and whose payload yields none was answered
    ``hash_underivable`` at every pass, its payload fetched again each time: there was no hash
    to remember it by. Its tracker and the tracker's own id name it instead.

    Args:
        provider: The tracker offering the release.
        tracker_id: The tracker's own id of the release.

    Returns:
        The token, lower-case as ``tried_hashes`` stores its entries; never a hash's shape.
    """
    return f"{_UNHASHABLE}{provider}:{tracker_id}".lower()


def is_unhashable_token(tried: str) -> bool:
    """Tell a release named by its tracker's id (:func:`unhashable_token`) from an info-hash.

    Args:
        tried: One entry of a row's ``tried_hashes``.

    Returns:
        Whether it is such a token.
    """
    return tried.startswith(_UNHASHABLE)


def release_handle(wanted_id: int, *, provider: str, title: str, info_hash: str | None, size_bytes: int) -> str:
    """Name one release found for one wanted row: the handle a person picks it by, and the grab takes it by.

    ``<wantedId>:<digest>``: the row, so the grab finds where the choice was made without reading
    every row; and a digest of what the release IS (its tracker, title, hash and size), never of
    its rank. A search that offers the same release again gives the same handle; another release
    gives another, even one published under the very same name.

    Args:
        wanted_id: The wanted row the release was found for.
        provider: The tracker that offers it.
        title: Its name as the tracker publishes it.
        info_hash: Its torrent info-hash, ``None`` when the tracker gives none.
        size_bytes: Its size.

    Returns:
        The handle.
    """
    identity = "\x1f".join((provider, title, info_hash or "", str(size_bytes)))
    digest = hashlib.sha256(identity.encode()).hexdigest()[:_HANDLE_DIGEST_LENGTH]
    return f"{wanted_id}{RELEASE_HANDLE_SEPARATOR}{digest}"


@dataclass(frozen=True)
class FollowedSeries:
    """A TV series or movie the user wants to automatically acquire.

    Attributes:
        media_ref: Provider-ID key (tvdb_id primary).
        title: Human-readable title (for logging/display).
        active: Whether this series is actively searched.
        added_at: Unix epoch seconds when the series was followed.
        quality_profile_json: Nullable JSON string; rich profile = RP3a.
        cadence_json: Nullable JSON string; RP9/D2.
        kind: ``"show"`` (default — every legacy row) or ``"movie"``. Drives
            the §5 film lifecycle: a movie follow produces ONE
            ``WantedItem(kind="movie")`` at detect time and is auto-unfollowed
            once the acquired file is dispatched; a show follow produces
            per-episode items and is never auto-removed.
        id: SQLite rowid — populated by ``find_by_ref()`` / ``list_active()`` /
            ``list_all()`` / ``get()``; ``None`` for an as-yet-unpersisted item.
            The follow CLI needs it to call ``set_active`` (Follow D1).
        year: Release year of the followed media, or ``None``. Used by the grab
            to disambiguate an ambiguous title — a movie query « Wicker » returns
            every « Wicker* » film, so the year narrows the search AND lets a
            ``filter_to_movie`` identity filter drop the wrong-year releases
            (the Wicker wrong-movie bug, §5/§7). Populated only by SELECTs that
            fetch the ``year`` column (decoded defensively); other reads leave it
            ``None``.
    """

    media_ref: MediaRef
    title: str
    added_at: int
    active: bool = True
    quality_profile_json: str | None = None
    cadence_json: str | None = None
    kind: FollowKind = "show"
    id: int | None = None
    year: int | None = None
    #: The provider's ORIGINAL-language title (TMDB ``original_title``), or
    #: ``None`` when not resolved yet. Releases are commonly named in the
    #: original language while the follow carries the localized display title
    #: (« Avant d'aller dormir » vs `Before.I.Go.To.Sleep.2014...`), so the
    #: movie identity filter matches against BOTH (#435). Stored verbatim even
    #: when equal to ``title`` — non-NULL means « healed », which stops the
    #: detect-pass backfill from refetching. Populated only by SELECTs that
    #: fetch the column (decoded defensively, like ``year``).
    original_title: str | None = None
    #: The medium's original language, its provider code folded to two letters
    #: (``fr``), ``und`` when the provider answered with none, ``None`` while the
    #: detect-pass backfill has not healed the row (row 857). The acquisition
    #: takes an untagged release only when it is ``fr``: ``und`` and ``None``
    #: refuse it. Populated only by SELECTs that fetch the column.
    original_language: str | None = None
    #: Unix epoch seconds of the detect back-fill's last attempt to heal this row's original title
    #: or language (success or failure), ``None`` while it was never tried. The back-fill takes the
    #: never-tried rows first, then the longest-untried, so a row that fails for good cannot starve
    #: those behind it. Populated only by :meth:`list_active` and :meth:`list_requests`, the two
    #: readers the back-fill is fed from.
    original_backfill_attempted_at: int | None = None
    #: The operator authorised REPLACING a copy already in the library (§5).
    #: Detect honours it once — without it, a film already owned is closed on
    #: sight and the replacement the UI promised never runs. Cleared as soon as
    #: the wanted row exists.
    replace_owned: bool = False
    #: ``"follow"`` (every row written before migration 027) or ``"request"``: a one-off
    #: request is a ``followed_series`` row with this scope (DESIGN O-2 A). Populated by
    #: every ``followed_series`` reader; no writer sets it yet.
    scope: FollowScope = "follow"
    #: Unix epoch seconds when the last requester left, ``None`` while the follow stands.
    removed_at: int | None = None

    def __post_init__(self) -> None:
        """Validate the kind and scope literals.

        Raises:
            ValueError: If ``kind`` is not ``"movie"`` or ``"show"``, or ``scope`` is not
                ``"follow"`` or ``"request"``.
        """
        if self.kind not in ("movie", "show"):
            raise ValueError(f'Invalid FollowedSeries.kind={self.kind!r}; must be "movie" or "show"')
        if self.scope not in ("follow", "request"):
            raise ValueError(f'Invalid FollowedSeries.scope={self.scope!r}; must be "follow" or "request"')

    @property
    def shown_title(self) -> str:
        """What the medium is called where a person reads it: never blank, an old follow holding no title.

        Returns:
            Its title, else its original one, else its id at its provider (``tvdb:81189``).
        """
        return self.title.strip() or (self.original_title or "").strip() or self.media_ref.name

    @property
    def is_following(self) -> bool:
        """Whether this row is a standing follow: active, of scope ``follow`` and not removed.

        A one-off request row (DESIGN O-2 A) or a removed row is not a follow even when its
        ``active`` flag reads true, so a caller asking « is this medium followed? » reads
        this and never ``active`` alone.

        Returns:
            ``True`` for a standing follow.
        """
        return self.active and self.scope == "follow" and self.removed_at is None


@dataclass(frozen=True)
class AiredEpisode:
    """A TV episode with a KNOWN air date — aired OR announced (episode-states D1).

    Emitted by :func:`~personalscraper.acquire.airing.poll_known` (all known
    dates). Only episodes with NO
    parseable date (unscheduled / TBA / malformed) are excluded. The name is kept
    (a rename would be pure churn); ``air_date`` carries the aired-vs-future
    distinction, compared against ``today`` by the caller.

    Attributes:
        media_ref: Provider-ID key of the parent followed series (tvdb_id primary).
        season: Season number (1-based; specials / season 0 are excluded by the poller).
        episode: Episode number within the season.
        air_date: The parsed air-date (always a real :class:`datetime.date`); may
            be in the future for an announced episode.
        title: Episode title for display/logging; empty string when the provider
            did not supply one.
    """

    media_ref: MediaRef
    season: int
    episode: int
    air_date: date | None
    title: str = ""

    def aired(self, today: date) -> bool:
        """Say whether it has aired.

        Args:
            today: The reference date.

        Returns:
            ``True`` too without a date: the poll keeps such an episode of a show that is over alone.
        """
        return self.air_date is None or has_aired(self.air_date, today)

    @property
    def said_date(self) -> str | None:
        """Its air date as text, ``None`` when the provider gives none."""
        return None if self.air_date is None else self.air_date.isoformat()


@dataclass(frozen=True)
class SeriesCatalog:
    """Everything ONE provider poll learned about one followed series.

    Emitted by :func:`~personalscraper.acquire.airing.poll_catalog`. It exists so
    the production status can reach the store without a second round of provider
    calls: the poll already fetches the series details to enumerate the seasons,
    and used to discard every field but the season list.

    Attributes:
        followed_id: The ``followed_series`` rowid this catalogue belongs to, or
            ``None`` for an unpersisted follow.
        media_ref: Provider-ID key of the series (tvdb_id primary).
        series_status: The provider's raw production status (TVDB « Continuing »
            / « Ended », TMDB « Returning Series » / « Ended » / « Canceled »),
            or ``None`` when the provider names none. ``None`` is IGNORANCE, not
            « still running » — the card never claims « Terminé » on it.
        episodes: Every episode with a known air date, futures included, and those without one that have aired
            (:func:`undated_aired_by`).
        unread_seasons: The seasons of the poll that could not be read, empty for a whole poll.
            The episodes are then a part of the show, and a show is read whole or not at all:
            detect withholds a partial catalogue from the cache, the enqueue and the season mint.
        undated_seasons: The seasons the provider lists an episode of with no air date, or no episode: which
            of them are not finished, :func:`seasons_on_a_break` says (row 706).
        listed: Every episode the poll read, those with no date included: what the catalogue keeps.
    """

    followed_id: int | None
    media_ref: MediaRef
    series_status: str | None
    episodes: list[AiredEpisode]
    unread_seasons: tuple[int, ...] = ()
    undated_seasons: tuple[int, ...] = ()
    listed: tuple[AiredEpisode, ...] = ()

    def __post_init__(self) -> None:
        """Keep ``listed`` a superset of ``episodes``: a poll that said nothing more listed exactly those."""
        if not self.listed:
            object.__setattr__(self, "listed", tuple(self.episodes))

    @property
    def complete(self) -> bool:
        """Whether every season of the poll was read."""
        return not self.unread_seasons


#: Provider production-status values that mean « no further episode will come ».
#: Compared case-folded, so TVDB's ``Ended`` and TMDB's ``Ended`` / ``Canceled``
#: all land here. Any other value — and ``None`` — means the series is NOT known
#: to be finished; see :func:`series_has_ended`.
SERIES_ENDED_STATUSES = frozenset({"ended", "canceled", "cancelled"})


def series_has_ended(series_status: str | None) -> bool:
    """Whether the provider POSITIVELY states the series is finished.

    The distinction « À jour » vs « Terminé » rests on this and nothing else,
    because the obvious alternative does not hold: an absence of announced
    episodes is not the end of a series. On 2026-08-09 « House of the Dragon »
    had zero future episodes in the catalogue while airing that very day — a
    rule reading « plus rien d'annoncé ⇒ terminé » would have declared a running
    series finished, the same shape of untruth as the founding « À jour » on
    zero knowledge.

    So silence is never a verdict here: ``None`` (never polled, or a provider
    that names no status) returns ``False``.

    Args:
        series_status: The provider's raw production-status string, or ``None``.

    Returns:
        ``True`` only when the provider names a terminal status.
    """
    if series_status is None:
        return False
    return series_status.strip().casefold() in SERIES_ENDED_STATUSES


def undated_aired_by(series_status: str | None, dates: Iterable[date | None]) -> date | None:
    """The day by which the episodes a show's catalogue gives no date for have aired.

    THE ONE RULE OF AN EPISODE WITH NO DATE, for the library's counts and for the follows alike: a show that has ended
    airs nothing more, so its catalogue forgot the date. Counted by dates alone, « T'choupi et Doudou » read « 1 aired,
    1 held, 100 % » with 65 held of 200. While an episode is still dated ahead, the show is not over whatever its
    status says; a show that runs, or whose status is unknown, is counted by dates.

    Args:
        series_status: The provider's raw production status, or ``None``.
        dates: The air dates its catalogue gives; ``None`` where it gives none.

    Returns:
        The last date the catalogue gives, ``date.min`` when it gives none at all; ``None`` for a show not ended:
        nothing then says that such an episode has aired.
    """
    if not series_has_ended(series_status):
        return None
    return max((one for one in dates if one is not None), default=date.min)


def seasons_on_a_break(undated_seasons: Iterable[int], series_status: str | None) -> frozenset[int]:
    """The seasons an episode with no date holds unfinished, among those whose dated episodes have all aired.

    AN ENDED SHOW HAS NONE: nothing more of it airs, so an episode its provider never dated is a hole in the
    catalogue, not a break. « Caméra Café », over since 2004, had seven seasons with one: none was ever asked
    whole, and its 472 dated episodes were asked one by one. The app reads such an episode the same way
    (:func:`~personalscraper.app.acquisition.states.season_ahead`).

    Args:
        undated_seasons: The seasons the provider lists with an episode of no date, or with none.
        series_status: The provider's raw production status, or ``None``.

    Returns:
        The seasons not finished yet.
    """
    return frozenset() if series_has_ended(series_status) else frozenset(undated_seasons)


def was_searched(last_search_at: int | None, last_search_outcome: str | None) -> bool:
    """Tell whether a search ever reached a request, from what its row keeps.

    A VERDICT IS A SEARCH MADE, dated or not: the reprise empties the date of a waiting request, so the next pass
    takes it at once, and keeps what v0's last search concluded. An empty date alone says « due now ».

    Args:
        last_search_at: When it was last searched, as its row keeps it.
        last_search_outcome: What that search concluded, as its row keeps it.

    Returns:
        ``True`` when either is kept.
    """
    return last_search_at is not None or last_search_outcome is not None


@dataclass(frozen=True)
class SeasonReason:
    """Why the engine asked a season whole, recorded the instant it did (``wanted.season_reason_json``, migration 060).

    Attributes:
        episodes: The episodes whose own searches found nothing to take, in order.
        aired: How many episodes the season has.
        held: How many of them the library held.
    """

    episodes: tuple[int, ...]
    aired: int
    held: int

    def to_json(self) -> str:
        """Serialise the reason for its column.

        Returns:
            The JSON object.
        """
        return json.dumps({"episodes": self.episodes, "aired": self.aired, "held": self.held})

    @classmethod
    def from_json(cls, blob: str | None) -> SeasonReason | None:
        """Read the reason back from its column.

        Args:
            blob: The JSON object, or ``None``.

        Returns:
            The reason; ``None`` when none was recorded.
        """
        if blob is None:
            return None
        read = json.loads(blob)
        return cls(tuple(read["episodes"]), read["aired"], read["held"])


@dataclass(frozen=True)
class WantedItem:
    """A specific episode or movie the acquisition engine wants to grab.

    Attributes:
        media_ref: Provider-ID key.
        kind: ``"movie"`` or ``"episode"``.
        status: Current acquisition state.
        enqueued_at: Unix epoch seconds when the item was enqueued.
        followed_id: The ``followed_series`` rowid the row belongs to. Required since migration 038: a
            follow is never deleted under its rows (it is marked removed), so no row is left without one.
        season: Season number (episodes only).
        episode: Episode number (episodes only).
        criteria_json: Nullable JSON for search criteria (RP3a).
        last_search_at: Unix epoch seconds of last search attempt.
        attempts: Number of searches that CONCLUDED for this row: ``claim_for_search`` adds one, an
            inconclusive search refunds it, and a grab claim (``claim_for_grab``) adds none, since
            a grab is no search. It is the count the season escalation reads, and the grab pass
            applies no cap to it.
        id: SQLite rowid — populated by ``list_pending()`` / ``get()`` /
            ``list_stale_searching()``; ``None`` for an as-yet-unpersisted item.
            The acquisition service needs it to call ``claim_for_search`` /
            ``mark_grabbed`` / ``set_status`` (RP5b, was a blocking gap).
        grabbed_hash: Torrent info-hash of the release this row is committed to.
            Written in TWO phases (D2): ``record_grab_intent`` reserves it
            BEFORE the orchestrator's ``add()`` (the row still reads
            'searching' — an intention), and ``mark_grabbed`` /
            ``confirm_grab_intent`` promotes the row to 'grabbed' afterwards.

            The idempotence guard consults this hash rather than the status
            alone, so once it is set no later pass can re-grab or re-emit —
            including a row left at 'searching' by a crash anywhere in the
            add→confirm window. Such a row is never reclaimed by the stale
            sweep (that would add a second torrent); the reconciliation replays
            it against the torrent client: present ⇒ confirmed 'grabbed' with
            its seed obligation recorded, absent ⇒ hash cleared and the row is
            searchable again.

            A grab that FAILS rather than crashing releases the reservation
            itself, on the way out (``clear_grab_intent``, called for every
            non-success disposition before the status write). That path must
            not lean on the reconciliation: it decides nothing without a
            reachable torrent client, and an unreachable client is the very
            thing that makes ``add()`` fail. A row whose hash outlived its
            failed add is reachable by NOTHING — not the stale sweep (it
            refuses a hash-carrying row), not the grab pass (the guard above),
            not the search pass ('searching' is not 'pending'), not even the
            cadence cutoff (the gate skips out before the age check).

            So the hash always points at a torrent that was really handed to
            the client, and neither a crash nor a failed add can strand an
            orphan or swap the chosen release. ``None`` until a grab commits.
        last_search_outcome: Named issue of the last search pass
            (``no_candidates``, ``all_filtered``, ``trackers_unavailable``,
            ``available``, …). ``None`` means never searched — the honest
            default for pre-existing rows and freshly-enqueued items: we
            genuinely do not know. Distinguishing ``None`` from a real outcome
            is what prevents a tracker outage from reading as « À jour ».
        last_search_found: Count of TAKEABLE candidates — survivors of the
            exact-episode filter, the hard profile filters and the
            ``min_seeders`` floor — at the time of the last concluded search.
            ``None`` when the search did NOT conclude (outage, open circuit,
            dead swarm): zero would falsely claim « I looked, there is
            nothing », which is the lie of the Furious incident (DESIGN §1).
            ``None`` is also the default for never-searched rows.
        tried_hashes: Lowercase info-hashes of releases already grabbed-and-failed
            for this item (dead swarm / broken payload). The auto-reswitch
            (reswitch #342) appends the stalled hash before requeueing, and the
            next search ranks EXCLUDING these so it never loops back to a known
            dead release. Empty tuple = none tried (the default for pre-existing
            rows and the ordinary first grab). Populated only by SELECTs that
            fetch ``tried_hashes_json``; other reads leave it empty.
        removed_hashes: Those of :attr:`tried_hashes` whose torrent, or files, were removed rather than failed; read
            from the same column.
        last_search_refusals: What the last concluded search found and which profile
            demand refused it (row 857), or ``None``: never searched, a search that did
            not conclude, or a row read by a SELECT that does not fetch the column.
        outage_streak: How many searches in a row an outage ended (a tracker did not answer), the last
            one included; ``0`` once every tracker answered, and for a row read by a SELECT that does
            not read the column. It bounds the retries the cadence grants after an outage
            (:data:`personalscraper.acquire.cadence.MAX_OUTAGE_RETRIES`).
        carried: The row was written by the reprise from v0's store, with the status v0 left it in; v1 taking
            a release for it, or closing it with one, ends that. A closed row v0 left stands for what it closed
            whatever the library holds: v0's history is not judged against v1's index, so the switchover asks
            again nothing v0 had ended. ``False`` for every row v1 writes, and for a row read by a SELECT that does not
            read the column.
        season_reason: Why the engine asked this season whole, ``None`` for any other row, and for a row read by a
            SELECT that leaves the column out.
        trigger: Whose request it is: ``"manual"`` (a person's, an engine's row they asked since included) or
            ``"automatic"`` (detect, the search conversions). ``None`` is an honest
            "unknown": every row written before migration 027, and v0's frozen season
            route, which writes none.
    """

    media_ref: MediaRef
    kind: WantedKind
    status: WantedStatus
    enqueued_at: int
    followed_id: int
    season: int | None = None
    episode: int | None = None
    criteria_json: str | None = None
    last_search_at: int | None = None
    attempts: int = 0
    id: int | None = None
    grabbed_hash: str | None = None
    last_search_outcome: str | None = None
    last_search_found: int | None = None
    tried_hashes: tuple[str, ...] = ()
    removed_hashes: tuple[str, ...] = ()
    absorbed_by: int | None = None
    trigger: WantedTrigger | None = None
    last_search_refusals: SearchRefusals | None = None
    outage_streak: int = 0
    carried: bool = False
    season_reason: SeasonReason | None = None

    def __post_init__(self) -> None:
        """Validate kind, status and trigger values.

        Raises:
            ValueError: If kind, status or trigger is not a valid literal.
        """
        valid_kinds: tuple[str, ...] = ("movie", "episode", "season")
        valid_statuses: tuple[str, ...] = (
            "pending",
            "searching",
            "available",
            "grabbed",
            "done",
            "abandoned",
            "absorbed",
            "fallback_episodes",
        )
        if self.kind not in valid_kinds:
            raise ValueError(f"Invalid WantedItem.kind={self.kind!r}; must be one of {valid_kinds}")
        if self.status not in valid_statuses:
            raise ValueError(f"Invalid WantedItem.status={self.status!r}; must be one of {valid_statuses}")
        if self.trigger not in (None, "manual", "automatic"):
            raise ValueError(f'Invalid WantedItem.trigger={self.trigger!r}; must be "manual", "automatic" or None')

    @property
    def searched(self) -> bool:
        """Whether a search ever reached the row (:func:`was_searched`)."""
        return was_searched(self.last_search_at, self.last_search_outcome)


#: The rule that meets a seed obligation (migration 041): seed time or ratio, seed time alone, or not known —
#: a tracker whose rules are not written (operator ruling O-3 B), which nothing meets.
SeedRuleName = Literal["time_or_ratio", "time_only", "unknown"]


@dataclass(frozen=True)
class SeedObligation:
    """A seed obligation created when a torrent payload is dispatched.

    The deletion authority consults this table before permitting any deletion
    of a dispatched path.

    Attributes:
        info_hash: Torrent info-hash (hex string).
        source_tracker: Tracker name string (e.g. ``"c411"``).
        min_seed_time_s: Minimum seed time in seconds (snapshot from TrackerEconomyConfig).
        min_ratio: Minimum ratio (snapshot).
        added_at: Unix epoch seconds when obligation was recorded.
        dispatched_path: Absolute path of the dispatched media (set after move).
        satisfied_at: Unix epoch seconds when obligation was satisfied (nullable).
        breached_at: Unix epoch seconds when obligation was breached (nullable).
        released_at: Unix epoch seconds when tracker released the obligation (nullable).
        id: ``seed_obligation`` row id, set on rows read back from the store and
            ``None`` on a not-yet-stored obligation.
        absent_since: Unix epoch seconds of the first sweep that did not find the
            torrent in the client (nullable); cleared when the torrent is seen again.
        cross_seed_of: For a cross-seed copy, the hash of the torrent it was cross-seeded from; ``None``
            for every other obligation. Written at insert; the store's reads do not carry it yet.
        seed_rule: The rule that meets it, snapshotted at its writing like the floors
            (:data:`SeedRuleName`); ``None`` when it was not recorded (a row written before the rule was),
            read through ``acquire.obligations.rule_of``.
        satisfied_by: The arm the sweep stamped it met by; ``None`` when unmet, met before migration 029,
            or not read.
        observed_ratio: The torrent's own ratio at the last sweep that held it (nullable).
        observed_seed_time_s: The torrent's own seed time at that sweep (nullable).
        observed_at: When that sweep read them (nullable): no read, or a row the reprise carried.
        seeding_since: The instant its torrent's seeding is counted from (nullable): written once, by the
            first sweep that read it seeding, as that sweep's instant minus the seed time read. The one
            deadline is this plus the binding seed time (``acquire.obligations.deadline_of``).
    """

    info_hash: str
    source_tracker: str
    min_seed_time_s: int
    min_ratio: float
    added_at: int
    dispatched_path: str | None = None
    satisfied_at: int | None = None
    breached_at: int | None = None
    released_at: int | None = None
    id: int | None = None
    absent_since: int | None = None
    cross_seed_of: str | None = None
    seed_rule: SeedRuleName | None = None
    satisfied_by: SatisfiedBy | None = None
    observed_ratio: float | None = None
    observed_seed_time_s: int | None = None
    observed_at: int | None = None
    seeding_since: int | None = None

    def __post_init__(self) -> None:
        """Enforce the non-negativity invariant on the seed-obligation floors.

        A negative ``min_seed_time_s`` would make
        ``seed_time_elapsed >= obligation.min_seed_time_s`` trivially true in
        :meth:`DeleteAuthority.may_delete`, silently passing the HnR guard for a
        live seed (T1). A negative ``min_ratio`` is likewise nonsensical. Both
        are snapshots from a TrackerEconomyConfig, so a negative value here is a
        programming error worth surfacing at construction.

        Raises:
            ValueError: If ``min_seed_time_s`` or ``min_ratio`` is negative.
        """
        if self.min_seed_time_s < 0:
            raise ValueError(f"SeedObligation.min_seed_time_s must be >= 0; got {self.min_seed_time_s}")
        if self.min_ratio < 0:
            raise ValueError(f"SeedObligation.min_ratio must be >= 0; got {self.min_ratio}")


@dataclass(frozen=True)
class ObligationRecord:
    """A ``seed_obligation`` row with every fact it holds, as the obligations read model needs it.

    Attributes:
        obligation: The obligation itself, ``cross_seed_of`` included.
        satisfied_by: Why it was met; ``None`` when unmet, or met before migration 029.
        released_by: How it ended; ``None`` while running, or released with no cause recorded.
        breach_seen_at: When the operator marked its breach seen (nullable).
        observed_ratio: The torrent's own ratio at the last sweep (nullable).
        observed_seed_time_s: The torrent's own seed time at the last sweep (nullable).
    """

    obligation: SeedObligation
    satisfied_by: SatisfiedBy | None = None
    released_by: ReleasedBy | None = None
    breach_seen_at: int | None = None
    observed_ratio: float | None = None
    observed_seed_time_s: int | None = None


def follow_admits(season: int, air_date: date | None, aired_by: date | None, today: date) -> bool:
    """Whether an episode of the catalogue is listed by a follow of its show.

    The one admission rule: specials (season 0) never count and an episode with no known air date is left out
    (nothing to announce, nothing to search) unless its show is over (:func:`undated_aired_by`). Aired or
    announced is then said by :func:`has_aired`.

    Args:
        season: The episode's season number.
        air_date: Its air date, ``None`` when unknown.
        aired_by: The day its show's undated episodes had aired by; ``None`` when nothing says they have.
        today: The reference date.

    Returns:
        True when the follow lists it (aired or announced).
    """
    return season >= 1 and (air_date is not None or has_aired(aired_by, today))


def has_aired(day: date | None, today: date) -> bool:
    """THE ONE COMPARISON of « aired »: whether a day has come.

    Args:
        day: The episode's air date, or the day its show's undated episodes had aired by; ``None`` when nothing
            says when it airs.
        today: The reference date; an episode airing today has aired.

    Returns:
        Whether it has; ``False`` when nothing says so.
    """
    return day is not None and day <= today


def aired_of_season(
    episodes: Iterable[CatalogueEpisode], season: int, today: date | None = None
) -> list[CatalogueEpisode]:
    """Return the episodes of *season* that have AIRED, from a follow's catalogue (row 706).

    The catalogue holds the announced episodes beside the aired ones (the completeness shows them). The one
    rule of « the aired episodes of a season », for every reader that counts them, covers a pack by them
    or queues them.

    Args:
        episodes: The follow's catalogue (every season).
        season: The season.
        today: The day « aired » is judged against; the machine's day when ``None``.

    Returns:
        The aired episodes of the season, in the order given.
    """
    day = today or date.today()
    return [one for one in episodes if one.season == season and one.aired(day)]


@dataclass(frozen=True)
class FollowCard:
    """The card facts of a ``followed_series`` row the follow readers show, beside its identity.

    Attributes:
        poster_url: The poster's address the add path or the backfill stored, or ``None``.
        series_status: The provider's raw production status of a show (« Continuing »,
            « Ended »), or ``None`` when unknown or for a film.
        release_date: A film's release date as the provider gave it, ISO-8601 (``YYYY-MM-DD``);
            ``None`` when the provider names none, was never asked, or for a show.
        unreleased: The provider says the film is not released yet (its status is not « Released »).
        release_read_at: Unix epoch seconds of the provider's last answer about the film's release;
            ``None`` while it never answered.
    """

    poster_url: str | None
    series_status: str | None
    release_date: str | None = None
    unreleased: bool = False
    release_read_at: int | None = None


@dataclass(frozen=True)
class SetAsideMark:
    """An episode, or a whole season, of a followed show a person stopped waiting for.

    Attributes:
        followed_id: The follow's rowid.
        season: The season's number.
        episode: The episode's number; ``None`` for the whole season.
        set_aside_at: Unix epoch seconds of the act.
        account_id: Who asked, or ``None`` when not known.
    """

    followed_id: int
    season: int
    episode: int | None
    set_aside_at: int
    account_id: str | None = None


@dataclass(frozen=True)
class FollowRequester:
    """One account's ask for a follow (``acquisition_requester`` table).

    The engine never learns of rights: ``account_id`` is an opaque id, and the rules over
    requesters (what is in force, who may read) are the acquisition model's, not the store's.

    Attributes:
        followed_id: FK to the ``followed_series`` row asked for.
        account_id: The asking account, opaque to the engine.
        via: How the account asked: ``"follow"`` or ``"request"``.
        floor: The requester's own quality floor as a vertical resolution (720, 1080 or
            2160), ``None`` when none is set.
        paused: Whether this requester paused its ask.
        since: Unix epoch seconds when the account first asked.
    """

    followed_id: int
    account_id: str
    via: RequesterVia
    floor: int | None
    paused: bool
    since: int

    def __post_init__(self) -> None:
        """Validate the via and the floor before the CHECK constraints would.

        Raises:
            ValueError: If ``via`` is not ``"follow"`` or ``"request"``, or ``floor`` is
                neither ``None`` nor one of :data:`REQUESTER_FLOORS`.
        """
        if self.via not in ("follow", "request"):
            raise ValueError(f'Invalid FollowRequester.via={self.via!r}; must be "follow" or "request"')
        if self.floor is not None and self.floor not in REQUESTER_FLOORS:
            raise ValueError(
                f"Invalid FollowRequester.floor={self.floor!r}; must be None or one of {sorted(REQUESTER_FLOORS)}"
            )


@dataclass(frozen=True)
class WantedCandidate:
    """One ranked candidate a concluded search found for a wanted row (``wanted_candidate``).

    The set of a wanted row is replaced wholesale by its next concluded search. The row
    carries no ``wanted_id``: the set is read and written by the wanted row's id.

    Attributes:
        rank: Position in the ranked set, 1 the best; unique within a wanted row.
        provider: The tracker that offered the release.
        title: The release's title as the tracker published it.
        info_hash: The torrent info-hash, ``None`` when the tracker gave none.
        size_bytes: The release's size.
        seeders: The seeders when searched.
        resolution: The parsed resolution (``"1080p"``), ``None`` when unknown.
        source: The parsed source (``"WEB"``), ``None`` when unknown.
        language: The parsed language tag, ``None`` when unknown.
        score: The ranking score.
        season: The season the release numbers, ``None`` when it numbers none.
        episode: The episode the release numbers, ``None`` for a pack or none.
        searched_at: Unix epoch seconds of the concluded search that found it.
        freeleech: What its tracker said of it when searched: ``True`` free, ``False`` counted,
            ``None`` when the tracker did not say — and for a candidate stored before the
            fact was kept (migration 049). Unknown is never free.
        download_factor: The share of the size the tracker counts (0 freeleech, 0.5 silverleech, 1
            whole), ``None`` when it did not say, and for a counted candidate stored before the factor
            was kept (migration 054).
        first_for_cost: Why what it costs in ratio put it first, where the ranking alone put another:
            ``freeleech`` or ``tracker`` (migration 064); ``None`` when cost did not decide.
    """

    rank: int
    provider: str
    title: str
    info_hash: str | None
    size_bytes: int
    seeders: int
    resolution: str | None
    source: str | None
    language: str | None
    score: int
    season: int | None
    episode: int | None
    searched_at: int
    freeleech: bool | None = None
    download_factor: float | None = None
    first_for_cost: str | None = None

    @property
    def ratio_cost(self) -> RatioCost:
        """What taking it would add to the account's counted download.

        Returns:
            Its size and the factor its search read.
        """
        return RatioCost(self.size_bytes, self.download_factor)


@dataclass(frozen=True)
class SuggestionRow:
    """One title of the suggestions deck (``suggestion``, migration 028; ``details_at``, 045).

    The deck is replaced wholesale by each refresh; a title is in it once, by
    ``(provider, provider_id, kind)``.

    Attributes:
        provider: The provider that recommended the title (``"trakt"``, ``"tmdb"``…).
        provider_id: The title's id at that provider: a number, an IMDb id or a slug.
        kind: ``"movie"`` or ``"show"``.
        title: The provider's title.
        year: The release or first-air year, ``None`` when the provider gave none.
        rating: The provider's rating, ``None`` when the recommendation carried none.
        poster: The poster's address, ``None`` when the recommendation carried none.
        reason: Why it is suggested, as a code.
        seed_key: The title whose recommendation this is (``"tmdb:603"``, ``"imdb:tt0133093"``).
        also_seeds: The other titles that recommend it too: it stays while one of them, or ``seed_key``, is held
            or followed.
        refreshed_at: Unix epoch seconds of the refresh that wrote the row.
        id: The row's rising key (the deck's order and its cursor); ``None`` until persisted.
        external_ids: The other ids the provider gave the title beside ``provider_id``
            (``"imdb"`` / ``"tmdb"`` / ``"tvdb"`` → the id as text): a provider that names its titles
            by a slug is matched to the library and the follows by these. Empty when it gave none.
        details_at: Unix epoch seconds TMDB answered for the card's title (in the configured metadata
            language; a show's is TVDB's, migration 056) and poster (migration 045); ``None`` while not
            done, for the next refresh to take.
        rank: For a card a title the reader watched brought, its place among such cards, set at the read; ``None``
            on a card of the deck.
    """

    provider: str
    provider_id: str
    kind: FollowKind
    title: str
    year: int | None
    rating: float | None
    poster: str | None
    reason: SuggestionReason
    seed_key: str
    refreshed_at: int
    id: int | None = None
    external_ids: dict[str, str] = field(default_factory=dict)
    details_at: int | None = None
    also_seeds: tuple[str, ...] = ()
    rank: int | None = None


@dataclass(frozen=True)
class SourceOutcomeRow:
    """How the last refresh's ask of one recommendation source ended (``suggestion_source``, migration 044).

    Attributes:
        provider: The recommendation source (``"trakt"``).
        outcome: ``answered``, ``refused`` or ``unreachable``.
        http_status: The refusal's status (401, 403) for ``refused``; the last status an outage came with for
            ``unreachable``, ``None`` when none came (a timeout); ``None`` for ``answered``.
        asked_at: Unix epoch seconds of the refresh.
    """

    provider: str
    outcome: SourceOutcome
    http_status: int | None
    asked_at: int


@dataclass(frozen=True)
class TrackerObservation:
    """One reading of an account's figures, as the tracker published them (migration 029).

    Nothing is derived: a tracker whose client does not publish a figure leaves it ``None``. The one
    exception is C411's ratio, its site's formula over its own totals, applied by its client.

    Attributes:
        tracker: The tracker's name.
        observed_at: Unix epoch seconds of the reading (with ``tracker``, the row's key).
        uploaded_bytes: Bytes the account uploaded.
        downloaded_bytes: Bytes the account downloaded.
        ratio: The account's ratio; ``None`` when the tracker published volumes and no ratio (C411
            excepted, see above), or when the ratio is infinite.
        ratio_infinite: ``True`` when the tracker's ratio is infinite (draupnirr's ``null``, C411's
            total download of 0), as distinct from an absent one.
        bonus: The bonus-point balance, ``None`` when the tracker does not publish one.
        hnr_count: The hit-and-run count, ``None`` when the tracker does not publish one.
        bonus_per_hour: The points earned an hour, ``None`` when the tracker does not publish it.
        bonus_earned: The points ever earned, spent ones included, ``None`` when it does not publish them.
    """

    tracker: str
    observed_at: int
    uploaded_bytes: int
    downloaded_bytes: int
    ratio: float | None = None
    ratio_infinite: bool = False
    bonus: float | None = None
    hnr_count: int | None = None
    bonus_per_hour: float | None = None
    bonus_earned: float | None = None


@dataclass(frozen=True)
class TrackerDay:
    """What one tracker account moved during one calendar day in Europe/Paris (the tracker day table, migration 053).

    Folded from the readings (``app/trackers/ledger.py``) and kept once they are pruned.

    Attributes:
        tracker: The tracker's name.
        day: The day, ``YYYY-MM-DD`` (with ``tracker``, the row's key).
        first_at: Unix epoch seconds of the day's first reading.
        last_at: Unix epoch seconds of its last one.
        uploaded_bytes: The account's Upload counter at the last reading.
        downloaded_bytes: The account's Download counter at the last reading.
        uploaded_delta: Bytes uploaded during the day, ``None`` when no two readings measure any of it.
        downloaded_delta: Bytes downloaded during the day, ``None`` like the above.
        from_start: Whether the day is measured from its midnight on.
        restarted: Whether a counter went down during the day: the deltas leave that step out.
    """

    tracker: str
    day: str
    first_at: int
    last_at: int
    uploaded_bytes: int
    downloaded_bytes: int
    uploaded_delta: int | None
    downloaded_delta: int | None
    from_start: bool
    restarted: bool = False


@dataclass(frozen=True)
class TrackerHealthRow:
    """What the engine recorded of one tracker's health (the tracker health table, migration 029).

    Attributes:
        tracker: The tracker's name (the row's key).
        reachable: ``False`` from the first unanswered call, ``True`` again at the next answer.
        unreachable_since: Unix epoch seconds of the first unanswered call of the run, ``None`` while reachable.
        last_ok_at: When a call last succeeded, ``None`` when none did.
        last_failure_at: When a call last failed, kept as history after a success.
        failure_kind: The kind of that last failure (``"auth"``, ``"circuit"``, ``"timeout"``, ``"api"``…).
        auth_failures: How many identifier refusals ran consecutively (reset by a success).
        first_auth_failure_at: When that run of refusals began, ``None`` when there is none.
        disabled_reason: Why the engine switched the tracker off, ``None`` when it did not.
        disabled_message: The engine's message for that switch-off; a record for the log, never served.
        disabled_since: When the tracker was switched off.
        ratio_alerted_at: When the ratio alert was sent, ``None`` once the ratio recovered.
        updated_at: Unix epoch seconds of the last write to the row.
        stats_refusal: The kind the last account read failed with (``"scope"`` for a key without the right to the
            statistics, else ``"auth"``, ``"api"``, ``"circuit"``, ``"timeout"``…), ``None`` when it gave figures
            or none was made (migration 039).
    """

    tracker: str
    reachable: bool
    unreachable_since: int | None
    last_ok_at: int | None
    last_failure_at: int | None
    failure_kind: str | None
    auth_failures: int
    first_auth_failure_at: int | None
    disabled_reason: TrackerDisabledReason | None
    disabled_message: str | None
    disabled_since: int | None
    ratio_alerted_at: int | None
    updated_at: int
    stats_refusal: str | None = None


class CrossSeedWrite(IntEnum):
    """What writing a pair's outcome did; false when nothing was written."""

    HELD = 0
    WRITTEN = 1
    #: Written, and the pair entered a failure: it was not in one when the write replaced it.
    ENTERED_FAILURE = 2


@dataclass(frozen=True)
class SearchClaim:
    """The answer to a claim of one cross-seed search (K6 DESIGN § 2.4).

    With both fields at their default the search is counted and may go.

    Attributes:
        spent: No unit is left today; nothing was counted.
        wait_s: Seconds of the delay still to run before a claim can go; nothing was counted.
    """

    spent: bool = False
    wait_s: int = 0


@dataclass(frozen=True)
class CrossSeedPair:
    """What is stored of one (origin torrent, other tracker) pair (``cross_seed_pair``, migration 031).

    Attributes:
        source_hash: The origin's info-hash, lower case.
        tracker: The other tracker.
        state: The pair's state, ``None`` only while a first attempt is in progress.
        reason: The code of a failure or a mismatch.
        candidate: The candidate's release name on that tracker.
        via: How the pair got its candidate.
        at: Unix epoch seconds the state was taken (the injection, for a pair that ran).
        stopped_at: Unix epoch seconds of the stop.
        stop_cause: Why it was stopped.
        entry_hash: The cross-seed's own client entry, while active.
        attempt_hash: The info-hash of an injection in progress.
        attempt_at: Unix epoch seconds that injection began.
        absent_since: Unix epoch seconds the sweep first did not find the entry of a running pair that
            has no obligation of its own (migration 032).
        tracker_reason: The tracker's words on a refused publication (migration 033).
        upload_issue: Why TorrentMate sent nothing (migration 033).
        adopted: The running entry was already in the client, not injected by the engine: stopping the pair
            leaves it and its obligation (migration 034).
    """

    source_hash: str
    tracker: str
    state: CrossSeedPairState | None = None
    reason: CrossSeedReason | None = None
    candidate: str | None = None
    via: CrossSeedVia | None = None
    at: float | None = None
    stopped_at: float | None = None
    stop_cause: CrossSeedStopCause | None = None
    entry_hash: str | None = None
    attempt_hash: str | None = None
    attempt_at: float | None = None
    absent_since: float | None = None
    tracker_reason: str | None = None
    upload_issue: CrossSeedUploadIssue | None = None
    adopted: bool = False


@dataclass(frozen=True)
class CrossSeedPublication:
    """What is stored of one publication asked for a pair (``cross_seed_publication``, migrations 033 and 035).

    Attributes:
        source_hash: The origin's info-hash, lower case.
        tracker: The tracker published to.
        state: How far it went.
        sheet_digest: The digest of the sheet the person read.
        asked_by: The account that asked.
        prepared_at: Unix epoch seconds it was prepared.
        title: The release name sent, ``None`` when the origin could not be read.
        info_hash: The hash of the torrent built here, ``None`` until it is.
        site_hash: The hash the tracker gives it, ``info_hash`` again when it confirms ours.
        site_id: The tracker's identifier of the torrent.
        sent_at: Unix epoch seconds the sending was claimed; ``None`` while a draft, and on
            ``draft_missing`` when the draft was first not found.
        answered_at: Unix epoch seconds it was known accepted or refused.
        followed_at: Unix epoch seconds of the last question asked about it afterwards.
        act: What was asked.
        draft_id: The tracker's identifier of the draft, ``None`` when it never gave one.
        draft_at: Unix epoch seconds the draft was sent, ``None`` for what was never a draft.
    """

    source_hash: str
    tracker: str
    state: CrossSeedPublicationState
    sheet_digest: str
    asked_by: str
    prepared_at: float
    title: str | None = None
    info_hash: str | None = None
    site_hash: str | None = None
    site_id: str | None = None
    sent_at: float | None = None
    answered_at: float | None = None
    followed_at: float | None = None
    act: CrossSeedPublicationAct = "publication"
    draft_id: str | None = None
    draft_at: float | None = None


__all__ = [
    "RELEASE_HANDLE_SEPARATOR",
    "CHOSEN_RELEASE_FAILED",
    "CHOSEN_RELEASE_GONE",
    "COST_HOLD_REASONS",
    "CHOSEN_RELEASE_NOT_BETTER",
    "CHOSEN_RELEASE_OFF_PROFILE",
    "CHOSEN_RELEASE_NOT_FREELEECH",
    "CHOSEN_RELEASE_OVER_SIZE",
    "HOLD_REASONS",
    "takes_a_pick",
    "held_pick_of",
    "OPEN_WANTED_STATUSES",
    "REQUESTER_FLOORS",
    "TRACKER_FAILURE_AUTH",
    "TRACKER_STATS_REFUSAL_SCOPE",
    "AiredEpisode",
    "CrossSeedOutcome",
    "CrossSeedPair",
    "CrossSeedPairState",
    "CrossSeedPublication",
    "CrossSeedPublicationAct",
    "CrossSeedPublicationState",
    "CrossSeedReason",
    "CrossSeedStopCause",
    "CrossSeedUploadIssue",
    "CrossSeedVia",
    "CrossSeedWrite",
    "FollowRequester",
    "FollowScope",
    "FollowedSeries",
    "ObligationRecord",
    "ReleasedBy",
    "RequesterVia",
    "SatisfiedBy",
    "SearchClaim",
    "SeedObligation",
    "SetAsideMark",
    "SourceOutcome",
    "SourceOutcomeRow",
    "SuggestionReason",
    "SuggestionRow",
    "TrackerDisabledReason",
    "TrackerHealthRow",
    "TrackerDay",
    "TrackerObservation",
    "WantedCandidate",
    "WantedItem",
    "was_searched",
    "WantedKind",
    "WantedStatus",
    "WantedTrigger",
    "release_handle",
]
