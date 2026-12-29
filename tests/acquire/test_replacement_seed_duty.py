"""``replacement_seed_duty``: what filing a replacement over a held film meets of its seeding.

The replacement dialog's ``seedDuty`` must say what the filing WILL do, so it is read from the very
functions the filing calls, in its order: the permit (``may_delete``), then, on a veto, what the filing
would break (``filing_break``). THE SAME DERIVATION is tested here: for each store-and-client state, one
test asks the field AND runs the filing's decision on the same fixtures (``dispatch/_item.py``'s own
sequence), and asserts they agree: the filing replaces ⇔ the field is ``none`` or ``seedsElsewhere``; it
waits ⇔ ``waits`` or ``unknown``; it skips on unreadable obligations ⇔ null. It falls when either side
changes alone.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from unittest.mock import patch

import pytest

from personalscraper.acquire.delete_authority import (
    SEED_DUTY_ELSEWHERE,
    SEED_DUTY_NONE,
    SEED_DUTY_UNKNOWN,
    SEED_DUTY_WAITS,
    DeleteAuthority,
    build_delete_authority,
)
from personalscraper.acquire.domain import SeedObligation, SeedRuleName
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TorrentScope, TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW, FilingBreak, ObligationsUnreadable
from personalscraper.core.event_bus import EventBus

_ECONOMIES = {"tracker-a": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=0, min_ratio=1.0)}
OWED = "0wed" + "0" * 36

#: What the filing does over the held folder: it replaces it, waits staged for the seeding, or skips unread.
Filing = Literal["replaces", "waits", "skips"]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An acquire store on a temp ``acquire.db``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    built = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield built
    finally:
        built.close()


class _Client:
    """A torrent client whose by-hash listing answers the torrents it lists, or refuses to answer."""

    def __init__(
        self, contents: dict[str, Path | None] | None = None, *, answers: bool = True, category: str = "mine"
    ) -> None:
        """Hold what the client lists.

        Args:
            contents: Info hash → where its files lie (``None``: listed with no content path).
            answers: ``False``: every listing raises (the client does not answer).
            category: The category every listed torrent sits in.
        """
        self.contents = contents or {}
        self.answers = answers
        self.category = category

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the listed torrents among *hashes*.

        Args:
            hashes: The info hashes asked.

        Returns:
            The torrents listed among them, each with its content path.

        Raises:
            ConnectionError: When the client does not answer.
        """
        if not self.answers:
            raise ConnectionError("client unreachable")
        asked = {one.lower() for one in hashes}
        return [
            TorrentItem(
                hash=h,
                name=h,
                size_bytes=1,
                progress=1.0,
                state="uploading",
                content_path=path,
                category=self.category,
            )
            for h, path in self.contents.items()
            if h.lower() in asked
        ]


@dataclass(frozen=True)
class _World:
    """One store-and-client state: the held film's folder and the authority over it."""

    folder: Path
    authority: DeleteAuthority
    store: ConcreteAcquireStore


def _world(
    store: ConcreteAcquireStore,
    tmp_path: Path,
    client: _Client | None,
    *,
    owed: bool = True,
    tracker: str = "tracker-a",
    seed_rule: SeedRuleName | None = None,
    scope: TorrentScope | None = None,
) -> _World:
    """A held film's folder with one seed obligation on its file, and the authority the filing builds.

    Args:
        store: The store.
        tmp_path: The test's temporary directory.
        client: The torrent client; ``None`` when none is configured.
        owed: The obligation still owes its seeding (else it is met by the wall clock on its floor).
        tracker: The obligation's tracker; one with no economy configured has no rule written.
        seed_rule: The rule written on the row (``unknown``: the tracker declares no economy).
        scope: The instance's scope in a shared client; ``None`` is the whole client.

    Returns:
        The world.
    """
    folder = tmp_path / "library" / "Film (1999)"
    folder.mkdir(parents=True)
    (folder / "Film.mkv").write_text("held copy")
    store.seed.add(
        SeedObligation(
            info_hash=OWED,
            source_tracker=tracker,
            min_seed_time_s=999_999 if owed else 60,
            min_ratio=1.0,
            added_at=int(time.time()) - (0 if owed else 3_600),
            dispatched_path=str(folder / "Film.mkv"),
            seed_rule=seed_rule,
        )
    )
    authority = build_delete_authority(
        store=store,
        torrent_client=client,  # type: ignore[arg-type]  # the by-hash listing alone is read
        economy=_ECONOMIES,
        scope=scope,
        event_bus=EventBus(),
    )
    return _World(folder=folder, authority=authority, store=store)


