"""The fire's slot a follow's card must not say is read from the run, never typed (row 957, point 2).

WHAT IT PAID FOR. `searched_nothing_card.py` and `rehearsal_screens.py` held that a follow's card never says the
scheduler's next fire (« Next search at 3 h 40 ») beside a row its own back-off dates later (row 611). The
hour was a literal in the rule, so the check looked for one sentence only: a card that said the slot the page's own
header draws (« à 3 h 10 et 15 h 10 ») went through, and a change of the fixture's fire turned the check into one
that holds nothing. `common.fire_slots` derives the sentences from what the run drew.

Pure functions over text: no browser, no Playwright.
"""

from __future__ import annotations

import sys

from _harness_tmpdir import tmpdir_kept
from _repo_paths import HARNESS

sys.path.insert(0, str(HARNESS))

with tmpdir_kept():
    from common import fire_slots

SENTENCE = "Next search at {{at}}."
CLOCK = "{{hour}} h {{minute}}"
HEADER = "Automatic search: twice a day, at 3 h 10 and 15 h 10"
OWN_DAY = "Searched, found nothing. Next search on 31 December."


def says_a_slot(card, header, served=None):
    """Whether the card says one of the slots the run drew."""
    return any(slot in card for slot in fire_slots(SENTENCE, CLOCK, header, served))


def test_each_hour_the_header_draws_is_a_slot_the_card_must_not_say():
    """A card that says the header's own slot is caught, whichever of its hours it says."""
    assert fire_slots(SENTENCE, CLOCK, HEADER) == ["Next search at 3 h 10.", "Next search at 15 h 10."]
    assert says_a_slot("Searched, found nothing. Next search at 3 h 10.", HEADER)
    assert says_a_slot("Searched, found nothing. Next search at 15 h 10.", HEADER)


def test_the_slot_the_page_served_is_one_more():
    """The fire the status served is a slot too, drawn or not by the header: the fixture's fire is not its cadence."""
    assert says_a_slot("Next search at 3 h 40.", HEADER, "3 h 40")
    assert not says_a_slot("Next search at 3 h 40.", HEADER)


def test_a_card_that_says_its_own_day_says_no_slot():
    """The fixed card draws a day, which no slot is."""
    assert not says_a_slot(OWN_DAY, HEADER, "3 h 40")


def test_an_hour_is_read_whole():
    """« 13 h 10 » is not the slot « 3 h 10 » inside it, and a repeated hour is one slot."""
    assert fire_slots(SENTENCE, CLOCK, "at 13 h 10 and 3 h 10 then 3 h 10") == [
        "Next search at 13 h 10.",
        "Next search at 3 h 10.",
    ]
    assert not says_a_slot("Next search at 13 h 10.", "at 3 h 10")
    # Not an hour at all: a longer number around the same digits.
    assert fire_slots(SENTENCE, CLOCK, "at 123 h 10 then 3 h 105") == []


def test_a_header_with_no_hour_gives_no_slot():
    """The rule reads it as a failure of its own, never as a card with nothing to say."""
    assert fire_slots(SENTENCE, CLOCK, "Automatic search: stopped") == []
