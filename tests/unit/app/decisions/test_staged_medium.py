"""Unit tests for :class:`DecisionMedia` — the staged medium a decision names (row 126).

A decision's ``mediaId`` is its folder's card's: the contract's ``PendingDecision.mediaId`` and
``SettledDecision.mediaId`` are « the same id its folder's card serves in ``QueueCard.mediaId``,
derived the same way ». So every case here reads BOTH sides over one store and one staging — the
decision's read and :meth:`CardReads.staging` — and holds them equal, never an expected id alone.
The tunnels live in a real ``app.db`` (``tmp_path``); the staging's folders are a fake.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from _repo_paths import CONTRACT

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.decisions.staged_medium import DecisionMedia, HeldIdentity
from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    Reclassification,
    Rung,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import (
    CardReads,
    CardRequester,
    RequesterVia,
    StagedFolder,
    media_id_for,
)
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.core.sqlite import apply_migrations, open_db
from tests.unit.app.tunnels.test_card_reads import FakeAcquisitions, FakeDownloads, FakeFolders

OWNER = AccountId("account-owner")
STAGING_ROOT = Path("/staging")
FOLDER = f"{STAGING_ROOT}/001-TV Shows/Silo"
LIBRARY = "/library/Films/King Kong (1933)"
MOVED_TO = f"{STAGING_ROOT}/098-AUTRES/Silo"


@pytest.fixture
def repository(tmp_path: Path) -> Iterator[TunnelRepository]:
    """The tunnel repository over a migrated ``app.db`` holding the owner's account.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The repository.
    """
    connection: sqlite3.Connection = open_db(tmp_path / "app.db")
    apply_migrations(connection, _MIGRATIONS_DIR)
    connection.execute(
        "INSERT INTO account (id, name, email, role_id, created_at, updated_at)"
        " VALUES (?, ?, ?, 'household', 1.0, 1.0)",
        (OWNER, OWNER, f"{OWNER}@example.test"),
    )
    try:
        yield TunnelRepository(connection)
    finally:
        connection.close()


@pytest.fixture
def folders() -> FakeFolders:
    """No folder in the staging yet.

    Returns:
        The fake.
    """
    return FakeFolders()


def _tunnel(tunnel_id: str, created_at: int = 100, **fields: object) -> Tunnel:
    """Build a direct add's tunnel on the folder, queued with no rung yet.

    Args:
        tunnel_id: Its id.
        created_at: When it was opened: the latest on a path owns its folder.
        **fields: The fields that differ.

    Returns:
        The tunnel.
    """
    values: dict[str, object] = {
        "id": TunnelId(tunnel_id),
        "created_at": created_at,
        "updated_at": created_at,
        "info_hash": "a" * 40,
        "release_name": "Silo.S02E05.1080p",
        "chosen_at": 30,
        "staging_path": FOLDER,
    }
    values.update(fields)
    return Tunnel(**values)  # type: ignore[arg-type]


def _superseded(tunnel_id: str) -> Tunnel:
    """Build a tunnel closed ``superseded`` at its filing, its folder still staged.

    Args:
        tunnel_id: Its id.

    Returns:
        The tunnel.
    """
    tunnel = _tunnel(tunnel_id)
    tunnel.advance(Rung.SCRAPE, 110)
    tunnel.advance(Rung.DISPATCH, 120)
    tunnel.close(ClosureReason.SUPERSEDED, "Newer.Release.2160p", 130)
    return tunnel


def _staged(folders: FakeFolders, path: str = FOLDER) -> None:
    """List one folder in the staging.

    Args:
        folders: The staging's folders.
        path: The folder.
    """
    folders.held.append(StagedFolder(path, series=True))


def _dropped_by_hand(repository: TunnelRepository, folders: FakeFolders) -> None:
    """A folder no tunnel carries: its own card."""
    _staged(folders)


def _carried(repository: TunnelRepository, folders: FakeFolders) -> None:
    """An open tunnel carrying its listed folder."""
    repository.save(_tunnel("t-open", state=TunnelState.RUNNING, rung=Rung.SCRAPE))
    _staged(folders)


def _carried_folder_gone(repository: TunnelRepository, folders: FakeFolders) -> None:
    """An open tunnel whose folder the staging no longer lists."""
    repository.save(_tunnel("t-open", state=TunnelState.RUNNING, rung=Rung.SCRAPE))


def _filed_then_new_folder(repository: TunnelRepository, folders: FakeFolders) -> None:
    """A filed tunnel's path, a new folder staged at it: the new folder's own card."""
    repository.save(_tunnel("t-filed", state=TunnelState.RUNNING, rung=Rung.DISPATCH, filed_path="/disk1/Silo"))
    _staged(folders)


def _filed_folder_gone(repository: TunnelRepository, folders: FakeFolders) -> None:
    """A filed tunnel, nothing at its old name."""
    repository.save(_tunnel("t-filed", state=TunnelState.RUNNING, rung=Rung.DISPATCH, filed_path="/disk1/Silo"))


def _older_tunnel_on_a_later_ones_path(repository: TunnelRepository, folders: FakeFolders) -> None:
    """An open tunnel on a path a later tunnel, since done, was opened on: neither card names it."""
    repository.save(_tunnel("t-old", state=TunnelState.RUNNING, rung=Rung.SCRAPE))
    repository.save(_tunnel("t-later", created_at=200, info_hash="b" * 40, state=TunnelState.DONE, rung=Rung.PLEX))
    _staged(folders)


def _superseded_hold(repository: TunnelRepository, folders: FakeFolders) -> None:
    """A folder a ``superseded`` tunnel still holds: the closed tunnel's card."""
    repository.save(_superseded("t-closed"))
    _staged(folders)


