"""The title mode of the details getters: strict by default, as served for a reader that names nothing.

A show's or a film's title the provider serves double-encoded, with no clean one beside it, makes
``TVDBClient.get_series`` / ``get_tv`` / ``get_movie`` refuse (``ProviderTitleUnreadableError``): the
title would name a folder, a file or an NFO title. That refusal is the DEFAULT, so a call site that
forgets the mode is refused rather than filing a corrupted name.

A READER whose answer names nothing (the catalogue refresh and the airing poll read a show's status
and seasons, a read route shows a sheet) opts out by name, around its own call::

    with title_mode(TitleMode.AS_SERVED):
        details = client.get_tv(provider_id)

The mode is held in a context variable, so it reaches the TVDB client through any client the reader
holds (a TMDB client ignores it) and ends with the ``with`` block; it is never set for a thread or a
call it does not enclose.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum


class TitleMode(Enum):
    """How a details getter treats a title that holds a double encoding and has no clean twin.

    Attributes:
        STRICT: Refuse the item (the default: the title can name a file).
        AS_SERVED: Return the title as the provider served it, for a reader that names nothing.
    """

    STRICT = "strict"
    AS_SERVED = "as_served"


_CURRENT: ContextVar[TitleMode] = ContextVar("title_mode", default=TitleMode.STRICT)


@contextmanager
def title_mode(mode: TitleMode) -> Iterator[None]:
    """Run the enclosed calls of the details getters in *mode*, then restore the mode that was.

    Args:
        mode: The mode the enclosed calls run in.

    Yields:
        Nothing: the mode holds for the body of the ``with`` block.
    """
    token = _CURRENT.set(mode)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def current_title_mode() -> TitleMode:
    """The mode the details getters run in here: :attr:`TitleMode.STRICT` unless a reader opted out.

    Returns:
        The current mode.
    """
    return _CURRENT.get()
