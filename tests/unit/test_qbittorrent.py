"""Tests for api/torrent/qbittorrent.py."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import qbittorrentapi

from personalscraper.acquire.orchestrator import _sandbox_refusal
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem, TorrentLimits, TorrentSource, lookup_scoped
from personalscraper.api.torrent._errors import (
    QBitAuthLockoutError,
    TorrentAuthError,
    TorrentUnreachableError,
)
from personalscraper.api.torrent.qbittorrent import (
    QBitClient,
    _map_qbit_api_error,
    _torrent_item,
    build_client,
)
from personalscraper.conf.models.api_config import ProductionScope, TorrentClientEntry, TorrentScope


class TestTorrentItemMapping:
    """qBit TorrentDictionary → TorrentItem conversion."""

    def test_basic_mapping(self) -> None:
        """All fields are mapped correctly."""
        mock = MagicMock()
        mock.hash = "abc123"
        mock.name = "Test Movie"
        mock.total_size = 5000000000
        mock.progress = 1
        mock.state = "uploading"
        mock.ratio = 1.5
        mock.content_path = "/data/movie"
        mock.category = "movies"
        mock.added_on = 1712345678

        item = _torrent_item(mock)
        assert item.hash == "abc123"
        assert item.name == "Test Movie"
        assert item.size_bytes == 5000000000
        assert item.progress == 1.0
        assert item.state == "uploading"
        assert item.ratio == 1.5
        assert item.content_path == Path("/data/movie")
        assert item.category == "movies"
        assert item.added_on == datetime.fromtimestamp(1712345678)

    def test_download_path_is_mapped_beside_the_save_path(self) -> None:
        """Row 717 round 2 (c): the incomplete folder the client states is read, beside the save path."""
        mock = MagicMock()
        mock.state = "downloading"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        mock.save_path = "/ssd/torrents/complete"
        mock.download_path = "/ssd/torrents/incomplete"

        item = _torrent_item(mock)

        assert (item.save_path, item.download_path) == ("/ssd/torrents/complete", "/ssd/torrents/incomplete")

    @pytest.mark.parametrize("raw", ["", None, 7], ids=["empty", "absent", "not-text"])
    def test_a_download_path_not_stated_as_text_is_empty(self, raw: object) -> None:
        """Row 717 round 2: a download path the client does not state as a path is empty, never a guess."""
        mock = MagicMock()
        mock.state = "downloading"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        mock.download_path = raw

        assert _torrent_item(mock).download_path == ""

    def test_healthy_state_has_no_error_code(self) -> None:
        """A normal torrent carries error_code=None."""
        mock = MagicMock()
        mock.state = "uploading"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        assert _torrent_item(mock).error_code is None

    def test_missing_files_state_sets_error_code(self) -> None:
        """QBit ``missingFiles`` → the missing_files code (§8 — data vanished).

        Red-on-old: this state fell through to a neutral ``in_client`` bucket
        with no reason, so the operator never saw the breakage.
        """
        mock = MagicMock()
        mock.state = "missingFiles"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        item = _torrent_item(mock)
        assert item.state == "missingFiles"
        assert item.error_code is TorrentErrorCode.MISSING_FILES

    def test_error_state_sets_error_code(self) -> None:
        """QBit ``error`` state → the client_error code."""
        mock = MagicMock()
        mock.state = "error"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        assert _torrent_item(mock).error_code is TorrentErrorCode.CLIENT_ERROR

    def test_eta_maps_to_eta_seconds(self) -> None:
        """Map qBit `eta` (seconds) onto TorrentItem.eta_seconds."""
        mock = MagicMock()
        mock.eta = 720
        assert _torrent_item(mock).eta_seconds == 720

    def test_dlspeed_maps_to_download_speed(self) -> None:
        """Map qBit `dlspeed` (bytes/s) onto TorrentItem.download_speed, a genuine 0 included."""
        mock = MagicMock()
        mock.dlspeed = 1_500_000
        assert _torrent_item(mock).download_speed == 1_500_000
        mock.dlspeed = 0
        assert _torrent_item(mock).download_speed == 0

    def test_dlspeed_absent_or_non_numeric_is_none(self) -> None:
        """Duck-typed junk degrades to unknown, never to a false 0."""
        assert _torrent_item(MagicMock()).download_speed is None

    def test_eta_infinity_sentinel_is_none(self) -> None:
        """8640000 is qBit's « infinity/unknown » sentinel — honest None."""
        mock = MagicMock()
        mock.eta = 8640000
        assert _torrent_item(mock).eta_seconds is None

    def test_eta_negative_or_non_numeric_is_none(self) -> None:
        """Negative or duck-typed junk degrades to None, never raises."""
        mock = MagicMock()
        mock.eta = -1
        assert _torrent_item(mock).eta_seconds is None
        assert _torrent_item(MagicMock()).eta_seconds is None

    def test_seeding_time_maps_to_seeding_time_s(self) -> None:
        """Map qBit `seeding_time` (seconds really seeded) onto seeding_time_s."""
        mock = MagicMock()
        mock.seeding_time = 259200
        assert _torrent_item(mock).seeding_time_s == 259200

    def test_seeding_time_absent_negative_or_non_numeric_is_none(self) -> None:
        """Absent, negative or duck-typed junk is an honest None, never a guess."""
        mock = MagicMock()
        mock.seeding_time = -1
        assert _torrent_item(mock).seeding_time_s is None
        assert _torrent_item(MagicMock()).seeding_time_s is None

    def test_num_complete_maps_to_swarm_seeds(self) -> None:
        """QBit ``num_complete`` → ``swarm_seeds`` (reswitch #342)."""
        mock = MagicMock()
        mock.state = "stalledDL"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        mock.num_complete = 12
        assert _torrent_item(mock).swarm_seeds == 12

    def test_num_complete_zero_is_kept_as_dead_swarm(self) -> None:
        """A genuine 0 (dead swarm) must survive as 0, not collapse to None."""
        mock = MagicMock()
        mock.state = "stalledDL"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        mock.num_complete = 0
        assert _torrent_item(mock).swarm_seeds == 0

    def test_num_complete_negative_one_is_unknown(self) -> None:
        """QBit returns -1 when it does not know → normalized to None (unknown)."""
        mock = MagicMock()
        mock.state = "stalledDL"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        mock.num_complete = -1
        assert _torrent_item(mock).swarm_seeds is None

    def test_num_complete_without_working_tracker_is_unknown(self) -> None:
        """No working tracker yet ⇒ the 0 is qBit's peer-list fallback, not a swarm count.

        Before its first successful announce qBittorrent's ``tracker`` field is
        empty and ``num_complete`` falls back to the connected-seed count (0 on a
        torrent added seconds ago). Read as a dead swarm, it made the grab pass
        delete a torrent seconds after adding it (The Holy Boy, 2026-12-12).
        """
        mock = MagicMock()
        mock.state = "metaDL"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        mock.tracker = ""
        mock.num_complete = 0
        assert _torrent_item(mock).swarm_seeds is None

    def test_num_complete_zero_with_working_tracker_is_dead_swarm(self) -> None:
        """A working tracker reporting 0 complete copies is a confirmed dead swarm."""
        mock = MagicMock()
        mock.state = "stalledDL"
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        mock.tracker = "https://tracker.example/announce"
        mock.num_complete = 0
        assert _torrent_item(mock).swarm_seeds == 0

    def test_ratio_field_present_on_item(self) -> None:
        """Regression for BUG #8: every TorrentItem must carry a `ratio` attribute.

        Pre-fix, TorrentItem did not declare a `ratio` field and `_torrent_item()`
        did not populate one, so `getattr(item, 'ratio', None)` returned None for
        every qBit torrent in production. The min_ratio gate in ingest.py treated
        None as 0.0, silently bypassing the seeding-ratio check (fail-open).

        The integration test fixture `FakeTorrent` had its own `ratio` field with
        a default of 0.0, masking the missing mapping in real `TorrentItem`.
        This test exercises the real mapping with a non-default ratio value.
        """
        mock = MagicMock()
        mock.ratio = 2.5
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        item = _torrent_item(mock)
        assert hasattr(item, "ratio")
        assert isinstance(item.ratio, float)
        assert item.ratio == 2.5

    def test_ratio_falls_back_to_zero_when_missing(self) -> None:
        """When qBit returns ratio=None (rare), TorrentItem.ratio is 0.0 (not None)."""
        mock = MagicMock()
        mock.ratio = None
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        item = _torrent_item(mock)
        assert item.ratio == 0.0
        assert isinstance(item.ratio, float)

    def test_progress_casts_int_to_float(self) -> None:
        """Progress int (qBit 5.x) is cast to float."""
        mock = MagicMock()
        mock.progress = 1
        mock.content_path = "/x"
        mock.category = ""
        mock.added_on = 0
        item = _torrent_item(mock)
        assert isinstance(item.progress, float)
        assert item.progress == 1.0

    def test_empty_category_maps_to_none(self) -> None:
        """Empty string category becomes None."""
        mock = MagicMock()
        mock.category = ""
        mock.content_path = "/x"
        mock.added_on = 0
        item = _torrent_item(mock)
        assert item.category is None

    def test_empty_content_path_maps_to_none(self) -> None:
        """Empty string content_path becomes None."""
        mock = MagicMock()
        mock.content_path = ""
        mock.category = ""
        mock.added_on = 0
        item = _torrent_item(mock)
        assert item.content_path is None


