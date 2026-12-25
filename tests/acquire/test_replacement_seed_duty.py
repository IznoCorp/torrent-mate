"""``replacement_seed_duty``: what filing a replacement over a held film does to its seeding (row 1012).

The replacement dialog's ``seedDuty`` must say what the filing WILL do, so it is read from the very
functions the filing calls: the permit (``may_delete``), then the breach's own reading of the client
(``_broken_by``) and of the rows (``_owed``). THE SAME DERIVATION is tested here: for each store-and-client
state, one test asks the field AND runs the filing's decision on the same fixtures, and asserts they agree
(the filing stamps a breach ⇔ the field is ``breaks``; the filing waits ⇔ the field is null). It falls when
either side changes alone.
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
    SEED_DUTY_BREAKS,
    SEED_DUTY_ELSEWHERE,
    SEED_DUTY_NONE,
    SEED_DUTY_UNKNOWN,
    DeleteAuthority,
    build_delete_authority,
)
from personalscraper.acquire.domain import SeedObligation, SeedRuleName
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TorrentScope, TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW, ObligationsUnreadable
from personalscraper.core.event_bus import EventBus

_ECONOMIES = {"tracker-a": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=0, min_ratio=1.0)}
OWED = "0wed" + "0" * 36

#: What the filing did: ``waits`` (the obligations unreadable, the replacement kept staged), else the stamped hashes.
Filing = Literal["waits"] | frozenset[str]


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
    """Run the filing's decision over the held folder, as a film's replace runs it.

    The permit first: obligations that cannot be read keep the new version staged (torrent-mate#1504's skip).
    A veto then stamps the breach over the folder whole (a film's replace destroys it, ``_destroyed_payload``).

    Args:
        world: The state.

    Returns:
        ``waits``, or the hashes the filing stamped.
    """
    try:
        decision = world.authority.may_delete(world.folder)
    except ObligationsUnreadable:
        return "waits"
    if decision is not ALLOW:
        world.authority.mark_breach(world.folder, (world.folder,))
    return frozenset(
        record.obligation.info_hash.lower()
        for record in world.store.seed.list_records()
        if record.obligation.breached_at is not None
    )


def _agree(duty: str | None, filing: Filing) -> None:
    """Assert the field and the filing say the same thing.

    Args:
        duty: The field's answer.
        filing: What the filing did.
    """
    assert (duty is None) == (filing == "waits"), (duty, filing)
    if filing != "waits":
        assert (duty == SEED_DUTY_BREAKS) == bool(filing), (duty, filing)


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
    """For each store-and-client state, the field and the filing agree."""

    def test_none_nothing_is_owed(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A met obligation: the permit allows, the filing stamps nothing, the field says ``none``."""
        world = _world(store, tmp_path, _Client(), owed=False)

        duty = _field(world)

        assert duty == SEED_DUTY_NONE
        assert world.authority.replacement_seed_duty(world.folder).owed_until is None  # type: ignore[union-attr]
        _agree(duty, _filing(world))

    def test_seeds_elsewhere_the_torrent_seeds_its_own_files(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Owed, the client lists the torrent with its files elsewhere: nothing stamped, ``seedsElsewhere``."""
        world = _world(store, tmp_path, _Client({OWED: tmp_path / "downloads" / "Film"}))

        duty = _field(world)

        assert duty == SEED_DUTY_ELSEWHERE
        _agree(duty, _filing(world))

    def test_breaks_the_torrent_seeds_the_held_folder(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Owed, the client lists the torrent with its files in the held folder: the filing stamps, ``breaks``."""
        folder = tmp_path / "library" / "Film (1999)"
        world = _world(store, tmp_path, _Client({OWED: folder}))

        duty = _field(world)
        answer = world.authority.replacement_seed_duty(world.folder)

        assert duty == SEED_DUTY_BREAKS
        assert answer is not None and answer.owed_until is not None
        filing = _filing(world)
        assert filing == frozenset({OWED})
        _agree(duty, filing)

    @pytest.mark.parametrize("client", [None, _Client(answers=False)], ids=["no-client", "client-silent"])
    def test_unknown_the_client_does_not_answer(
        self, store: ConcreteAcquireStore, tmp_path: Path, client: _Client | None
    ) -> None:
        """Owed, the client does not answer: the filing stamps nothing (row 1013), the field says ``unknown``."""
        world = _world(store, tmp_path, client)

        duty = _field(world)

        assert duty == SEED_DUTY_UNKNOWN
        _agree(duty, _filing(world))

    def test_null_the_obligations_cannot_be_read(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The obligations cannot be read: the filing waits, the field is null."""
        world = _world(store, tmp_path, _Client())

        with patch.object(store.seed, "find_active_under", side_effect=RuntimeError("database is locked")):
            duty = _field(world)
            filing = _filing(world)

        assert duty is None
        _agree(duty, filing)

    def test_a_met_row_broken_beside_an_owed_row_elsewhere_is_no_breach(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """One row owed seeding elsewhere, one met row seeding the held folder: the veto stamps nothing.

        The filing stamps only a row held owed AND broken (row 1013): the met row is broken but not owed, the owed
        one is not broken. The field says ``seedsElsewhere``, never ``breaks``.
        """
        folder = tmp_path / "library" / "Film (1999)"
        met = "4e7" + "0" * 37
        world = _world(store, tmp_path, _Client({OWED: tmp_path / "downloads" / "Film", met: folder}))
        store.seed.add(
            SeedObligation(
                info_hash=met,
                source_tracker="tracker-a",
                min_seed_time_s=60,
                min_ratio=1.0,
                added_at=int(time.time()) - 3_600,
                dispatched_path=str(folder / "Film.mkv"),
            )
        )

        duty = _field(world)

        assert duty == SEED_DUTY_ELSEWHERE
        filing = _filing(world)
        assert filing == frozenset()
        _agree(duty, filing)

    def test_an_unlisted_torrent_agrees_with_the_filing(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Owed, the client answers and lists the torrent nowhere: whatever the filing does, the field says it."""
        world = _world(store, tmp_path, _Client())

        _agree(_field(world), _filing(world))


class TestTheDueCase:
    """The owed case, on ``_broken_by`` as torrent-mate#1520 merged it (row 1013).

    Only a listed torrent whose files lie under the folder is broken; an unlisted one is never stamped, nor
    another instance's.
    """

    def test_an_unlisted_owed_torrent_reads_none_and_the_filing_stamps_nothing(
        self, store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Owed, the client answers and lists it nowhere: the replacement breaks nothing of it, ``none``."""
        world = _world(store, tmp_path, _Client())

        with caplog.at_level(logging.WARNING):
            answer = world.authority.replacement_seed_duty(world.folder)
            filing = _filing(world)

        assert answer is not None and answer.duty == SEED_DUTY_NONE
        assert answer.owed_until is not None, "the permit still vetoes: the seeding is owed"
        assert filing == frozenset()
        assert "acquire.mark_breach.torrent_unlisted" in caplog.text
        _agree(answer.duty, filing)

    def test_an_owed_torrent_of_another_instance_reads_none_and_is_never_stamped(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Owed, listed in another instance's category with its files in the folder: not ours, ``none``."""
        folder = tmp_path / "library" / "Film (1999)"
        scope = TorrentScope(category="mine", download_root=tmp_path / "downloads")
        world = _world(store, tmp_path, _Client({OWED: folder}, category="theirs"), scope=scope)

        duty = _field(world)
        filing = _filing(world)

        assert duty == SEED_DUTY_NONE
        assert filing == frozenset()
        _agree(duty, filing)

    def test_an_owed_torrent_of_this_instance_in_the_folder_breaks(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """The same torrent in this instance's category: the filing stamps it, ``breaks``."""
        folder = tmp_path / "library" / "Film (1999)"
        scope = TorrentScope(category="mine", download_root=tmp_path / "downloads")
        world = _world(store, tmp_path, _Client({OWED: folder}, category="mine"), scope=scope)

        duty = _field(world)
        filing = _filing(world)

        assert duty == SEED_DUTY_BREAKS
        assert filing == frozenset({OWED})

    def test_a_listed_torrent_with_no_content_path_is_not_broken(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Owed, listed with no content path: the filing does not know it broken and stamps nothing."""
        world = _world(store, tmp_path, _Client({OWED: None}))

        duty = _field(world)
        filing = _filing(world)

        assert duty == SEED_DUTY_ELSEWHERE
        assert filing == frozenset()
        _agree(duty, filing)

    @pytest.mark.parametrize(
        ("inside", "expected"), [(True, SEED_DUTY_BREAKS), (False, SEED_DUTY_ELSEWHERE)], ids=["in-folder", "elsewhere"]
    )
    def test_a_row_whose_rule_is_unknown_is_owed_with_no_instant(
        self, store: ConcreteAcquireStore, tmp_path: Path, inside: bool, expected: str
    ) -> None:
        """A grab's row whose tracker declares no economy (rule ``unknown``): owed, never free, no date named."""
        folder = tmp_path / "library" / "Film (1999)"
        where = folder if inside else tmp_path / "downloads" / "Film"
        world = _world(store, tmp_path, _Client({OWED: where}), tracker="tracker-b", seed_rule="unknown")

        answer = world.authority.replacement_seed_duty(world.folder)
        filing = _filing(world)

        assert answer is not None and answer.duty == expected
        assert answer.owed_until is None, "no instant can be named while the rules are not written"
        assert filing == (frozenset({OWED}) if inside else frozenset())
        _agree(answer.duty, filing)


class _AnswersOnce(_Client):
    """A client whose first listing answers and every later one raises (it went away mid-read)."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Answer once, then refuse.

        Args:
            hashes: The info hashes asked.

        Returns:
            The torrents listed, the first time.
        """
        listed = super().get_by_hashes(hashes)
        self.answers = False
        return listed


class TestTheErrorPaths:
    """A read that fails inside the judgement is ``unknown``, as the breach stamps nothing then."""

    def test_a_client_that_leaves_between_the_two_reads_is_unknown(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """The breach's listing answered, the listed-or-not one raises: ``unknown``, never ``none``."""
        world = _world(store, tmp_path, _AnswersOnce({OWED: tmp_path / "downloads" / "Film"}))

        assert _field(world) == SEED_DUTY_UNKNOWN

    def test_a_judgement_that_raises_is_unknown(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The rows the breach judges cannot be read the second time: ``unknown``, the owed instant kept."""
        world = _world(store, tmp_path, _Client({OWED: tmp_path / "downloads" / "Film"}))
        real = store.seed.find_active_under
        calls: list[Path] = []

        def fails_last(path: Path) -> list[SeedObligation]:
            calls.append(path)
            if len(calls) >= 3:  # the permit's read, the breach's read, then the judgement's
                raise RuntimeError("database is locked")
            return real(path)

        with patch.object(store.seed, "find_active_under", side_effect=fails_last):
            answer = world.authority.replacement_seed_duty(world.folder)

        assert answer is not None and answer.duty == SEED_DUTY_UNKNOWN
        assert answer.owed_until is not None
