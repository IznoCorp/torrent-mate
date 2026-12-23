"""``torrents adopt`` and ``seed mark`` / ``unmark`` / ``list`` under production's scope, on a fake client."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from click.testing import Result
from rich.console import Console

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.cli import app as cli_app
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from tests.fixtures.torrent_scope import PRODUCTION_TORRENT_CONFIG, SCOPED_TORRENT_CONFIG, torrent

_BY_HAND = "1" * 40
_FILED_SEED_PURE = "2" * 40
_PREPROD = "3" * 40
_DEV = "4" * 40
_MARKED = "5" * 40


class _TagsOnlyClient:
    """A client that lists and tags: any other call fails the test.

    Attributes:
        items: The torrents held, by hash; their tags change as the client's would.
        added: Each ``add_tags`` call, in order.
        removed: Each ``remove_tags`` call, in order.
    """

    def __init__(self) -> None:
        """Hold a hand add, a seed-pure one, a sandbox's of each kind and one already marked."""
        held = [
            torrent(_BY_HAND, None, tags=[]),
            torrent(_FILED_SEED_PURE, "movies", tags=["c411", SEED_PURE]),
            torrent(_PREPROD, "tm-preprod", tags=["tm-preprod", SEED_PURE]),
            torrent(_DEV, "tm-dev", tags=[]),
            torrent(_MARKED, None, tags=["tm-prod", SEED_ONLY], progress=0.5),
        ]
        self.items = {item.hash: item for item in held}
        self.added: list[tuple[str, list[str]]] = []
        self.removed: list[tuple[str, list[str]]] = []

    def get_all_hashes(self) -> set[str]:
        """Return every hash."""
        return set(self.items)

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents of those hashes."""
        return [self.items[h] for h in sorted(hashes) if h in self.items]

    def get_completed(self) -> list[TorrentItem]:
        """Return the completed torrents."""
        return [item for item in self.items.values() if item.progress >= 1.0]

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Record the call and add the tags."""
        self.added.append((info_hash, list(tags)))
        item = self.items[info_hash]
        item.tags = [*item.tags, *(tag for tag in tags if tag not in item.tags)]

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Record the call and remove the tags."""
        self.removed.append((info_hash, list(tags)))
        item = self.items[info_hash]
        item.tags = [tag for tag in item.tags if tag not in tags]


class _AdoptionClient(_TagsOnlyClient):
    """The client adoption may use: it reads and adds tags, nothing else."""

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Fail: adoption never removes a tag."""
        raise AssertionError("adoption removed a tag")

    def get_completed(self) -> list[TorrentItem]:
        """Fail: adoption reads every torrent, finished or not."""
        raise AssertionError("adoption listed the completed torrents only")


def _run(args: list[str], config: Config, torrent_config: TorrentConfig, client: object) -> Result:
    """Run a command over *config* with the client section and the client given.

    Args:
        args: The command line.
        config: The synthetic configuration.
        torrent_config: Its ``torrent`` section.
        client: The torrent client the boundary hands out.

    Returns:
        The result.
    """
    from tests.conftest import make_cli_runner

    loaded = config.model_copy(update={"torrent": torrent_config})

    @contextmanager
    def _boundary(*_args: object, **_kwargs: object) -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(torrent_client=client)

    module = "personalscraper.commands.seed" if args[0] == "seed" else "personalscraper.commands.torrents"
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=Path("fake.json5")),
        patch("personalscraper.conf.loader.load_config", return_value=loaded),
        patch("personalscraper.cli.configure_logging"),
        patch(f"{module}.per_step_boundary", _boundary),
        patch(f"{module}.cli_helpers.get_settings"),
    ):
        return make_cli_runner().invoke(cli_app, args)


def _tags(client: _TagsOnlyClient) -> dict[str, list[str]]:
    """Return each torrent's tags."""
    return {info_hash: list(item.tags) for info_hash, item in client.items.items()}