class TestTorrentItemTagsField:
    """TorrentItem.tags field — D4."""

    def test_default_empty_list(self) -> None:
        """TorrentItem.tags defaults to empty list."""
        item = TorrentItem(hash="h", name="n", size_bytes=0, progress=0.0, state="up")
        assert item.tags == []
        assert isinstance(item.tags, list)

    def test_qbit_mapper_splits_csv(self) -> None:
        """QBit _torrent_item splits comma-separated tags string into list."""
        mock = MagicMock()
        mock.hash = "h"
        mock.name = "n"
        mock.total_size = 0
        mock.progress = 0.0
        mock.state = "up"
        mock.ratio = 0.0
        mock.content_path = ""
        mock.category = ""
        mock.added_on = 0
        mock.tags = "action,drama,2024"
        assert _torrent_item(mock).tags == ["action", "drama", "2024"]

    def test_qbit_mapper_empty_tags(self) -> None:
        """QBit _torrent_item handles empty tags string as empty list."""
        mock = MagicMock()
        mock.hash = "h"
        mock.name = "n"
        mock.total_size = 0
        mock.progress = 0.0
        mock.state = "up"
        mock.ratio = 0.0
        mock.content_path = ""
        mock.category = ""
        mock.added_on = 0
        mock.tags = ""
        assert _torrent_item(mock).tags == []