def _reclassified(repository: TunnelRepository, folders: FakeFolders) -> None:
    """A medium moved aside as no medium: no card at its old name nor where it went."""
    _staged(folders, MOVED_TO)
    repository.record_reclassification(
        Reclassification(
            medium="medium-1",
            media_id=media_id_for("098-AUTRES/Silo"),
            from_path=FOLDER,
            to_path=MOVED_TO,
            at=100,
        )
    )


_Setup = Callable[[TunnelRepository, FakeFolders], None]
_NAMED = media_id_for("001-TV Shows/Silo")

CASES: list[tuple[_Setup, str, str | None]] = [
    (_dropped_by_hand, FOLDER, _NAMED),
    (_carried, FOLDER, _NAMED),
    (_carried, unicodedata.normalize("NFD", FOLDER.replace("Silo", "Am\u00e9lie")), None),
    (_carried_folder_gone, FOLDER, None),
    (_filed_then_new_folder, FOLDER, _NAMED),
    (_filed_folder_gone, FOLDER, None),
    (_older_tunnel_on_a_later_ones_path, FOLDER, None),
    (_superseded_hold, FOLDER, _NAMED),
    (_reclassified, FOLDER, None),
    (_reclassified, MOVED_TO, None),
]


def _card_ids(repository: TunnelRepository, folders: FakeFolders) -> set[str]:
    """Every ``mediaId`` the staging read's cards name, read by an owner who sees every card.

    Args:
        repository: The tunnels.
        folders: The staging's folders.

    Returns:
        The ids.
    """
    reads = CardReads(
        repository,
        FakeAcquisitions(),
        FakeDownloads(),
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
    )
    owner = Actor(
        account_id=OWNER,
        name="owner",
        role_id=RoleId("role-member"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.ACQUISITION_REQUEST, Right.ACQUISITION_SEE_OTHERS}),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    staging = reads.staging(owner)
    return {card.media_id for card in (*staging.stuck, *staging.moving, *staging.settled) if card.media_id is not None}


@pytest.mark.parametrize(
    ("setup", "path", "expected"),
    CASES,
    ids=[
        "dropped_by_hand",
        "carried",
        "another_folder",
        "carried_folder_gone",
        "filed_then_new_folder",
        "filed_folder_gone",
        "older_tunnel_on_a_later_ones_path",
        "superseded_hold",
        "reclassified_old_name",
        "reclassified_new_place",
    ],
)
def test_a_decision_names_the_medium_its_folders_card_names(
    repository: TunnelRepository, folders: FakeFolders, setup: _Setup, path: str, expected: str | None
) -> None:
    """The decision's ``mediaId`` is the card's of its folder; null where no card names the folder."""
    setup(repository, folders)
    named = _card_ids(repository, folders)

    served = DecisionMedia(repository, folders, staging_root=STAGING_ROOT).media_ids([path])

    assert served == {path: expected}
    # PARITY: the id served is one a staging card names, and a card naming the folder's id is answered.
    folder_id = media_id_for(Path(unicodedata.normalize("NFC", path)).relative_to(STAGING_ROOT).as_posix())
    assert served[path] == (folder_id if folder_id in named else None)


