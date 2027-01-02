"""Why a pipeline step did what it did, as codes the interface words.

A :class:`StepReason` says what a step did or met as a code and its facts, so the interface
and the command line word it in the reader's language. ``StepReport.warnings`` and
``.details`` carry no sentence: they stay for counts and machine facts.

A parameter is a name, a count, a path inside the staging or an exception's class.
Never an exception's message: it can carry a URL with a key.

The module imports nothing from the engine: ``models`` imports it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum, unique
from pathlib import Path


@unique
class MissingPart(StrEnum):
    """What a filed medium can lack without its filing having failed: the ``part`` of the reasons that say it.

    A stable name: with the ``season`` and ``episode`` beside it, it is all a later try needs to know.
    """

    POSTER = "poster"
    LANDSCAPE = "landscape"
    SEASON_POSTER = "season_poster"
    EPISODE_IMAGE = "episode_image"
    EPISODE_NFO = "episode_nfo"


@unique
class StepReasonCode(StrEnum):
    """Every reason a step gives, ``step.<step>.<reason>``; the comment names its parameters."""

    # Any step.
    MORE = "step.more"  # count: the reasons left out of a stored list
    CRASHED = "step.crashed"  # errorClass
    SKIPPED = "step.skipped"  # the step was not run, having nothing to work on
    STOPPED = "step.stopped"  # by: who stopped it, left out when it is not known. Nothing failed.
    NOT_STARTED = "step.not_started"  # its worker ended before its work, at each of the tries given it
    SETTINGS_UNREAD = "step.settings_unread"  # idem, its settings refusing to be read
    FOLDER_LOST = "step.folder_lost"  # name: gone from its name since a step was cut short, not found
    NOT_A_MEDIUM = "step.not_a_medium"  # name, directory, movies, shows: neither a film nor a show, left where it is
    NFO_NO_ID = "step.nfo_no_id"  # name: a filed folder whose sheet holds no id to compare with Plex's match

    INGEST_COPIED = "step.ingest.copied"  # name
    INGEST_MOVED = "step.ingest.moved"  # name
    INGEST_COPIED_OBLIGATION_UNKNOWN = "step.ingest.copied_obligation_unknown"  # name: copied, its seed unknown
    INGEST_ORPHAN_ENTRY = "step.ingest.orphan_entry"  # name, path
    INGEST_CONTENT_MISSING = "step.ingest.content_missing"  # name
    INGEST_ALL_CONTENT_MISSING = "step.ingest.all_content_missing"  # count
    INGEST_INSUFFICIENT_SPACE = "step.ingest.insufficient_space"  # name
    INGEST_CLIENT_REMOVAL_FAILED = "step.ingest.client_removal_failed"  # name, errorClass
    INGEST_TRANSFER_FAILED = "step.ingest.transfer_failed"  # name
    INGEST_TRANSFER_REFUSED = "step.ingest.transfer_refused"  # name, path: the place taken or the file not verified
    INGEST_SYMLINK_REFUSED = "step.ingest.symlink_refused"  # name, path, kind: a link refused, LinkKind
    INGEST_DEST_COLLISION = "step.ingest.dest_collision"  # name, source, dest, path: a copy that does not match
    INGEST_SIZE_DIFFERS = "step.ingest.size_differs"  # name, file: a video cut in the download, waited for
    INGEST_SOURCE_LEFT = "step.ingest.source_left"  # name, path: the verified move could not remove its source
    INGEST_ITEM_FAILED = "step.ingest.item_failed"  # name, errorClass
    INGEST_ABORTED = "step.ingest.aborted"  # count, errorClass
    INGEST_NO_TORRENT_CLIENT = "step.ingest.no_torrent_client"
    INGEST_TORRENT_NOT_COMPLETED = "step.ingest.torrent_not_completed"
    INGEST_CLIENT_OFF = "step.ingest.client_off"  # no client is asked to answer: a state, nothing to ingest
    INGEST_CLIENT_LOCKED_OUT = "step.ingest.client_locked_out"
    INGEST_CLIENT_AUTH_REFUSED = "step.ingest.client_auth_refused"  # status: the HTTP status
    INGEST_CLIENT_UNREACHABLE = "step.ingest.client_unreachable"
    INGEST_FAILED = "step.ingest.failed"  # errorClass

    SORT_MOVED = "step.sort.moved"  # name, destination
    SORT_WOULD_MOVE = "step.sort.would_move"  # name, destination
    SORT_SEED_PURE = "step.sort.seed_pure"  # name
    SORT_NOT_OWN = "step.sort.not_own"  # name
    SORT_SEED_ONLY = "step.sort.seed_only"  # name
    SORT_RATIO = "step.sort.ratio"  # name
    SORT_DESTINATION_REFUSED = "step.sort.destination_refused"  # name
    SORT_ALREADY_EXISTS = "step.sort.already_exists"  # name
    SORT_MERGE_LANDING_KEPT = "step.sort.merge_landing_kept"  # name: the staged film in place holds a landing
    SORT_FOLDER_UNLISTED = "step.sort.folder_unlisted"  # name: the staged film in place cannot be listed whole
    SORT_FAILED = "step.sort.failed"  # name, errorClass
    SORT_PARKED_LEFT = "step.sort.parked_left"  # name, path: a film the sorter parked is still beside its place

    CLEAN_EXTRACTED = "step.clean.extracted"  # name
    CLEAN_WOULD_EXTRACT = "step.clean.would_extract"  # name
    CLEAN_EXTRACT_FAILED = "step.clean.extract_failed"  # name, errorClass, cause: extractor, password, taken…
    CLEAN_EXTRACT_NO_VIDEO = "step.clean.extract_no_video"  # name
    CLEAN_EXTRACT_INCOMPLETE = "step.clean.extract_incomplete"  # name, files: listed, missing or cut short
    CLEAN_EXTRACT_RENAMED = "step.clean.extract_renamed"  # name, file: its videos under their new names
    CLEAN_EXTRACT_PARTLY = "step.clean.extract_partly"  # name, out: brought out, file: its videos named otherwise
    CLEAN_ARCHIVES_LEFT = "step.clean.archives_left"  # name: the archives nothing extracts
    CLEAN_SAMPLE_STRIPPED = "step.clean.sample_stripped"  # path
    CLEAN_WOULD_STRIP_SAMPLE = "step.clean.would_strip_sample"  # path
    CLEAN_SAMPLE_STRIP_FAILED = "step.clean.sample_strip_failed"  # path, errorClass
    CLEAN_SAMPLE_DIR_KEPT = "step.clean.sample_dir_kept"  # path: holds a video above the clip size
    CLEAN_SAMPLE_KEPT = "step.clean.sample_kept"  # path: named as a sample, it may be the film
    CLEAN_LEFT_OUT = "step.clean.left_out"  # name, count: the release's files that are no part of the medium
    CLEAN_WOULD_LEAVE_OUT = "step.clean.would_leave_out"  # name, count
    CLEAN_LEAVE_OUT_FAILED = "step.clean.leave_out_failed"  # path, errorClass: it stays
    CLEAN_UNKNOWN_KEPT = "step.clean.unknown_kept"  # path: of no kind media are made of, filed all the same
    CLEAN_RENAMED = "step.clean.renamed"  # name, newName
    CLEAN_WOULD_RENAME = "step.clean.would_rename"  # name, newName
    CLEAN_RENAME_PROPAGATED = "step.clean.rename_propagated"  # disks: list
    CLEAN_WOULD_PROPAGATE_RENAME = "step.clean.would_propagate_rename"  # disks: list
    CLEAN_MERGED = "step.clean.merged"  # name, newName, count
    CLEAN_MERGE_INCOMPLETE = "step.clean.merge_incomplete"  # name, count
    CLEAN_MERGE_IDENTITY_UNVERIFIED = "step.clean.merge_identity_unverified"  # name, newName
    CLEAN_RENAME_FAILED = "step.clean.rename_failed"  # name, errorClass
    CLEAN_DEDUPLICATED = "step.clean.deduplicated"  # name: the category folder, count
    CLEAN_DEDUP_FAILED = "step.clean.dedup_failed"  # name: the category folder, count

    SCRAPE_SCRAPED = "step.scrape.scraped"  # name, nfo: 0 or 1, artwork: count, episodes: count
    SCRAPE_ARTWORK_RECOVERED = "step.scrape.artwork_recovered"  # name, artwork: count
    SCRAPE_REPAIRED = "step.scrape.repaired"  # name
    SCRAPE_UNMATCHED = "step.scrape.unmatched"  # name
    SCRAPE_QUEUED_FOR_DECISION = "step.scrape.queued_for_decision"  # name
    SCRAPE_ALREADY_DONE = "step.scrape.already_done"  # name
    SCRAPE_NO_CATEGORY = "step.scrape.no_category"  # name
    SCRAPE_CATEGORY_DEFAULTED = "step.scrape.category_defaulted"  # name, folder: no provider names a genre
    SCRAPE_SEASON_UNREAD = "step.scrape.season_unread"  # name, season: its provider did not answer, its files wait
    SCRAPE_SKIPPED = "step.scrape.skipped"  # name, action
    SCRAPE_MATCH_FAILED = "step.scrape.match_failed"  # name, errorClass
    SCRAPE_DETAILS_FAILED = "step.scrape.details_failed"  # name, errorClass
    SCRAPE_PROVIDERS_UNAVAILABLE = "step.scrape.providers_unavailable"  # name
    SCRAPE_RENAME_FAILED = "step.scrape.rename_failed"  # name, errorClass
    SCRAPE_NFO_FAILED = "step.scrape.nfo_failed"  # name, errorClass, cause: denied, full, gone, disk or content
    SCRAPE_FORMER_LEFT = "step.scrape.former_left"  # name, errorClass, cause: denied, full, gone, disk or unknown
    SCRAPE_FAILED = "step.scrape.failed"  # name, errorClass
    SCRAPE_MERGE_INCOMPLETE = "step.scrape.merge_incomplete"  # name, count
    SCRAPE_VIDEO_RENAME_FAILED = "step.scrape.video_rename_failed"  # name, file, errorClass
    SCRAPE_SUBTITLE_LEFT = "step.scrape.subtitle_left"  # name, files: list, whose they are unknown, kept in place
    SCRAPE_SUBTITLE_LANGUAGE_UNKNOWN = "step.scrape.subtitle_language_unknown"  # name, files: list, beside the video
    SCRAPE_ORPHAN_VIDEO_KEPT = "step.scrape.orphan_video_kept"  # name, file, errorClass
    SCRAPE_ROOT_VIDEOS_KEPT = "step.scrape.root_videos_kept"  # name, count: no proven merge, none removed
    SCRAPE_MERGE_IDENTITY_UNVERIFIED = "step.scrape.merge_identity_unverified"  # name, newName
    SCRAPE_JOIN_NAME_TAKEN = "step.scrape.join_name_taken"  # name, newName, files: list, nothing moved
    SCRAPE_LIBRARY_FOLDER_TAKEN = "step.scrape.library_folder_taken"  # folder: another library folder, nothing moved
    SCRAPE_KEY_REFUSED = "step.scrape.key_refused"  # provider: its id; every provider asked refuses its key
    SCRAPE_QUESTION_UNWRITTEN = "step.scrape.question_unwritten"  # the question of its identity: a relaunch asks it
    SCRAPE_ARTWORK_FAILED = "step.scrape.artwork_failed"  # name, errorClass
    SCRAPE_ARTWORK_RECOVERY_FAILED = "step.scrape.artwork_recovery_failed"  # name, errorClass
    # The part is a MissingPart. The cause: ``none`` (a provider answered, none has one), ``unasked`` (no provider could
    # be asked), ``failed`` (the download or a provider did), ``unjudged`` (nothing could check what was received),
    # ``untraced`` (the destructive journal does not answer), or the disk's: ``denied``, ``full``, ``gone``, ``disk``.
    SCRAPE_IMAGE_MISSING = "step.scrape.image_missing"  # name, part, cause, season, episode, errorClass
    # An image of the video is there meanwhile.
    SCRAPE_IMAGE_STAND_IN = "step.scrape.image_stand_in"  # name, part, cause, season, episode, errorClass
    # Something is there that nothing could judge: left as it is.
    SCRAPE_IMAGE_UNREAD = "step.scrape.image_unread"  # name, part, season, episode
    SCRAPE_EPISODE_NFO_FAILED = "step.scrape.episode_nfo_failed"  # name, part, season, episode, errorClass
    SCRAPE_EPISODE_NFO_UNREADABLE = "step.scrape.episode_nfo_unreadable"  # name, season, episode, errorClass: kept
    SCRAPE_EPISODE_EXISTS = "step.scrape.episode_exists"  # name, file, destination
    # One number, other words: each stays under its own name, whatever would have replaced an ordinary episode.
    SCRAPE_SPECIAL_KEPT = "step.scrape.special_kept"  # name, file, files: list, those of its number it is kept beside
    SCRAPE_EPISODES_NOT_RENAMED = "step.scrape.episodes_not_renamed"  # name, count
    SCRAPE_EPISODES_UNMATCHED = "step.scrape.episodes_unmatched"  # name, files: list
    SCRAPE_EPISODE_COVERAGE_UNKNOWN = "step.scrape.episode_coverage_unknown"  # name, files: list, kept as named
    # The number is the key: the file is filed under it, and said.
    SCRAPE_EPISODE_TITLE_DIFFERS = "step.scrape.episode_title_differs"  # name, files: list, filed by their number
    # The cause is a Piece (bonus, part, short, unread, beside); each length in minutes, absent when unknown.
    # release: only for a short film in place of which another one can be looked for (``app/tunnels/real_audio.py``).
    SCRAPE_PIECE_HELD = "step.scrape.piece_held"  # name, file, cause, minutes, expected, release: kept as named
    SCRAPE_NAMES_ANOTHER = "step.scrape.names_another"  # name, files: list, whose names say another work, kept as named
    SCRAPE_MEDIUM_GONE = "step.scrape.medium_gone"  # name: deleted from the library meanwhile. Nothing failed.
    SCRAPE_FOLDER_UNREADABLE = "step.scrape.folder_unreadable"  # name: in the library, its folder not on the disks

    SCRAPE_FOLDER_REMOVED = "step.scrape.folder_removed"  # name: out of the index since its folder left the disks
    SCRAPE_ROW_REPLACED = "step.scrape.row_replaced"  # name: its row went for another's: merged, identified again
    SCRAPE_ROW_UNKNOWN = "step.scrape.row_unknown"  # id: the library holds no such row, and no trace says why

    SCRAPE_IDENTITY_MISMATCH = "step.scrape.identity_mismatch"  # name, fetched: what its recorded id names instead
    SCRAPE_LOW_CONFIDENCE = "step.scrape.low_confidence"  # name: a match was found, none sure enough to be written

    CLEANUP_REMOVED = "step.cleanup.removed"  # path
    CLEANUP_WOULD_REMOVE = "step.cleanup.would_remove"  # path
    CLEANUP_REMOVE_FAILED = "step.cleanup.remove_failed"  # path, errorClass

    ENFORCE_NAME_SANITIZED = "step.enforce.name_sanitized"  # name, newName
    ENFORCE_NAME_COLLISION = "step.enforce.name_collision"  # name, newName: both files stay
    ENFORCE_DS_STORE_REMOVED = "step.enforce.ds_store_removed"  # name
    ENFORCE_RESOURCE_FORK_REMOVED = "step.enforce.resource_fork_removed"  # name
    ENFORCE_SANITIZE_FAILED = "step.enforce.sanitize_failed"  # name
    ENFORCE_NFO_RENAMED = "step.enforce.nfo_renamed"  # name, file, newName
    ENFORCE_EXTRA_NFO_REMOVED = "step.enforce.extra_nfo_removed"  # name, file
    ENFORCE_NFO_UNREADABLE = "step.enforce.nfo_unreadable"  # name, file: kept, never judged residual
    ENFORCE_DUPLICATE_ARTWORK_REMOVED = "step.enforce.duplicate_artwork_removed"  # name, file, kept: the one kept
    ENFORCE_ORPHAN_EPISODE_MOVED = "step.enforce.orphan_episode_moved"  # name, file, folder
    ENFORCE_EPISODE_MOVE_FAILED = "step.enforce.episode_move_failed"  # name, file, errorClass
    ENFORCE_EMPTY_DIR_REMOVED = "step.enforce.empty_dir_removed"  # name, folder
    ENFORCE_ORPHAN_POSTER_REMOVED = "step.enforce.orphan_poster_removed"  # name, file
    ENFORCE_TVSHOW_NFO_MISSING = "step.enforce.tvshow_nfo_missing"  # name
    ENFORCE_MERGE_LANDING_KEPT = "step.enforce.merge_landing_kept"  # name, file: an interrupted merge's, kept
    ENFORCE_COLLISION_KEPT = "step.enforce.collision_kept"  # name, file: a name collision of this pass kept it
    ENFORCE_INCOHERENT = "step.enforce.incoherent"  # name, check: the failed check's name

    VERIFY_VALID = "step.verify.valid"  # name, category
    VERIFY_FIXED = "step.verify.fixed"  # name, category, checks: list of check names
    VERIFY_BLOCKED = "step.verify.blocked"  # name, checks: list of check names
    # name, release, accepted: the audio tiers asked, found: the languages held, episodes: those concerned (none for a
    # film), request: why no other release can be looked for
    VERIFY_VIDEO_BROKEN = "step.verify.video_broken"  # name, release, episodes, request, others, cause, held
    VERIFY_AUDIO_MISSING = "step.verify.audio_missing"  # name, release, accepted, found, episodes, request

    # The cause: ``refused`` (YouTube refuses this machine), ``none`` (nothing found), ``unanswered``, ``waiting``
    # (tried lately), ``disk`` (no room), ``failed``. ``at``: when it is asked again, epoch; ``ended``: no more.
    TRAILERS_MISSING = "step.trailers.missing"  # name, cause, at, ended
    TRAILERS_STATE_LOCKED = "step.trailers.state_locked"  # another process holds the state file
    TRAILERS_STATE_WRITE_FAILED = "step.trailers.state_write_failed"  # errorClass

    # A follow that ended by itself: on the detection that ended it, or on the Plex check of the journey that did.
    # A dead download switched by a grab: what stopped, and the release taken instead once one was.
    GRAB_REPLACED = "step.grab.replaced"  # name, stopped, release
    GRAB_STOPPED = "step.grab.stopped"  # name, stopped
    RATIO_TOOK = "step.ratio.took"  # name, tracker: a release RWK took

    FOLLOW_FILM_ENDED = "step.follow.film_ended"  # name
    FOLLOW_SHOW_ENDED = "step.follow.show_ended"  # name: the show is over and held whole

    DISPATCH_MOVED = "step.dispatch.moved"  # name, disk
    DISPATCH_MERGED = "step.dispatch.merged"  # name, disk
    DISPATCH_SPECIAL_KEPT = "step.dispatch.special_kept"  # name, file, files: list, as SCRAPE_SPECIAL_KEPT
    DISPATCH_SPECIAL_NOT_RENAMED = "step.dispatch.special_not_renamed"  # name, file: it might replace another one
    DISPATCH_REPLACED = "step.dispatch.replaced"  # name, disk
    DISPATCH_NO_CATEGORY = "step.dispatch.no_category"  # name
    DISPATCH_ILLEGAL_NAMES = "step.dispatch.illegal_names"  # name
    DISPATCH_DISK_FULL = "step.dispatch.disk_full"  # name, disk
    DISPATCH_DISK_NOT_CONNECTED = "step.dispatch.disk_not_connected"  # name, disk
    DISPATCH_NO_DISK_WITH_ROOM = "step.dispatch.no_disk_with_room"  # name, category
    DISPATCH_REPLACE_IDENTITY_CONFLICT = "step.dispatch.replace_identity_conflict"  # name, provider, sourceId, targetId
    DISPATCH_MERGE_IDENTITY_CONFLICT = "step.dispatch.merge_identity_conflict"  # name, provider, sourceId, targetId
    DISPATCH_IDENTITY_UNVERIFIED = "step.dispatch.identity_unverified"  # name, cause: an UnverifiedCause or none
    # The one of the two copies that could not be read to its end. Both files stay.
    DISPATCH_LENGTH_UNREAD = "step.dispatch.length_unread"  # name, file, cause: which copy, and why
    # The lengths in minutes. Both files stay.
    DISPATCH_SHORTER_KEPT = "step.dispatch.shorter_kept"  # name, file: the library's, minutes, expected, held: damaged
    DISPATCH_MERGE_LANDING_KEPT = "step.dispatch.merge_landing_kept"  # name, path: the folder holding a landing
    DISPATCH_FOLDER_UNLISTED = "step.dispatch.folder_unlisted"  # name, path: a folder that cannot be listed whole
    DISPATCH_EXISTING_COPY_UNKNOWN = "step.dispatch.existing_copy_unknown"  # name, disk
    DISPATCH_DISK_FAILING = "step.dispatch.disk_failing"  # name, disk, count: copies failed in a row on it
    DISPATCH_SEED_OBLIGATIONS_UNKNOWN = "step.dispatch.seed_obligations_unknown"  # name: the folder in place kept
    DISPATCH_SEED_OWED = "step.dispatch.seed_owed"  # name: the folder in place still seeds an owed torrent
    DISPATCH_SEED_RULES_UNWRITTEN = "step.dispatch.seed_rules_unwritten"  # name: its tracker's rules not written
    DISPATCH_SEED_CLIENT_UNREAD = "step.dispatch.seed_client_unread"  # name: the client could not be read
    DISPATCH_ASIDE_LEFT = "step.dispatch.aside_left"  # name, aside
    DISPATCH_REMOVAL_UNFINISHED = "step.dispatch.removal_unfinished"  # name
    DISPATCH_SUPERSEDED = "step.dispatch.superseded"  # name, winner
    DISPATCH_DESTINATION_REFUSED = "step.dispatch.destination_refused"  # name
    DISPATCH_FAILED = "step.dispatch.failed"  # name
    DISPATCH_ORPHANS_CLEANED = "step.dispatch.orphans_cleaned"  # count
    DISPATCH_WOULD_CLEAN_ORPHANS = "step.dispatch.would_clean_orphans"  # count
    DISPATCH_MERGE_BACKUP_LEFT = "step.dispatch.merge_backup_left"  # path: former files nothing proves replaced


#: The codes that say a problem: something failed, was refused, held or left for the operator.
#: A capped list keeps them first, as the stored text keeps its warnings first. A new code
#: that says a problem joins this set.
PROBLEM_CODES: frozenset[StepReasonCode] = frozenset(
    {
        StepReasonCode.CRASHED,
        StepReasonCode.SCRAPE_PIECE_HELD,
        StepReasonCode.DISPATCH_LENGTH_UNREAD,
        StepReasonCode.DISPATCH_SHORTER_KEPT,
        StepReasonCode.FOLDER_LOST,
        StepReasonCode.NOT_A_MEDIUM,
        StepReasonCode.NFO_NO_ID,
        StepReasonCode.INGEST_ORPHAN_ENTRY,
        StepReasonCode.INGEST_CONTENT_MISSING,
        StepReasonCode.INGEST_ALL_CONTENT_MISSING,
        StepReasonCode.INGEST_INSUFFICIENT_SPACE,
        StepReasonCode.INGEST_CLIENT_REMOVAL_FAILED,
        StepReasonCode.INGEST_TRANSFER_FAILED,
        StepReasonCode.INGEST_TRANSFER_REFUSED,
        StepReasonCode.INGEST_SYMLINK_REFUSED,
        StepReasonCode.INGEST_DEST_COLLISION,
        StepReasonCode.INGEST_SIZE_DIFFERS,
        StepReasonCode.INGEST_SOURCE_LEFT,
        StepReasonCode.INGEST_ITEM_FAILED,
        StepReasonCode.INGEST_ABORTED,
        StepReasonCode.INGEST_NO_TORRENT_CLIENT,
        StepReasonCode.INGEST_TORRENT_NOT_COMPLETED,
        StepReasonCode.INGEST_CLIENT_LOCKED_OUT,
        StepReasonCode.INGEST_CLIENT_AUTH_REFUSED,
        StepReasonCode.INGEST_CLIENT_UNREACHABLE,
        StepReasonCode.INGEST_FAILED,
        StepReasonCode.SORT_DESTINATION_REFUSED,
        StepReasonCode.SORT_ALREADY_EXISTS,
        StepReasonCode.SORT_MERGE_LANDING_KEPT,
        StepReasonCode.SORT_FOLDER_UNLISTED,
        StepReasonCode.SORT_FAILED,
        StepReasonCode.SORT_PARKED_LEFT,
        StepReasonCode.CLEAN_EXTRACT_FAILED,
        StepReasonCode.CLEAN_EXTRACT_NO_VIDEO,
        StepReasonCode.CLEAN_EXTRACT_INCOMPLETE,
        StepReasonCode.CLEAN_EXTRACT_RENAMED,
        StepReasonCode.CLEAN_EXTRACT_PARTLY,
        StepReasonCode.CLEAN_ARCHIVES_LEFT,
        StepReasonCode.CLEAN_SAMPLE_STRIP_FAILED,
        StepReasonCode.CLEAN_SAMPLE_DIR_KEPT,
        StepReasonCode.CLEAN_SAMPLE_KEPT,
        StepReasonCode.CLEAN_LEAVE_OUT_FAILED,
        StepReasonCode.CLEAN_UNKNOWN_KEPT,
        StepReasonCode.CLEAN_MERGE_INCOMPLETE,
        StepReasonCode.CLEAN_MERGE_IDENTITY_UNVERIFIED,
        StepReasonCode.CLEAN_RENAME_FAILED,
        StepReasonCode.CLEAN_DEDUP_FAILED,
        StepReasonCode.SCRAPE_UNMATCHED,
        StepReasonCode.SCRAPE_QUEUED_FOR_DECISION,
        StepReasonCode.SCRAPE_NO_CATEGORY,
        StepReasonCode.SCRAPE_CATEGORY_DEFAULTED,
        StepReasonCode.SCRAPE_SEASON_UNREAD,
        StepReasonCode.SCRAPE_MATCH_FAILED,
        StepReasonCode.SCRAPE_DETAILS_FAILED,
        StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE,
        StepReasonCode.SCRAPE_RENAME_FAILED,
        StepReasonCode.SCRAPE_NFO_FAILED,
        StepReasonCode.SCRAPE_FORMER_LEFT,
        StepReasonCode.SCRAPE_FAILED,
        StepReasonCode.SCRAPE_MERGE_INCOMPLETE,
        StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED,
        StepReasonCode.SCRAPE_SUBTITLE_LEFT,
        StepReasonCode.SCRAPE_SUBTITLE_LANGUAGE_UNKNOWN,
        StepReasonCode.SCRAPE_ORPHAN_VIDEO_KEPT,
        StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT,
        StepReasonCode.SCRAPE_MERGE_IDENTITY_UNVERIFIED,
        StepReasonCode.SCRAPE_JOIN_NAME_TAKEN,
        StepReasonCode.SCRAPE_LIBRARY_FOLDER_TAKEN,
        StepReasonCode.SCRAPE_KEY_REFUSED,
        StepReasonCode.SCRAPE_QUESTION_UNWRITTEN,
        StepReasonCode.SCRAPE_ARTWORK_FAILED,
        StepReasonCode.SCRAPE_ARTWORK_RECOVERY_FAILED,
        StepReasonCode.SCRAPE_IMAGE_MISSING,
        StepReasonCode.SCRAPE_IMAGE_UNREAD,
        StepReasonCode.SCRAPE_EPISODE_NFO_FAILED,
        StepReasonCode.SCRAPE_EPISODE_NFO_UNREADABLE,
        StepReasonCode.SCRAPE_EPISODE_EXISTS,
        StepReasonCode.SCRAPE_SPECIAL_KEPT,
        StepReasonCode.SCRAPE_EPISODES_NOT_RENAMED,
        StepReasonCode.SCRAPE_EPISODES_UNMATCHED,
        StepReasonCode.SCRAPE_EPISODE_COVERAGE_UNKNOWN,
        StepReasonCode.SCRAPE_EPISODE_TITLE_DIFFERS,
        StepReasonCode.SCRAPE_NAMES_ANOTHER,
        StepReasonCode.SCRAPE_FOLDER_UNREADABLE,
        StepReasonCode.SCRAPE_FOLDER_REMOVED,
        StepReasonCode.SCRAPE_ROW_REPLACED,
        StepReasonCode.SCRAPE_ROW_UNKNOWN,
        StepReasonCode.SCRAPE_IDENTITY_MISMATCH,
        StepReasonCode.SCRAPE_LOW_CONFIDENCE,
        StepReasonCode.CLEANUP_REMOVE_FAILED,
        StepReasonCode.ENFORCE_SANITIZE_FAILED,
        StepReasonCode.ENFORCE_NAME_COLLISION,
        StepReasonCode.ENFORCE_EPISODE_MOVE_FAILED,
        StepReasonCode.ENFORCE_NFO_UNREADABLE,
        StepReasonCode.ENFORCE_TVSHOW_NFO_MISSING,
        StepReasonCode.ENFORCE_MERGE_LANDING_KEPT,
        StepReasonCode.ENFORCE_COLLISION_KEPT,
        StepReasonCode.ENFORCE_INCOHERENT,
        StepReasonCode.VERIFY_BLOCKED,
        StepReasonCode.VERIFY_VIDEO_BROKEN,
        StepReasonCode.VERIFY_AUDIO_MISSING,
        StepReasonCode.TRAILERS_STATE_LOCKED,
        StepReasonCode.TRAILERS_STATE_WRITE_FAILED,
        StepReasonCode.DISPATCH_SPECIAL_KEPT,
        StepReasonCode.DISPATCH_SPECIAL_NOT_RENAMED,
        StepReasonCode.DISPATCH_NO_CATEGORY,
        StepReasonCode.DISPATCH_ILLEGAL_NAMES,
        StepReasonCode.DISPATCH_DISK_FULL,
        StepReasonCode.DISPATCH_DISK_NOT_CONNECTED,
        StepReasonCode.DISPATCH_NO_DISK_WITH_ROOM,
        StepReasonCode.DISPATCH_REPLACE_IDENTITY_CONFLICT,
        StepReasonCode.DISPATCH_MERGE_IDENTITY_CONFLICT,
        StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED,
        StepReasonCode.DISPATCH_MERGE_LANDING_KEPT,
        StepReasonCode.DISPATCH_FOLDER_UNLISTED,
        StepReasonCode.DISPATCH_EXISTING_COPY_UNKNOWN,
        StepReasonCode.DISPATCH_DISK_FAILING,
        StepReasonCode.DISPATCH_SEED_OBLIGATIONS_UNKNOWN,
        StepReasonCode.DISPATCH_SEED_OWED,
        StepReasonCode.DISPATCH_SEED_RULES_UNWRITTEN,
        StepReasonCode.DISPATCH_SEED_CLIENT_UNREAD,
        StepReasonCode.DISPATCH_ASIDE_LEFT,
        StepReasonCode.DISPATCH_REMOVAL_UNFINISHED,
        StepReasonCode.DISPATCH_DESTINATION_REFUSED,
        StepReasonCode.DISPATCH_FAILED,
        StepReasonCode.DISPATCH_MERGE_BACKUP_LEFT,
    }
)


def staging_relative(path: Path, staging_dir: Path) -> str:
    """Give *path* as a parameter: a path inside the staging.

    Args:
        path: A path of an item.
        staging_dir: The staging root.

    Returns:
        The path under *staging_dir*, or *path* whole when it is not under it.
    """
    if path.is_relative_to(staging_dir):
        return path.relative_to(staging_dir).as_posix()
    return str(path)


#: The ``cause`` of a ``SCRAPE_FAILED`` whose question for a person could not be recorded: the next run asks it again.
QUESTION_UNWRITTEN = "question_unwritten"

#: A parameter: a string, a number or a list of names.
ReasonParam = str | int | float | list[str]


def _is_param(value: object) -> bool:
    """Tell whether *value* is a string, a number or a list of names.

    Args:
        value: The candidate parameter.

    Returns:
        True for the three accepted shapes; a ``bool`` is not a number here.
    """
    if isinstance(value, list):
        return all(isinstance(item, str) for item in value)
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class StepReason:
    """One reason of a step: a code and the facts the interface words it with.

    Attributes:
        code: What happened.
        params: The facts, by the names the code's comment gives.
    """

    code: StepReasonCode
    params: dict[str, ReasonParam] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse a parameter that is no string, number or list of names.

        An exception object is refused here: its message can carry a URL with a key.

        Raises:
            TypeError: A parameter has another shape; the message names it, never its value.
        """
        for name, value in self.params.items():
            if not _is_param(value):
                raise TypeError(f"reason {self.code}: parameter {name!r} is a {type(value).__name__}")
