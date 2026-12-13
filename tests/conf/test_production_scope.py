"""Tests for production's scope in a shared torrent client: the whole of it, less the sandboxes' categories."""

from pathlib import Path

import json5
import pytest
from pydantic import ValidationError

from personalscraper.conf.environment import Environment
from personalscraper.conf.isolation import (
    ENVIRONMENT_MARKER,
    EnvironmentIsolationError,
    assert_isolated,
    assert_prod_scoped,
)
from personalscraper.conf.models.api_config import (
    ProductionScope,
    TorrentClientEntry,
    TorrentConfig,
    TorrentScope,
)
from personalscraper.conf.models.config import Config
from personalscraper.core.tags import SEED_ONLY, SEED_PURE

_EXAMPLE_TORRENT = Path(__file__).resolve().parents[2] / "config.example" / "torrent.json5"
_SANDBOXES = ("tm-preprod", "tm-dev")


def _torrent(entry: TorrentClientEntry) -> TorrentConfig:
    """Build the ``torrent`` section with one active client.

    Args:
        entry: The client's entry.

    Returns:
        The section.
    """
    return TorrentConfig(active="qbittorrent", clients={"qbittorrent": entry})


def _config(test_config: Config, entry: TorrentClientEntry) -> Config:
    """Put one active torrent client in the synthetic configuration.

    Args:
        test_config: The synthetic configuration.
        entry: The client's entry.

    Returns:
        The configuration.
    """
    return test_config.model_copy(update={"torrent": _torrent(entry)})


class TestProductionScope:
    """ProductionScope validation and the tags it writes."""

    def test_the_instance_tag_defaults_to_tm_prod(self) -> None:
        """Production names itself ``tm-prod`` unless told otherwise."""
        scope = ProductionScope(sandbox_categories=_SANDBOXES)
        assert scope.instance_tags == ("tm-prod",)

    def test_a_grab_carries_the_instance_tag_alone(self) -> None:
        """What production adds carries its tag, and never ``seed-pure``."""
        assert ProductionScope(sandbox_categories=_SANDBOXES).grab_tags == ("tm-prod",)

    def test_a_cross_seed_carries_the_instance_tag_and_seed_only(self) -> None:
        """A cross-seed of production carries ``seed-only`` beside its tag."""
        assert ProductionScope(sandbox_categories=_SANDBOXES).cross_seed_tags == ("tm-prod", SEED_ONLY)

    def test_no_sandbox_category_refused(self) -> None:
        """Without a category left out, production would take the sandboxes' torrents."""
        with pytest.raises(ValidationError, match="sandbox_categories"):
            ProductionScope(sandbox_categories=())

    @pytest.mark.parametrize("category", ["", " ", " tm-dev", "tm-dev "])
    def test_blank_or_padded_sandbox_category_refused(self, category: str) -> None:
        """A blank category would match uncategorised torrents, a padded one nothing."""
        with pytest.raises(ValidationError, match="sandbox_categories"):
            ProductionScope(sandbox_categories=(category,))

    @pytest.mark.parametrize("tags", [(), ("",), (SEED_PURE,), (SEED_ONLY,)])
    def test_a_missing_blank_or_triage_instance_tag_refused(self, tags: tuple[str, ...]) -> None:
        """The instance tag follows the sandboxes' rules."""
        with pytest.raises(ValidationError, match="instance_tags"):
            ProductionScope(sandbox_categories=_SANDBOXES, instance_tags=tags)


