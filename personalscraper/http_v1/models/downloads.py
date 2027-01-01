"""The downloads' and obligations' bodies: the contract's ``Download``, ``Obligation`` and the removal's.

A field the contract requires is always served, ``null`` included; no figure is computed here.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import WithJsonSchema

from personalscraper.app.library.poster import poster_of_medium
from personalscraper.app.trackers.downloads import (
    CrossSeedQuota,
    Download,
    DownloadDeferral,
    Downloads,
    DownloadState,
    TorrentErrorCode,
)
from personalscraper.app.trackers.obligations import CrossSeedOrigin, Obligation, ObligationRule
from personalscraper.app.trackers.removal import KeptBecause, Removal
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.acquisition_reads import ProviderIdsOrNull, ids_of
from personalscraper.http_v1.models.cards import ReplacementWithheldModel
from personalscraper.http_v1.models.ratio_measures import RatioCostModel

#: The contract's nullable ``satisfiedBy``: written as the contract writes a nullable enum.
_SatisfiedByOrNone = Annotated[
    Literal["seedTime", "ratio", "elapsed"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["seedTime", "ratio", "elapsed", None]}),
]

#: The contract's nullable ``releasedBy``.
_ReleasedByOrNone = Annotated[
    Literal["removedHere", "goneFromClient"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["removedHere", "goneFromClient", None]}),
]


#: The contract's reasons a pair is refused.
_PAIR_REASONS: Final = (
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
)


#: The contract's ``UploadIssue``: what TorrentMate itself refuses to send.
_UPLOAD_ISSUES: Final = (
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
)

#: One ``UploadIssue``, as the publication's sheet lists them.
UploadIssueName = Annotated[str, WithJsonSchema({"type": "string", "enum": list(_UPLOAD_ISSUES)})]


def _nullable_enum(*members: str) -> WithJsonSchema:
    """Write a nullable enum as the contract writes it, ``null`` a member.

    Args:
        *members: The enum's values.

    Returns:
        The schema override.
    """
    return WithJsonSchema({"oneOf": [{"type": "string", "enum": list(members)}, {"type": "null"}]})


class CrossSeedPublicationModel(ContractModel):
    """The contract's ``CrossSeedPublication``: a publication that may be online, or its draft.

    Attributes:
        status: Waiting for the tracker, in its list, left without an answer, kept as a draft, or a
            draft the tracker no longer lists.
        sent_at: When the request left; ``None`` while a draft.
        draft_at: When the draft was sent; ``None`` for a publication never drafted.
        draft_url: The draft's page on the tracker; ``None`` for a publication never drafted.
        discardable: Whether the draft's identifier is recorded, so that it can be deleted from here.
        corrected_since: Whether the medium was corrected after the publication or its draft was written, which
            may describe the former one.
    """

    status: Literal["pending", "listed", "unanswered", "draft", "draft_missing"]
    sent_at: float | None
    draft_at: float | None
    draft_url: str | None
    discardable: bool
    corrected_since: bool


class CrossSeedPairModel(ContractModel):
    """The contract's ``CrossSeedPair``: one origin torrent on one other tracker.

    Attributes:
        tracker: The other tracker.
        state: Where the pair stands.
        reason: Why it was refused.
        candidate: The release it matched.
        via: How it was found.
        tracker_reason: The tracker's own words.
        upload_issue: Why TorrentMate sent nothing.
        publication: The publication that may be online.
        wait_reason: What it waits on.
        at: When it reached that state.
        stopped_at: When it stopped.
        stop_cause: Why it stopped.
        entry_hash: The client entry it made.
        adopted: Whether that entry is the operator's own torrent.
        entry_shared: Whether another running pair holds it.
        excluded: Whether it is excluded.
        searching: Whether a search runs.
        uploading: Whether an upload runs.
    """

    tracker: str
    state: Literal["active", "stopped", "trackerWithout", "error", "noMatch", "notSearched"]
    reason: Annotated[str | None, _nullable_enum(*_PAIR_REASONS)]
    candidate: str | None
    via: Annotated[Literal["search", "upload"] | None, _nullable_enum("search", "upload")]
    tracker_reason: str | None
    upload_issue: Annotated[str | None, _nullable_enum(*_UPLOAD_ISSUES)]
    publication: CrossSeedPublicationModel | None
    wait_reason: Annotated[Literal["downloading", "quota"] | None, _nullable_enum("downloading", "quota")]
    at: float | None
    stopped_at: float | None
    stop_cause: Annotated[Literal["switch", "removed", "gone"] | None, _nullable_enum("switch", "removed", "gone")]
    entry_hash: str | None
    adopted: bool
    entry_shared: bool
    excluded: bool
    searching: bool
    uploading: bool


class TorrentCrossSeedModel(ContractModel):
    """The contract's ``TorrentCrossSeed``: an origin's cross-seed, tracker by tracker.

    Attributes:
        pairs: One per other tracker.
        title_excluded: Whether the whole title is excluded.
    """

    pairs: list[CrossSeedPairModel]
    title_excluded: bool


class DownloadDeferralModel(ContractModel):
    """The contract's ``DownloadDeferral``: why a finished torrent is not taken in.

    Attributes:
        reason: The cause.
        tracker: For the ratio, the tracker whose floor it is under; ``None`` otherwise.
        minimum_ratio: For the ratio, that tracker's own floor; ``None`` otherwise.
    """

    reason: Literal["ratio_below_threshold", "insufficient_space", "content_missing"]
    tracker: str | None
    minimum_ratio: float | None

    @classmethod
    def from_deferral(cls, deferral: DownloadDeferral) -> DownloadDeferralModel:
        """Map the read model's deferral.

        Args:
            deferral: The deferral.

        Returns:
            The body.
        """
        return cls.model_validate(
            {"reason": deferral.reason, "tracker": deferral.tracker, "minimumRatio": deferral.minimum_ratio}
        )


def _poster(download: Download) -> str | None:
    """The poster an entry's card draws: the read's, else what the library's tile of the medium draws.

    Args:
        download: The entry.

    Returns:
        The folder's or the follow's, as the read names it; else :func:`poster_of_medium` over what the
        library holds; else ``None``.
    """
    if download.poster is not None:
        return download.poster
    held = download.held_poster
    if held is None:
        return None
    return poster_of_medium(held.kind, held.ids, held.folder_poster, held.provider_url, held.language_poster_url)


class DownloadModel(ContractModel):
    """The contract's ``Download``: one entry of the download client.

    Attributes:
        info_hash: The entry's hash.
        name: The torrent's name in the client.
        title: The medium's title.
        kind: Film, episode or season pack.
        season: The season, ``None`` for a film.
        episode: The episode, ``None`` for a film or a pack.
        state: The client's state.
        progress: ``0.0`` to ``1.0``.
        size_bytes: The size.
        eta_seconds: Time left, ``None`` when none runs.
        error_code: Why the client refuses it, as a closed code the interface words.
        ids: The medium's provider ids, ``None`` when unidentified.
        tracker: The tracker it runs on, ``None`` when it runs on none of the configured ones.
        provenance: Where the entry comes from; ``seedOnly``, grabbed here then kept for seeding only: never filed;
            ``ratio``, kept by RWK for the ratio alone.
        ratio: The entry's own ratio.
        deadline: When its obligation is met by seed time (epoch seconds).
        deadline_state: What the deadline is: dated (``deadline`` is the whole of what is owed),
            owed with no obligation recorded yet, a tracker's seeding rules not written or not
            known, met, broken, released, or owed with no seed time reported. Only ``met`` and
            ``released`` read as nothing owed.
        rules_tracker: For ``rulesUnwritten``, the tracker whose seeding rules are not written
            (not always the entry's own ``tracker``); ``None`` for every other state.
        deferral: Why the finished torrent is not taken in.
        added_at: When the client added it (epoch seconds).
        swarm_seeds: Complete sources.
        swarm_leechers: Incomplete peers.
        downloaded_bytes: Received.
        uploaded_bytes: Sent.
        download_rate: Bytes per second.
        upload_rate: Bytes per second.
        poster: The medium's poster.
        folder: The staging folder held for it.
        cross_seed: The origin's cross-seed: ``None`` on a cross-seed's own entry.
        replacement_withheld: Why the replacement of this dead download is held back, and since when (row 954);
            ``None`` unless it still downloads and the last reswitch pass held it back.
        freeleech: What its tracker stated of the release when the grab that took it searched again;
            ``None`` when the tracker did not say, or no grab of this instance kept a reading of it.
        asked_for: What it was grabbed for, when it holds another medium; ``None`` otherwise.
    """

    info_hash: str
    name: str
    title: str
    kind: Literal["movie", "episode", "season"]
    season: int | None
    episode: int | None
    state: DownloadState
    progress: float
    size_bytes: int
    eta_seconds: int | None
    error_code: TorrentErrorCode | None
    ids: ProviderIdsOrNull
    tracker: str | None
    provenance: Literal["downloaded", "crossSeed", "seedOnly", "ratio", "published", "draft"]
    ratio: float
    deadline: float | None
    deadline_state: Literal[
        "dated",
        "owedUndated",
        "rulesUnwritten",
        "rulesUnknown",
        "met",
        "breached",
        "released",
        "seedTimeUnknown",
        "nothingOwed",
    ]
    rules_tracker: str | None
    deferral: DownloadDeferralModel | None
    added_at: float | None
    swarm_seeds: int | None
    swarm_leechers: int | None
    downloaded_bytes: int | None
    uploaded_bytes: int | None
    download_rate: int | None
    upload_rate: int | None
    poster: str | None
    folder: str | None
    cross_seed: TorrentCrossSeedModel | None
    replacement_withheld: ReplacementWithheldModel | None
    freeleech: bool | None = None
    ratio_cost: RatioCostModel | None = None
    asked_for: str | None = None

    @classmethod
    def from_download(cls, download: Download) -> DownloadModel:
        """Map the read model's entry.

        Args:
            download: The entry.

        Returns:
            The body.
        """
        return cls(
            info_hash=download.info_hash,
            name=download.name,
            title=download.title,
            kind=download.kind,
            season=download.season,
            episode=download.episode,
            state=download.state,
            progress=download.progress,
            size_bytes=download.size_bytes,
            eta_seconds=download.eta_seconds,
            error_code=download.error_code,
            ids=ids_of(download.ids),
            tracker=download.tracker,
            provenance=download.provenance,
            ratio=download.ratio,
            deadline=download.deadline,
            deadline_state=download.deadline_state,
            rules_tracker=download.rules_tracker,
            deferral=None if download.deferral is None else DownloadDeferralModel.from_deferral(download.deferral),
            added_at=download.added_at,
            swarm_seeds=download.swarm_seeds,
            swarm_leechers=download.swarm_leechers,
            downloaded_bytes=download.downloaded_bytes,
            uploaded_bytes=download.uploaded_bytes,
            download_rate=download.download_rate,
            upload_rate=download.upload_rate,
            poster=_poster(download),
            folder=download.folder,
            cross_seed=None
            if download.cross_seed is None
            else TorrentCrossSeedModel.model_validate(download.cross_seed, from_attributes=True),
            replacement_withheld=ReplacementWithheldModel.from_record(download.replacement_withheld),
            freeleech=download.freeleech,
            asked_for=download.asked_for,
            ratio_cost=None if download.ratio_cost is None else RatioCostModel.from_cost(download.ratio_cost),
        )


class CrossSeedQuotaModel(ContractModel):
    """The contract's ``CrossSeedQuota``: the engine's bounds on a cross-seed search.

    Attributes:
        used: Searches spent today.
        per_day: The daily bound.
        delay_seconds: The delay between two searches.
    """

    used: int
    per_day: int
    delay_seconds: int

    @classmethod
    def from_quota(cls, quota: CrossSeedQuota) -> CrossSeedQuotaModel:
        """Map the engine's quota.

        Args:
            quota: The quota.

        Returns:
            The body.
        """
        return cls(used=quota.used, per_day=quota.per_day, delay_seconds=quota.delay_seconds)


class DownloadsModel(ContractModel):
    """The contract's ``Downloads``: every entry the download client holds.

    Attributes:
        client_available: Whether the client answered.
        client_off: Whether nobody asked it to answer: the active client is switched off or none is
            active. False for an outage and while it answers.
        downloads: One per entry.
        cross_seed_quota: The search bounds.
    """

    client_available: bool
    client_off: bool
    downloads: list[DownloadModel]
    cross_seed_quota: CrossSeedQuotaModel

    @classmethod
    def from_downloads(cls, downloads: Downloads) -> DownloadsModel:
        """Map the read model.

        Args:
            downloads: The read.

        Returns:
            The body.
        """
        return cls(
            client_available=downloads.client_available,
            client_off=downloads.client_off,
            downloads=[DownloadModel.from_download(one) for one in downloads.downloads],
            cross_seed_quota=CrossSeedQuotaModel.from_quota(downloads.cross_seed_quota),
        )


class CrossSeedOriginModel(ContractModel):
    """The contract's ``CrossSeedOrigin``: the torrent a cross-seed's obligation is the copy of.

    Attributes:
        info_hash: The origin's hash.
        title: The origin's medium title.
        media: The origin's provider ids, ``None`` when unidentified.
        tracker: The origin's tracker, ``None`` when none is known.
    """

    info_hash: str
    title: str
    media: ProviderIdsOrNull
    tracker: str | None

    @classmethod
    def from_origin(cls, origin: CrossSeedOrigin) -> CrossSeedOriginModel:
        """Map the read model's origin.

        Args:
            origin: The origin.

        Returns:
            The body.
        """
        return cls(info_hash=origin.info_hash, title=origin.title, media=ids_of(origin.media), tracker=origin.tracker)


class ObligationRuleModel(ContractModel):
    """The contract's ``ObligationRule``: one rule an obligation may be judged under (row 960).

    Attributes:
        seed_rule: What meets it: by seed time or ratio, by seed time only, or ``unknown``.
        minimum_ratio: Its per-torrent ratio floor, the margin not added.
        minimum_seed_time_seconds: Its seed-time floor.
    """

    seed_rule: Literal["time_or_ratio", "time_only", "unknown"]
    minimum_ratio: float
    minimum_seed_time_seconds: int

    @classmethod
    def from_rule(cls, rule: ObligationRule) -> ObligationRuleModel:
        """Map one rule.

        Args:
            rule: The read model's rule.

        Returns:
            The body.
        """
        return cls(
            seed_rule=rule.seed_rule,
            minimum_ratio=rule.minimum_ratio,
            minimum_seed_time_seconds=rule.minimum_seed_time_seconds,
        )


class ObligationModel(ContractModel):
    """The contract's ``Obligation``: one seeding obligation.

    Attributes:
        info_hash: The torrent it is owed on.
        source_tracker: Who it is owed to.
        title: The composed title.
        dispatched_path: Where the dispatch put the files.
        minimum_ratio: The ratio floor owed: the binding one, the higher of the written floor and today's.
        required_ratio: The ratio that meets it: the floor plus the margin; ``None`` unless ``seed_rule``
            is ``time_or_ratio``, no ratio meeting it then.
        seed_rule: The binding rule: by seed time or ratio, by seed time only, or ``unknown``
            (its tracker's rules are not written: nothing meets it).
        minimum_seed_time_seconds: The binding seed time owed.
        rule_shown: Which rule the floors are: ``same``, ``today``, ``written`` or ``mixed``.
        written_rule: The rule written on the row when it was added.
        today_rule: Its tracker's rule today, ``None`` when none is read beside it.
        met_earlier_at: When it was stamped met under the written rule, for a row owed again.
        observed_ratio: The torrent's own ratio at the last sweep.
        accumulated_seed_time_seconds: The torrent's own seed time at the last sweep.
        hit_and_run_count: The tracker account's count.
        added_at: When it began (epoch seconds).
        satisfied_at: When it was met, while that stamp holds under the binding rule.
        satisfied_by: Which arm meets it.
        breached_at: When it was broken.
        released_at: When it ended early.
        released_by: How it ended.
        cross_seed_of: The origin, when a cross-seed created it.
    """

    info_hash: str
    source_tracker: str
    title: str | None
    dispatched_path: str | None
    minimum_ratio: float
    required_ratio: float | None
    seed_rule: Literal["time_or_ratio", "time_only", "unknown"]
    minimum_seed_time_seconds: int
    rule_shown: Literal["same", "today", "written", "mixed"]
    written_rule: ObligationRuleModel
    today_rule: ObligationRuleModel | None
    met_earlier_at: float | None
    observed_ratio: float | None
    accumulated_seed_time_seconds: int | None
    hit_and_run_count: int | None
    added_at: float
    satisfied_at: float | None
    satisfied_by: _SatisfiedByOrNone
    breached_at: float | None
    released_at: float | None
    released_by: _ReleasedByOrNone
    cross_seed_of: CrossSeedOriginModel | None

    @classmethod
    def from_obligation(cls, obligation: Obligation) -> ObligationModel:
        """Map the read model's obligation.

        Args:
            obligation: The obligation.

        Returns:
            The body.
        """
        origin = obligation.cross_seed_of
        return cls(
            info_hash=obligation.info_hash,
            source_tracker=obligation.source_tracker,
            title=obligation.title,
            dispatched_path=obligation.dispatched_path,
            minimum_ratio=obligation.minimum_ratio,
            required_ratio=obligation.required_ratio,
            seed_rule=obligation.seed_rule,
            minimum_seed_time_seconds=obligation.minimum_seed_time_seconds,
            rule_shown=obligation.rule_shown,
            written_rule=ObligationRuleModel.from_rule(obligation.written_rule),
            today_rule=None if obligation.today_rule is None else ObligationRuleModel.from_rule(obligation.today_rule),
            met_earlier_at=obligation.met_earlier_at,
            observed_ratio=obligation.observed_ratio,
            accumulated_seed_time_seconds=obligation.accumulated_seed_time_s,
            hit_and_run_count=obligation.hit_and_run_count,
            added_at=obligation.added_at,
            satisfied_at=obligation.satisfied_at,
            satisfied_by=obligation.satisfied_by,
            breached_at=obligation.breached_at,
            released_at=obligation.released_at,
            released_by=obligation.released_by,
            cross_seed_of=None if origin is None else CrossSeedOriginModel.from_origin(origin),
        )


class ObligationsModel(ContractModel):
    """The contract's ``Obligations``: every seeding obligation.

    Attributes:
        items: The obligations, newest first.
    """

    items: list[ObligationModel]


class RemoveDownloadBody(ContractModel):
    """``removeDownload``'s request.

    Attributes:
        delete_files: Whether the entry's files leave the disk with it.
    """

    delete_files: bool


class RemovedDownloadModel(ContractModel):
    """What ``removeDownload`` did (K5-G2).

    Attributes:
        removed: The hashes of the entries that left the client.
        released_on: The trackers whose running obligation it closed.
        files_kept: The hashes whose files stayed although deletion was asked.
        files_kept_because: Every reason they stayed, each once; empty exactly when ``files_kept`` is.
    """

    removed: list[str]
    released_on: list[str]
    files_kept: list[str]
    files_kept_because: list[KeptBecause]

    @classmethod
    def from_removal(cls, removal: Removal) -> RemovedDownloadModel:
        """Map the removal's outcome.

        Args:
            removal: What the removal did.

        Returns:
            The body.
        """
        return cls(
            removed=list(removal.removed),
            released_on=list(removal.released_on),
            files_kept=list(removal.files_kept),
            files_kept_because=list(removal.files_kept_because),
        )