def _filing(world: _World) -> Filing:
    """Run the filing's decision over the held folder, as a film's replace runs it (``dispatch/_item.py``).

    The permit first: obligations that cannot be read skip the filing. A veto then asks what the filing would
    break over the folder whole (a film's replace destroys it): anything but ``NONE`` waits.

    Args:
        world: The state.

    Returns:
        What the filing does.
    """
    try:
        decision = world.authority.may_delete(world.folder)
    except ObligationsUnreadable:
        return "skips"
    if decision is ALLOW:
        return "replaces"
    return "replaces" if world.authority.filing_break(world.folder, (world.folder,)) is FilingBreak.NONE else "waits"


#: The filing's act each answer of the field announces.
_ANNOUNCES: dict[str | None, Filing] = {
    SEED_DUTY_NONE: "replaces",
    SEED_DUTY_ELSEWHERE: "replaces",
    SEED_DUTY_WAITS: "waits",
    SEED_DUTY_UNKNOWN: "waits",
    None: "skips",
}


def _field(world: _World) -> str | None:
    """Ask the field over the held folder.

    Args:
        world: The state.

    Returns:
        The duty, ``None`` when the obligations cannot be read.
    """
    answer = world.authority.replacement_seed_duty(world.folder)
    return None if answer is None else answer.duty


