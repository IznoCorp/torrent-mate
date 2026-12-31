"""K6 P15 — ``PairsRead``: an origin's cross-seed, tracker by tracker (DESIGN § 2.7)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.cross_seed import _FAILURES
from personalscraper.app.supervisor.model import CrossSeedAct, CrossSeedJob
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.pairs import (
    CROSS_SEED_FAILURES,
    CrossSeedPairView,
    PairsRead,
    PublicationView,
    TorrentCrossSeed,
    draft_pages,
)
from personalscraper.app.tunnels.model import LibraryCorrection
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.core.tags import SEED_PURE
from tests.unit.app.trackers.read_fixtures import (
    HASH_A,
    HASH_B,
    HASH_C,
    NOW,
    KeeperFake,
    NoTunnels,
    Stores,
    config_with,
    entry,
)

_MOVIE = "Film.2020.1080p.BluRay.x264-GROUP"
_SHOW = "Show.S01E02.1080p.WEB.x264-GROUP"


@pytest.fixture
def stores(tmp_path: Path) -> Iterator[Stores]:
    """``acquire.db`` on the test's directory.

    Args:
        tmp_path: The test's directory.

    Yields:
        The stores.
    """
    built = Stores(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _config(base: Config, **switches: bool) -> Config:
    """Four trackers on and switched on, digitalcore taking no film.

    Args:
        base: The synthetic configuration.
        **switches: Each tracker whose cross-seed switch is not the default (on).

    Returns:
        The configuration.
    """
    names = ("c411", "v3x", "digitalcore", "draupnirr")
    tracker = TrackerConfig(
        providers={name: TrackerProviderConfig(enabled=True, cross_seed=switches.get(name, True)) for name in names},
        priority=list(names),
        priority_by_media_type={"movie": ["c411", "v3x", "draupnirr"]},
    )
    return config_with(base).model_copy(update={"tracker": tracker})


def _read(
    config: Config, stores: Stores, *items: object, asked: tuple[CrossSeedJob, ...] = ()
) -> dict[str, TorrentCrossSeed]:
    """Read the pairs of some entries.

    Args:
        config: The configuration.
        stores: The stores.
        *items: The client's entries.
        asked: The open cross-seed requests.

    Returns:
        Origin hash → its cross-seed.
    """
    return PairsRead(NoTunnels(), lambda: asked).read(config, stores.seeding, list(items))  # type: ignore[arg-type]


def _by_tracker(cross_seed: TorrentCrossSeed) -> dict[str, CrossSeedPairView]:
    """Key an origin's pairs by tracker.

    Args:
        cross_seed: The origin's cross-seed.

    Returns:
        Tracker → pair.
    """
    return {pair.tracker: pair for pair in cross_seed.pairs}


def _origin(name: str = _MOVIE, **facts: object) -> object:
    """An origin downloaded from C411.

    Args:
        name: Its release name.
        **facts: Further facts of the entry.

    Returns:
        The entry.
    """
    return entry(HASH_A, name=name, tags=["c411"], **facts)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("state", "reason", "entry_hash"),
    [("active", None, HASH_B), ("error", "verify_timeout", None), ("noMatch", None, None)],
)
def test_a_stored_outcome_is_the_pairs_word(
    test_config: Config, stores: Stores, state: str, reason: str | None, entry_hash: str | None
) -> None:
    """``active``, ``error`` and ``noMatch`` are the stored row's."""
    stores.seeding.cross_seed_pairs.write_outcome(
        HASH_A,
        "v3x",
        state=state,  # type: ignore[arg-type]
        at=NOW,
        reason=reason,  # type: ignore[arg-type]
        candidate="Candidate",
        via="search",
        entry_hash=entry_hash,
    )

    pair = _by_tracker(_read(_config(test_config), stores, _origin())[HASH_A])["v3x"]

    assert (pair.state, pair.reason, pair.entry_hash, pair.at) == (state, reason, entry_hash, NOW)
    found = state != "noMatch"
    assert (pair.candidate, pair.via) == (("Candidate", "search") if found else (None, None))
    assert (pair.wait_reason, pair.stopped_at, pair.stop_cause) == (None, None, None)


