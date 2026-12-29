"""Category-related config models.

Includes: category config, pattern-based classification rules, genre mappings,
and the special anime detection rule.
"""

import re
from typing import Final, Literal

from pydantic import Field, field_validator, model_validator
from pydantic.config import JsonDict
from pydantic_core import PydanticCustomError

from personalscraper.conf.ids import CATEGORY_IDS_IN_ORDER, default_label
from personalscraper.conf.models._base import _StrictModel

#: A setting that names a category takes a built-in one, or one the configuration adds.
_NAMES_A_CATEGORY: Final[JsonDict] = {"choices": [*CATEGORY_IDS_IN_ORDER], "choices_from": "custom_categories"}

#: The TVDB genres that name a category, in the order that settles a series holding several of them.
SHIPPED_TVDB_MAPPING: Final[dict[int, str]] = {
    27: "anime",  # Anime
    17: "tv_shows_animation",  # Animation
    13: "tv_shows_documentary",  # Documentary
    3: "tv_programs",  # Reality
    4: "tv_programs",  # News
    8: "tv_programs",  # Game Show
    23: "tv_programs",  # Talk Show
    36: "tv_programs",  # Awards Show
}

#: The table ``config.example/`` seeded before its ids were checked against TVDB's own list: 3 is Reality, 10
#: Fantasy, 11 Family. Nothing read it then; applied as it stands, every fantasy series would be a TV program.
_MISNUMBERED_TVDB_MAPPING: Final[dict[int, str]] = {
    27: "anime",
    17: "tv_shows_animation",
    3: "tv_shows_documentary",
    8: "tv_programs",
    10: "tv_programs",
    11: "tv_programs",
}


class CategoryConfig(_StrictModel):
    """Customisation of the folder name of a category.

    Attributes:
        folder_name: Folder name on disk for this category.
        aliases: Alternative labels accepted by the CLI (--category).
    """

    folder_name: str = Field(..., min_length=1, description="Name of this category's folder on disk.")
    aliases: list[str] = Field(default_factory=list, description="Other labels the CLI accepts (--category).")

    @classmethod
    def default_for(cls, category_id: str) -> "CategoryConfig":
        """Build a default CategoryConfig for a category ID.

        Args:
            category_id: A builtin or custom category ID.

        Returns:
            CategoryConfig with folder_name derived from the ID.
        """
        return cls(folder_name=default_label(category_id))


