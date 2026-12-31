"""The category of a series, from the genres its provider gives, the other provider asked when they do not settle it.

A series matched by one provider is judged on that provider's genres. Two cases leave them unable to name the
category: they are missing (no genre at all, or an animation whose country is not said, so that nothing tells an
anime from a cartoon), or they contradict each other (a documentary that is also reality TV, reality TV that is also
a drama, an « Anime » made outside the countries of the anime rule). The other provider is then asked, and what it
says is taken when it is clearer. When neither gives a genre, the series takes the default category, and the caller
is told so.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from personalscraper.conf.ids import TV_PROGRAMS, TV_SHOWS_ANIMATION, one_category

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

__all__ = ["NO_GENRE", "Doubt", "GenreAnswer", "answer_of", "doubt_of", "resolve_series_category"]

#: The reason given when no provider named a genre: the category is the default one, chosen for want of a better.
NO_GENRE: Final = "no_genre"

#: TVDB's « Animation ». TMDB's is ``anime_rule.requires_genre_id``.
_TVDB_ANIMATION: Final = 17

#: The genres of a fiction, by provider: Drama and Crime. No TV program is one.
_FICTION: Final[dict[str, frozenset[int]]] = {"tvdb": frozenset({12, 14}), "tmdb": frozenset({18, 80})}

#: The reasons of a category a person or their rules decided: no genre has a say in it.
_DECIDED: Final = ("nfo_override", "category_rules")


class Doubt(StrEnum):
    """Why a provider's genres do not settle the category of a series."""

    MISSING = "missing"
    CONTRADICTORY = "contradictory"


@dataclass(frozen=True)
class GenreAnswer:
    """What one provider says of a series' genres.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``: the two number their genres apart.
        names: The genres' names.
        ids: Their ids at that provider.
        countries: The countries the series comes from, two letters each.
    """

    provider: str
    names: tuple[str, ...]
    ids: tuple[int, ...]
    countries: tuple[str, ...]

    def arguments(self) -> dict[str, Any]:
        """Word the answer as the classifier takes it.

        Returns:
            The classifier's genre and country arguments.
        """
        by_tvdb = self.provider == "tvdb"
        return {
            "tmdb_genres": list(self.names) or None,
            "tmdb_genre_ids": None if by_tvdb else list(self.ids) or None,
            "tvdb_genre_ids": list(self.ids) or None if by_tvdb else None,
            "origin_country": list(self.countries) or None,
        }


def answer_of(data: dict[str, Any]) -> GenreAnswer:
    """Read the genres of a show or a film from its provider's data.

    Args:
        data: The classifier-shaped data. ``tvdb_genre_ids`` is there, even empty, when TVDB gave it.

    Returns:
        What the provider says.
    """
    genres = [genre for genre in data.get("genres") or [] if isinstance(genre, dict)]
    countries: list[str] = []
    listed = data.get("origin_country") or data.get("production_countries") or []
    for item in listed if isinstance(listed, list) else []:
        code = (item.get("iso_3166_1") or item.get("iso_639_1")) if isinstance(item, dict) else item
        if isinstance(code, str) and code:
            countries.append(code)
    by_tvdb = "tvdb_genre_ids" in data
    ids = data["tvdb_genre_ids"] if by_tvdb else [genre["id"] for genre in genres if genre.get("id") is not None]
    return GenreAnswer(
        provider="tvdb" if by_tvdb else "tmdb",
        names=tuple(genre["name"] for genre in genres if genre.get("name")),
        ids=tuple(ids),
        countries=tuple(countries),
    )


def doubt_of(config: Config, answer: GenreAnswer) -> Doubt | None:
    """Tell whether a provider's genres settle the category of a series.

    Args:
        config: The configuration, whose tables say which genres name a category.
        answer: What the provider says.

    Returns:
        Why they do not; ``None`` when they do, a series no genre of which names a category included: it is one of
        the default category, known as such.
    """
    if not answer.ids and not answer.names:
        return Doubt.MISSING
    by_tvdb = answer.provider == "tvdb"
    table = config.genre_mapping.tvdb if by_tvdb else config.genre_mapping.tmdb_tv
    named = {one_category(table[genre]) for genre in answer.ids if genre in table}
    rule = config.anime_rule
    # A rule naming the cartoons' own category tells nothing apart: no country is in question.
    if rule.enabled and rule.applies_to in ("tv", "both") and one_category(rule.maps_to) != TV_SHOWS_ANIMATION:
        animation = _TVDB_ANIMATION if by_tvdb else rule.requires_genre_id
        animated = animation in answer.ids
        if rule.maps_to in named:
            if answer.countries and not set(answer.countries) & set(rule.requires_origin_country):
                return Doubt.CONTRADICTORY
            # An anime is animated: its two genres name one category.
            named.discard(table.get(animation, ""))
        elif animated and not answer.countries:
            return Doubt.MISSING
    staged = named == {TV_PROGRAMS} and _FICTION[answer.provider] & set(answer.ids)
    return Doubt.CONTRADICTORY if len(named) > 1 or staged else None


def resolve_series_category(
    config: Config,
    answer: GenreAnswer,
    classify: Callable[[GenreAnswer], tuple[str | None, str]],
    ask_other: Callable[[], GenreAnswer | None],
) -> tuple[str | None, str]:
    """Name the category of a series, the other provider asked when the first one's genres do not settle it.

    Args:
        config: The configuration.
        answer: What the provider that matched the series says.
        classify: Classifies the series on one provider's answer.
        ask_other: Asks the other provider; ``None`` when it does not know the series or does not answer.

    Returns:
        The category and why. The reason is :data:`NO_GENRE` when neither provider named a genre.
    """
    category, reason = classify(answer)
    if reason.startswith(_DECIDED):
        return category, reason
    doubt = doubt_of(config, answer)
    if doubt is None:
        return category, reason
    other = ask_other()
    if other is not None and (other.ids or other.names):
        second, second_reason = classify(other)
        # A drawn series stays one, even where the other provider names no genre that says so.
        drawn = category in (TV_SHOWS_ANIMATION, config.anime_rule.maps_to)
        clearer = doubt_of(config, other) is None and not (drawn and second_reason.startswith("default"))
        if clearer or not (answer.ids or answer.names):
            return second, f"{second_reason} ({other.provider}, {answer.provider} {doubt})"
    if not (answer.ids or answer.names):
        return category, NO_GENRE
    return category, reason
