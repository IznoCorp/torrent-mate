"""The texts a person types: one line, bounded, with no control character.

They are kept, logged and handed to providers: a NUL, a line break or an escape sequence would break
whichever reads them. The check is a validator and not a schema keyword, so the contract's document
is unchanged; a refused value answers 400 ``request.invalid`` naming its field.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from typing import Annotated, Any, Final

from pydantic import AfterValidator

#: A name shown for an account or a role.
NAME_MAX: Final = 100
#: The longest address mail takes.
EMAIL_MAX: Final = 254
#: A password, far over what anyone types.
PASSWORD_MAX: Final = 1024
#: A medium's title.
TITLE_MAX: Final = 500
#: What is typed in a search field.
SEARCH_MAX: Final = 200
#: A folder's path, as the library spells it.
PATH_MAX: Final = 4096

#: Control characters, and half a surrogate pair, which no file nor store can hold.
_REFUSED: Final = frozenset({"Cc", "Cs"})


def _line(limit: int) -> Callable[[str], str]:
    """Build the check of one line of at most ``limit`` characters.

    Args:
        limit: The longest value taken.

    Returns:
        The validator.
    """

    def check(value: str) -> str:
        """Refuse a value too long, or holding a control character.

        Args:
            value: What was typed.

        Returns:
            It, unchanged.

        Raises:
            ValueError: It is too long or holds a control character.
        """
        if len(value) > limit or any(unicodedata.category(char) in _REFUSED for char in value):
            raise ValueError("not a line of the length taken")
        return value

    return check


def _no_control(value: Any) -> Any:
    """Refuse a value holding a control character in any of its texts, keys included.

    Tabs and line breaks pass: a setting may be written on several lines.

    Args:
        value: A JSON value.

    Returns:
        It, unchanged.

    Raises:
        ValueError: One of its texts holds a control character.
    """
    pending = [value]
    while pending:
        one = pending.pop()
        if isinstance(one, str):
            if any(unicodedata.category(char) in _REFUSED and char not in "\t\r\n" for char in one):
                raise ValueError("a control character")
        elif isinstance(one, dict):
            pending.extend(one.keys())
            pending.extend(one.values())
        elif isinstance(one, list):
            pending.extend(one)
    return value


def _writable(value: str) -> str:
    """Refuse a password too long to be one, or holding half a surrogate pair, which no hash can read.

    Args:
        value: What was typed; any other character is its author's business.

    Returns:
        It, unchanged.

    Raises:
        ValueError: It is too long or holds half a surrogate pair.
    """
    if len(value) > PASSWORD_MAX or any(unicodedata.category(char) == "Cs" for char in value):
        raise ValueError("not a password")
    return value


NameText = Annotated[str, AfterValidator(_line(NAME_MAX))]
EmailText = Annotated[str, AfterValidator(_line(EMAIL_MAX))]
TitleText = Annotated[str, AfterValidator(_line(TITLE_MAX))]
PasswordText = Annotated[str, AfterValidator(_writable)]
SearchText = Annotated[str, AfterValidator(_line(SEARCH_MAX))]
PathText = Annotated[str, AfterValidator(_line(PATH_MAX))]

#: The check of a free JSON value, for a field typed as one.
NO_CONTROL: Final = AfterValidator(_no_control)
