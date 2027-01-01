"""A medium is never matched by its title outside the places listed here (the operator, 2027-01-01).

A medium is its provider ids and its kind; failing a common id, title, year and kind agreeing with one candidate
alone; otherwise not known (:mod:`personalscraper.core.same_medium`). This guard reads the package's syntax trees
and reports every function that

- compares a title with a title (``==``, ``!=``, ``in``, ``not in``),
- folds a title into a comparable form, or
- compares a title column in SQL.

Each such function must be listed in :data:`_ALLOWED` with its reason. A new one is answered by using the shared
module; it is listed only when it recognises a medium from a raw name, ranks, cleans names, or compares texts
that name no medium. The guard is a net, not a proof: a title held in a variable of another name escapes it.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PACKAGE = _REPO_ROOT / "personalscraper"

_TITLE_NAME = re.compile(r"title|series_name|show_name|movie_name|film_name|media_name|norm_name|norm_key", re.I)
_TITLE_SQL = re.compile(
    r"(?:\b(?:WHERE|AND|OR|ON)\s+(?:lower\()?(?:\w+\.)?(?:title|original_title|norm_title|title_sort)\b\)?"
    r"(?:\s+COLLATE\s+\w+)?\s*(?:=|!=|<>|\bIN\b|\bLIKE\b))|GROUP BY[^)]*\btitle",
    re.I,
)
_FOLDS = frozenset(
    {
        "title_letters",
        "_title_key",
        "_title_words",
        "title_words",
        "normalize_title",
        "_normalize_title",
        "normalize_title_core",
        "media_processor",
        "names_one_title",
        "_titles_match",
        "_words_cover",
        "fuzzy_match_score",
        "is_same_title",
        "holds_title",
    }
)

#: The one place that decides whether two records name one medium.
_SHARED = "core/same_medium.py"

# The reasons a function may compare titles.
_RELEASE = "recognises a medium from a release name: title, year, kind and numbering decide"
_RAW_NAME = "recognises a medium from a folder, a file or an NFO name that carries nothing else"
_TYPED = "matches what the operator or a rule of theirs typed"
_RANKS = "ranks or orders candidates; merges, replaces and refuses nothing"
_NAMES = "cleans, writes or picks the title of one medium already identified"
_WITHIN = "compares names inside one medium's own folder or sheet"
_TEXT = "compares texts that name no medium"
_BY_RULE = "the identity rule itself, applied in a query or after the shared module decided"
_CHECKS = "checks a provider's or Plex's claim about a medium named by id; a mismatch only withholds"
_CAUTIOUS = "a shared title only holds back or asks: it never merges, replaces or deletes"

_ALLOWED: dict[str, tuple[str, ...]] = {
    _RELEASE: (
        "acquire/_dedup.py::_fuzzy_key",
        "acquire/_filters.py::_adds_a_year",
        "acquire/_filters.py::_bears_another_title",
        "acquire/_filters.py::_contradicts_the_film",
        "acquire/_filters.py::_covers_distinct",
        "acquire/_filters.py::_drops_distinct_words",
        "acquire/_filters.py::_is_an_unnumbered_part",
        "acquire/_filters.py::_is_another_film",
        "acquire/_filters.py::_is_other_series",
        "acquire/_filters.py::_leaves_a_year_out",
        "acquire/_filters.py::_names_title_word_for_word",
        "acquire/_filters.py::_names_wanted_movie",
        "acquire/_filters.py::_names_wanted_title",
        "acquire/_filters.py::_numbering_words",
        "acquire/_filters.py::_numbers_the_saga",
        "acquire/_filters.py::_titles_match",
        "acquire/_filters.py::_told_apart",
        "acquire/_filters.py::_too_small",
        "acquire/_filters.py::_without_the_cut",
        "acquire/_filters.py::_year_of_the_title",
        "acquire/_filters.py::filter_to_movie",
        "acquire/_filters.py::former_title_named",
        "acquire/_filters.py::states_a_year",
        "acquire/_filters.py::title_words",
        "acquire/publication.py::_listed",
        "acquire/publication.py::PublicationService._room_for",
        "acquire/publication.py::PublicationService._saving",
        "acquire/cost_order.py::_reason",
        "trailers/discovery/trailer_finder.py::TrailerFinder.candidates",
        "trailers/discovery/upload_judge.py::_title_spans",
    ),
    _RAW_NAME: (
        "sorter/matcher.py::find_matching_directory",
        "namesakes.py::names_contradict",
        "scraper/_film_identity.py::_words",
        "scraper/_match_movie.py::_known_by_another_title",
        "scraper/_match_score.py::_is_two_titles",
        "scraper/_match_score.py::_length_ratio_guard",
        "scraper/_match_score.py::_score_result",
        "scraper/_match_score.py::_score_results",
        "scraper/_match_score.py::_score_results.borne",
        "scraper/_match_score.py::_score_results.judged",
        "scraper/_match_score.py::_significant_tokens",
        "scraper/_match_score.py::_title_key",
        "scraper/_match_score.py::is_same_title",
        "scraper/_match_tv.py::_at_tvdb",
        "scraper/_match_tv.py::_bearing",
        "scraper/_match_tv.py::_exact_title_hits",
        "scraper/_match_tv.py::_tv_fallback_title_variants",
        "scraper/_other_titles.py::holds_title",
        "scraper/classifier.py::ClassifierMixin._resolve_title",
        "scraper/existing_validator_drift.py::_infer_year_from_child_names",
        "text_utils.py::fuzzy_match_score",
        "text_utils.py::names_one_title",
    ),
    _TYPED: (
        "acquire/follow_rules.py::_holds_words",
        "acquire/follow_rules.py::find_matches",
        "app/acquisition/follow_rules.py::_checked",
        "app/acquisition/follow_rules.py::_slugs",
        "app/decisions/search.py::_shown",
        "app/decisions/search.py::_shown.named",
        "indexer/scanner/_modes/backfill_ids.py::_fetch_candidate_rows",
        "insights/recommender.py::_evaluate_movie",
    ),
    _RANKS: (
        "scraper/search_ranking.py::_words",
        "scraper/search_ranking.py::other_writing",
    ),
    _NAMES: (
        "acquire/_catalogue_titles.py::CatalogueTitles._read",
        "acquire/_catalogue_titles.py::CatalogueTitles.of",
        "acquire/metadata_enrich.py::_prefer_localized",
        "app/library/explore_marks.py::_name",
        "commands/library/dedup_titles.py::_is_nfd",
    ),
    _WITHIN: (
        "scraper/_film_subtitles.py::_after_title",
        "scraper/episode_manager.py::_one_spelling",
        "scraper/nfo_carry_over.py::_names",
        "indexer/scanner/_modes/_item_stage.py::_nfo_identity",
    ),
    _BY_RULE: (
        # Title (canonical), year and kind in the query, one row alone accepted.
        "indexer/release_linker.py::find_item_for_path",
        # The title is a prefilter; ``the_same`` decides.
        "indexer/repos/item_repo.py::get_alike",
        # ``compare`` decides among the rows of that title.
        "indexer/merge_items.py::_namesake_holds",
        # Names the followed show called as the folder is, to abstain from forcing an id.
        "scraper/follow_provenance.py::resolve_followed_tvdb",
        "api/metadata/imdb.py::IMDbClient.validate_id",
        "api/metadata/imdb.py::_normalize_title",
        # Tmdb, TVDB, then the manual key: the title alone only with the folder when no year is known.
        "trailers/_state_model.py::make_state_key",
    ),
    _CHECKS: ("maintenance/plex_guard.py::_check_target",),
    _CAUTIOUS: (
        "acquire/other_film.py::ProviderOtherFilm.__call__",
        "acquire/other_film.py::ProviderOtherFilm.names_another",
        "acquire/other_series.py::ProviderOtherSeries.__call__",
        "acquire/other_series.py::ProviderOtherSeries.namesakes",
        "process/dedup.py::dedup_folders",
    ),
}


def _mentions_title(node: ast.AST) -> bool:
    """Tell whether an expression names something a title is held in.

    Args:
        node: The expression.

    Returns:
        ``True`` for a name, an attribute or a string key that says title.
    """
    for part in ast.walk(node):
        if isinstance(part, ast.Name):
            name = part.id
        elif isinstance(part, ast.Attribute):
            name = part.attr
        elif isinstance(part, ast.Subscript) and isinstance(part.slice, ast.Constant):
            name = str(part.slice.value)
        else:
            continue
        if _TITLE_NAME.search(name):
            return True
    return False


def _matches_by_title(node: ast.AST, docstrings: set[int]) -> bool:
    """Tell whether one syntax node compares titles.

    Args:
        node: The node.
        docstrings: The ids of the docstring constants, which are prose.

    Returns:
        ``True`` for a title compared with a title, a title folded, or a title column compared in SQL.
    """
    if isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
        return sum(_mentions_title(side) for side in (node.left, *node.comparators)) >= 2
    if isinstance(node, ast.Call):
        return getattr(node.func, "id", getattr(node.func, "attr", None)) in _FOLDS
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
        return bool(_TITLE_SQL.search(node.value))
    return False


def _sites(source: str) -> set[str]:
    """Name the functions of a module that compare titles.

    Args:
        source: The module's text.

    Returns:
        Their dotted names; ``""`` for the module's own level.
    """
    tree = ast.parse(source)
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    found: set[str] = set()

    def visit(node: ast.AST, within: str) -> None:
        """Walk the tree, keeping the enclosing function's name."""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            within = f"{within}.{node.name}" if within else node.name
        if _matches_by_title(node, docstrings):
            found.add(within)
        for child in ast.iter_child_nodes(node):
            visit(child, within)

    visit(tree, "")
    return found


def test_the_guard_sees_the_three_forms() -> None:
    """A title compared, folded, or queried is reported; a title written is not."""
    assert _sites("def f(a, b):\n    return a.title == b.title\n") == {"f"}
    assert _sites("def f(a):\n    return title_letters(a)\n") == {"f"}
    assert _sites("def f(c):\n    c.execute('SELECT id FROM t WHERE title = ?')\n") == {"f"}
    assert _sites("def f(c):\n    c.execute('UPDATE t SET title = ? WHERE id = ?')\n") == set()


def test_no_medium_is_matched_by_its_title_outside_the_listed_places() -> None:
    """Every function that compares titles is listed with its reason, and every listed one still does."""
    listed = {site for sites in _ALLOWED.values() for site in sites}
    found = {
        f"{path.relative_to(_PACKAGE).as_posix()}::{site}"
        for path in _PACKAGE.rglob("*.py")
        if path.relative_to(_PACKAGE).as_posix() != _SHARED
        for site in _sites(path.read_text(encoding="utf-8"))
    }

    assert sorted(found - listed) == [], (
        "a medium matched by its title: use personalscraper.core.same_medium, or list it with its reason"
    )
    assert sorted(listed - found) == [], "listed, but compares no title any more: remove it"
