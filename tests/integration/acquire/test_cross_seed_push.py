"""The push ``crossseed.failed``: per pair entering a failure, and per publication or draft that fails.

K6 P16 (DESIGN § 2.10) and K7 P12 (DESIGN § 2.12).
The real engine of :mod:`tests.integration.acquire.test_cross_seed_pass` and the real publication service
of :mod:`tests.acquire.test_publication` over a real store, with the real push relay listening on its bus.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire.cross_seed import _FAILURES
from personalscraper.acquire.domain import CrossSeedPublicationAct
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.api.tracker._publish import Refused, Unanswered
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import PushMemory
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests.acquire.test_publication import _ORIGIN_TRACKER as _PUBLISHED_ORIGIN
from tests.acquire.test_publication import _SOURCE as _PUBLISHED_SOURCE
from tests.acquire.test_publication import _TARGET, Killed, World, _die
from tests.acquire.test_publication_draft import Keeper
from tests.integration.acquire.test_cross_seed_pass import (
    _ORIGIN,
    _SIZE,
    _age_history,
    _Scene,
    _scene,
    _torrent,
)
from tests.integration.acquire.test_cross_seed_service import _SOURCE_HASH

_VIEWER = "account-viewer"
_BLIND = "account-blind"
_TITLE = "Movie (2024)"
_UNREADABLE = b"not a torrent"
_CONTRACT = Path(__file__).parents[3] / "contract" / "openapi.json"


class _Push:
    """Records each fan-out."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.
        """
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real store on ``tmp_path/acquire.db``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def app_store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` with a viewer of the trackers and an account without ``trackers.view``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    opened = AppStore(tmp_path / "app.db")
    opened.roles.insert_role(
        Role(id=RoleId("role-seeder"), name="seeder", kind=RoleKind.ORDINARY, rights=frozenset({Right.TRACKERS_VIEW})),
        now=1.0,
    )
    for account_id, role_id in ((_VIEWER, "role-seeder"), (_BLIND, "household")):
        opened.accounts.insert_account(
            Account(
                id=account_id,
                name=account_id,
                email=f"{account_id}@example.org",
                avatar="",
                role_id=role_id,
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
                language=Language.FR,
            )
        )
    try:
        yield opened
    finally:
        opened.close()


def _listen(scene: _Scene, app_store: AppStore) -> _Push:
    """Put the push relay on the engine's bus, its sends run at once.

    Args:
        scene: The engine's scene.
        app_store: The accounts.

    Returns:
        The fake channel.
    """
    push = _Push()
    PushRelay(
        AppStoreAccounts(app_store),
        AppStoreSwitches(app_store),
        push,
        title_of=lambda info_hash, dispatched_path: _TITLE,
        defer=lambda send: send(),
    ).subscribe(scene.service._event_bus)
    return push


def test_three_refused_candidates_push_once(tmp_path: Path, store: ConcreteAcquireStore, app_store: AppStore) -> None:
    """One push for the pair, its code naming the failure, its tap on the origin's panel."""
    scene = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE] * 3})
    push = _listen(scene, app_store)

    result = scene.service.check(_SOURCE_HASH)

    assert len(result.rejected) == 3
    assert [(account, m.code, dict(m.params), m.link) for account, m in push.sent] == [
        (
            _VIEWER,
            "crossseed.failed.fetch_failed",
            {"title": _TITLE, "tracker": "draupnirr"},
            f"/trackers?panel=torrent:{_SOURCE_HASH.lower()}:{_ORIGIN}",
        )
    ]


def test_a_second_failed_pass_pushes_nothing(tmp_path: Path, store: ConcreteAcquireStore, app_store: AppStore) -> None:
    """The pair stays in failure: it is not entering it again."""
    scene = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE]})
    push = _listen(scene, app_store)

    scene.service.check(_SOURCE_HASH)
    _age_history(tmp_path)
    scene.service.check(_SOURCE_HASH)

    assert scene.searched() == [("draupnirr", "error")] * 2
    assert len(push.sent) == 1