class TestTheSameDerivation:
    """For each store-and-client state, the field says what the filing does."""

    def test_none_nothing_is_owed(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A met obligation: the permit allows, the filing replaces, the field says ``none``."""
        world = _world(store, tmp_path, _Client(), owed=False)

        answer = world.authority.replacement_seed_duty(world.folder)

        assert answer is not None and (answer.duty, answer.owed_until) == (SEED_DUTY_NONE, None)
        assert _filing(world) == _ANNOUNCES[answer.duty]

    def test_seeds_elsewhere_the_torrent_seeds_its_own_files(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Owed, the client lists the torrent with its files elsewhere: the filing replaces a copy."""
        world = _world(store, tmp_path, _Client({OWED: tmp_path / "downloads" / "Film"}))

        duty = _field(world)

        assert duty == SEED_DUTY_ELSEWHERE
        assert _filing(world) == _ANNOUNCES[duty] == "replaces"

    def test_waits_the_torrent_seeds_the_held_folder(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Owed, the torrent seeds from the held folder's own files: the filing waits, the instant named."""
        folder = tmp_path / "library" / "Film (1999)"
        world = _world(store, tmp_path, _Client({OWED: folder}))

        answer = world.authority.replacement_seed_duty(world.folder)

        assert answer is not None and answer.duty == SEED_DUTY_WAITS
        assert answer.owed_until is not None
        assert _filing(world) == _ANNOUNCES[answer.duty] == "waits"

    @pytest.mark.parametrize(
        "client",
        [None, _Client(answers=False), _Client(), _Client({OWED: None})],
        ids=["no-client", "client-silent", "torrent-unlisted", "no-content-path"],
    )
    def test_unknown_where_the_torrent_seeds_from_cannot_be_read(
        self, store: ConcreteAcquireStore, tmp_path: Path, client: _Client | None
    ) -> None:
        """Owed, and where the torrent seeds from is not known: unknown is never free, the filing waits."""
        world = _world(store, tmp_path, client)

        duty = _field(world)

        assert duty == SEED_DUTY_UNKNOWN
        assert _filing(world) == _ANNOUNCES[duty] == "waits"

    def test_unknown_a_torrent_of_another_instance(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Owed, listed in another instance's category: not this instance's to read, ``unknown``."""
        folder = tmp_path / "library" / "Film (1999)"
        scope = TorrentScope(category="mine", download_root=tmp_path / "downloads")
        world = _world(store, tmp_path, _Client({OWED: folder}, category="theirs"), scope=scope)

        duty = _field(world)

        assert duty == SEED_DUTY_UNKNOWN
        assert _filing(world) == _ANNOUNCES[duty]

    def test_null_the_obligations_cannot_be_read(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The obligations cannot be read: the filing skips, the field is null."""
        world = _world(store, tmp_path, _Client())

        with patch.object(store.seed, "find_active_under", side_effect=RuntimeError("database is locked")):
            duty = _field(world)
            filing = _filing(world)

        assert duty is None
        assert filing == _ANNOUNCES[duty] == "skips"

    @pytest.mark.parametrize(
        ("inside", "expected"), [(True, SEED_DUTY_WAITS), (False, SEED_DUTY_ELSEWHERE)], ids=["in-folder", "elsewhere"]
    )
    def test_a_row_whose_rule_is_unknown_is_owed_with_no_instant(
        self, store: ConcreteAcquireStore, tmp_path: Path, inside: bool, expected: str
    ) -> None:
        """A grab's row whose tracker declares no economy (rule ``unknown``): owed, never free, no date named."""
        folder = tmp_path / "library" / "Film (1999)"
        where = folder if inside else tmp_path / "downloads" / "Film"
        world = _world(store, tmp_path, _Client({OWED: where}), tracker="tracker-b", seed_rule="unknown")

        answer = world.authority.replacement_seed_duty(world.folder)

        assert answer is not None and answer.duty == expected
        assert answer.owed_until is None, "no instant can be named while the rules are not written"
        assert _filing(world) == _ANNOUNCES[answer.duty]


def _warned(capture: pytest.LogCaptureFixture) -> list[str]:
    """The events logged at warning or above.

    Args:
        capture: The log.

    Returns:
        Their names.
    """
    return [
        str(record.msg["event"]) if isinstance(record.msg, dict) else record.getMessage()
        for record in capture.records
        if record.levelno >= logging.WARNING
    ]


@pytest.mark.parametrize(
    ("state", "facts"),
    [
        ("seeds its own copy", {}),
        ("rules not written", {"tracker": "tracker-b", "seed_rule": "unknown"}),
        ("its place unknown", {}),
        ("absent from the client", {}),
    ],
)
def test_a_screen_that_asks_warns_of_no_veto_and_the_filing_does(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture, state: str, facts: dict[str, object]
) -> None:
    """A search showed two vetoes in the log though nothing was being deleted (dev replay, 2026-12-29)."""
    listed: dict[str, Path | None] = {OWED: tmp_path / "torrents" / "Film.mkv"}
    if state == "its place unknown":
        listed = {OWED: None}
    elif state == "absent from the client":
        listed = {}
    world = _world(store, tmp_path, _Client(listed), **facts)  # type: ignore[arg-type]

    with caplog.at_level(logging.DEBUG):
        assert _field(world) not in (None, SEED_DUTY_NONE)
        assert _warned(caplog) == []
        assert not any("copy_replaced" in record.getMessage() for record in caplog.records if record.levelno > 10)
        caplog.clear()
        _filing(world)
    assert any("delete_authority.veto" in event for event in _warned(caplog))


def test_what_a_screen_cannot_read_is_still_warned_of(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A client that does not answer is a fault, whoever asks."""
    world = _world(store, tmp_path, _Client(answers=False))

    with caplog.at_level(logging.DEBUG):
        assert _field(world) == SEED_DUTY_UNKNOWN

    assert [event for event in _warned(caplog) if "filing_break.unreadable" in event]
