"""Library CLI commands package.

Re-exports the Typer command functions from the domain submodules.
"""

from personalscraper.commands.library.analyze import (
    library_analyze,
    library_recommend,
    library_report,
    library_rescrape,
    library_rescrape_item,
)
from personalscraper.commands.library.audit import library_ghost_audit, library_reconcile, library_relink
from personalscraper.commands.library.catalogue import library_catalogue_refresh
from personalscraper.commands.library.dedup_titles import library_dedup_titles
from personalscraper.commands.library.doctor import library_doctor
from personalscraper.commands.library.duplicates_by_id import library_duplicates_by_id
from personalscraper.commands.library.fix_canonical_provider import library_fix_canonical_provider
from personalscraper.commands.library.fix_nfo import library_fix_nfo
from personalscraper.commands.library.fix_nfo_language import library_fix_nfo_language
from personalscraper.commands.library.fix_orphan_files import library_fix_orphan_files
from personalscraper.commands.library.fix_season_counts import library_fix_season_counts
from personalscraper.commands.library.gc import library_gc
from personalscraper.commands.library.idless import library_idless
from personalscraper.commands.library.keep_best_copy import library_keep_best_copy
from personalscraper.commands.library.maintenance import library_clean, library_repair, library_validate, library_verify
from personalscraper.commands.library.merge_duplicate_items import library_merge_duplicate_items
from personalscraper.commands.library.name_subtitles import library_name_subtitles
from personalscraper.commands.library.query import library_search, library_show, library_status
from personalscraper.commands.library.recategorize import library_recategorize
from personalscraper.commands.library.remove_phantom_rows import library_remove_phantom_rows
from personalscraper.commands.library.retire_ghost_items import library_retire_ghost_items
from personalscraper.commands.library.scan import library_index, library_init_canonical

__all__ = [
    "library_analyze",
    "library_catalogue_refresh",
    "library_clean",
    "library_dedup_titles",
    "library_fix_canonical_provider",
    "library_fix_nfo",
    "library_fix_orphan_files",
    "library_fix_season_counts",
    "library_doctor",
    "library_duplicates_by_id",
    "library_gc",
    "library_ghost_audit",
    "library_idless",
    "library_index",
    "library_init_canonical",
    "library_keep_best_copy",
    "library_fix_nfo_language",
    "library_name_subtitles",
    "library_merge_duplicate_items",
    "library_recategorize",
    "library_recommend",
    "library_reconcile",
    "library_relink",
    "library_remove_phantom_rows",
    "library_repair",
    "library_report",
    "library_rescrape",
    "library_rescrape_item",
    "library_retire_ghost_items",
    "library_search",
    "library_show",
    "library_status",
    "library_validate",
    "library_verify",
]