@pytest.mark.parametrize("candidates", [[], [_torrent("draupnirr", piece_length=524288)]], ids=["no-match", "mismatch"])
def test_a_mismatch_and_no_match_push_nothing(
    tmp_path: Path, store: ConcreteAcquireStore, app_store: AppStore, candidates: list[bytes]
) -> None:
    """Neither is a failure."""
    scene = _scene(tmp_path, store, {"draupnirr": candidates}, sizes={"draupnirr": _SIZE})
    push = _listen(scene, app_store)

    scene.service.check(_SOURCE_HASH)

    assert len(scene.searched()) == 1
    assert push.sent == []


@pytest.mark.parametrize(
    ("state", "reason"),
    [("noMatch", None), ("error", "file_list_mismatch")],
    ids=["from-no-match", "from-a-mismatch"],
)
def test_a_pair_that_was_not_in_failure_pushes_when_it_fails(
    tmp_path: Path, store: ConcreteAcquireStore, app_store: AppStore, state: str, reason: str | None
) -> None:
    """An earlier outcome that was no failure does not hold the push back."""
    store.cross_seed_pairs.write_outcome(_SOURCE_HASH, "draupnirr", state=state, reason=reason, at=1.0)  # type: ignore[arg-type]
    scene = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE]})
    push = _listen(scene, app_store)

    scene.service.check(_SOURCE_HASH)

    assert [m.code for _, m in push.sent] == ["crossseed.failed.fetch_failed"]


def test_a_pair_stopped_since_its_failure_pushes_again(
    tmp_path: Path, store: ConcreteAcquireStore, app_store: AppStore
) -> None:
    """A stopped pair left the failure: failing again is entering it again."""
    scene = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE]})
    push = _listen(scene, app_store)
    scene.service.check(_SOURCE_HASH)
    assert store.cross_seed_pairs.begin_attempt(_SOURCE_HASH, "draupnirr", "f" * 40, 2.0)
    assert store.cross_seed_pairs.stop(_SOURCE_HASH, "draupnirr", "switch", 3.0)
    _age_history(tmp_path)

    scene.service.check(_SOURCE_HASH)

    assert len(push.sent) == 2


def test_the_switch_off_silences_the_failed_cross_seed(
    tmp_path: Path, store: ConcreteAcquireStore, app_store: AppStore
) -> None:
    """An account that switched ``crossseed.failed`` off receives nothing."""
    app_store.preferences.set_enabled(_VIEWER, "crossseed.failed", enabled=False, now=2.0)
    scene = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE] * 3})
    push = _listen(scene, app_store)

    scene.service.check(_SOURCE_HASH)

    assert scene.searched() == [("draupnirr", "error")]
    assert push.sent == []


