"""RWK's torrents: kept for the ratio alone, never a medium, in whichever environment.

Known by a tag that starts with ``rwk-``. The other readers' own tests hold their case beside the others:
the reswitch, the preprod's purge, the handover, the tunnels' closures, the downloads read and the sort.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from personalscraper.acquire.obligation_backfill import _place_by_files
from personalscraper.api.torrent import is_ratio, triage_skip_reason
from personalscraper.app.supervisor.watching import _count_active_downloads
from personalscraper.conf.models.api_config import ClientScope, ProductionScope, TorrentScope
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from tests.fixtures.torrent_scope import PREPROD_HASH, PROD_HASH, PRODUCTION, SCOPE, torrent

_SCOPES: list[ClientScope | None] = [None, SCOPE, PRODUCTION]


@pytest.mark.parametrize("scope", _SCOPES, ids=["unscoped", "sandbox", "production"])
@pytest.mark.parametrize("tag", ["rwk-prod", "rwk-preprod", "rwk-dev"])
def test_no_environment_files_a_ratio_torrent(scope: ClientScope | None, tag: str) -> None:
    """Its own tag or another environment's, an instance that sees the torrent as its own leaves it alone."""
    category = scope.category if isinstance(scope, TorrentScope) else None
    instance = [] if scope is None else list(scope.instance_tags)
    assert triage_skip_reason(torrent(PROD_HASH, category, tags=[*instance, tag]), scope) == "ratio"


def test_a_ratio_torrent_added_by_hand_with_its_tag_alone_is_left_by_production() -> None:
    """Production takes what is added by hand without its tag: not this one."""
    assert triage_skip_reason(torrent(PROD_HASH, None, tags=["rwk-prod"]), PRODUCTION) == "ratio"


def test_a_ratio_torrent_of_another_environment_is_not_own() -> None:
    """The scope speaks first: production's and the sandboxes' leave each other's aside."""
    theirs = torrent(PREPROD_HASH, "tm-preprod", tags=["tm-preprod", "rwk-preprod"])
    ours = torrent(PROD_HASH, None, tags=["tm-prod", "rwk-prod"])
    assert triage_skip_reason(theirs, PRODUCTION) == "not_own"
    assert triage_skip_reason(ours, SCOPE) == "not_own"


@pytest.mark.parametrize(
    ("tags", "unscoped", "production"),
    [
        ([], None, None),
        (["c411"], None, None),
        (["tm-prod", "c411"], None, None),
        ([SEED_PURE], "seed_pure", None),
        ([SEED_ONLY], None, None),
        (["tm-prod", SEED_ONLY], None, "seed_only"),
        (["my-rwk-", "RWK-prod"], None, None),
    ],
)
def test_without_the_tag_the_triage_answers_what_it_did(
    tags: list[str], unscoped: str | None, production: str | None
) -> None:
    """With no ``rwk-`` tag in the client, nothing of the triage changes."""
    item = torrent(PROD_HASH, None, tags=tags)
    assert is_ratio(item) is False
    assert triage_skip_reason(item, None) == unscoped
    assert triage_skip_reason(item, PRODUCTION) == production
    assert triage_skip_reason(item, SCOPE) == "not_own"


def test_tags_not_read_never_make_a_ratio_torrent() -> None:
    """A torrent whose tags the client did not give is a torrent like any other."""
    item = torrent(PROD_HASH, None)
    unread = replace(item, tags=None)  # type: ignore[arg-type]  # a degenerate answer
    assert is_ratio(unread) is False


def test_no_pipeline_run_waits_for_a_ratio_download() -> None:
    """The quiescence gate counts the downloads a run waits for: a ratio torrent is none."""
    running = torrent(PROD_HASH, None, progress=0.4)
    assert _count_active_downloads([running]) == 1
    assert _count_active_downloads([replace(running, tags=["rwk-prod"])]) == 0


def test_a_ratio_torrent_is_never_tied_to_a_library_folder() -> None:
    """A library file of the same size is not its own: the back-fill reads none of its files."""
    store, client = MagicMock(), MagicMock()
    store.seed.untraced.return_value = []
    # Nothing recorded of it: only its tag keeps its files from being read.
    store.seed.find_active_by_hash.return_value = None
    store.seed.find_released_by_hash.return_value = None
    store.cross_seed_pairs.by_entry.return_value = []
    store.publications.keeps_files.return_value = False
    store.provenance.knows.return_value = False
    client.list_files.return_value = []
    _place_by_files(store, client, [torrent(PROD_HASH, None, tags=["rwk-prod"])], lambda sizes: {})
    client.list_files.assert_not_called()


def test_each_scope_gives_the_tags_of_what_it_keeps_for_the_ratio(tmp_path: Path) -> None:
    """The instance's tags and its ratio tag, plus v0's mark while v0 runs; none when no tag is set."""
    sandbox = TorrentScope(category="tm-preprod", download_root=tmp_path, ratio_tag="rwk-preprod")
    production = ProductionScope(sandbox_categories=("tm-preprod",), ratio_tag="rwk-prod")
    assert sandbox.ratio_tags == ("tm-preprod", "rwk-preprod", SEED_PURE)
    assert production.ratio_tags == ("tm-prod", "rwk-prod")
    assert SCOPE.ratio_tags == PRODUCTION.ratio_tags == ()
    assert "rwk-preprod" not in (*sandbox.grab_tags, *sandbox.cross_seed_tags)


@pytest.mark.parametrize("tag", ["", "rwk-", "rwk", "ratio", "RWK-prod", "rwk-my prod", "rwk-a,b"])
def test_a_ratio_tag_no_reader_would_know_is_refused(tmp_path: Path, tag: str) -> None:
    """Under another tag, or one the client cuts, the torrent would be filed as a medium."""
    with pytest.raises(ValidationError, match="ratio_tag"):
        TorrentScope(category="tm-preprod", download_root=tmp_path, ratio_tag=tag)
    with pytest.raises(ValidationError, match="ratio_tag"):
        ProductionScope(sandbox_categories=("tm-preprod",), ratio_tag=tag)


def test_a_ratio_tag_is_no_instance_tag(tmp_path: Path) -> None:
    """Among the instance tags it would mark every grab, and none would be filed."""
    with pytest.raises(ValidationError, match="ratio tag"):
        TorrentScope(category="tm-preprod", download_root=tmp_path, instance_tags=("rwk-preprod",))
