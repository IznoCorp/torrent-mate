"""The cross-seed publication store: one row per (origin, tracker) ever asked."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from personalscraper.acquire._ports import PublicationSubStore
from personalscraper.acquire.domain import CrossSeedPublication, CrossSeedPublicationState
from personalscraper.acquire.store import ConcreteAcquireStore


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A temporary acquire store.

    Args:
        tmp_path: Pytest's temporary directory.

    Yields:
        The store, closed afterwards.
    """
    acquire = ConcreteAcquireStore(tmp_path / "acquire.db")
    yield acquire
    acquire.close()


def _prepare(store: ConcreteAcquireStore, source: str = "aa", tracker: str = "c411", at: float = 10.0) -> bool:
    """Prepare a publication.

    Args:
        store: The store.
        source: The origin's hash.
        tracker: The tracker.
        at: The preparation's instant.

    Returns:
        What :meth:`prepare` answered.
    """
    return store.publications.prepare(
        source, tracker, title="Some.Release", sheet_digest="digest", asked_by="account-1", at=at
    )


def test_the_name_the_tracker_asked_for_is_recorded_with_the_built_torrent(store: ConcreteAcquireStore) -> None:
    """The tracker's naming rules renamed the release: its list and its search know that name."""
    assert _prepare(store)

    assert store.publications.built("aa", "c411", "bbbb", title="Some.Release.VFF.EAC3.5.1")

    publication = store.publications.get("aa", "c411")
    assert publication is not None
    assert (publication.title, publication.info_hash) == ("Some.Release.VFF.EAC3.5.1", "bbbb")


def test_a_built_torrent_without_a_name_keeps_the_prepared_one(store: ConcreteAcquireStore) -> None:
    """No name given: the release's own, recorded at its preparation, stays."""
    assert _prepare(store)

    assert store.publications.built("aa", "c411", "bbbb")

    publication = store.publications.get("aa", "c411")
    assert publication is not None
    assert publication.title == "Some.Release"


def _to_state(store: ConcreteAcquireStore, state: CrossSeedPublicationState, source: str = "aa") -> None:
    """Bring a publication to *state* by the store's own writes.

    Args:
        store: The store.
        state: The state to reach.
        source: The origin's hash.
    """
    publications = store.publications
    assert _prepare(store, source)
    if state == "prepared":
        return
    assert publications.built(source, "c411", f"built-{source}")
    if state == "refused":
        assert publications.answered_refused(source, "c411", at=30.0)
        return
    assert publications.claim_sending(source, "c411", at=20.0)
    if state == "unanswered":
        assert publications.unanswered(source, "c411")
    if state in ("sent", "listed"):
        assert publications.answered_sent(source, "c411", at=30.0, site_id="42", site_hash=f"site-{source}")
    if state == "listed":
        assert publications.listed(source, "c411")


def test_the_store_satisfies_its_port(store: ConcreteAcquireStore) -> None:
    """``store.publications`` is the port's implementation."""
    assert isinstance(store.publications, PublicationSubStore)


def test_a_pair_never_asked_has_no_publication(store: ConcreteAcquireStore) -> None:
    """Nothing is stored before a preparation."""
    assert store.publications.get("aa", "c411") is None
    assert store.publications.by_hash("aa") == []
    assert store.publications.open_ones() == []
    assert store.publications.waiting(followed_before=1e12) == []


def test_a_preparation_is_stored_without_a_hash(store: ConcreteAcquireStore) -> None:
    """The row exists before the torrent is built, its origin in lower case."""
    assert _prepare(store, "AA")

    assert store.publications.get("Aa", "c411") == CrossSeedPublication(
        source_hash="aa",
        tracker="c411",
        state="prepared",
        title="Some.Release",
        sheet_digest="digest",
        asked_by="account-1",
        prepared_at=10.0,
    )


def test_a_title_may_be_unknown_at_the_preparation(store: ConcreteAcquireStore) -> None:
    """An origin that left the client before the lane passed still gets its row."""
    assert store.publications.prepare("aa", "c411", title=None, sheet_digest="digest", asked_by="account-1", at=1.0)

    held = store.publications.get("aa", "c411")
    assert held is not None
    assert held.title is None


