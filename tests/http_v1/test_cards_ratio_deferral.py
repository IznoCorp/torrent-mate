"""Row 849 — a ratio deferral serves the ratio it read beside the floor it compared it with."""

from __future__ import annotations

from personalscraper.http_v1.models.cards import JourneyStageModel, _details


def test_a_ratio_deferral_serves_the_floor_and_the_ratio() -> None:
    """The block holds both figures; the rung served only the floor, and the card could name neither."""
    served = _details({"tracker": None, "threshold": 1.0, "ratio": 0.4})

    assert served == {"minimum_ratio": 1.0, "ratio": 0.4}
    body = JourneyStageModel(rung="arrived", state="waiting", **served).model_dump(by_alias=True)
    assert (body["minimumRatio"], body["ratio"], body["tracker"]) == (1.0, 0.4, None)


def test_a_ratio_that_is_no_number_is_not_served() -> None:
    """A block recorded with no ratio, or a flag in its place, serves none."""
    assert _details({"threshold": 1.0, "ratio": None}) == {"minimum_ratio": 1.0}
    assert _details({"threshold": 1.0, "ratio": True}) == {"minimum_ratio": 1.0}
