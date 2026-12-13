"""The media folders an enforce sub-component works on: a category's, or one item's.

``run_enforce(item=None)`` walks every media folder of the movie and TV
categories; ``run_enforce(item=<folder>)`` (K4b, a tunnel on one medium) hands
each sub-component that one folder instead.
"""

from collections.abc import Iterator
from pathlib import Path

from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import find_by_file_type, folder_name
from personalscraper.core.media_types import FileType


def media_folders(category_dir: Path, item: Path | None) -> Iterator[Path]:
    """Yield the media folders of a category an enforce pass works on.

    Args:
        category_dir: The movie or TV category directory.
        item: The one medium to work on, or ``None`` for every media folder of
            the category (its visible sub-directories, in name order).

    Yields:
        ``item`` alone when it lives directly under ``category_dir``; nothing
        when it lives elsewhere; every media folder when ``item`` is ``None``.
    """
    if item is not None:
        if item.parent == category_dir:
            yield item
        return
    for folder in sorted(category_dir.iterdir()):
        if folder.is_dir() and not folder.name.startswith("."):
            yield folder


def require_media_item(config: Config, item: Path) -> None:
    """Refuse a folder that is not a medium of the movie or TV staging category.

    Args:
        config: Loaded config naming the staging categories.
        item: The folder an enforce pass was asked to work on.

    Raises:
        ValueError: ``item`` does not live directly under the movie or the TV
            category directory — no enforce rule applies to it.
    """
    staging = config.paths.staging_dir
    categories = (
        staging / folder_name(find_by_file_type(config, FileType.MOVIE)),
        staging / folder_name(find_by_file_type(config, FileType.TVSHOW)),
    )
    if item.parent not in categories:
        raise ValueError(f"not a staged movie or TV medium: {item}")
