"""The CLI words a step's reasons (S-1a of the i18n plan).

``cli_reasons`` holds one text per :class:`StepReasonCode`, written from the interface's ``reasons.*``
texts. The step commands (``-v``) and the Rich console subscriber print each reason of a report in
the current language, and nothing else of it: a step's sentences are gone (S-1b). French
expectations are read from the catalogue: the ``tests/`` ratchet of ``check-no-french.py`` counts
any French literal and ignores pragmas.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable
from datetime import datetime
from io import StringIO
from typing import Any
from unittest.mock import patch

import pytest
from _repo_paths import DESIGN_SRC
from rich.console import Console
from typer.testing import CliRunner

from personalscraper import i18n
from personalscraper.cli import app
from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language, _catalogue, use_language
from personalscraper.models import StepReport
from personalscraper.pipeline_events import StepCompleted
from personalscraper.reports.reason_words import reason_in_words
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.subscribers.rich_console import RichConsoleSubscriber
from tests._doubles.write_hold import free_hold

_BOUNDARY_MOD = importlib.import_module("personalscraper.cli_helpers.boundary")
_SHIPPED = i18n.__file__.rsplit("/", 1)[0]

runner = CliRunner()


def _interface(language: str) -> dict[str, str]:
    """The interface's ``reasons.*`` texts of one language, by flat key."""
    catalogue = json.loads((DESIGN_SRC / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
    return _catalogue.flatten(catalogue["reasons"])


def _worded(language: str) -> dict[str, str]:
    """The shipped ``cli_reasons`` texts of one language, by flat key."""
    path = f"{_SHIPPED}/{language}/cli_reasons.json"
    with open(path, encoding="utf-8") as handle:
        return _catalogue.flatten(json.load(handle))


@pytest.mark.parametrize("language", ["fr", "en"])
def test_every_reason_is_worded_like_the_interface(language: str) -> None:
    """The CLI's reason texts are the interface's: same keys, same placeholders, each language."""
    interface, command_line = _interface(language), _worded(language)
    assert set(command_line) == set(interface)
    drifted = [
        key
        for key, text in interface.items()
        if _catalogue.placeholders(text) != _catalogue.placeholders(command_line[key])
    ]
    assert not drifted, drifted


@pytest.mark.parametrize("language", list(Language))
def test_a_refused_key_names_its_provider(language: Language) -> None:
    """The sentence names the provider, and keeps no placeholder."""
    with use_language(language):
        said = reason_in_words(StepReason(StepReasonCode.SCRAPE_KEY_REFUSED, {"provider": "tmdb"}))
    assert "TMDB" in said and "{{" not in said


def _french(key: str, **params: str | int) -> str:
    """The French catalogue text of ``key``."""
    return i18n.t(key, language=Language.FR, **params)


_MATCH_FAILED = StepReason(StepReasonCode.SCRAPE_MATCH_FAILED, {"name": "Some.Film.2020", "errorClass": "ReadTimeout"})


def _says_in_both_languages(produce: Callable[[], str], reason: StepReason) -> None:
    """Assert ``produce()`` prints the reason's words in the current language, whichever it is."""
    english = i18n.t("cli_reasons." + reason.code, language=Language.EN, **reason.params)
    french = _french("cli_reasons." + reason.code, **reason.params)
    assert english != french
    with use_language(Language.EN):
        in_english = produce()
    with use_language(Language.FR):
        in_french = produce()
    assert english in in_english and french not in in_english
    assert french in in_french and english not in in_french


def _report(name: str) -> StepReport:
    """A step report that holds one reason, and one sentence that is never printed."""
    return StepReport(name=name, success_count=1, details=["detail-line"], reasons=[_MATCH_FAILED])


# (argv, patch target, what the patched step returns)
_COMMANDS: list[tuple[list[str], str, Callable[[], Any]]] = [
    (["sort"], "personalscraper.sorter.run.run_sort", lambda: _report("sort")),
    (["scrape"], "personalscraper.scraper.run.run_scrape", lambda: _report("scrape")),
    (["verify"], "personalscraper.verify.run.run_verify", lambda: (_report("verify"), [])),
    (["enforce"], "personalscraper.enforce.run.run_enforce", lambda: _report("enforce")),
    (["dispatch"], "personalscraper.dispatch.run.run_dispatch", lambda: (_report("dispatch"), [])),
    (["clean"], "personalscraper.process.run.run_clean", lambda: _report("clean")),
    (["cleanup"], "personalscraper.process.run.run_cleanup", lambda: _report("cleanup")),
    (
        ["process"],
        "personalscraper.process.run.run_process",
        lambda: (_report("clean"), _report("scrape"), _report("cleanup")),
    ),
]


@pytest.mark.parametrize(("argv", "target", "result"), _COMMANDS, ids=[c[0][0] for c in _COMMANDS])
def test_a_step_command_prints_the_words_of_its_reasons(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], target: str, result: Callable[[], Any]
) -> None:
    """``-v`` prints each reason of the report in the current language, and none of its sentences."""
    monkeypatch.setattr(_BOUNDARY_MOD, "write_hold", free_hold())

    def produce() -> str:
        with patch(target, return_value=result()):
            invoked = runner.invoke(app, ["--verbose", *argv])
        assert invoked.exit_code == 0, invoked.output
        assert "detail-line" not in invoked.output
        return invoked.output

    _says_in_both_languages(produce, _MATCH_FAILED)


def test_the_rich_console_prints_the_words_of_the_reasons_of_a_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """The verbose live console words each reason of a completed step, in the current language."""

    def produce() -> str:
        buffer = StringIO()
        bus = EventBus()
        RichConsoleSubscriber(bus, Console(file=buffer, width=200, force_terminal=False), verbose=True)
        bus.emit(StepCompleted(step="scrape", report=_report("scrape"), elapsed_s=1.0))
        return buffer.getvalue()

    _says_in_both_languages(produce, _MATCH_FAILED)


def test_a_name_with_brackets_is_printed_as_it_is() -> None:
    """A release name such as ``[YTS]`` is text on the console, never markup."""
    reason = StepReason(StepReasonCode.SCRAPE_UNMATCHED, {"name": "[YTS] Some.Film"})
    buffer = StringIO()
    bus = EventBus()
    RichConsoleSubscriber(bus, Console(file=buffer, width=200, force_terminal=False), verbose=True)
    report = StepReport(name="scrape", reasons=[reason])
    with use_language(Language.EN):
        bus.emit(StepCompleted(step="scrape", report=report, elapsed_s=1.0))
    assert "[YTS] Some.Film" in buffer.getvalue()


@pytest.mark.parametrize(
    ("reason", "english"),
    [
        (StepReason(StepReasonCode.MORE, {"count": 1}), "and 1 more reason"),
        (StepReason(StepReasonCode.MORE, {"count": 4}), "and 4 more reasons"),
        (
            StepReason(StepReasonCode.CLEAN_RENAME_PROPAGATED, {"disks": ["Disk A", "Disk B"]}),
            "Rename carried over to Disk A, Disk B",
        ),
        (
            StepReason(StepReasonCode.SCRAPE_SCRAPED, {"name": "X", "nfo": 1, "artwork": 3, "episodes": 0}),
            "X: identified — sheet written, 3 artworks",
        ),
        (
            StepReason(StepReasonCode.SCRAPE_SCRAPED, {"name": "X", "nfo": 0, "artwork": 0, "episodes": 0}),
            "X: identified — nothing new to write",
        ),
        (
            StepReason(
                StepReasonCode.SCRAPE_DETAILS_FAILED, {"name": "X", "errorClass": "ProviderTitleUnreadableError"}
            ),
            "X: the provider's title is corrupted: the medium was not processed rather than filed under a "
            "damaged name. If the other provider knows it, choosing it by hand with that provider's id processes it.",
        ),
        (
            StepReason(StepReasonCode.SCRAPE_DETAILS_FAILED, {"name": "X", "errorClass": "ReadTimeout"}),
            "X: the details could not be read (ReadTimeout)",
        ),
        (
            StepReason(StepReasonCode.SCRAPE_DETAILS_FAILED, {"name": "X"}),
            "X: the details could not be read (Exception)",
        ),
        (
            StepReason(StepReasonCode.SCRAPE_NFO_FAILED, {"name": "X", "errorClass": "OSError", "cause": "full"}),
            "X: its sheet could not be written in its folder. Its disk is full: free some space, "
            "then run the step again.",
        ),
        (
            StepReason(StepReasonCode.SCRAPE_NFO_FAILED, {"name": "X", "errorClass": "OSError"}),
            "X: its sheet could not be written in its folder. Check its disk in System, then run the step again.",
        ),
        (
            StepReason(StepReasonCode.SCRAPE_FORMER_LEFT, {"name": "X", "errorClass": "OSError", "cause": "gone"}),
            "X: the files of the former title could not be removed from its folder. The folder cannot be found there: "
            "check that its disk is plugged in, then run the step again.",
        ),
        (
            StepReason(StepReasonCode.DISPATCH_NO_DISK_WITH_ROOM, {"name": "X", "category": "tv_shows"}),
            "X: no disk has room (TV shows)",
        ),
        (
            StepReason(StepReasonCode.DISPATCH_NO_DISK_WITH_ROOM, {"name": "X", "category": "my_own"}),
            "X: no disk has room (my_own)",
        ),
        (
            StepReason(StepReasonCode.VERIFY_BLOCKED, {"name": "X", "checks": ["nfo_valid", "poster_present"]}),
            "X: blocked by verification — points not met: nfo_valid, poster_present",
        ),
        (
            StepReason(StepReasonCode.ENFORCE_INCOHERENT, {"name": "X", "check": "genre_coherence"}),
            "X: inconsistent — genre_coherence",
        ),
    ],
)
def test_the_composed_parameters_are_worded_as_the_interface_words_them(reason: StepReason, english: str) -> None:
    """A list, a count, a category and what a scrape found read as the interface reads them."""
    with use_language(Language.EN):
        assert reason_in_words(reason) == english


_CAUSES = ["old_style_nfo", "no_id", "unreadable", "staged_no_id", "no_common_provider"]


@pytest.mark.parametrize("cause", _CAUSES)
@pytest.mark.parametrize("language", [Language.EN, Language.FR])
def test_an_unproven_identity_words_its_cause_in_the_sentence(language: Language, cause: str) -> None:
    """Row 949: ``identity_unverified`` says its ``cause`` in its own words, never the bare key."""
    reason = StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": "Dune (2021)", "cause": cause})

    with use_language(language):
        said = reason_in_words(reason)

    wording = i18n.t(f"cli_reasons.identityCause.{cause}", language=language)
    assert said.startswith("Dune (2021)")
    assert said.endswith(wording)
    assert "{{" not in said and cause not in said


@pytest.mark.parametrize("params", [{"name": "Dune (2021)"}, {"name": "Dune (2021)", "cause": "no_such_cause"}])
@pytest.mark.parametrize("language", [Language.EN, Language.FR])
def test_a_reason_stored_without_its_cause_says_the_plain_fact(language: Language, params: dict[str, str]) -> None:
    """Row 949: an ``identity_unverified`` reason stored before the cause existed holds no raw placeholder."""
    with use_language(language):
        said = reason_in_words(StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, params))

    assert "{{" not in said and "no_such_cause" not in said
    assert said.endswith(i18n.t("cli_reasons.identityCause.unknown", language=language))


