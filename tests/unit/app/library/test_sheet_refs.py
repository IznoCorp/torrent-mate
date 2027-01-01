"""A TVDB sheet takes the TMDB ids of what it names, and links nobody on a doubt."""

from __future__ import annotations

from personalscraper.api.metadata._base import CastMember, MediaDetails, NamedRef
from personalscraper.app.library.facts import with_tmdb_refs


def _details(**more: object) -> MediaDetails:
    """A show's answer."""
    return MediaDetails(provider="tmdb", provider_id="1", title="A Show", **more)  # type: ignore[arg-type]


def test_a_name_is_linked_only_when_it_stands_for_one_person() -> None:
    """Accents and case apart; nobody and two namesakes get no id."""
    tvdb = _details(cast=[CastMember(name=name, role="r") for name in ("Éloïse Martin", "John Doe", "Nobody")])
    tmdb = _details(
        cast=[
            CastMember(name="eloise martin", role="r", person_id=1),
            CastMember(name="John Doe", role="r", person_id=2),
            CastMember(name="John Doe", role="r", person_id=3),
        ],
        studios=[NamedRef(4, "Studio")],
        networks=[NamedRef(5, "Network")],
        creator_refs=[NamedRef(6, "Creator")],
    )
    merged = with_tmdb_refs(tvdb, tmdb)
    assert [member.person_id for member in merged.cast] == [1, None, None]
    assert (merged.studios, merged.networks, merged.creator_refs) == (tmdb.studios, tmdb.networks, tmdb.creator_refs)