@pytest.fixture
def other_store(tmp_path: Path, store: ConcreteAcquireStore) -> Iterator[ConcreteAcquireStore]:
    """A second connection to the same ``acquire.db``, as another process holds.

    Args:
        tmp_path: The test's temporary directory.
        store: The first connection, which creates the file.

    Yields:
        The store.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _before_the_write(store: ConcreteAcquireStore, other_process: Callable[[], object]) -> None:
    """Run *other_process* whole just before *store* writes its pair's outcome.

    Args:
        store: The store whose write is delayed.
        other_process: What happens in between.
    """
    pairs = store.cross_seed_pairs
    write = pairs.write_outcome

    def delayed(*args: Any, **kwargs: Any) -> Any:
        """Let the other process go first, then write."""
        other_process()
        return write(*args, **kwargs)

    pairs.write_outcome = delayed  # type: ignore[method-assign]


def test_two_processes_failing_one_pair_push_once(
    tmp_path: Path, store: ConcreteAcquireStore, other_store: ConcreteAcquireStore, app_store: AppStore
) -> None:
    """The second process fails the pair while the first is about to: one entry into the failure."""
    first = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE]})
    second = _scene(tmp_path, other_store, {"draupnirr": [_UNREADABLE]})
    pushes = (_listen(first, app_store), _listen(second, app_store))
    _before_the_write(store, lambda: second.service.check(_SOURCE_HASH))

    first.service.check(_SOURCE_HASH)

    assert first.searched() == second.searched() == [("draupnirr", "error")]
    assert sum(len(push.sent) for push in pushes) == 1


def test_a_pair_another_process_took_out_of_its_failure_pushes_again(
    tmp_path: Path, store: ConcreteAcquireStore, other_store: ConcreteAcquireStore, app_store: AppStore
) -> None:
    """The failing pair finds no match elsewhere while this pass is about to write its failure."""
    store.cross_seed_pairs.write_outcome(_SOURCE_HASH, "draupnirr", state="error", reason="fetch_failed", at=1.0)
    scene = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE]})
    push = _listen(scene, app_store)
    _before_the_write(
        store,
        lambda: other_store.cross_seed_pairs.write_outcome(_SOURCE_HASH, "draupnirr", state="noMatch", at=2.0),
    )

    scene.service.check(_SOURCE_HASH)

    assert [m.code for _, m in push.sent] == ["crossseed.failed.fetch_failed"]


def test_the_contract_names_a_code_per_failure() -> None:
    """Every failure the engine stores has its code, and the bare one words a reason a device does not know."""
    codes = json.loads(_CONTRACT.read_text())["components"]["schemas"]["PushCode"]["enum"]

    assert sorted(code for code in codes if code.startswith("crossseed.")) == sorted(
        ["crossseed.failed", *(f"crossseed.failed.{reason}" for reason in _FAILURES)]
    )


# ---------------------------------------------------------------------------
# A publication's own failure (K7 P12, DESIGN § 2.12)
# ---------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path: Path, store: ConcreteAcquireStore) -> World:
    """An origin ready to be published or drafted.

    Args:
        tmp_path: The test's temporary directory.
        store: The acquire store.

    Returns:
        The publication's world.
    """
    made = World(tmp_path, store)
    made.publisher = Keeper(made)
    return made


def _listen_to(world: World, app_store: AppStore) -> _Push:
    """Put the push relay on a publication world's bus, its sends run at once.

    Args:
        world: The publication's world.
        app_store: The accounts.

    Returns:
        The fake channel.
    """
    push = _Push()
    PushRelay(
        AppStoreAccounts(app_store),
        AppStoreSwitches(app_store),
        push,
        title_of=lambda info_hash, dispatched_path: _TITLE,
        defer=lambda send: send(),
    ).subscribe(world.bus)
    return push


def _ask(world: World, act: CrossSeedPublicationAct = "publication") -> str:
    """Ask for the publication or the draft."""
    return world.service().publish(_PUBLISHED_SOURCE, _TARGET, world.digest(), "account-1", act=act)


def _the_one_push(world: World, code: str) -> list[tuple[str, str, dict[str, object], str]]:
    """Return the single push a failed publication of the world's origin makes."""
    link = f"/trackers?panel=torrent:{_PUBLISHED_SOURCE}:{_PUBLISHED_ORIGIN}"
    return [(_VIEWER, code, {"title": _TITLE, "tracker": _TARGET}, link)]


def _sent(push: _Push) -> list[tuple[str, str, dict[str, object], str]]:
    """Return what was pushed."""
    return [(account, m.code, dict(m.params), m.link) for account, m in push.sent]


@pytest.mark.parametrize("act", ["publication", "draft"])
def test_a_refused_publication_pushes_once(world: World, app_store: AppStore, act: CrossSeedPublicationAct) -> None:
    """The tracker refuses: one push, for a draft as for a publication."""
    keeper = world.publisher
    assert isinstance(keeper, Keeper)
    keeper.answer = Refused("no")
    keeper.save_error = Refused("no")
    keeper.keeps = False
    push = _listen_to(world, app_store)

    assert _ask(world, act) == "refused"
    world.service().settle_publications()

    assert _sent(push) == _the_one_push(world, "crossseed.failed.publish_failed")


def test_a_removal_the_client_refused_does_not_push_again(world: World, app_store: AppStore) -> None:
    """The settlement that ends the removal announces the failure again; the account was told."""
    world.publisher.answer = Refused("no")
    push = _listen_to(world, app_store)

    def refuse(info_hash: str) -> None:
        raise ApiError("qbittorrent", 500, "busy")

    world.client.on_delete = refuse
    assert _ask(world) == "refused"
    world.client.on_delete = None
    world.service().settle_publications()

    assert world.entries() == set() and len(world.rejected()) == 2
    assert _sent(push) == _the_one_push(world, "crossseed.failed.publish_failed")