def test_a_stopped_pair_says_when_and_why_and_no_reason(test_config: Config, stores: Stores) -> None:
    """``stopped`` carries its stop alone: the reason, candidate and date of the run are not projected."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW - 10, candidate="C", via="search", entry_hash=HASH_B)
    pairs.stop(HASH_A, "v3x", "switch", NOW)

    pair = _by_tracker(_read(_config(test_config), stores, _origin())[HASH_A])["v3x"]

    assert pair == CrossSeedPairView(
        tracker="v3x",
        state="stopped",
        stopped_at=NOW,
        stop_cause="switch",
    )


def test_a_tracker_taking_no_such_medium_is_without(test_config: Config, stores: Stores) -> None:
    """``trackerWithout``: no row, and the tracker's search order leaves out this kind."""
    read = _by_tracker(_read(_config(test_config), stores, _origin())[HASH_A])

    assert read["digitalcore"].state == "trackerWithout"
    assert read["v3x"].state == "notSearched"
    show = _by_tracker(_read(_config(test_config), stores, _origin(_SHOW))[HASH_A])
    assert show["digitalcore"].state == "notSearched"


def test_a_pair_never_searched_says_what_it_waits_on(test_config: Config, stores: Stores) -> None:
    """``downloading`` while the origin is incomplete, ``quota`` while the day is spent, else nothing."""
    config = _config(test_config).model_copy(update={"cross_seed": CrossSeedConfig(max_searches_per_day=1)})

    assert _by_tracker(_read(config, stores, _origin())[HASH_A])["v3x"].wait_reason is None
    assert _by_tracker(_read(config, stores, _origin(progress=0.5))[HASH_A])["v3x"].wait_reason == "downloading"
    stores.seeding.cross_seed.claim_search(1, 0, time.time())
    assert _by_tracker(_read(config, stores, _origin())[HASH_A])["v3x"].wait_reason == "quota"


def test_one_pair_per_other_tracker_switched_on_or_holding_a_row(test_config: Config, stores: Stores) -> None:
    """A tracker switched off keeps its « stoppé » and its « actif »; without a row it is not listed."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_B)
    pairs.write_outcome(HASH_A, "digitalcore", state="active", at=NOW, entry_hash=HASH_C)
    pairs.stop(HASH_A, "digitalcore", "switch", NOW)

    off = _config(test_config, v3x=False, digitalcore=False, draupnirr=False)
    read = _by_tracker(_read(off, stores, _origin())[HASH_A])

    assert {name: pair.state for name, pair in read.items()} == {"v3x": "active", "digitalcore": "stopped"}
    on = _by_tracker(_read(_config(test_config), stores, _origin())[HASH_A])
    assert list(on) == ["v3x", "digitalcore", "draupnirr"]


def test_an_origin_of_no_configured_tracker_is_offered_to_each(test_config: Config, stores: Stores) -> None:
    """O-2 A: no origin tracker is left out."""
    read = _read(_config(test_config), stores, entry(HASH_A, name=_MOVIE))

    assert list(_by_tracker(read[HASH_A])) == ["c411", "v3x", "digitalcore", "draupnirr"]


def test_a_cross_seeds_own_entry_is_no_origin(test_config: Config, stores: Stores) -> None:
    """An entry a pair names, or tagged a cross-seed, has no block of its own."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_B.upper())
    pairs.begin_attempt(HASH_A, "draupnirr", HASH_C, NOW)
    tagged = "d" * 40

    read = _read(
        _config(test_config),
        stores,
        _origin(),
        entry(HASH_B),
        entry(HASH_C),
        entry(tagged, tags=[SEED_PURE]),
    )

    assert list(read) == [HASH_A]


def test_a_ratio_torrent_is_no_origin(test_config: Config, stores: Stores) -> None:
    """RWK's torrents are never searched on another tracker, so no pair of theirs waits for a search."""
    kept = entry(HASH_B, name=_MOVIE, tags=["c411", "rwk-prod"])

    assert list(_read(_config(test_config), stores, _origin(), kept)) == [HASH_A]