def test_a_publication_is_found_by_either_hash(store: ConcreteAcquireStore) -> None:
    """The hash TorrentMate built and the tracker's own both name the publication, in any case."""
    _prepare(store)
    assert store.publications.built("AA", "c411", "OURS")
    assert store.publications.claim_sending("aa", "c411", at=20.0)
    assert store.publications.answered_sent("aa", "c411", at=30.0, site_id="42", site_hash="THEIRS")

    held = store.publications.get("aa", "c411")
    assert held is not None
    assert (held.info_hash, held.site_hash, held.site_id) == ("ours", "theirs", "42")
    assert (held.state, held.sent_at, held.answered_at) == ("sent", 20.0, 30.0)
    assert store.publications.by_hash("Ours") == [held]
    assert store.publications.by_hash("Theirs") == [held]
    assert store.publications.by_hash("aa") == []


def test_two_processes_claiming_at_once_give_one_sender(tmp_path: Path) -> None:
    """Two stores on one file claim the sending at the same instant: one is true, one false."""
    db_path = tmp_path / "acquire.db"
    sources = [f"source{index}" for index in range(20)]
    setup = ConcreteAcquireStore(db_path)
    for source in sources:
        _prepare(setup, source)
        setup.publications.built(source, "c411", f"built-{source}")
    setup.close()
    barrier = threading.Barrier(2)
    claims: dict[str, list[bool]] = {source: [] for source in sources}

    def claim() -> None:
        """Claim every sending through a store of its own."""
        own = ConcreteAcquireStore(db_path)
        publications = own.publications
        for source in sources:
            barrier.wait()
            claims[source].append(publications.claim_sending(source, "c411", at=20.0))
        own.close()

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(sorted(answers) == [False, True] for answers in claims.values()), claims


@pytest.mark.parametrize("state", ["sending", "unanswered", "sent", "listed"])
def test_nothing_is_prepared_over_a_publication_that_may_be_online(
    store: ConcreteAcquireStore, state: CrossSeedPublicationState
) -> None:
    """A second publication is refused, the row untouched."""
    _to_state(store, state)
    held = store.publications.get("aa", "c411")

    assert not _prepare(store, at=99.0)

    assert store.publications.get("aa", "c411") == held


def test_a_refused_publication_may_be_prepared_again(store: ConcreteAcquireStore) -> None:
    """The new preparation keeps nothing of the refused one."""
    _to_state(store, "refused")

    assert _prepare(store, at=99.0)

    assert store.publications.get("aa", "c411") == CrossSeedPublication(
        source_hash="aa",
        tracker="c411",
        state="prepared",
        title="Some.Release",
        sheet_digest="digest",
        asked_by="account-1",
        prepared_at=99.0,
    )


Write = Callable[[ConcreteAcquireStore], bool]

#: Each write of the store, with the states it moves a publication from.
_WRITES: dict[str, tuple[Write, set[CrossSeedPublicationState]]] = {
    "built": (lambda s: s.publications.built("aa", "c411", "other"), {"prepared"}),
    "claim_sending": (lambda s: s.publications.claim_sending("aa", "c411", at=50.0), {"prepared"}),
    "answered_sent": (lambda s: s.publications.answered_sent("aa", "c411", at=50.0), {"sending", "unanswered"}),
    "answered_refused": (
        lambda s: s.publications.answered_refused("aa", "c411", at=50.0),
        {"prepared", "sending", "unanswered"},
    ),
    "unanswered": (lambda s: s.publications.unanswered("aa", "c411"), {"sending"}),
    "listed": (lambda s: s.publications.listed("aa", "c411"), {"sent", "unanswered"}),
    "followed": (lambda s: s.publications.followed("aa", "c411", at=50.0), {"sent", "unanswered"}),
}


@pytest.mark.parametrize("state", ["prepared", "sending", "unanswered", "refused", "sent", "listed"])
@pytest.mark.parametrize("write", list(_WRITES))
def test_a_write_moves_a_publication_only_from_its_own_states(
    store: ConcreteAcquireStore, write: str, state: CrossSeedPublicationState
) -> None:
    """From any other state the write answers false and leaves the row as it was."""
    _to_state(store, state)
    held = store.publications.get("aa", "c411")
    call, sources = _WRITES[write]

    assert call(store) is (state in sources)

    if state not in sources:
        assert store.publications.get("aa", "c411") == held


def test_a_write_on_a_pair_never_asked_writes_nothing(store: ConcreteAcquireStore) -> None:
    """No write creates a row but the preparation."""
    for name, (call, _) in _WRITES.items():
        assert not call(store), name

    assert store.publications.get("aa", "c411") is None


