"""A step's reason, said in the reader's language for the command line.

The interface words a :class:`~personalscraper.reports.reasons.StepReason` in
``webui/design/src/lib/reasons.ts``; this module does the same for the terminal,
from the ``cli_reasons`` namespace, whose texts are the interface's ``reasons.*`` ones. A
parameter that is a code (a category) or a list is worded first, under its own name with
``Said``, as the interface does, so one text reads in both catalogues.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from personalscraper.i18n import has_text, t, t_code
from personalscraper.reports.reasons import QUESTION_UNWRITTEN, ReasonParam, StepReason, StepReasonCode

#: The namespace of :class:`StepReasonCode`'s words (a code set of ``tests/unit/i18n/test_catalogue.py``).
NAMESPACE = "cli_reasons"

#: The parameters whose value is a category id, worded when the catalogue knows it.
_CATEGORY_PARAMS = frozenset({"category"})

#: The codes whose sentence ends on their cause, and the group that words it.
_CAUSE_GROUPS = {
    StepReasonCode.CLEAN_EXTRACT_FAILED: "archiveCause",
    StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED: "identityCause",
    StepReasonCode.SCRAPE_PIECE_HELD: "pieceCause",
    StepReasonCode.SCRAPE_NFO_FAILED: "sheetCause",
    StepReasonCode.SCRAPE_FORMER_LEFT: "sheetCause",
    StepReasonCode.SCRAPE_IMAGE_MISSING: "imageCause",
    StepReasonCode.SCRAPE_IMAGE_STAND_IN: "imageCause",
    StepReasonCode.TRAILERS_MISSING: "trailerCause",
    StepReasonCode.VERIFY_VIDEO_BROKEN: "videoDamage",
}

#: The ending of the key a code takes where its reason says something of the library's copy (``held``).
_HELD_ENDINGS = {StepReasonCode.DISPATCH_SHORTER_KEPT: "Damaged", StepReasonCode.VERIFY_VIDEO_BROKEN: "Held"}

#: The codes naming one image, by its part.
_IMAGE_CODES = frozenset(
    {StepReasonCode.SCRAPE_IMAGE_MISSING, StepReasonCode.SCRAPE_IMAGE_STAND_IN, StepReasonCode.SCRAPE_IMAGE_UNREAD}
)

#: The codes whose sentence gives two lengths, each one or the other possibly unknown.
_LENGTH_CODES = frozenset({StepReasonCode.SCRAPE_PIECE_HELD, StepReasonCode.DISPATCH_SHORTER_KEPT})

#: Check names are the ids ``--check`` takes, so the command line says them as they come.
_CHECK_PARAMS = frozenset({"check", "checks"})


def _error_class_in_words(value: object) -> str:
    """Word the cause of a failed details read: an exception class the catalogue knows, else the plain fact.

    Args:
        value: The ``errorClass`` parameter, or ``None`` when the reason carries none.

    Returns:
        The class's own words when the catalogue holds them, else the generic sentence naming the class.
    """
    cls = str(value) if value is not None else "Exception"
    key = f"{NAMESPACE}.errorClass.{cls}"
    return t(key) if has_text(key) else t(f"{NAMESPACE}.errorClass.unknown", errorClass=cls)


def _cause_in_words(group: str, value: object) -> str:
    """Word a reason's cause; a reason stored before the cause existed says the plain fact.

    Args:
        group: The group that words the causes of its code.
        value: The ``cause`` parameter, or ``None`` when the reason carries none.

    Returns:
        The cause's words, or the ``unknown`` words for an absent or unrecognised cause.
    """
    key = f"{NAMESPACE}.{group}.{value}"
    return t(key) if value is not None and has_text(key) else t(f"{NAMESPACE}.{group}.unknown")


def _category_in_words(value: str) -> str:
    """Word a category id, or give it as it comes when it is a custom one.

    Args:
        value: The category id.

    Returns:
        The catalogue's word for the id, else the id.
    """
    key = f"{NAMESPACE}.category.{value}"
    return t(key) if has_text(key) else value


def _found_in_words(params: dict[str, ReasonParam]) -> str:
    """What a scraped medium got, as one list.

    Args:
        params: The reason's counts: ``nfo``, ``artwork`` and ``episodes``.

    Returns:
        The list in words, or the line saying nothing was written.
    """
    parts = []
    if params.get("nfo"):
        parts.append(t(f"{NAMESPACE}.found.nfo"))
    for name in ("artwork", "episodes"):
        count = params.get(name)
        if isinstance(count, (int, float)) and count:
            parts.append(t(f"{NAMESPACE}.found.{name}", count=count))
    return ", ".join(parts) if parts else t(f"{NAMESPACE}.found.nothing")


def _params_in_words(params: dict[str, ReasonParam]) -> dict[str, Any]:
    """The parameters a sentence takes: each as it came, and worded where it names something.

    Args:
        params: The reason's.

    Returns:
        Them, with a ``…Said`` one beside each worded one.
    """
    values: dict[str, Any] = {}  # Any: a ``**`` of mixed texts and counts is not a ``language`` for the checker
    for name, value in params.items():
        if isinstance(value, list):
            values[name] = values[f"{name}Said"] = ", ".join(value)
            continue
        values[name] = value
        if name in _CATEGORY_PARAMS:
            values[f"{name}Said"] = _category_in_words(str(value))
        elif name in _CHECK_PARAMS:
            values[f"{name}Said"] = str(value)
        elif name == "provider":
            values[f"{name}Said"] = str(value).upper()  # ``tmdb``: written TMDB wherever it is read
    return values


def _lengths_in_words(params: dict[str, ReasonParam]) -> str:
    """Say how long a file is beside what it was compared to.

    Args:
        params: The reason's: ``minutes``, ``expected``, each absent when nothing says it.

    Returns:
        Both lengths, the one known, or that none is.
    """
    known = (
        "both"
        if {"minutes", "expected"} <= params.keys()
        else next((k for k in ("minutes", "expected") if k in params), "none")
    )
    return t(f"{NAMESPACE}.lengths.{known}", minutes=str(params.get("minutes")), expected=str(params.get("expected")))


def _trailer_in_words(reason: StepReason, values: dict[str, Any]) -> str:
    """Say why a trailer did not come, and when it is asked for again.

    Args:
        reason: The reason.
        values: Its worded parameters.

    Returns:
        The sentence; one asked for no more says no hour.
    """
    if "ended" in reason.params:
        return t(f"{NAMESPACE}.{reason.code}Ended", **values)
    at = float(str(reason.params["at"]))
    return t_code(NAMESPACE, reason.code, **values, whenSaid=datetime.fromtimestamp(at).strftime("%d/%m %H:%M"))


def reason_in_words(reason: StepReason) -> str:
    """Say one reason as a line of the command line, in the current language.

    Args:
        reason: The code and its facts.

    Returns:
        The sentence, without markup.
    """
    if reason.code is StepReasonCode.SCRAPE_FAILED and reason.params.get("cause") == QUESTION_UNWRITTEN:
        return t(f"{NAMESPACE}.{reason.code}QuestionUnwritten", name=str(reason.params["name"]))
    values = _params_in_words(reason.params)
    if (group := _CAUSE_GROUPS.get(reason.code)) is not None:
        values["causeSaid"] = _cause_in_words(group, reason.params.get("cause"))
    if reason.code is StepReasonCode.DISPATCH_LENGTH_UNREAD:
        # Both copies may bear one name: the cause says which, and names it.
        own = f"{NAMESPACE}.lengthCause.{reason.params.get('cause')}"
        values["causeSaid"] = t(own if has_text(own) else f"{NAMESPACE}.lengthCause.unknown", **values)
    if reason.code in _LENGTH_CODES:
        values["minutesSaid"] = _lengths_in_words(reason.params)
    if reason.code in _IMAGE_CODES:
        values["partSaid"] = t(f"{NAMESPACE}.part.{reason.params.get('part')}", **values)
    if reason.code is StepReasonCode.SCRAPE_DETAILS_FAILED:
        values["errorClassSaid"] = _error_class_in_words(reason.params.get("errorClass"))
    if reason.code is StepReasonCode.SCRAPE_SCRAPED:
        values["found"] = _found_in_words(reason.params)
    if "held" in reason.params and (ending := _HELD_ENDINGS.get(reason.code)) is not None:
        return t(f"{NAMESPACE}.{reason.code}{ending}", **values)
    if reason.code is StepReasonCode.TRAILERS_MISSING:
        return _trailer_in_words(reason, values)
    return t_code(NAMESPACE, reason.code, **values)