def test_an_unanswered_publication_pushes_once(world: World, app_store: AppStore) -> None:
    """It may be online: the account is told once, however many passes settle it."""
    world.publisher.answer = Unanswered("timeout")
    push = _listen_to(world, app_store)

    assert _ask(world) == "unanswered"
    world.service().settle_publications()
    world.service().settle_publications()

    assert _sent(push) == _the_one_push(world, "crossseed.failed.publish_failed")


def test_a_publication_that_died_before_its_sending_pushes_once(world: World, app_store: AppStore) -> None:
    """Said by the pass that settles it."""
    push = _listen_to(world, app_store)
    world.client.on_announce = _die
    with pytest.raises(Killed):
        _ask(world)
    world.client.on_announce = None
    assert push.sent == []

    world.service().settle_publications()
    world.service().settle_publications()

    assert _sent(push) == _the_one_push(world, "crossseed.failed.creation_failed")


def test_the_next_publication_of_the_pair_pushes_again(world: World, app_store: AppStore) -> None:
    """Once per publication, not once per pair."""
    world.publisher.answer = Refused("no")
    push = _listen_to(world, app_store)

    assert _ask(world) == "refused"
    world.wall.now += 60
    assert _ask(world) == "refused"

    assert [m.code for _, m in push.sent] == ["crossseed.failed.publish_failed"] * 2


def test_another_process_does_not_push_the_same_publication_again(
    tmp_path: Path, world: World, app_store: AppStore
) -> None:
    """The lane's next worker is another process: the environment remembers what it pushed."""
    world.publisher.answer = Refused("no")
    memory = PushMemory(tmp_path / "pushed.json")
    push = _Push()
    relays = [
        PushRelay(AppStoreAccounts(app_store), AppStoreSwitches(app_store), push, memory=memory, defer=lambda s: s())
        for _ in range(2)
    ]
    relays[0].subscribe(world.bus)
    assert _ask(world) == "refused"
    relays[1].subscribe(world.bus)

    world.bus.emit(replace(world.rejected()[0]))

    assert len(push.sent) == 1


@pytest.mark.parametrize("path", ["the-entry-is-gone", "the-engine-is-off"])
def test_a_publication_the_tracker_took_is_never_pushed_as_not_published(
    world: World, app_store: AppStore, path: str
) -> None:
    """It is online: a new gesture that cannot finish it says so on the page, and pushes nothing."""
    keeper = world.publisher
    assert isinstance(keeper, Keeper)
    push = _listen_to(world, app_store)
    if path == "the-entry-is-gone":
        assert _ask(world) == "published"
        world.client.drop(world.built_hash())
        assert world.store.cross_seed_pairs.stop(_PUBLISHED_SOURCE, _TARGET, "gone", world.wall.now)
    else:
        keeper.site_torrent = ApiError("c411", 500, "busy")
        assert _ask(world) == "unfinished"
        world.config = world.config.model_copy(
            update={"cross_seed": world.config.cross_seed.model_copy(update={"enabled": False})}
        )
    before = len(world.rejected())

    _ask(world)

    assert world.row().state == "sent"
    assert [event.reason for event in world.rejected()[before:]] == ["creation_failed"]
    assert push.sent == []


def test_a_draft_saved_missing_or_deleted_pushes_nothing(world: World, app_store: AppStore) -> None:
    """None of the three is a failure."""
    keeper = world.publisher
    assert isinstance(keeper, Keeper)
    push = _listen_to(world, app_store)

    assert _ask(world, "draft") == "drafted"
    kept = dict(keeper.kept)
    keeper.kept.clear()
    world.service().follow_drafts(_TARGET)
    keeper.kept.update(kept)
    world.service().follow_drafts(_TARGET)
    assert world.service().discard(_PUBLISHED_SOURCE, _TARGET) == "deleted"

    assert push.sent == []


def test_a_search_after_an_upload_failure_pushes_nothing_more(
    tmp_path: Path, store: ConcreteAcquireStore, app_store: AppStore
) -> None:
    """A pair a publication left in failure does not enter one again when a search fails."""
    store.cross_seed_pairs.write_outcome(_SOURCE_HASH, "draupnirr", state="error", reason="publish_failed", at=1.0)
    scene = _scene(tmp_path, store, {"draupnirr": [_UNREADABLE]})
    push = _listen(scene, app_store)

    scene.service.check(_SOURCE_HASH)

    assert scene.searched() == [("draupnirr", "error")]
    assert push.sent == []
