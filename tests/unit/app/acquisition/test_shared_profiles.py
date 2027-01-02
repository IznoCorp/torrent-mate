"""A Plex profile shared by several accounts counts as each one's viewing (2027-01-02), and opens nothing else.

Real ``app.db`` and ``acquire.db``; ids and names are invented. ``mine`` and ``other`` are linked to their own Plex
person, ``plain`` signs in with a password; ``Sofa`` is a profile of the owner's Plex Home that is nobody's account.
"""

from __future__ import annotations

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.app.accounts.model import PlexLink
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.viewed_titles import seen_titles, viewed_seeds, watched_by_accounts
from personalscraper.app.playback.model import Circle
from personalscraper.app.playback.service import PlaybackView, people_of
from personalscraper.app.playback.shared import shareable
from personalscraper.app.store.store import AppStore
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.test_suggestions import _actor
from tests.unit.app.acquisition.test_viewed_suggestions import (
    _MINE,
    _NOW,
    _OTHER,
    _PLAIN,
    _watch,
    acquire,
    app_store,
)

__all__ = ["acquire", "app_store"]

_SOFA = 33


def _sofa(app_store: AppStore, *, circle: Circle = Circle.HOME) -> int:
    """The shared profile, written as the server names it."""
    return app_store.playback.put_person(_SOFA, plex_id=_SOFA, name="Sofa", circle=circle, now=0)


def _watched_on_sofa(app_store: AppStore, tmdb: int) -> None:
    """One film watched on the shared profile."""
    _watch(app_store, _MINE, tmdb, person_id=_sofa(app_store))


def test_a_shared_profiles_viewing_is_seen_by_every_account_it_is_given_to(
    app_store: AppStore, acquire: ConcreteAcquireStore
) -> None:
    """Both accounts have seen it and are seeded by it; the third is not."""
    sofa = _sofa(app_store)
    _watched_on_sofa(app_store, 5)
    assert seen_titles(app_store, _MINE) == set()

    app_store.playback.set_shared(_MINE, sofa, shared=True)
    app_store.playback.set_shared(_OTHER, sofa, shared=True)

    for account in (_MINE, _OTHER):
        assert seen_titles(app_store, account) == {"movie:tmdb:5"}
        (seed,) = viewed_seeds(app_store, account, acquire.catalogue, now=_NOW)
        assert seed.ref == MediaRef(tmdb_id=5)
    assert seen_titles(app_store, _PLAIN) == set()
    assert len(watched_by_accounts(app_store, acquire.catalogue, now=_NOW)) == 2


def test_an_account_with_no_plex_link_counts_the_profile_it_is_given(app_store: AppStore) -> None:
    """A password account has the shared profile's viewings alone."""
    sofa = _sofa(app_store)
    app_store.playback.set_shared(_PLAIN, sofa, shared=True)

    assert people_of(app_store, _PLAIN) == {sofa}


def test_taking_the_profile_back_stops_counting_it(app_store: AppStore) -> None:
    """What counted is the account's own again."""
    sofa = _sofa(app_store)
    own = people_of(app_store, _MINE)
    app_store.playback.set_shared(_MINE, sofa, shared=True)
    assert people_of(app_store, _MINE) == own | {sofa}

    app_store.playback.set_shared(_MINE, sofa, shared=False)

    assert people_of(app_store, _MINE) == own


def test_a_cut_account_counts_nothing(app_store: AppStore) -> None:
    """Neither its own identity nor what it shares."""
    app_store.playback.set_shared(_MINE, _sofa(app_store), shared=True)
    app_store.accounts.set_sign_in_allowed(_MINE, allowed=False, now=1)

    assert people_of(app_store, _MINE) == set()


def test_only_a_plex_home_profile_that_is_nobodys_account_may_be_shared(app_store: AppStore) -> None:
    """A profile that becomes an account's identity counts for that account alone."""
    sofa = _sofa(app_store)
    assert [one.id for one in shareable(app_store)] == [sofa]

    app_store.playback.set_shared(_MINE, sofa, shared=True)
    # The profile becomes somebody's own identity: it stops counting for anybody else, what it watches is theirs.
    app_store.accounts.upsert_plex_link(PlexLink(_PLAIN, _SOFA, str(_SOFA), "p", "shared", None, None, 0, 0))

    assert shareable(app_store) == []
    assert sofa not in people_of(app_store, _MINE)
    assert people_of(app_store, _PLAIN) == {sofa}


def test_a_profile_that_left_the_home_stops_counting(app_store: AppStore) -> None:
    """The row stays, and says nothing."""
    sofa = _sofa(app_store)
    app_store.playback.set_shared(_MINE, sofa, shared=True)
    _sofa(app_store, circle=Circle.FRIEND)

    assert shareable(app_store) == []
    assert sofa not in people_of(app_store, _MINE)


def test_the_shared_profile_opens_nothing_of_the_playbacks(app_store: AppStore) -> None:
    """Who the reader is, and what they may see, stay on their own link."""
    sofa = _sofa(app_store)
    app_store.playback.set_shared(_MINE, sofa, shared=True)
    view = PlaybackView(app_store, book=lambda: None, link_of=lambda account: (11, False, "11"))  # type: ignore[arg-type,return-value]
    reader = _actor(_MINE, frozenset({Right.PLAYBACK_COMMAND}))

    assert view.visible(reader) == {}
    assert sofa not in view.own(reader)