class CategoryRule(_StrictModel):
    """Pattern-based classification rule.

    Exactly one of the ``match_*`` fields must be set. The first rule that
    matches in ``Config.category_rules`` determines the category (before
    ``genre_mapping``).

    Attributes:
        path_contains: Substring in str(source_path.resolve()). Case-sensitive.
        path_regex: Python regex (re.search, non-anchored) on source path. Case-sensitive.
        title_regex: Python regex on title (NFO <title> or filename stem). Case-sensitive.
        tmdb_genre_contains: Substring in a TMDB genre name. Case-insensitive.
        tmdb_keyword: TMDB keyword(s). Match if at least one is present.
        category: Result category_id if this rule matches.
        applies_to: Media type this rule applies to. Defaults to "both".
    """

    # Optional media-type filter.
    applies_to: Literal["movie", "tv", "both"] = Field(
        default="both",
        description=(
            'Media type this rule applies to: "movie", "tv", or "both". '
            'Rules with applies_to="movie" are skipped for TV media and vice-versa.'
        ),
    )

    # Exactly-one pattern fields (mutually exclusive, validated below)
    path_contains: str | None = Field(
        default=None,
        description=(
            "Substring of str(source_path.resolve()) (the media path in staging, before dispatch). Case-sensitive."
        ),
    )
    path_regex: str | None = Field(
        default=None,
        description=(
            "Python regex (re.search, non-anchored) on str(source_path.resolve()). Case-sensitive unless you add (?i)."
        ),
    )
    title_regex: str | None = Field(
        default=None,
        description=(
            "Python regex (re.search, non-anchored) on the title — NFO <title> if "
            "present, else filename.stem. Case-sensitive unless (?i)."
        ),
    )
    tmdb_genre_contains: str | None = Field(
        default=None,
        description=(
            "Substring of a TMDB genre name, as the API returns it (its language follows "
            "scraper_language). Case-insensitive match."
        ),
    )
    tmdb_keyword: list[str] | None = Field(
        default=None,
        description=(
            "TMDB keyword(s) (API /keywords). Matches when at least one is present. "
            "The scraper must ask TMDB for /keywords (B4)."
        ),
    )

    category: str = Field(..., description="Resulting category_id when this rule matches.")

    @field_validator("path_contains", "path_regex", "title_regex", "tmdb_genre_contains", "tmdb_keyword", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        """Read an empty pattern as no pattern, once, for every reader of the rule.

        The validator below counted an empty string as unset while the classifier tested ``is not None``:
        a rule holding ``path_contains: ""`` beside its real pattern loaded, and matched every medium (the
        empty string is in every path). Stored as ``None``, the two cannot disagree.

        Args:
            value: The pattern as written.

        Returns:
            ``None`` for an empty string or an empty list, the value unchanged otherwise.
        """
        return None if isinstance(value, (str, list)) and len(value) == 0 else value

    @field_validator("path_regex", "title_regex")
    @classmethod
    def _pattern_compiles(cls, value: str | None) -> str | None:
        """Refuse a regex that does not compile.

        The classifier runs ``re.search`` on these patterns: one that cannot compile used to load and
        raise at the first classification, long after the save that wrote it.

        Args:
            value: The pattern as written, or ``None`` when the rule matches on another field.

        Returns:
            The pattern, unchanged.

        Raises:
            PydanticCustomError: ``invalid_pattern`` when the pattern does not compile. The type is the
                code a refused save carries; the message never quotes the pattern.
        """
        if value:
            try:
                re.compile(value)
            except re.error as error:
                raise PydanticCustomError(
                    "invalid_pattern", "The pattern is not a valid regular expression."
                ) from error
        return value

    @model_validator(mode="after")
    def _exactly_one_pattern(self) -> "CategoryRule":
        """Validate that exactly one match pattern field is set.

        Returns:
            self after validation.

        Raises:
            ValueError: If zero or more than one pattern field is set.
        """

        # Treat empty string and empty list as "not set" to avoid rules that
        # parse but never match anything (silently wrong config).
        def _is_set(value: object) -> bool:
            if value is None:
                return False
            if isinstance(value, (str, list)) and len(value) == 0:
                return False
            return True

        fields = [
            self.path_contains,
            self.path_regex,
            self.title_regex,
            self.tmdb_genre_contains,
            self.tmdb_keyword,
        ]
        set_count = sum(1 for f in fields if _is_set(f))
        if set_count != 1:
            raise ValueError(
                f"CategoryRule must have exactly one non-empty match_* field (got {set_count}). "
                "Options: path_contains, path_regex, title_regex, tmdb_genre_contains, tmdb_keyword."
            )
        return self


class GenreMapping(_StrictModel):
    """Mapping genre ID → category_id per provider API.

    Genre IDs are stable (TMDB/TVDB do not change them). The names in the
    ``//`` comments of ``config.example/`` are only a hint.

    Attributes:
        tmdb_movies: TMDB Movies genre_id → category_id.
        tmdb_tv: TMDB TV genre_id → category_id.
        tvdb: TVDB genre_id → category_id; its order settles a series holding several mapped genres.
        default_movies_category: Fallback if no movie genre matches.
        default_tv_category: Fallback if no TV genre matches.
    """

    tmdb_movies: dict[int, str] = Field(
        default_factory=dict,
        description="TMDB Movies genre_id → category_id.",
        json_schema_extra=_NAMES_A_CATEGORY,
    )
    tmdb_tv: dict[int, str] = Field(
        default_factory=dict,
        description="TMDB TV genre_id → category_id.",
        json_schema_extra=_NAMES_A_CATEGORY,
    )
    tvdb: dict[int, str] = Field(
        default_factory=dict, description="TVDB genre_id → category_id.", json_schema_extra=_NAMES_A_CATEGORY
    )

    @field_validator("tvdb", mode="after")
    @classmethod
    def _renumbered(cls, table: dict[int, str]) -> dict[int, str]:
        """Read the misnumbered table every installation was seeded with as the one it meant to be.

        Args:
            table: The table of the configuration.

        Returns:
            The right table in place of the misnumbered one; any other table as it is.
        """
        return dict(SHIPPED_TVDB_MAPPING) if table == _MISNUMBERED_TVDB_MAPPING else table

    default_movies_category: str = Field(
        default="movies", description="Fallback when no movie genre matches.", json_schema_extra=_NAMES_A_CATEGORY
    )
    default_tv_category: str = Field(
        default="tv_shows", description="Fallback when no TV genre matches.", json_schema_extra=_NAMES_A_CATEGORY
    )


class AnimeRule(_StrictModel):
    """Special anime rule (TMDB has no dedicated Anime genre).

    If ``genre_id == requires_genre_id`` AND ``origin_country ∈ requires_origin_country``
    → ``maps_to``. Set ``enabled=false`` to disable.

    Attributes:
        enabled: Whether this rule is active.
        requires_genre_id: TMDB Animation genre ID (default 16).
        requires_origin_country: ISO origin_country codes that trigger the rule.
        maps_to: Result category_id.
        applies_to: Which media types to apply the rule to.
    """

    enabled: bool = Field(default=True)
    requires_genre_id: int = Field(default=16, description="TMDB Animation genre ID.")
    requires_origin_country: list[str] = Field(default_factory=lambda: ["JP"], description="Codes ISO origin_country.")
    maps_to: str = Field(default="anime", description="Resulting category_id.", json_schema_extra=_NAMES_A_CATEGORY)
    applies_to: Literal["movie", "tv", "both"] = Field(default="tv", description="Media types the rule applies to.")