class TestAdopt:
    """§ 5.2's table over the client."""

    def test_dry_by_default(self, test_config: Config) -> None:
        """Without ``--apply`` the pass says what it would add and adds nothing."""
        client = _AdoptionClient()

        result = _run(["torrents", "adopt"], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 0, result.output
        assert client.added == []
        assert _BY_HAND in result.output and _FILED_SEED_PURE in result.output
        assert _PREPROD not in result.output and _DEV not in result.output

    def test_apply_marks_what_is_outside_the_sandboxes(self, test_config: Config) -> None:
        """``tm-prod`` outside; ``seed-only`` first where ``seed-pure``; nothing in a sandbox."""
        client = _AdoptionClient()
        before = _tags(client)

        result = _run(["torrents", "adopt", "--apply"], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 0, result.output
        assert client.added == [
            (_BY_HAND, ["tm-prod"]),
            (_FILED_SEED_PURE, [SEED_ONLY, "tm-prod"]),
        ]
        assert _tags(client)[_FILED_SEED_PURE] == ["c411", SEED_PURE, SEED_ONLY, "tm-prod"]
        assert (_tags(client)[_PREPROD], _tags(client)[_DEV]) == (before[_PREPROD], before[_DEV])

    def test_a_second_pass_adds_nothing(self, test_config: Config) -> None:
        """What is marked stays as it is."""
        client = _AdoptionClient()
        _run(["torrents", "adopt", "--apply"], test_config, PRODUCTION_TORRENT_CONFIG, client)
        client.added.clear()

        result = _run(["torrents", "adopt", "--apply"], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 0, result.output
        assert client.added == []

    def test_a_refused_tag_is_said_and_the_others_are_still_marked(self, test_config: Config) -> None:
        """One torrent the client refuses ends the pass in error, after the others."""
        from personalscraper.api._contracts import ApiError, ProviderName

        class _Refusing(_AdoptionClient):
            def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
                if info_hash == _BY_HAND:
                    raise ApiError(provider=ProviderName.QBITTORRENT, http_status=502, message="refused")
                super().add_tags(info_hash, tags)

        client = _Refusing()

        result = _run(["torrents", "adopt", "--apply"], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 1, result.output
        assert [info_hash for info_hash, _ in client.added] == [_FILED_SEED_PURE]

    @pytest.mark.parametrize(
        "torrent_config",
        [SCOPED_TORRENT_CONFIG, TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry()})],
        ids=["sandbox", "unscoped"],
    )
    def test_refused_without_production_scope(self, test_config: Config, torrent_config: TorrentConfig) -> None:
        """Only production's scope says which torrents are production's."""
        client = _AdoptionClient()

        result = _run(["torrents", "adopt", "--apply"], test_config, torrent_config, client)

        assert result.exit_code == 1, result.output
        assert "production_scope" in result.output
        assert client.added == []

    def test_no_client_exits_two(self, test_config: Config) -> None:
        """As ``torrents-list`` does."""
        result = _run(["torrents", "adopt"], test_config, PRODUCTION_TORRENT_CONFIG, None)

        assert result.exit_code == 2, result.output


class TestSeedUnderProduction:
    """``seed`` writes and reads ``seed-only``, with the instance tag it is read with."""

    def test_mark_writes_seed_only(self, test_config: Config) -> None:
        """A hand add also takes ``tm-prod``, without which the mark would not be read."""
        client = _TagsOnlyClient()

        result = _run(["seed", "mark", _BY_HAND], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 0, result.output
        assert client.added == [(_BY_HAND, [SEED_ONLY, "tm-prod"])]

    def test_unmark_removes_seed_only_alone(self, test_config: Config) -> None:
        """The torrent stays production's."""
        client = _TagsOnlyClient()

        result = _run(["seed", "unmark", _MARKED], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 0, result.output
        assert client.removed == [(_MARKED, [SEED_ONLY])]

    @pytest.mark.parametrize("verb", ["mark", "unmark"])
    @pytest.mark.parametrize("info_hash", [_PREPROD, _DEV, "9" * 40], ids=["preprod", "dev", "absent"])
    def test_a_torrent_that_is_not_production_is_left_alone(
        self, test_config: Config, verb: str, info_hash: str
    ) -> None:
        """A sandbox's torrent is never tagged nor untagged by production; an absent one is said."""
        client = _TagsOnlyClient()

        result = _run(["seed", verb, info_hash], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 1, result.output
        assert (client.added, client.removed) == ([], [])

    def test_list_shows_the_seed_only_ones(self, test_config: Config) -> None:
        """``seed-pure`` alone is not read."""
        client = _TagsOnlyClient()
        client.items[_MARKED].progress = 1.0

        # Wide enough for the table to keep each name whole beside a full hash.
        with patch("personalscraper.commands.seed.console", Console(width=200)):
            result = _run(["seed", "list"], test_config, PRODUCTION_TORRENT_CONFIG, client)

        assert result.exit_code == 0, result.output
        assert client.items[_MARKED].name in result.output
        assert client.items[_FILED_SEED_PURE].name not in result.output


def test_a_sandbox_marks_seed_only_the_tag_its_own_triage_skips(test_config: Config) -> None:
    """The preprod's and dev's ``seed mark`` writes ``seed-only``: their triage never reads ``seed-pure``."""
    client = _TagsOnlyClient()

    result = _run(["seed", "mark", _PREPROD], test_config, SCOPED_TORRENT_CONFIG, client)

    assert result.exit_code == 0, result.output
    assert client.added == [(_PREPROD, [SEED_ONLY])]


@pytest.mark.parametrize("verb", ["mark", "unmark"])
@pytest.mark.parametrize("info_hash", [_BY_HAND, _DEV, "9" * 40], ids=["prod", "dev", "absent"])
def test_a_sandbox_leaves_another_instances_torrent_alone(test_config: Config, verb: str, info_hash: str) -> None:
    """The preprod never tags nor untags prod's or dev's torrent: ``seed-pure`` decides prod v0's ingest."""
    client = _TagsOnlyClient()

    result = _run(["seed", verb, info_hash], test_config, SCOPED_TORRENT_CONFIG, client)

    assert result.exit_code == 1, result.output
    assert (client.added, client.removed) == ([], [])
