"""The one rule of production's scope, as every reader of the shared client applies it.

A torrent of a sandbox category (or of a subcategory) is nobody's here; every other one is
production's, uncategorised and untagged included.
"""

from __future__ import annotations

import pytest

from personalscraper.api.torrent._base import (
    TorrentItem,
    category_refusal,
    lookup_scoped,
    scoped,
    scoped_hashes,
    triage_skip_reason,
)
from personalscraper.app.trackers.entries import is_cross_seed, own_entries
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from tests.fixtures.torrent_scope import (
    PRODUCTION,
    PRODUCTION_TORRENT_CONFIG,
    SCOPE,
    shared_client,
    torrent,
)

_BY_HAND = torrent("1" * 40, None, tags=[])
_FILED = torrent("2" * 40, "movies", tags=[])
_PREPROD = torrent("3" * 40, "tm-preprod", tags=["tm-preprod", SEED_PURE])
_DEV = torrent("4" * 40, "tm-dev", tags=["tm-dev"])
_DEV_SUB = torrent("5" * 40, "tm-dev/shows", tags=[])
_LOOKALIKE = torrent("6" * 40, "tm-devX", tags=[])
_ALL = [_BY_HAND, _FILED, _PREPROD, _DEV, _DEV_SUB, _LOOKALIKE]
_OWN = [_BY_HAND, _FILED, _LOOKALIKE]
_SANDBOXED = [_PREPROD, _DEV, _DEV_SUB]


class _Client:
    """A category-filing client holding :data:`_ALL`."""

    def get_completed(self) -> list[TorrentItem]:
        """Return the completed torrents."""
        return list(_ALL)

    def get_all_hashes(self) -> set[str]:
        """Return every hash."""
        return {item.hash for item in _ALL}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents of those hashes."""
        return [item for item in _ALL if item.hash in hashes]

    def get_by_category(self, category: str) -> list[TorrentItem]:
        """Return the torrents filed under *category*."""
        return [item for item in _ALL if item.category == category]


def test_the_whole_client_less_the_sandboxes_is_production() -> None:
    """Uncategorised, hand-added and filed torrents are production's; a sandbox's are not."""
    assert scoped(_ALL, PRODUCTION) == _OWN


@pytest.mark.parametrize("item", _OWN, ids=["by_hand", "filed", "lookalike"])
def test_a_torrent_without_category_or_tag_is_triaged(item: TorrentItem) -> None:
    """What is added by hand outside the sandboxes is taken."""
    assert triage_skip_reason(item, PRODUCTION) is None


@pytest.mark.parametrize("item", _SANDBOXED, ids=["preprod", "dev", "dev_sub"])
def test_a_sandbox_torrent_is_nobodys_for_the_triage(item: TorrentItem) -> None:
    """A torrent of a sandbox is never triaged by production."""
    assert triage_skip_reason(item, PRODUCTION) == "not_own"


def test_seed_pure_alone_is_not_read() -> None:
    """``seed-pure`` without ``seed-only`` is triaged: adoption is what protects it."""
    assert triage_skip_reason(torrent("7" * 40, None, tags=[SEED_PURE, "tm-prod"]), PRODUCTION) is None


def test_seed_only_is_read_with_the_instance_tag() -> None:
    """``seed-only`` beside ``tm-prod`` is skipped; alone it is not read."""
    marked = torrent("7" * 40, None, tags=["tm-prod", SEED_ONLY])
    alone = torrent("8" * 40, None, tags=[SEED_ONLY])
    assert triage_skip_reason(marked, PRODUCTION) == "seed_only"
    assert triage_skip_reason(alone, PRODUCTION) is None
    assert is_cross_seed(marked, PRODUCTION) is True
    assert is_cross_seed(alone, PRODUCTION) is False


def test_a_stored_hash_in_a_sandbox_is_set_apart() -> None:
    """The by-hash readers never act on a sandbox's torrent."""
    own, foreign = lookup_scoped(_Client(), {item.hash for item in _ALL}, PRODUCTION)
    assert own == _OWN
    assert foreign == {item.hash for item in _SANDBOXED}


def test_the_owned_hashes_leave_the_sandboxes_out() -> None:
    """Even from a client that lists by category."""
    assert scoped_hashes(_Client(), PRODUCTION) == {item.hash for item in _OWN}


def test_the_trackers_entries_are_the_same_set() -> None:
    """The trackers' read models list what the rule says."""
    assert own_entries(_ALL, PRODUCTION_TORRENT_CONFIG) == tuple(_OWN)


def test_production_asks_the_client_for_no_category_before_an_add() -> None:
    """Production files under no category: there is none to check."""
    assert category_refusal(shared_client(), PRODUCTION) is None


def test_a_sandbox_scope_still_owns_its_category_alone() -> None:
    """The preprod's and dev's scopes behave as before."""
    assert scoped(_ALL, SCOPE) == [_PREPROD]
    assert triage_skip_reason(_PREPROD, SCOPE) is None
    assert triage_skip_reason(_BY_HAND, SCOPE) == "not_own"
    assert triage_skip_reason(torrent("9" * 40, "tm-preprod", tags=[SEED_ONLY]), SCOPE) == "not_own"
    assert is_cross_seed(torrent("9" * 40, "tm-preprod", tags=[SEED_ONLY]), SCOPE) is True