@pytest.mark.parametrize("language", [Language.FR, Language.EN])
def test_a_question_not_written_says_the_next_run_asks_again(language: Language) -> None:
    """The failed identification of a medium nobody was asked about says so, never « failed ({{errorClass}}) »."""
    reason = StepReason(StepReasonCode.SCRAPE_FAILED, {"name": "Heat", "cause": "question_unwritten"})
    with use_language(language):
        said = reason_in_words(reason)
    assert said == i18n.t("cli_reasons.step.scrape.failedQuestionUnwritten", language=language, name="Heat")
    assert "{{" not in said and said.startswith("Heat")


def test_a_trailer_that_did_not_come_says_why_and_when() -> None:
    """Its cause and its next try; one asked for no more says no hour."""
    at = 1_798_974_000
    reason = StepReason(StepReasonCode.TRAILERS_MISSING, {"name": "Film", "cause": "refused", "at": at})
    ended = StepReason(StepReasonCode.TRAILERS_MISSING, {"name": "Film", "cause": "none", "ended": 1})

    with use_language(Language.EN):
        assert reason_in_words(reason) == (
            "Film: no trailer yet. YouTube is refusing this server's requests for now."
            f" Next try {datetime.fromtimestamp(at):%d/%m %H:%M}."
        )
        assert reason_in_words(ended) == "Film: no trailer. None was found."