def test_an_exclusion_marks_its_pair_and_the_titles_all(test_config: Config, stores: Stores) -> None:
    """``excluded`` is the pair's or its title's; ``title_excluded`` the title's alone."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.exclude_pair(HASH_A, "v3x")

    pair_only = _read(_config(test_config), stores, _origin())[HASH_A]
    pairs.exclude_title([f"hash:{HASH_A}"])
    whole = _read(_config(test_config), stores, _origin())[HASH_A]

    assert pair_only.title_excluded is False
    assert [pair.tracker for pair in pair_only.pairs if pair.excluded] == ["v3x"]
    assert whole.title_excluded is True
    assert all(pair.excluded for pair in whole.pairs)


@pytest.mark.parametrize(
    ("job", "searching"),
    [
        (CrossSeedJob(HASH_A, "v3x", by_hand=True), ["v3x"]),
        (CrossSeedJob(HASH_A, "v3x", by_hand=False), []),
        (CrossSeedJob(HASH_B, "v3x", by_hand=True), []),
        # Every tracker: those a pass could search, so neither the running one nor the one without the medium.
        (CrossSeedJob(HASH_A, None, by_hand=True), ["draupnirr"]),
    ],
)
def test_a_search_asked_by_hand_names_its_pairs(
    test_config: Config, stores: Stores, job: CrossSeedJob, searching: list[str]
) -> None:
    """``searching`` is true of the pairs an open hand request names."""
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_C)
    if job.tracker == "v3x":
        stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="noMatch", at=NOW)

    read = _read(_config(test_config), stores, _origin(), asked=(job,))[HASH_A]

    assert [pair.tracker for pair in read.pairs if pair.searching] == searching


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_a_search_naming_no_tracker_asks_no_drafted_pair(test_config: Config, stores: Stores, state: str) -> None:
    """A draft holds the pair's one attempt: it reads no search (K7 DESIGN § 2.13)."""
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="noMatch", at=NOW)
    stores.publication(state)  # type: ignore[arg-type]

    read = _by_tracker(
        _read(_config(test_config), stores, _origin(), asked=(CrossSeedJob(HASH_A, None, by_hand=True),))[HASH_A]
    )

    assert (read["v3x"].searching, read["draupnirr"].searching) == (False, True)


def test_the_failures_are_the_engines_and_the_two_of_an_upload() -> None:
    """A mismatch is not one; the engine's own set cannot drift from the read's."""
    assert CROSS_SEED_FAILURES == _FAILURES | {"creation_failed", "publish_failed"}


def _v3x(config: Config, stores: Stores, *, asked: tuple[CrossSeedJob, ...] = ()) -> CrossSeedPairView:
    """Read the origin's pair towards v3x.

    Args:
        config: The synthetic configuration.
        stores: The stores.
        asked: The open cross-seed requests.

    Returns:
        The pair.
    """
    return _by_tracker(_read(_config(config), stores, _origin(), asked=asked)[HASH_A])["v3x"]


def test_a_refused_publication_says_the_trackers_words(test_config: Config, stores: Stores) -> None:
    """``trackerReason`` is the row's, on ``publish_failed``."""
    stores.seeding.cross_seed_pairs.write_outcome(
        HASH_A, "v3x", state="error", at=NOW, reason="publish_failed", via="upload", tracker_reason="Duplicate"
    )

    pair = _v3x(test_config, stores)

    assert (pair.tracker_reason, pair.upload_issue) == ("Duplicate", None)


def test_a_publication_nothing_was_sent_of_says_why(test_config: Config, stores: Stores) -> None:
    """``uploadIssue`` is the row's closed code."""
    stores.seeding.cross_seed_pairs.write_outcome(
        HASH_A, "v3x", state="error", at=NOW, reason="creation_failed", via="upload", upload_issue="banned_team"
    )

    pair = _v3x(test_config, stores)

    assert (pair.tracker_reason, pair.upload_issue) == (None, "banned_team")


@pytest.mark.parametrize(
    ("state", "publication"),
    [
        ("prepared", None),
        ("refused", None),
        ("sent", PublicationView("pending", sent_at=NOW - 100)),
        ("listed", PublicationView("listed", sent_at=NOW - 100)),
        ("unanswered", PublicationView("unanswered", sent_at=NOW - 100)),
        ("draft", PublicationView("draft", draft_at=NOW - 100, draft_url="page:v3x:d1", discardable=True)),
        (
            "draft_missing",
            PublicationView(
                "draft_missing", sent_at=NOW - 40, draft_at=NOW - 100, draft_url="page:v3x:d1", discardable=True
            ),
        ),
    ],
)
def test_a_pair_says_the_publication_that_may_be_online_or_its_draft(
    test_config: Config, stores: Stores, state: str, publication: PublicationView | None
) -> None:
    """Read from the publication's own row; a draft's page is the tracker's."""
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="noMatch", at=NOW)
    stores.publication(state)  # type: ignore[arg-type]
    read = PairsRead(NoTunnels(), lambda: (), draft_url=lambda tracker, draft: f"page:{tracker}:{draft}")

    pairs = read.read(_config(test_config), stores.seeding, [_origin()])  # type: ignore[list-item]

    assert _by_tracker(pairs[HASH_A])["v3x"].publication == publication


