"""Which Plex profiles an account may share beside its own (the operator, 2027-01-02).

Several people watch on one profile of the owner's Plex Home: what is watched there counts as watched by each account
it is given to. A profile that is somebody's own identity is never shared: what it watches is that account's alone.
"""

from __future__ import annotations

from personalscraper.app.playback.model import Circle, PersonRow
from personalscraper.app.store.store import AppStore

__all__ = ["is_person", "shareable"]

#: The link of one account: its plex.tv id, whether it owns the server, and its plex.tv uuid.
type Link = tuple[int, bool, str]


def is_person(person: PersonRow, link: Link) -> bool:
    """Say whether a person is the one a link is of.

    Args:
        person: One who watches.
        link: An account's link.

    Returns:
        Whether their plex.tv id is the link's, or both own the server.
    """
    plex_id, owner, _uuid = link
    return person.plex_id == plex_id or (owner and person.circle is Circle.OWNER)


def shareable(store: AppStore) -> list[PersonRow]:
    """List the profiles that may be shared: those of the owner's Plex Home that are no account's own identity.

    Read again at every use: a profile that leaves the home, or becomes an account's own, stops counting.

    Args:
        store: The environment's ``app.db``.

    Returns:
        Them, by name.
    """
    links = [
        (link.plex_id, link.server_access == "owner", link.plex_uuid)
        for account in store.accounts.accounts()
        if (link := account.plex_link) is not None
    ]
    return [
        person
        for person in store.playback.people()
        if person.circle is Circle.HOME and not any(is_person(person, link) for link in links)
    ]