def test_a_decision_on_a_folder_spelt_nfd_names_the_nfc_folders_medium(
    repository: TunnelRepository, folders: FakeFolders
) -> None:
    """The decision's path and the folder's may differ in their Unicode form: one id (macOS NFD)."""
    accented = f"{STAGING_ROOT}/001-TV Shows/Am\u00e9lie"
    _staged(folders, accented)
    decided = unicodedata.normalize("NFD", accented)

    served = DecisionMedia(repository, folders, staging_root=STAGING_ROOT).media_ids([decided])

    assert served == {decided: media_id_for("001-TV Shows/Am\u00e9lie")}
    assert served[decided] in _card_ids(repository, folders)


def test_the_contract_serves_a_decision_s_medium_as_the_read_answers_it() -> None:
    """Both decision shapes require ``mediaId``, a string or null — the card's own type."""
    schemas = json.loads(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]

    for name in ("PendingDecision", "SettledDecision"):
        assert "mediaId" in schemas[name]["required"], name
        assert schemas[name]["properties"]["mediaId"]["type"] == ["string", "null"], name
    assert schemas["QueueCard"]["properties"]["mediaId"]["type"] == ["string", "null"]


JOURNEY_CASES: list[tuple[_Setup, str, str | None]] = [
    (_dropped_by_hand, FOLDER, None),
    (_carried, FOLDER, "t-open"),
    (_carried, unicodedata.normalize("NFD", FOLDER.replace("Silo", "Am\u00e9lie")), None),
    (_carried_folder_gone, FOLDER, "t-open"),
    (_filed_then_new_folder, FOLDER, None),
    (_filed_folder_gone, FOLDER, "t-filed"),
    (_older_tunnel_on_a_later_ones_path, FOLDER, None),
    (_superseded_hold, FOLDER, "t-closed"),
    (_reclassified, MOVED_TO, None),
]


@pytest.mark.parametrize(
    ("setup", "path", "expected"),
    JOURNEY_CASES,
    ids=[
        "dropped_by_hand",
        "carried",
        "another_folder",
        "carried_folder_gone",
        "filed_then_new_folder",
        "filed_folder_gone",
        "older_tunnel_on_a_later_ones_path",
        "superseded_hold",
        "reclassified_new_place",
    ],
)
def test_a_decision_names_its_folder_s_journey(
    repository: TunnelRepository, folders: FakeFolders, setup: _Setup, path: str, expected: str | None
) -> None:
    """Row 141: a decision's ``journeyId`` is its folder's card's while the staging lists the folder.

    A folder staged names the journey its card serves, ``null`` for a card no tunnel carries and for
    a folder no card names — never a filed tunnel's at its old name (review of torrent-mate#997,
    finding 1). A folder gone keeps the latest tunnel opened on its path, the one that filed it.
    """
    setup(repository, folders)

    served = DecisionMedia(repository, folders, staging_root=STAGING_ROOT).places([path])

    assert served.journey_ids == {path: expected}


def test_a_decision_on_a_folder_spelt_nfd_names_the_nfc_folders_journey(
    repository: TunnelRepository, folders: FakeFolders
) -> None:
    """The decision's path and the tunnel's may differ in their Unicode form: one journey (macOS NFD)."""
    accented = f"{STAGING_ROOT}/001-TV Shows/Am\u00e9lie"
    repository.save(_tunnel("t-open", state=TunnelState.RUNNING, rung=Rung.SCRAPE, staging_path=accented))
    decided = unicodedata.normalize("NFD", accented)

    served = DecisionMedia(repository, folders, staging_root=STAGING_ROOT).places([decided])

    assert served.journey_ids == {decided: "t-open"}