def _raw_torrent(info_hash: str, category: str) -> MagicMock:
    """Build a raw qBittorrent torrent record of *category*.

    Args:
        info_hash: The torrent's hash, also its name.
        category: Its qBittorrent category.

    Returns:
        A mock with the fields ``_torrent_item`` reads.
    """
    t = MagicMock()
    t.hash = info_hash
    t.name = info_hash
    t.total_size = 1000
    t.progress = 1.0
    t.state = "uploading"
    t.content_path = "/data"
    t.category = category
    t.added_on = 1712345678
    t.tags = ""
    return t


class TestBuildClient:
    """build_client() factory function."""

    def _entry(self) -> TorrentClientEntry:
        """Build a default TorrentClientEntry matching the production template defaults."""
        return TorrentClientEntry()

    def _env(self) -> dict[str, str]:
        """Build an env dict with valid credentials."""
        return {"QBIT_USERNAME": "admin", "QBIT_PASSWORD": "pass"}

    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client")
    def test_returns_authenticated_client(self, mock_client_cls: MagicMock, mock_get: MagicMock) -> None:
        """Pre-check passes, valid creds → authenticated QBitClient."""
        mock_get.return_value.status_code = 200
        mock_client = mock_client_cls.return_value

        result = build_client("qbittorrent", self._entry(), self._env())

        assert isinstance(result, QBitClient)
        mock_client.auth_log_in.assert_called_once()

    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client")
    def test_an_unscoped_instance_never_lists_the_sandboxes_torrents(
        self, mock_client_cls: MagicMock, mock_get: MagicMock
    ) -> None:
        """Prod (no scope) leaves the dev and preprod torrents out, with no config key (#1221).

        The sandboxes file their torrents under ``tm-dev`` / ``tm-preprod`` or a subcategory;
        listed, they would hold prod's quiescence gate, enter its ingest and its web's torrent list.
        A sandbox still lists its own category.
        """
        mock_get.return_value.status_code = 200
        mock_client_cls.return_value.torrents_info.return_value = [
            _raw_torrent("prod", ""),
            _raw_torrent("own", "movies"),
            _raw_torrent("near", "tm-devx"),
            _raw_torrent("dev", "tm-dev"),
            _raw_torrent("preprod", "tm-preprod"),
            _raw_torrent("sub", "tm-dev/c411"),
        ]

        prod = build_client("qbittorrent", self._entry(), self._env())
        kept = {"prod", "own", "near"}
        assert {t.hash for t in prod.get_completed()} == kept
        assert prod.get_all_hashes() == kept
        assert {t.hash for t in prod.get_by_hashes({"prod", "dev", "preprod"})} == kept

        sandbox_entry = TorrentClientEntry(
            scope=TorrentScope(category="tm-dev", download_root=Path("/sandbox"), instance_tags=("tm-dev",))
        )
        sandbox = build_client("qbittorrent", sandbox_entry, self._env())
        assert "dev" in sandbox.get_all_hashes()

    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client")
    def test_a_sandbox_client_is_scoped_by_construction(self, mock_client_cls: MagicMock, mock_get: MagicMock) -> None:
        """A sandbox's client lists its own category alone, with no ``scoped()`` at the call site.

        Every listing of the shared client answers the other sandbox's and prod's torrents too (the
        raw ``torrents_info``); the client built from a sandbox's scope drops them itself, so a new
        call site that forgets ``scoped()`` cannot leak (row 427).
        """
        mock_get.return_value.status_code = 200
        mock_client_cls.return_value.torrents_info.return_value = [
            _raw_torrent("prod", ""),
            _raw_torrent("movies", "movies"),
            _raw_torrent("dev", "tm-dev"),
            _raw_torrent("preprod", "tm-preprod"),
            _raw_torrent("sub", "tm-preprod/c411"),
        ]
        entry = TorrentClientEntry(
            scope=TorrentScope(category="tm-preprod", download_root=Path("/sandbox"), instance_tags=("tm-preprod",))
        )

        sandbox = build_client("qbittorrent", entry, self._env())

        assert {t.hash for t in sandbox.get_completed()} == {"preprod"}
        assert sandbox.get_all_hashes() == {"preprod"}
        assert {t.hash for t in sandbox.get_by_hashes({"prod", "dev", "preprod"})} == {"preprod"}
        assert {t.hash for t in sandbox.get_by_category("tm-preprod")} == {"preprod"}

    def _scoped_sandbox(self, mock_client_cls: MagicMock, mock_get: MagicMock) -> tuple[QBitClient, MagicMock]:
        """Build a preprod sandbox client over a shared instance holding one torrent of each owner.

        Args:
            mock_client_cls: The patched ``qbittorrentapi.Client`` class.
            mock_get: The patched pre-check request.

        Returns:
            The scoped client and the mock of the underlying API client.
        """
        mock_get.return_value.status_code = 200
        torrents = [_raw_torrent("prod", ""), _raw_torrent("dev", "tm-dev"), _raw_torrent("preprod", "tm-preprod")]

        def torrents_info(torrent_hashes: list[str] | None = None, **_: object) -> list[MagicMock]:
            return [t for t in torrents if torrent_hashes is None or t.hash in torrent_hashes]

        api = mock_client_cls.return_value
        api.torrents_info.side_effect = torrents_info
        entry = TorrentClientEntry(
            scope=TorrentScope(category="tm-preprod", download_root=Path("/sandbox"), instance_tags=("tm-preprod",))
        )
        return build_client("qbittorrent", entry, self._env()), api

    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client")
    def test_a_scoped_client_still_tells_a_foreign_hash_from_an_absent_one(
        self, mock_client_cls: MagicMock, mock_get: MagicMock
    ) -> None:
        """``lookup_scoped`` hands back the other instances' hashes as ``foreign``, not as absent.

        The guards that leave « held by another instance » alone (the cross-seed delete, the obligations,
        the reconciliation, the publication) read ``foreign``; a scoped client that listed its own torrents
        alone would empty it and have them act on what is not theirs.
        """
        sandbox, _api = self._scoped_sandbox(mock_client_cls, mock_get)
        scope = TorrentScope(category="tm-preprod", download_root=Path("/sandbox"), instance_tags=("tm-preprod",))

        own, foreign = lookup_scoped(sandbox, {"prod", "dev", "preprod", "gone"}, scope)

        assert {t.hash for t in own} == {"preprod"}
        assert foreign == {"prod", "dev"}

    @pytest.mark.parametrize(
        "write",
        [
            lambda c, h: c.pause(h),
            lambda c, h: c.resume(h),
            lambda c, h: c.delete(h, delete_files=True),
            lambda c, h: c.add_tags(h, ["x"]),
            lambda c, h: c.remove_tags(h, ["x"]),
            lambda c, h: c.apply_limits(h, TorrentLimits(ratio=1.0, up_bytes_per_s=1, down_bytes_per_s=1)),
        ],
        ids=["pause", "resume", "delete", "add_tags", "remove_tags", "apply_limits"],
    )
    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client")
    def test_a_scoped_client_writes_only_its_own_torrents(
        self, mock_client_cls: MagicMock, mock_get: MagicMock, write: Callable[[QBitClient, str], None]
    ) -> None:
        """A write by hash on another instance's torrent reaches nothing, an own one reaches the API."""
        sandbox, api = self._scoped_sandbox(mock_client_cls, mock_get)
        mutators = [
            api.torrents_pause,
            api.torrents_resume,
            api.torrents_delete,
            api.torrents_addTags,
            api.torrents_removeTags,
            api.torrents_set_share_limits,
            api.torrents_set_upload_limit,
            api.torrents_set_download_limit,
        ]

        write(sandbox, "prod")
        write(sandbox, "dev")
        assert not any(m.called for m in mutators)

        write(sandbox, "preprod")
        assert any(m.called for m in mutators)

    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client")
    def test_prod_still_refuses_a_hash_a_sandbox_holds(self, mock_client_cls: MagicMock, mock_get: MagicMock) -> None:
        """The listings hide the sandbox's torrent, yet prod's grab guard still sees it and refuses its hash.

        A grab of a hash the client already holds is idempotent: past a blind guard, prod would take the
        sandbox's torrent for its own.
        """
        held = "a" * 40
        mock_get.return_value.status_code = 200
        torrents = [_raw_torrent(held, "tm-dev"), _raw_torrent("prod", "")]

        def torrents_info(torrent_hashes: list[str] | None = None, **_: object) -> list[MagicMock]:
            return [t for t in torrents if torrent_hashes is None or t.hash in torrent_hashes]

        mock_client_cls.return_value.torrents_info.side_effect = torrents_info
        sandboxes = ("tm-dev", "tm-preprod")
        entry = TorrentClientEntry(production_scope=ProductionScope(sandbox_categories=sandboxes))
        prod = build_client("qbittorrent", entry, self._env())
        source = TorrentSource.from_magnet(f"magnet:?xt=urn:btih:{held}")

        assert prod.get_all_hashes() == {"prod"}
        assert _sandbox_refusal(prod, source, sandboxes) == "sandbox_hash"

    @pytest.mark.parametrize(
        "entry",
        [
            TorrentClientEntry(sandbox_categories=("tm-extra",)),
            TorrentClientEntry(production_scope=ProductionScope(sandbox_categories=("tm-extra",))),
        ],
        ids=["sandbox_categories", "production_scope"],
    )
    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.qbittorrentapi.Client")
    def test_configured_sandbox_categories_are_hidden_too(
        self, mock_client_cls: MagicMock, mock_get: MagicMock, entry: TorrentClientEntry
    ) -> None:
        """A sandbox category the config names is hidden beside the built-in two."""
        mock_get.return_value.status_code = 200
        mock_client_cls.return_value.torrents_info.return_value = [
            _raw_torrent("prod", ""),
            _raw_torrent("extra", "tm-extra"),
            _raw_torrent("dev", "tm-dev"),
        ]

        assert build_client("qbittorrent", entry, self._env()).get_all_hashes() == {"prod"}

    def test_missing_credentials_raises(self) -> None:
        """Empty env → ApiError for missing credentials."""
        with pytest.raises(ApiError, match="Missing QBIT_USERNAME"):
            build_client("qbittorrent", self._entry(), {})

    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    def test_unreachable_raises(self, mock_get: MagicMock) -> None:
        """Connection error during pre-check → ApiError(http_status=0) per DESIGN §1.1."""
        import requests as req

        mock_get.side_effect = req.ConnectionError("boom")
        with pytest.raises(ApiError, match="unreachable") as exc_info:
            build_client("qbittorrent", self._entry(), self._env())
        assert exc_info.value.http_status == 0
        assert exc_info.value.provider == "qbittorrent"

    @patch("personalscraper.api.torrent.qbittorrent.requests.get")
    @patch("personalscraper.api.torrent.qbittorrent.lockout_path")
    def test_lockout_blocks_login(self, mock_path: MagicMock, mock_get: MagicMock) -> None:
        """Active lockout file → QBitAuthLockoutError before login."""
        mock_get.return_value.status_code = 200
        mock_lockout = mock_path.return_value
        mock_lockout.exists.return_value = True
        mock_lockout.stat.return_value.st_mtime = __import__("time").time()

        with pytest.raises(QBitAuthLockoutError):
            build_client("qbittorrent", self._entry(), self._env())