def test_each_ending_is_read_back(store: ConcreteAcquireStore) -> None:
    """Each state keeps the instants it was given."""
    for state in ("refused", "unanswered", "listed"):
        _to_state(store, state, state)

    refused = store.publications.get("refused", "c411")
    unanswered = store.publications.get("unanswered", "c411")
    listed = store.publications.get("listed", "c411")

    assert refused is not None and unanswered is not None and listed is not None
    assert (refused.state, refused.sent_at, refused.answered_at) == ("refused", None, 30.0)
    assert (unanswered.state, unanswered.sent_at, unanswered.answered_at) == ("unanswered", 20.0, None)
    assert (listed.state, listed.sent_at, listed.answered_at, listed.site_id) == ("listed", 20.0, 30.0, "42")


def test_the_open_ones_are_those_not_ended(store: ConcreteAcquireStore) -> None:
    """A publication is open while prepared, sending or unanswered."""
    for state in ("prepared", "sending", "unanswered", "refused", "sent", "listed"):
        _to_state(store, state, state)

    assert [row.source_hash for row in store.publications.open_ones()] == ["prepared", "sending", "unanswered"]


def test_the_waiting_ones_are_those_not_followed_since(store: ConcreteAcquireStore) -> None:
    """A sent or unanswered publication waits until it is followed, then until the follow grows old."""
    for state in ("prepared", "sending", "unanswered", "refused", "sent", "listed"):
        _to_state(store, state, state)

    assert [row.source_hash for row in store.publications.waiting(followed_before=100.0)] == ["sent", "unanswered"]

    assert store.publications.followed("sent", "c411", at=100.0)

    assert [row.source_hash for row in store.publications.waiting(followed_before=100.0)] == ["unanswered"]
    assert [row.source_hash for row in store.publications.waiting(followed_before=101.0)] == ["sent", "unanswered"]


def test_a_later_search_leaves_the_publication_and_clears_the_trackers_words(store: ConcreteAcquireStore) -> None:
    """The publication outlives the pair's rows, which a search replaces whole."""
    _to_state(store, "refused")
    held = store.publications.get("aa", "c411")
    store.cross_seed_pairs.write_outcome(
        "aa", "c411", state="error", reason="publish_failed", at=30.0, tracker_reason="Already uploaded"
    )

    store.cross_seed_pairs.write_outcome("aa", "c411", state="noMatch", at=40.0)

    pair = store.cross_seed_pairs.get("aa", "c411")
    assert pair is not None
    assert pair.tracker_reason is None
    assert store.publications.get("aa", "c411") == held


def test_the_claim_reaches_the_disk_before_the_request_leaves(store: ConcreteAcquireStore) -> None:
    """A power cut must not turn a sent publication back into ``prepared``, « nothing was sent »."""
    assert _prepare(store)
    conn = store.publications._conn  # type: ignore[attr-defined]
    seen: list[tuple[int, int]] = []

    def at_commit(statement: str) -> None:
        if statement.strip().upper() == "COMMIT":
            seen.append(
                (conn.execute("PRAGMA synchronous").fetchone()[0], conn.execute("PRAGMA fullfsync").fetchone()[0])
            )

    before = (conn.execute("PRAGMA synchronous").fetchone()[0], conn.execute("PRAGMA fullfsync").fetchone()[0])
    conn.set_trace_callback(at_commit)
    try:
        assert store.publications.claim_sending("aa", "c411", at=20.0)
    finally:
        conn.set_trace_callback(None)

    assert seen == [(2, 1)]  # FULL, and a real flush on macOS
    assert (conn.execute("PRAGMA synchronous").fetchone()[0], conn.execute("PRAGMA fullfsync").fetchone()[0]) == before


def test_the_sending_is_never_claimed_inside_a_transaction(store: ConcreteAcquireStore) -> None:
    """Nothing would be committed before the request leaves."""
    assert _prepare(store)

    with pytest.raises(RuntimeError), store.transaction():
        store.publications.claim_sending("aa", "c411", at=20.0)

    publication = store.publications.get("aa", "c411")
    assert publication is not None and publication.state == "prepared"