@pytest.mark.parametrize(
    "setup",
    [_dropped_by_hand, _carried, _filed_then_new_folder, _older_tunnel_on_a_later_ones_path, _superseded_hold],
    ids=["dropped_by_hand", "carried", "filed_then_new_folder", "older_tunnel_on_a_later_ones_path", "superseded_hold"],
)
def test_a_decision_s_journey_is_the_one_its_folder_s_card_serves(
    repository: TunnelRepository, folders: FakeFolders, setup: _Setup
) -> None:
    """PARITY: on a staged folder, the decision's journey is the card's naming it, ``null`` with no card."""
    setup(repository, folders)
    reads = CardReads(
        repository,
        FakeAcquisitions(),
        FakeDownloads(),
        folders,
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=STAGING_ROOT,
    )
    owner = Actor(
        account_id=OWNER,
        name="owner",
        role_id=RoleId("role-member"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.ACQUISITION_REQUEST, Right.ACQUISITION_SEE_OTHERS}),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    staging = reads.staging(owner)
    cards = [card for card in (*staging.stuck, *staging.moving, *staging.settled) if card.media_id == _NAMED]

    served = DecisionMedia(repository, folders, staging_root=STAGING_ROOT).places([FOLDER])

    assert served.journey_ids[FOLDER] == (cards[0].journey_id if cards else None)
    assert served.media_ids[FOLDER] == (cards[0].media_id if cards else None)


def test_the_contract_serves_a_decision_s_journey_as_a_card_s() -> None:
    """Both decision shapes require ``journeyId``, a string or null — the card's own type; a pending one its ``id``."""
    schemas = json.loads(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]

    for name in ("PendingDecision", "SettledDecision"):
        assert "journeyId" in schemas[name]["required"], name
        assert schemas[name]["properties"]["journeyId"]["type"] == ["string", "null"], name
    assert schemas["QueueCard"]["properties"]["journeyId"]["type"] == ["string", "null"]
    assert "id" in schemas["PendingDecision"]["required"]


@pytest.mark.parametrize(
    ("scrape_done", "media_key", "expected"),
    [
        (False, "tmdb:244", {LIBRARY: HeldIdentity("tmdb", 244)}),
        (False, None, {LIBRARY: None}),
        (True, "tmdb:244", {}),
    ],
    ids=["refused", "refused, identity unknown", "applied"],
)
def test_a_correction_the_scrape_did_not_apply_says_what_the_folder_is_still_held_as(
    repository: TunnelRepository,
    folders: FakeFolders,
    scrape_done: bool,
    media_key: str | None,
    expected: dict[str, HeldIdentity | None],
) -> None:
    """The choice names another medium than the folder's until the scrape gave it that identity."""
    correction = _tunnel("t-correction", staging_path=LIBRARY, filed_path=LIBRARY, media_key=media_key)
    correction.advance(Rung.SCRAPE, 110)
    if scrape_done:
        correction.pass_rung(120)
    else:
        correction.block(BlockReason.STEP_ERROR, {"error": "taken"}, 120)
    repository.save(correction)

    served = DecisionMedia(repository, folders, staging_root=STAGING_ROOT).places([LIBRARY])

    assert served.held_as == expected


@pytest.mark.parametrize(
    ("ends", "applying"),
    [
        (lambda one: (one.block(BlockReason.IDENTITY_PENDING, {}, 112), one.resume(115)), True),
        (lambda _one: None, True),
        (lambda one: one.block(BlockReason.IDENTITY_PENDING, {}, 120), True),
        (lambda one: one.block(BlockReason.PROVIDER_UNREACHABLE, {}, 120), True),
        (lambda one: one.block(BlockReason.STEP_ERROR, {"error": "taken"}, 120), False),
        (lambda one: one.close(ClosureReason.SUPERSEDED, None, 120), False),
    ],
    ids=["waits its turn", "runs", "settled an instant ago", "a provider away", "refused", "given up"],
)
def test_a_correction_not_applied_yet_is_told_from_one_refused(
    repository: TunnelRepository, folders: FakeFolders, ends: Callable[[Tunnel], object], applying: bool
) -> None:
    """The sheet « Corriger » gives back said a choice under way was not applied (dev, 2026-12-30)."""
    correction = _tunnel("t-correction", staging_path=LIBRARY, filed_path=LIBRARY, media_key="tmdb:244")
    correction.advance(Rung.SCRAPE, 110)
    ends(correction)
    repository.save(correction)

    served = DecisionMedia(repository, folders, staging_root=STAGING_ROOT).places([LIBRARY])

    assert served.held_as == {LIBRARY: HeldIdentity("tmdb", 244)}
    assert (LIBRARY in served.applying) is applying
