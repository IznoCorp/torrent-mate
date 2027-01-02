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

from personalscraper.acquire.domain import SourceOutcomeRow
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.recommendation_sources import (
    RECOMMENDER_SECRETS,
    MissingSource,
    RecommendationSources,
    SourceFact,
    missing_sources,
    recommendation_sources_missing,
    source_facts,
)
from personalscraper.app.acquisition.suggestions import Suggestions
from personalscraper.app.configuration.secrets import NOT_OFFERED
from personalscraper.conf.envfile import read_env_catalog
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
    """Every reader is told the deck cannot be refilled; which secret lacks, who reads the configuration alone."""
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

    member = service.read(_actor(), None).no_source
    assert bool(member) and tuple(member) == ()
    reader = _actor(rights=frozenset({Right.ACQUISITION_REQUEST, Right.CONFIGURATION_VIEW}))
    assert service.read(reader, None).no_source == gap


_REFUSED = SourceOutcomeRow("trakt", "refused", 403, 1_800_000_000)


def test_a_source_the_refresh_asks_is_served_with_what_it_stored() -> None:
    """The stored outcome is served as it was derived: never derived again here (row 916)."""
    assert source_facts(sources=("trakt",), stored={"trakt": _REFUSED}) == (
        SourceFact("trakt", "refused", 403, 1_800_000_000),
    )


def test_a_source_no_refresh_asked_is_never_asked() -> None:
    """No row: served never asked, with no status and no hour."""
    assert source_facts(sources=("trakt",), stored={}) == (SourceFact("trakt", "never_asked", None, None),)


def test_a_recommender_that_is_no_source_today_is_not_served_whatever_was_stored() -> None:
    """A stale refusal of a provider taken off the list, or left without its key, says nothing."""
    assert source_facts(sources=(), stored={"trakt": _REFUSED}) == ()


def test_a_listed_recommender_without_its_key_is_not_served(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The refresh asks only a listed AND keyed recommender: one without its key is the deck's ``no_source``."""
    monkeypatch.delenv(TRAKT, raising=False)
    config = SimpleNamespace(providers=SimpleNamespace(RecommendationProvider={"trakt": 1}))
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    store.suggestions.record_outcomes([_REFUSED])
    store.close()
    service = RecommendationSources(
        config=cast("Config", config),
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
    )

    assert service.read(_actor()) == ()

    monkeypatch.setenv(TRAKT, "present")

    assert service.read(_actor()) == (SourceFact("trakt", "refused", 403, 1_800_000_000),)


def test_the_key_a_refusing_source_needs_is_one_the_secrets_screen_writes() -> None:
    """The deck sends the reader to the settings screen's secrets to save a valid key: that screen must write it.

    The screen offers, and ``updateSecrets`` writes, every key of the example env catalogue but the ones never
    offered; a sentence naming a screen that cannot set the key would be a defect (row 916).
    """
    offered = {key for key in read_env_catalog(Path(__file__).parents[4] / ".env.example") if key not in NOT_OFFERED}

    assert set(RECOMMENDER_SECRETS.values()) <= offered
