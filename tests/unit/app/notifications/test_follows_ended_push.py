"""``PushRelay``: the follows a detection ended make one notice an account, whatever their number.

The titles and provider ids below are invented.
"""

from __future__ import annotations

from collections.abc import Collection
from types import SimpleNamespace

import pytest

from personalscraper.acquire.detect import DetectAction, DetectOutcome
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications import wiring
from personalscraper.app.notifications.push_events import PushRelay
from personalscraper.core.identity import MediaRef
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport

_RIGHTS = {
    "asker": {Right.LIBRARY_READ, Right.ACQUISITION_REQUEST, Right.ACQUISITION_FOLLOW},
    "neighbour": {Right.ACQUISITION_FOLLOW},
    "keeper": {Right.LIBRARY_READ, Right.ACQUISITION_FOLLOW, Right.ACQUISITION_SEE_OTHERS, Right.SYSTEM_VIEW},
    "stranger": {Right.TRACKERS_VIEW, Right.SYSTEM_VIEW},
}
_FOLLOWS = tuple(
    DetectAction(
        "show", f"Show {one}", None, None, None, None, DetectOutcome.SHOW_ENDED, media_ref=MediaRef(tvdb_id=one)
    )
    for one in range(1, 10)
)


class _Accounts:
    """Four accounts, by their rights."""

    def holding(self, right: Right) -> list[SimpleNamespace]:
        """Answer those that hold a right."""
        return [SimpleNamespace(id=name, language=Language.FR) for name, held in _RIGHTS.items() if right in held]


class _Switches:
    """The accounts' switches; the ones named are off."""

    def __init__(self, *off: str) -> None:
        """Hold the accounts that switched arrivals off."""
        self.off = off

    def enabled(self, account_id: str, notification_type: str) -> bool:
        """Answer the switch of an arrival."""
        assert notification_type == "acquisition.arrived"
        return account_id not in self.off


class _Push:
    """Records each push."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the push."""
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)


def _asked_two(ref: MediaRef | None, kind: str | None) -> Collection[str]:
    """The asker asked for the first two shows."""
    assert kind == "show"
    return ("asker",) if ref is not None and (ref.tvdb_id or 0) <= 2 else ()


def _told(*off: str) -> list[tuple[str, str, dict[str, object], str]]:
    """Tell the nine follows, and read what was sent."""
    push = _Push()
    relay = PushRelay(_Accounts(), _Switches(*off), push, defer=lambda send: send(), asked_by=_asked_two)
    relay.push_follows_ended("run-one", _FOLLOWS)
    return [(account, message.code, dict(message.params), message.link) for account, message in push.sent]


def test_nine_follows_make_one_notice_an_account() -> None:
    """Each is told of its own, by name; the tap leads to the run, or to the follows where no run is read."""
    code = "acquisition.arrived.follows_ended"
    assert _told() == [
        ("asker", code, {"titles": "Show 1, Show 2", "count": 2}, "/acquisition?tab=follows"),
        # ``title`` is for a device whose former worker says the code by its type's line, which names one title.
        (
            "keeper",
            f"{code}_more",
            {"titles": "Show 1, Show 2, Show 3", "title": "Show 1, Show 2, Show 3", "others": 6},
            "/run/run-one",
        ),
    ]


def test_four_follows_are_all_named() -> None:
    """« et 1 autre » would take the room of the name it hides."""
    push = _Push()
    relay = PushRelay(_Accounts(), _Switches("asker"), push, defer=lambda send: send(), asked_by=_asked_two)
    relay.push_follows_ended("run-one", _FOLLOWS[:4])

    [(_, message)] = push.sent
    assert message.params == {"titles": "Show 1, Show 2, Show 3, Show 4", "count": 4}


def test_a_follow_ended_is_named_as_the_library_names_it() -> None:
    """The title every screen says, by the follow's ids and kind."""
    push = _Push()
    relay = PushRelay(
        _Accounts(),
        _Switches("asker"),
        push,
        defer=lambda send: send(),
        asked_by=_asked_two,
        shown_title=lambda ref, kind, title: f"{kind} {ref.tvdb_id if ref else None}, not {title}",
    )
    relay.push_follows_ended("run-one", _FOLLOWS[:1])

    assert push.sent[0][1].params["titles"] == "show 1, not Show 1"


def test_one_follow_alone_leads_to_its_sheet() -> None:
    """Where « Suivre » keeps it, for who reads the runs and for who does not."""
    push = _Push()
    relay = PushRelay(_Accounts(), _Switches(), push, defer=lambda send: send(), asked_by=_asked_two)
    relay.push_follows_ended("run-one", _FOLLOWS[:1])

    assert {account: message.link for account, message in push.sent} == {
        "asker": "/media/tvdb/1?kind=show",
        "keeper": "/media/tvdb/1?kind=show",
    }


def test_an_account_that_switched_arrivals_off_is_not_told() -> None:
    """The notice follows the switch of its type."""
    assert [account for account, *_ in _told("keeper")] == ["asker"]


def test_a_notice_that_cannot_be_sent_never_stops_the_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail-soft, as every notice of a pass."""

    def closed(config: object) -> object:
        """Refuse to open ``app.db``."""
        raise OSError("closed")

    monkeypatch.setattr(wiring, "build_app_store", closed)

    wiring.push_follows_ended(SimpleNamespace(), SimpleNamespace(), "run-one", _FOLLOWS)  # type: ignore[arg-type]
