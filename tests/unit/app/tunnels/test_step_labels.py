"""Every step a medium goes through has its French label, on the run's page and on the card's ladder.

The steps are read from the engine (``Rung``), never copied: one added without its words, or left out of the
ladder, fails here.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from personalscraper.app.tunnels import read_model
from personalscraper.app.tunnels.model import Rung

_WORDS = json.loads(
    (Path(__file__).resolve().parents[4] / "webui" / "design" / "src" / "i18n" / "fr.json").read_text(encoding="utf-8")
)

#: The steps the card says as one, by the ladder's word for them.
_SAID = {
    "arrived": frozenset({Rung.INGEST}),
    "identified": read_model._IDENTIFIED,
    "sorted": read_model._SORTED,
    "trailer": read_model._TRAILER,
    "shelved": read_model._FILED,
    "verified": read_model._VERIFIED,
}


@pytest.mark.parametrize("rung", list(Rung))
def test_a_step_has_its_words_on_the_run_and_on_the_ladder(rung: Rung) -> None:
    """The run's page names the step itself; the card names the one group that holds it."""
    assert _WORDS["screens"]["run"]["step"][rung.value].strip()

    holding = [token for token, steps in _SAID.items() if rung in steps]
    assert len(holding) == 1
    ladder = _WORDS["surfaces"]["ladder"]
    assert (ladder["rungs"].get(holding[0]) or ladder["steps"][holding[0]]).strip()


def test_the_renaming_is_said_where_it_happens() -> None:
    """A medium takes its final name with its identity (the scrape step): the rung that says one says the other."""
    said = _WORDS["surfaces"]["ladder"]["rungs"]["identified"]

    assert said == "identifié et renommé"  # french-ok: the rung's label