class TestTheClientEntry:
    """The entry holds one shape, and one list of sandboxes."""

    def test_the_active_scope_is_the_production_one(self) -> None:
        """Every reader gets production's scope where the sandboxes' one would be."""
        scope = ProductionScope(sandbox_categories=_SANDBOXES)
        assert _torrent(TorrentClientEntry(production_scope=scope)).active_scope() == scope

    def test_the_sandbox_categories_are_the_production_scope_list(self) -> None:
        """The grab and the watcher read the same list the scope holds."""
        entry = TorrentClientEntry(production_scope=ProductionScope(sandbox_categories=_SANDBOXES))
        assert _torrent(entry).active_sandbox_categories() == _SANDBOXES

    def test_both_shapes_on_one_client_refused(self, tmp_path: Path) -> None:
        """A client is a sandbox's or production's, never both."""
        with pytest.raises(ValidationError, match="production_scope"):
            TorrentClientEntry(
                scope=TorrentScope(category="tm-preprod", download_root=tmp_path),
                production_scope=ProductionScope(sandbox_categories=_SANDBOXES),
            )

    def test_a_second_list_of_sandboxes_refused(self) -> None:
        """The entry's own list beside the scope's would be two answers to one question."""
        with pytest.raises(ValidationError, match="sandbox_categories"):
            TorrentClientEntry(
                sandbox_categories=("tm-dev",),
                production_scope=ProductionScope(sandbox_categories=_SANDBOXES),
            )

    def test_the_example_documents_production_scope(self) -> None:
        """The commented block of ``config.example`` is a valid entry."""
        lines = _EXAMPLE_TORRENT.read_text(encoding="utf-8").splitlines()
        start = next(i for i, line in enumerate(lines) if "production_scope:" in line and "qbittorrent:" in line)
        block = []
        for line in lines[start:]:
            block.append(line.split("//", 1)[1])
            if line.rstrip().endswith("}},"):
                break
        entry = json5.loads("{" + "\n".join(block) + "}")["qbittorrent"]
        scope = TorrentClientEntry.model_validate(entry).production_scope
        assert scope is not None
        assert scope.sandbox_categories == _SANDBOXES


class TestWhereTheShapeIsAllowed:
    """Production's scope is production's; a v1 process of prod needs it."""

    @pytest.mark.parametrize("env", [Environment.STAGING, Environment.DEV])
    @pytest.mark.parametrize("enabled", [True, False])
    def test_a_sandbox_refuses_production_scope(self, test_config: Config, env: Environment, enabled: bool) -> None:
        """The preprod or dev taking the whole client would take production's torrents."""
        data_dir = test_config.paths.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / ENVIRONMENT_MARKER).write_text(f"{env.value}\n", encoding="utf-8")
        config = _config(
            test_config,
            TorrentClientEntry(enabled=enabled, production_scope=ProductionScope(sandbox_categories=_SANDBOXES)),
        )
        config = config.model_copy(
            update={"web": config.web.model_copy(update={"stream_key": f"personalscraper:events:{env.value}"})}
        )
        with pytest.raises(EnvironmentIsolationError, match="production_scope"):
            assert_isolated(config, env)

    def test_prod_accepts_production_scope(self, test_config: Config) -> None:
        """Its own shape loads and starts in prod."""
        test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
        entry = TorrentClientEntry(production_scope=ProductionScope(sandbox_categories=_SANDBOXES))
        config = _config(test_config, entry)
        assert_isolated(config, Environment.PROD)
        assert_prod_scoped(config, Environment.PROD)

    def test_an_unscoped_prod_is_refused(self, test_config: Config) -> None:
        """An enabled client with no scope would be taken whole, sandboxes included."""
        with pytest.raises(EnvironmentIsolationError, match="production_scope"):
            assert_prod_scoped(_config(test_config, TorrentClientEntry()), Environment.PROD)

    def test_prod_on_a_sandbox_scope_is_refused(self, test_config: Config, tmp_path: Path) -> None:
        """A block copied from the preprod: prod would own the preprod's torrents and none of its own."""
        entry = TorrentClientEntry(scope=TorrentScope(category="tm-preprod", download_root=tmp_path))
        with pytest.raises(EnvironmentIsolationError, match="production_scope"):
            assert_prod_scoped(_config(test_config, entry), Environment.PROD)

    def test_prod_without_a_client_to_use_is_not_refused(self, test_config: Config) -> None:
        """A switched-off client, or none, is taken by nobody."""
        assert_prod_scoped(_config(test_config, TorrentClientEntry(enabled=False)), Environment.PROD)
        assert_prod_scoped(test_config, Environment.PROD)

    def test_a_sandbox_is_not_asked_for_it(self, test_config: Config, tmp_path: Path) -> None:
        """The preprod's own scope rule stands."""
        entry = TorrentClientEntry(scope=TorrentScope(category="tm-preprod", download_root=tmp_path))
        assert_prod_scoped(_config(test_config, entry), Environment.STAGING)