class TestQBitClient:
    """QBitClient Protocol implementation."""

    def _client(self) -> QBitClient:
        """Build a QBitClient with a mocked underlying client."""
        c = QBitClient("localhost", 8081, "admin", "pass")
        c._client = MagicMock()
        return c

    def test_provider_name(self) -> None:
        """provider_name is qbittorrent."""
        client = self._client()
        assert client.provider_name == "qbittorrent"

    def test_required_creds(self) -> None:
        """REQUIRED_CREDS lists QBIT_USERNAME and QBIT_PASSWORD."""
        assert QBitClient.REQUIRED_CREDS == ["QBIT_USERNAME", "QBIT_PASSWORD"]

    def test_get_completed_returns_torrent_items(self) -> None:
        """get_completed() maps qBit results to TorrentItem list."""
        client = self._client()
        mock_t = MagicMock()
        mock_t.hash = "abc"
        mock_t.name = "Test"
        mock_t.total_size = 1000
        mock_t.progress = 1.0
        mock_t.state = "uploading"
        mock_t.content_path = "/data"
        mock_t.category = "cat"
        mock_t.added_on = 1712345678
        client._client.torrents_info.return_value = [mock_t]  # type: ignore[attr-defined]

        items = client.get_completed()
        assert len(items) == 1
        assert isinstance(items[0], TorrentItem)
        client._client.torrents_info.assert_called_once_with(status_filter="completed")  # type: ignore[attr-defined]

    def test_get_all_hashes(self) -> None:
        """get_all_hashes() returns set of torrent hashes."""
        client = self._client()
        mock_t = MagicMock()
        mock_t.hash = "abc"
        client._client.torrents_info.return_value = [mock_t]  # type: ignore[attr-defined]

        hashes = client.get_all_hashes()
        assert hashes == {"abc"}

    def test_get_by_hashes_maps_and_filters(self) -> None:
        """get_by_hashes() forwards the hash filter and maps to TorrentItem (A4)."""
        client = self._client()
        mock_t = MagicMock()
        mock_t.hash = "abc"
        mock_t.name = "Robot"
        mock_t.total_size = 1000
        mock_t.progress = 0.5
        mock_t.state = "downloading"
        mock_t.content_path = "/data"
        mock_t.category = "cat"
        mock_t.added_on = 1712345678
        client._client.torrents_info.return_value = [mock_t]  # type: ignore[attr-defined]

        items = client.get_by_hashes({"abc"})
        assert len(items) == 1
        assert isinstance(items[0], TorrentItem)
        assert items[0].progress == 0.5
        client._client.torrents_info.assert_called_once_with(torrent_hashes=["abc"])  # type: ignore[attr-defined]

    def test_get_by_hashes_empty_short_circuits(self) -> None:
        """get_by_hashes(set()) returns [] WITHOUT querying (a bare query = all torrents)."""
        client = self._client()
        assert client.get_by_hashes(set()) == []
        client._client.torrents_info.assert_not_called()  # type: ignore[attr-defined]

    def test_get_by_category_asks_qbit_for_the_category(self) -> None:
        """get_by_category() sends one category-filtered request and maps the result."""
        client = self._client()
        mock_t = MagicMock()
        mock_t.hash = "abc"
        mock_t.name = "Robot"
        mock_t.total_size = 1000
        mock_t.progress = 1.0
        mock_t.state = "uploading"
        mock_t.content_path = "/data"
        mock_t.category = "scoped"
        mock_t.added_on = 1712345678
        client._client.torrents_info.return_value = [mock_t]  # type: ignore[attr-defined]

        items = client.get_by_category("scoped")
        assert [i.hash for i in items] == ["abc"]
        client._client.torrents_info.assert_called_once_with(category="scoped")  # type: ignore[attr-defined]

    def test_get_by_category_blank_is_refused(self) -> None:
        """A blank category is never sent: qBit reads it as « uncategorised »."""
        client = self._client()
        with pytest.raises(ValueError, match="category"):
            client.get_by_category("  ")
        client._client.torrents_info.assert_not_called()  # type: ignore[attr-defined]

    def test_is_seeding_uses_state_enum(self) -> None:
        """is_seeding() delegates to qbittorrentapi state_enum.is_uploading."""
        client = self._client()
        mock_t = MagicMock()
        mock_t.state_enum.is_uploading = True
        client._client.torrents_info.return_value = [mock_t]  # type: ignore[attr-defined]

        torrent = TorrentItem(hash="abc", name="t", size_bytes=1, progress=1.0, state="uploading")
        assert client.is_seeding(torrent) is True

    def test_pause_resume_delete(self) -> None:
        """pause/resume/delete delegate to qbittorrentapi methods."""
        client = self._client()
        client.pause("abc")
        client._client.torrents_pause.assert_called_once_with(torrent_hashes="abc")  # type: ignore[attr-defined]

        client.resume("abc")
        client._client.torrents_resume.assert_called_once_with(torrent_hashes="abc")  # type: ignore[attr-defined]

        client.delete("abc", delete_files=True)
        client._client.torrents_delete.assert_called_once_with(torrent_hashes="abc", delete_files=True)  # type: ignore[attr-defined]

    def test_resume_403_raises_apierror(self) -> None:
        """``resume()`` raises ``ApiError(http_status=403)`` on ``Forbidden403Error``.

        Typed-error mapping from the 10.3 API hardening — an auth/IP-ban error
        on resume must be observable as a uniform ``ApiError`` per the
        :class:`TorrentController` contract, not a raw library exception.
        """
        client = self._client()
        client._client.torrents_resume.side_effect = qbittorrentapi.Forbidden403Error(  # type: ignore[attr-defined]
            "ip banned"
        )
        with pytest.raises(ApiError, match="resume forbidden") as exc_info:
            client.resume("abc")
        assert exc_info.value.http_status == 403

    def test_delete_403_raises_apierror(self) -> None:
        """``delete()`` raises ``ApiError(http_status=403)`` on ``Forbidden403Error``.

        Typed-error mapping from the 10.3 API hardening — an auth/IP-ban error
        on delete must be observable as a uniform ``ApiError`` per the
        :class:`TorrentController` contract, not a raw library exception.
        """
        client = self._client()
        client._client.torrents_delete.side_effect = qbittorrentapi.Forbidden403Error(  # type: ignore[attr-defined]
            "ip banned"
        )
        with pytest.raises(ApiError, match="delete forbidden") as exc_info:
            client.delete("abc")
        assert exc_info.value.http_status == 403

    def test_login_logout_delegate_to_auth_methods(self) -> None:
        """``login()`` and ``logout()`` call the underlying auth methods."""
        client = self._client()
        client._client.auth_log_in.return_value = None  # type: ignore[attr-defined]
        client._client.auth_log_out.return_value = None  # type: ignore[attr-defined]

        client.login()
        client._client.auth_log_in.assert_called_once()  # type: ignore[attr-defined]

        client.logout()
        client._client.auth_log_out.assert_called_once()  # type: ignore[attr-defined]

    def test_login_failed_raises_apierror_401(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """qbittorrentapi.LoginFailed → ApiError(http_status=401) per DESIGN §1.1."""
        # The failed login writes a lockout file: keep it out of the real ``~/.cache``.
        monkeypatch.setenv("HOME", str(tmp_path))
        client = self._client()
        client._client.auth_log_in.side_effect = qbittorrentapi.LoginFailed("bad creds")  # type: ignore[attr-defined]

        with pytest.raises(ApiError, match="login failed") as exc_info:
            client.login()
        assert exc_info.value.http_status == 401
        assert exc_info.value.provider == "qbittorrent"

    def test_forbidden_raises_apierror_403(self) -> None:
        """qbittorrentapi.Forbidden403Error → ApiError(http_status=403)."""
        client = self._client()
        client._client.auth_log_in.side_effect = qbittorrentapi.Forbidden403Error("ip banned")  # type: ignore[attr-defined]

        with pytest.raises(ApiError, match="IP banned") as exc_info:
            client.login()
        assert exc_info.value.http_status == 403
        assert exc_info.value.provider == "qbittorrent"


class TestQBitNeutralErrorTranslation:
    """The ingest-boundary read methods translate qbittorrentapi exceptions.

    ``get_completed`` / ``get_all_hashes`` / ``is_seeding`` / ``get_content_path``
    map the provider library's transport/auth exceptions onto the family-neutral
    :mod:`personalscraper.api.torrent._errors` hierarchy so the ingest step never
    imports ``qbittorrentapi`` (PIPELINE-CORE-06 / TORRENT-TRACKERS-08). The
    neutral errors subclass :class:`ApiError`, so ``http_status`` still carries
    the auth/connection distinction.
    """

    def _client(self) -> QBitClient:
        c = QBitClient("localhost", 8081, "admin", "pass")
        c._client = MagicMock()
        return c

    def test_get_completed_login_failed_maps_to_auth_error_401(self) -> None:
        """LoginFailed on the listing call → TorrentAuthError(401)."""
        client = self._client()
        client._client.torrents_info.side_effect = qbittorrentapi.LoginFailed("bad creds")  # type: ignore[attr-defined]
        with pytest.raises(TorrentAuthError, match="login failed") as exc_info:
            client.get_completed()
        assert exc_info.value.http_status == 401

    def test_get_completed_forbidden_maps_to_auth_error_403(self) -> None:
        """Forbidden403Error on the listing call → TorrentAuthError(403), IP-ban wording."""
        client = self._client()
        client._client.torrents_info.side_effect = qbittorrentapi.Forbidden403Error("ip banned")  # type: ignore[attr-defined]
        with pytest.raises(TorrentAuthError, match="banned") as exc_info:
            client.get_completed()
        assert exc_info.value.http_status == 403

    def test_get_completed_connection_error_maps_to_unreachable(self) -> None:
        """APIConnectionError on the listing call → TorrentUnreachableError(0)."""
        client = self._client()
        client._client.torrents_info.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        with pytest.raises(TorrentUnreachableError, match="unreachable") as exc_info:
            client.get_completed()
        assert exc_info.value.http_status == 0

    def test_get_all_hashes_connection_error_maps_to_unreachable(self) -> None:
        """APIConnectionError on get_all_hashes → TorrentUnreachableError."""
        client = self._client()
        client._client.torrents_info.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        with pytest.raises(TorrentUnreachableError):
            client.get_all_hashes()

    def test_get_by_hashes_connection_error_maps_to_unreachable(self) -> None:
        """APIConnectionError on get_by_hashes → TorrentUnreachableError, never the raw client error."""
        client = self._client()
        client._client.torrents_info.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        with pytest.raises(TorrentUnreachableError):
            client.get_by_hashes({"abc"})

    def test_get_content_path_connection_error_maps_to_unreachable(self) -> None:
        """APIConnectionError on get_content_path → TorrentUnreachableError."""
        client = self._client()
        client._client.torrents_info.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        torrent = TorrentItem(hash="abc", name="t", size_bytes=1, progress=1.0, state="uploading")
        with pytest.raises(TorrentUnreachableError):
            client.get_content_path(torrent)

    def test_is_seeding_connection_error_maps_to_unreachable(self) -> None:
        """APIConnectionError on is_seeding → TorrentUnreachableError."""
        client = self._client()
        client._client.torrents_info.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        torrent = TorrentItem(hash="abc", name="t", size_bytes=1, progress=1.0, state="uploading")
        with pytest.raises(TorrentUnreachableError):
            client.is_seeding(torrent)

    def test_connection_status_reads_the_transfer_info_word(self) -> None:
        """The client's own network connection is the word of its transfer info."""
        client = self._client()
        client._client.transfer_info.return_value = {"connection_status": "firewalled", "dl_info_speed": 0}
        assert client.connection_status() == "firewalled"

    def test_connection_status_without_a_word_is_empty(self) -> None:
        """A transfer info that carries no status says nothing (the reswitch reads it as unknown)."""
        client = self._client()
        client._client.transfer_info.return_value = {"dl_info_speed": 0}
        assert client.connection_status() == ""

    def test_connection_status_connection_error_maps_to_unreachable(self) -> None:
        """APIConnectionError on the transfer info → TorrentUnreachableError."""
        client = self._client()
        client._client.transfer_info.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        with pytest.raises(TorrentUnreachableError):
            client.connection_status()

    def test_transfer_rate_sums_download_and_upload(self) -> None:
        """Row 717: what the whole client transfers is its download and upload rates summed."""
        client = self._client()
        client._client.transfer_info.return_value = {"dl_info_speed": 0, "up_info_speed": 2048}
        assert client.transfer_rate() == 2048

    @pytest.mark.parametrize(
        "info",
        [{"dl_info_speed": 5}, {"dl_info_speed": "5", "up_info_speed": 0}, {"dl_info_speed": True, "up_info_speed": 0}],
        ids=["no-upload", "text", "bool"],
    )
    def test_transfer_rate_not_served_whole_is_none(self, info: dict[str, object]) -> None:
        """Row 717: a transfer info that does not carry both rates as whole numbers reads no rate."""
        client = self._client()
        client._client.transfer_info.return_value = info
        assert client.transfer_rate() is None

    def test_transfer_rate_connection_error_maps_to_unreachable(self) -> None:
        """APIConnectionError on the transfer info → TorrentUnreachableError."""
        client = self._client()
        client._client.transfer_info.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        with pytest.raises(TorrentUnreachableError):
            client.transfer_rate()


class TestQBitProviderErrorMap:
    """One consolidated ``_map_qbit_api_error`` table for the mutation methods.

    ``list_files`` / ``properties`` / ``resume`` / ``delete`` / ``add`` /
    ``inject`` previously each duplicated the same except-chain (TORRENT-TRACKERS-01,
    audit ×6). They now route through this single helper; the dispatch must stay
    behaviour-preserving.
    """

    def _client(self) -> QBitClient:
        c = QBitClient("localhost", 8081, "admin", "pass")
        c._client = MagicMock()
        return c

    def test_map_not_found_with_id(self) -> None:
        """A NotFound404 with an id maps to a 404 naming the hash (list_files/properties)."""
        err = _map_qbit_api_error("list_files", qbittorrentapi.NotFound404Error("x"), not_found_id="deadbeef")
        assert err.http_status == 404
        assert "deadbeef" in err.message

    def test_map_not_found_without_id_falls_to_connection(self) -> None:
        """resume/delete pass no id → a 404 is an APIConnectionError subclass → 0."""
        err = _map_qbit_api_error("resume", qbittorrentapi.NotFound404Error("x"))
        assert err.http_status == 0
        assert "connection error" in err.message

    def test_map_forbidden(self) -> None:
        """Forbidden403Error → 403 with the op-scoped message."""
        err = _map_qbit_api_error("resume", qbittorrentapi.Forbidden403Error("ban"))
        assert err.http_status == 403
        assert "resume forbidden" in err.message

    def test_map_unauthorized_and_login_failed(self) -> None:
        """Both Unauthorized401Error and LoginFailed → 401."""
        assert _map_qbit_api_error("delete", qbittorrentapi.Unauthorized401Error("x")).http_status == 401
        assert _map_qbit_api_error("delete", qbittorrentapi.LoginFailed("x")).http_status == 401

    def test_map_corrupt_payload_and_torrent_file(self) -> None:
        """415 → corrupt payload; TorrentFileError family → 0 (unreadable .torrent)."""
        assert _map_qbit_api_error("add", qbittorrentapi.UnsupportedMediaType415Error("x")).http_status == 415
        tf = _map_qbit_api_error("add", qbittorrentapi.TorrentFileNotFoundError("x"))
        assert tf.http_status == 0
        assert "could not read torrent file" in tf.message

    def test_map_connection_and_generic(self) -> None:
        """APIConnectionError → 0; a bare/generic APIError → 502."""
        assert _map_qbit_api_error("properties", qbittorrentapi.APIConnectionError("x")).http_status == 0
        assert _map_qbit_api_error("properties", qbittorrentapi.APIError("x")).http_status == 502

    def test_list_files_not_found_maps_to_404(self) -> None:
        """list_files routes a NotFound404 through the helper with its info_hash → 404."""
        client = self._client()
        client._client.torrents_files.side_effect = qbittorrentapi.NotFound404Error("x")  # type: ignore[attr-defined]
        with pytest.raises(ApiError, match="not found") as ei:
            client.list_files("deadbeef")
        assert ei.value.http_status == 404

    def test_add_bare_connection_error_propagates_uncaught(self) -> None:
        """add() deliberately does NOT map a bare APIConnectionError (historical behaviour)."""
        client = self._client()
        client._client.torrents_add.side_effect = qbittorrentapi.APIConnectionError("refused")  # type: ignore[attr-defined]
        from personalscraper.api.torrent._base import TorrentSource

        src = TorrentSource.from_magnet("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567")
        with pytest.raises(qbittorrentapi.APIConnectionError):
            client.add(src)


class TestAnnounced:
    """``announced`` reads ``torrents/trackers``."""

    @staticmethod
    def _client(trackers: list[tuple[str, int]]) -> QBitClient:
        """Build a client whose torrent lists those ``(url, status)`` trackers."""
        client = QBitClient("localhost", 8080, "u", "p")
        client._client = MagicMock()
        client._client.torrents_trackers.return_value = [MagicMock(url=url, status=status) for url, status in trackers]
        return client

    @pytest.mark.parametrize(
        ("trackers", "announced"),
        [
            ([("https://tracker.invalid/announce/x", 2)], True),
            ([("https://tracker.invalid/announce/x", 1)], False),
            ([("https://tracker.invalid/announce/x", 4)], False),
            ([("** [DHT] **", 2), ("** [PeX] **", 2), ("** [LSD] **", 2)], False),
        ],
    )
    def test_only_a_tracker_that_answered_counts(self, trackers: list[tuple[str, int]], announced: bool) -> None:
        """DHT, PeX and LSD are no tracker."""
        assert self._client(trackers).announced("abc") is announced

    def test_a_client_error_is_the_uniform_one(self) -> None:
        """A missing torrent raises ``ApiError``."""
        client = self._client([])
        client._client.torrents_trackers.side_effect = qbittorrentapi.NotFound404Error()

        with pytest.raises(ApiError):
            client.announced("abc")
