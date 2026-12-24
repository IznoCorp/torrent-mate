"""Which recommendation source a deck lacks, and why (dev audit D25).

A deck read with no source able to refill it said « Aucune suggestion pour le moment », a sentence that
promises suggestions which cannot come. The page now carries what is missing: the provider that recommends
(Trakt), the secret it needs, and whether that secret is absent or the provider is simply not listed. OMDb answers
no recommendation, so its key is never asked for (dev audit r874).
"""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.acquisition.recommendation_sources import (
    MissingSource,
    missing_sources,
    recommendation_sources_missing,
)
from personalscraper.app.acquisition.suggestions import Suggestions
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from tests.unit.app.acquisition.test_suggestions import _actor, _Library, _NoTitles, _Rejections

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

TRAKT = "TRAKT_CLIENT_ID"
TMDB = "TMDB_API_KEY"
OMDB = "OMDB_API_KEY"


def test_no_provider_listed_and_no_key_names_both_recommenders_with_their_key_missing() -> None:
    """Nothing listed under ``RecommendationProvider``, no key: Trakt then TMDB, each its key (row 924)."""
    assert missing_sources(configured=(), defined_secrets=()) == (
        MissingSource(provider="trakt", secret=TRAKT, cause="key_missing"),
        MissingSource(provider="tmdb", secret=TMDB, cause="key_missing"),
    )


def test_a_key_that_is_set_but_whose_provider_is_not_listed_says_not_configured() -> None:
    """The key is there; what is missing is the line that lists the provider."""
    assert missing_sources(configured=(), defined_secrets=(TRAKT, TMDB)) == (
        MissingSource(provider="trakt", secret=TRAKT, cause="not_configured"),
        MissingSource(provider="tmdb", secret=TMDB, cause="not_configured"),
    )


def test_omdb_is_never_named_as_a_remedy() -> None:
    """OMDb answers no recommendation: listed and keyed, it is still never named (dev audit r874)."""
    assert missing_sources(configured=("omdb",), defined_secrets=(OMDB,)) == (
        MissingSource(provider="trakt", secret=TRAKT, cause="key_missing"),
        MissingSource(provider="tmdb", secret=TMDB, cause="key_missing"),
    )


def test_one_listed_recommender_is_a_source() -> None:
    """Nothing is missing once the refresh has a provider to ask."""
    assert missing_sources(configured=("trakt",), defined_secrets=(TRAKT,)) == ()


def test_a_listed_recommender_without_its_key_is_no_source_and_says_its_key_is_missing() -> None:
    """Listed is not provisioned: the engine builds a recommender only with its key, so the refresh asks nobody."""
    assert missing_sources(configured=("trakt",), defined_secrets=()) == (
        MissingSource(provider="trakt", secret=TRAKT, cause="key_missing"),
        MissingSource(provider="tmdb", secret=TMDB, cause="key_missing"),
    )


def test_the_keys_presence_is_read_where_the_engine_reads_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine resolves a key from the process environment, not from the env file's text."""
    monkeypatch.setenv(TRAKT, "from-the-process-environment")
    monkeypatch.delenv(OMDB, raising=False)
    monkeypatch.delenv(TMDB, raising=False)
    config = SimpleNamespace(providers=SimpleNamespace(RecommendationProvider={"trakt": 1}))

    assert recommendation_sources_missing(cast("Config", config)) == ()

    monkeypatch.delenv(TRAKT)

    assert recommendation_sources_missing(cast("Config", config)) == (
        MissingSource(provider="trakt", secret=TRAKT, cause="key_missing"),
        MissingSource(provider="tmdb", secret=TMDB, cause="key_missing"),
    )


def test_tmdb_listed_and_keyed_is_a_source() -> None:
    """TMDB recommends (row 924): listed with its key, nothing is missing even without Trakt."""
    assert missing_sources(configured=("tmdb",), defined_secrets=(TMDB,)) == ()


def test_tmdb_listed_without_its_key_is_no_source() -> None:
    """Listed is not provisioned, for TMDB as for Trakt."""
    assert missing_sources(configured=("tmdb",), defined_secrets=()) != ()


def test_a_deck_read_carries_what_its_refresh_lacks(tmp_path: Path) -> None:
    """The page tells the reader, whatever their rights, that the deck cannot be refilled and why."""
    gap = (MissingSource(provider="trakt", secret=TRAKT, cause="key_missing"),)
    service = Suggestions(
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        open_ownership=lambda: _Library(),
        open_index=lambda: nullcontext(_NoTitles()),
        cursor_key=lambda: b"k" * 32,
        rejections=_Rejections({}),
        owner=lambda: "account-owner",
        bus=EventBus(),
        sources_missing=lambda: gap,
    )

    assert service.read(_actor(), None).no_source == gap
