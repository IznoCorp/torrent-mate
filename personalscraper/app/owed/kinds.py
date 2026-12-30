"""Every kind of thing the retry knows: add one here, and the job, the sheet, the list and the health check have it."""

from __future__ import annotations

from typing import Final

from personalscraper.app.owed.episode_titles import EPISODE_TITLES
from personalscraper.app.owed.images import IMAGES
from personalscraper.app.owed.model import OwedKind
from personalscraper.app.owed.poster_language import POSTER_LANGUAGE
from personalscraper.app.owed.trailer import TRAILER

__all__ = ["KINDS"]

KINDS: Final[tuple[OwedKind, ...]] = (TRAILER, EPISODE_TITLES, *IMAGES, POSTER_LANGUAGE)