def test_a_refused_publication_prepared_again_forgets_its_sending(store: ConcreteAcquireStore) -> None:
    """``sent_at`` says a sending, ``followed_at`` a question: neither outlives the refusal."""
    assert _prepare(store)
    assert store.publications.claim_sending("aa", "c411", at=20.0)
    assert store.publications.unanswered("aa", "c411")
    assert store.publications.followed("aa", "c411", at=25.0)
    assert store.publications.answered_refused("aa", "c411", at=30.0)

    assert _prepare(store, at=40.0)

    publication = store.publications.get("aa", "c411")
    assert publication is not None
    assert (publication.sent_at, publication.answered_at, publication.followed_at) == (None, None, None)


def test_a_prepared_publication_may_be_prepared_again(store: ConcreteAcquireStore) -> None:
    """Only the four states that may be online refuse it."""
    assert _prepare(store)

    assert _prepare(store, at=40.0)


def test_what_ended_with_its_entry_still_claimed_is_unfinished(store: ConcreteAcquireStore) -> None:
    """The pair's claim of the publication's hash says an entry is still to be dealt with."""
    _to_state(store, "sent", source="aa")
    _to_state(store, "refused", source="bb")
    _to_state(store, "sent", source="cc")
    _to_state(store, "prepared", source="dd")
    assert store.cross_seed_pairs.begin_attempt("aa", "c411", "built-aa", 1.0)
    assert store.cross_seed_pairs.begin_attempt("bb", "c411", "built-bb", 1.0)
    assert store.cross_seed_pairs.begin_attempt("cc", "c411", "another-candidate", 1.0)

    assert [one.source_hash for one in store.publications.unfinished()] == ["aa", "bb"]


@pytest.mark.parametrize(
    ("state", "pair", "kept"),
    [
        ("prepared", None, True),
        ("sending", None, True),
        ("unanswered", "error", True),
        ("refused", None, False),
        ("sent", None, True),
        ("sent", "noMatch", True),
        ("sent", "error", True),
        ("sent", "active", False),
        ("sent", "stopped", False),
        ("listed", "error", True),
        ("listed", "active", False),
    ],
)
def test_the_files_of_a_publication_that_is_out_or_may_be_are_kept(
    store: ConcreteAcquireStore, state: CrossSeedPublicationState, pair: str | None, kept: bool
) -> None:
    """By the origin's hash or the entry's: every open one, and a sent one whose pair is not running."""
    _to_state(store, state)
    pairs = store.cross_seed_pairs
    if pair == "stopped":
        pairs.write_outcome("aa", "c411", state="active", at=1.0, entry_hash="built-aa")
        assert pairs.stop("aa", "c411", "removed", 2.0)
    elif pair is not None:
        pairs.write_outcome("aa", "c411", state=pair, at=1.0)  # type: ignore[arg-type]

    assert store.publications.keeps_files("AA") is kept
    if state != "prepared":
        assert store.publications.keeps_files("built-aa") is kept


# ---------------------------------------------------------------------------
# A draft (migration 035)
# ---------------------------------------------------------------------------


def _to_draft(store: ConcreteAcquireStore, state: CrossSeedPublicationState, source: str = "aa") -> None:
    """Bring a publication to *state* by the writes of a draft.

    Args:
        store: The store.
        state: ``sending``, ``draft`` or ``draft_missing``.
        source: The origin's hash.
    """
    publications = store.publications
    assert publications.prepare(
        source, "c411", title="Some.Release", sheet_digest="digest", asked_by="account-1", at=10.0, act="draft"
    )
    assert publications.built(source, "c411", f"built-{source}")
    assert publications.claim_sending(source, "c411", at=20.0)
    if state == "sending":
        return
    assert publications.drafted(source, "c411", draft_id="d1")
    if state == "draft_missing":
        assert publications.draft_missing(source, "c411", at=40.0)


def test_a_draft_moves_the_sending_date_to_its_own(store: ConcreteAcquireStore) -> None:
    """``sent_at`` stays the date of a publication; a draft not found is dated when first seen so."""
    _to_draft(store, "draft")
    held = store.publications.get("aa", "c411")
    assert held is not None
    assert (held.state, held.act, held.draft_id, held.draft_at, held.sent_at) == ("draft", "draft", "d1", 20.0, None)

    assert store.publications.draft_missing("aa", "c411", at=40.0)
    assert not store.publications.draft_missing("aa", "c411", at=99.0)
    missing = store.publications.get("aa", "c411")
    assert missing is not None
    assert (missing.state, missing.draft_at, missing.sent_at) == ("draft_missing", 20.0, 40.0)

    assert store.publications.draft_found("aa", "c411", draft_id="d9")
    found = store.publications.get("aa", "c411")
    assert found is not None
    assert (found.state, found.draft_id, found.draft_at, found.sent_at) == ("draft", "d1", 20.0, None)