@pytest.mark.parametrize(("draft_id", "discardable"), [("d1", True), (None, False)])
def test_only_a_draft_whose_id_is_recorded_is_offered_for_deletion(
    test_config: Config, stores: Stores, draft_id: str | None, discardable: bool
) -> None:
    """``discardable`` says the id is recorded: ``discardCrossSeedDraft`` refuses a draft without one.

    A draft the list found after a worker kill carries no id (K7 P14 F1): the panel must not offer a
    deletion the service answers ``cross_seed.no_draft``.
    """
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="noMatch", at=NOW)
    stores.publication("draft", draft_id=draft_id)
    read = PairsRead(NoTunnels(), lambda: (), draft_url=lambda tracker, draft: f"page:{tracker}:{draft}")

    pairs = read.read(_config(test_config), stores.seeding, [_origin()])  # type: ignore[list-item]

    publication = _by_tracker(pairs[HASH_A])["v3x"].publication
    assert publication is not None and publication.discardable is discardable


@pytest.mark.parametrize(
    ("state", "opened_at", "since"),
    [
        ("draft", NOW - 50, True),
        ("draft_missing", NOW - 50, True),
        ("draft", NOW - 200, False),
        ("sent", NOW - 50, True),
        ("listed", NOW - 50, True),
        ("unanswered", NOW - 50, True),
        ("listed", NOW - 200, False),
    ],
    ids=["draft", "missing draft", "drafted after it", "sent", "listed", "unanswered", "published after it"],
)
def test_a_draft_or_a_publication_written_before_a_correction_is_said(
    test_config: Config, stores: Stores, state: str, opened_at: float, since: bool
) -> None:
    """It describes the former film on the tracker's own site, which only its person can put right."""
    stores.seeding.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="noMatch", at=NOW)
    stores.publication(state)  # type: ignore[arg-type]
    stores.obligation(HASH_A, dispatched_path="/films/Heat (1995)")
    corrected = SimpleNamespace(
        library_corrections=lambda: [
            LibraryCorrection("/films/Heat (1995)", "tmdb:2", False, int(opened_at), None, None)
        ]
    )
    read = PairsRead(NoTunnels(), lambda: (), corrected=CorrectedMediaRead(corrected, lambda _folder, key: key))

    pairs = read.read(_config(test_config), stores.seeding, [_origin()])  # type: ignore[list-item]

    publication = _by_tracker(pairs[HASH_A])["v3x"].publication
    assert publication is not None and publication.corrected_since is since


def test_a_publication_outlives_a_cut_and_a_later_search(test_config: Config, stores: Stores) -> None:
    """The publication is not the pair's row, which every outcome replaces."""
    pairs = stores.seeding.cross_seed_pairs
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW - 80, via="upload", entry_hash=HASH_B)
    stores.publication("listed")
    pairs.stop(HASH_A, "v3x", "removed", NOW - 50)

    cut = _v3x(test_config, stores)
    pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, via="search", entry_hash=HASH_B)
    found = _v3x(test_config, stores)

    assert cut.publication == found.publication == PublicationView("listed", sent_at=NOW - 100)
    assert found.via == "search"


@pytest.mark.parametrize(
    ("act", "searching", "uploading"),
    [
        (CrossSeedAct.SEARCH, True, False),
        (CrossSeedAct.UPLOAD, False, True),
        (CrossSeedAct.DRAFT, False, True),
        (CrossSeedAct.FOLLOW, False, False),
    ],
)
def test_a_request_says_its_own_act(
    test_config: Config, stores: Stores, act: CrossSeedAct, searching: bool, uploading: bool
) -> None:
    """``uploading`` is an open publication or draft of the pair, never a search; and the reverse."""
    job = CrossSeedJob(HASH_A.upper(), "v3x", by_hand=True, act=act, sheet_digest="digest", asked_by="account")

    read = _by_tracker(_read(_config(test_config), stores, _origin(), asked=(job,))[HASH_A])

    assert (read["v3x"].searching, read["v3x"].uploading) == (searching, uploading)
    assert (read["draupnirr"].searching, read["draupnirr"].uploading) == (False, False)


def test_a_drafts_page_is_its_publishers_that_keeps_drafts() -> None:
    """A tracker whose publisher keeps none, or with no publisher, has no page; the table is built once."""
    built: list[int] = []

    def publishers() -> dict[str, object]:
        built.append(1)
        return {"c411": KeeperFake(), "v3x": object()}

    page = draft_pages(publishers)  # type: ignore[arg-type]
    assert built == []

    assert page("c411", "d1") == "https://tracker.invalid/drafts/d1"
    assert (page("v3x", "d1"), page("draupnirr", "d1")) == (None, None)
    assert built == [1]