def test_a_sending_never_answered_may_go_straight_to_missing(store: ConcreteAcquireStore) -> None:
    """The claim's instant is the draft's date; an id learnt later is kept."""
    _to_draft(store, "sending")

    assert store.publications.draft_missing("aa", "c411", at=40.0)
    held = store.publications.get("aa", "c411")
    assert held is not None
    assert (held.draft_at, held.sent_at, held.draft_id) == (20.0, 40.0, None)

    assert store.publications.draft_found("aa", "c411", draft_id="d9")
    found = store.publications.get("aa", "c411")
    assert found is not None and found.draft_id == "d9"


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_nothing_is_prepared_over_a_draft(store: ConcreteAcquireStore, state: CrossSeedPublicationState) -> None:
    """Delete it first."""
    _to_draft(store, state)
    held = store.publications.get("aa", "c411")

    assert not _prepare(store, at=99.0)

    assert store.publications.get("aa", "c411") == held


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_a_draft_he_published_is_sent_when_that_is_learnt(
    store: ConcreteAcquireStore, state: CrossSeedPublicationState
) -> None:
    """``sent_at`` is the publication's, ``draft_at`` stays the draft's."""
    _to_draft(store, state)

    assert store.publications.answered_sent("aa", "c411", at=50.0)

    held = store.publications.get("aa", "c411")
    assert held is not None
    assert (held.state, held.sent_at, held.draft_at) == ("sent", 50.0, 20.0)


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_a_deleted_draft_is_refused_and_may_be_prepared_again(
    store: ConcreteAcquireStore, state: CrossSeedPublicationState
) -> None:
    """The new preparation keeps nothing of the draft."""
    _to_draft(store, state)

    assert store.publications.answered_refused("aa", "c411", at=50.0)
    assert _prepare(store, at=99.0)

    held = store.publications.get("aa", "c411")
    assert held is not None
    assert (held.act, held.draft_id, held.draft_at, held.sent_at) == ("publication", None, None, None)


def test_a_missing_draft_is_followed_and_may_be_listed(store: ConcreteAcquireStore) -> None:
    """The daily search also asks about it; a draft still there is not asked about."""
    _to_draft(store, "draft", "there")
    _to_draft(store, "draft_missing", "gone")

    assert [one.source_hash for one in store.publications.waiting(followed_before=100.0)] == ["gone"]
    assert not store.publications.followed("there", "c411", at=100.0)
    assert not store.publications.listed("there", "c411")
    assert store.publications.followed("gone", "c411", at=100.0)
    assert store.publications.listed("gone", "c411")


def test_the_open_drafts_are_those_the_tracker_may_still_hold(store: ConcreteAcquireStore) -> None:
    """Of one tracker, or of all."""
    _to_draft(store, "draft", "aa")
    _to_draft(store, "draft_missing", "bb")
    _to_draft(store, "sending", "cc")

    assert [one.source_hash for one in store.publications.open_drafts()] == ["aa", "bb"]
    assert [one.source_hash for one in store.publications.open_drafts("c411")] == ["aa", "bb"]
    assert store.publications.open_drafts("v3x") == []
    assert [one.source_hash for one in store.publications.open_ones()] == ["cc"]


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_the_files_of_a_draft_are_kept(store: ConcreteAcquireStore, state: CrossSeedPublicationState) -> None:
    """By the origin's hash or the entry's."""
    _to_draft(store, state)

    assert store.publications.keeps_files("aa")
    assert store.publications.keeps_files("built-aa")


@pytest.mark.parametrize("state", ["draft", "draft_missing"])
def test_a_stop_leaves_the_pair_of_a_draft(store: ConcreteAcquireStore, state: CrossSeedPublicationState) -> None:
    """The pair holds an attempt a stop would otherwise write over."""
    _to_draft(store, state)
    assert store.cross_seed_pairs.begin_attempt("aa", "c411", "built-aa", 1.0)

    assert not store.cross_seed_pairs.stop("aa", "c411", "switch", 2.0)

    pair = store.cross_seed_pairs.get("aa", "c411")
    assert pair is not None and (pair.state, pair.attempt_hash) == (None, "built-aa")
