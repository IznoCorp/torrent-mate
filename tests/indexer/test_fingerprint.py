"""Tests for personalscraper.indexer.fingerprint.

Covers:
- ``fingerprint_tier1`` — returns (size, mtime_ns, ctime_ns) from a stat result.
- ``oshash`` — OpenSubtitles hash correctness, edge cases, and regression vectors.
- ``xxh3_partial`` — determinism and small-file handling.
- ``OSHASH_EXTENSIONS`` — allowlist completeness check.
- ``disable_cache`` — no-op on non-Darwin; does not raise on Darwin.
"""

from __future__ import annotations

import os
import platform
import struct
from pathlib import Path
from unittest import mock

import pytest

from personalscraper.core.macos_io import disable_cache
from personalscraper.indexer import fingerprint
from personalscraper.indexer.fingerprint import (
    OSHASH_EXTENSIONS,
    fingerprint_tier1,
    oshash,
    xxh3_partial,
)
from tests._media_files import write_placeholder_media

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_U64_MOD = 1 << 64


# ---------------------------------------------------------------------------
# fingerprint_tier1
# ---------------------------------------------------------------------------


class TestFingerprintTier1:
    """Tests for ``fingerprint_tier1``."""

    def test_fingerprint_tier1_returns_size_mtime_ctime(self, tmp_path: Path) -> None:
        """Returned tuple must exactly match the ``stat_result`` fields."""
        f = tmp_path / "sample.txt"
        f.write_bytes(b"hello world")

        st = f.stat()
        result = fingerprint_tier1(st)

        assert result == (st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        assert result[0] == 11  # len("hello world")


# ---------------------------------------------------------------------------
# oshash
# ---------------------------------------------------------------------------


class TestOshash:
    """Tests for the OpenSubtitles hash implementation."""

    def test_oshash_empty_file_returns_zeros(self, tmp_path: Path) -> None:
        """Empty file must return the all-zero 16-char sentinel."""
        f = tmp_path / "empty.mkv"
        f.write_bytes(b"")
        assert oshash(f) == "0000000000000000"

    def test_oshash_small_file(self, tmp_path: Path) -> None:
        """File under 64 KiB must complete without error and return a 16-hex string."""
        f = tmp_path / "small.mp4"
        f.write_bytes(b"\xab" * 1000)
        result = oshash(f)
        assert len(result) == 16
        assert all(c in "0123456789abcdef" for c in result)

    def test_oshash_deterministic_for_known_content(self, tmp_path: Path) -> None:
        """Two calls on identical content must return the same hash (regression vector)."""
        content = b"\x42" * 200_000  # 200 KiB of 0x42
        f = tmp_path / "known.avi"
        f.write_bytes(content)

        result_a = oshash(f)
        result_b = oshash(f)
        assert result_a == result_b

        # --- regression vector -----------------------------------------------
        # Computed once and pinned.  Recompute manually if the algorithm changes:
        #   filesize = 200_000
        #   head = b"\x42" * 65536  (padded naturally — file > 64 KiB)
        #   tail = b"\x42" * 65536  (last 65 536 bytes of the 200 000-byte file)
        #   Each 8-byte word = 0x4242424242424242 = 4774451407313060418
        #   sum_head = 8192 * 4774451407313060418 = 39128994614802671616 (mod 2^64)
        #   sum_tail = same
        #   hash = (200000 + sum_head + sum_tail) mod 2^64
        word = struct.unpack_from("<Q", b"\x42" * 8)[0]  # 4774451407313060418
        sum_chunk = (8192 * word) % _U64_MOD
        expected_hash = (200_000 + sum_chunk + sum_chunk) % _U64_MOD
        expected_hex = f"{expected_hash:016x}"
        assert result_a == expected_hex, (
            f"OSHash regression vector mismatch: got {result_a!r}, expected {expected_hex!r}"
        )

    def test_oshash_returns_16_hex_chars(self, tmp_path: Path) -> None:
        """Result must always be exactly 16 lowercase hexadecimal characters."""
        f = tmp_path / "video.mkv"
        write_placeholder_media(f, 1024 * 1024)  # 1 MiB, and a sparse read
        # returns the same zeroes, so the hash is the same hash.
        result = oshash(f)
        assert len(result) == 16
        assert result == result.lower()
        assert all(c in "0123456789abcdef" for c in result)


# ---------------------------------------------------------------------------
# xxh3_partial
# ---------------------------------------------------------------------------


class TestXxh3Partial:
    """Tests for ``xxh3_partial``."""

    def test_xxh3_partial_deterministic(self, tmp_path: Path) -> None:
        """Two calls on the same file must return an identical digest."""
        f = tmp_path / "media.mkv"
        f.write_bytes(b"\xde\xad\xbe\xef" * 512_000)  # 2 MiB
        assert xxh3_partial(f) == xxh3_partial(f)

    def test_xxh3_partial_handles_small_files(self, tmp_path: Path) -> None:
        """Files smaller than ``2 * partial_bytes`` must hash without error."""
        f = tmp_path / "tiny.mp4"
        f.write_bytes(b"\xff" * 100)  # well under default 2×1 MiB
        result = xxh3_partial(f)
        assert len(result) == 16
        assert all(c in "0123456789abcdef" for c in result)

    def test_xxh3_partial_empty_file(self, tmp_path: Path) -> None:
        """Empty file must return a consistent 16-hex-char digest (all-zero xxh3)."""
        f = tmp_path / "empty.mkv"
        f.write_bytes(b"")
        result = xxh3_partial(f)
        assert len(result) == 16


# ---------------------------------------------------------------------------
# OSHASH_EXTENSIONS
# ---------------------------------------------------------------------------


class TestOshashExtensions:
    """Tests for the ``OSHASH_EXTENSIONS`` allowlist."""

    _EXPECTED_EXTENSIONS: frozenset[str] = frozenset(
        {
            "mkv",
            "mp4",
            "avi",
            "mov",
            "wmv",
            "flv",
            "mpg",
            "mpeg",
            "m4v",
            "webm",
            "ts",
            "m2ts",
            "mts",
            "3gp",
            "vob",
            "ogv",
            "rmvb",
        }
    )

    def test_oshash_extensions_contains_common_video_formats(self) -> None:
        """All 17 canonical video extensions must be present in the frozenset."""
        assert len(self._EXPECTED_EXTENSIONS) == 17, "Test fixture must list 17 extensions"
        missing = self._EXPECTED_EXTENSIONS - OSHASH_EXTENSIONS
        assert not missing, f"Missing extensions from OSHASH_EXTENSIONS: {sorted(missing)}"

    def test_oshash_extensions_is_frozenset(self) -> None:
        """``OSHASH_EXTENSIONS`` must be a ``frozenset`` (immutable, hashable)."""
        assert isinstance(OSHASH_EXTENSIONS, frozenset)

    def test_oshash_extensions_no_leading_dot(self) -> None:
        """Extensions must be stored without a leading dot."""
        for ext in OSHASH_EXTENSIONS:
            assert not ext.startswith("."), f"Extension {ext!r} must not start with a dot"

    def test_oshash_extensions_lowercase(self) -> None:
        """Extensions must be lowercase."""
        for ext in OSHASH_EXTENSIONS:
            assert ext == ext.lower(), f"Extension {ext!r} is not lowercase"


# ---------------------------------------------------------------------------
# disable_cache
# ---------------------------------------------------------------------------


class TestDisableCache:
    """Tests for ``personalscraper.core.macos_io.disable_cache``.

    Mirrors the structure of ``TestSequentialHint``:

    * **Non-Darwin** — must be a genuine no-op: no system calls, no imports,
      no exceptions.  Verified by patching ``macos_io._IS_DARWIN`` to ``False``
      so the test is deterministic on any CI platform.

    * **Darwin (real call)** — when running on macOS, ``F_NOCACHE`` must be
      accepted by the kernel without raising.  Skipped on non-Darwin.

    * **Invalid fd** — the function must swallow ``OSError`` silently (e.g.
      when the fd is closed or points to a non-cacheable file type like a
      socket or pipe).  This exercises the ``except (OSError, ValueError)``
      guard so that cache-bypass failure never breaks the surrounding read path.
    """

    def test_disable_cache_noop_on_non_darwin(self, tmp_path: Path) -> None:
        """``disable_cache`` must be a no-op and not raise on non-Darwin.

        Patching ``_IS_DARWIN`` to ``False`` simulates a Linux or Windows host
        regardless of where this test actually runs.
        """
        f = tmp_path / "cache_test.bin"
        f.write_bytes(b"\x00" * 1024)

        fd = os.open(f, os.O_RDONLY)
        try:
            import personalscraper.core.macos_io as _macos_io_mod

            with mock.patch.object(_macos_io_mod, "_IS_DARWIN", False):
                # Must not raise — on a non-Darwin host the call is a no-op.
                disable_cache(fd)
        finally:
            os.close(fd)

    def test_disable_cache_darwin_does_not_raise(self, tmp_path: Path) -> None:
        """On Darwin, ``disable_cache`` must not raise for a valid open fd.

        Skipped on non-Darwin so Linux/Windows CI never attempts the syscall.
        ACC-NTFS-B1: F_NOCACHE works on arm64 Darwin (operator pre-verified).
        """
        if platform.system() != "Darwin":
            import pytest

            pytest.skip("F_NOCACHE is a macOS-only fcntl — skipping on non-Darwin")

        f = tmp_path / "cache_darwin.bin"
        f.write_bytes(b"\xcd" * 4096)

        fd = os.open(f, os.O_RDONLY)
        try:
            # Real F_NOCACHE call — must complete without OSError on arm64 macOS.
            disable_cache(fd)
        finally:
            os.close(fd)

    def test_disable_cache_swallows_oserror_on_invalid_fd(self) -> None:
        """``disable_cache`` must not propagate OSError for an invalid fd.

        An already-closed fd produces EBADF; the function must swallow it
        silently so that cache-bypass failure never breaks the surrounding
        read path.
        """
        import personalscraper.core.macos_io as _macos_io_mod

        # Force the Darwin code path so the fcntl call is actually attempted.
        with mock.patch.object(_macos_io_mod, "_IS_DARWIN", True):
            # fd -1 is always invalid — the kernel returns EBADF.
            # Must not raise.
            disable_cache(-1)


def test_oshash_sums_each_chunk_in_one_reading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Word by word, sixteen thousand calls a file were most of a full scan's processor time."""
    video = tmp_path / "video.mkv"
    video.write_bytes(bytes(range(256)) * 1024)
    calls: list[str] = []
    real = fingerprint.struct

    class Counted:
        """``struct``, counting its calls."""

        def __getattr__(self, name: str) -> object:
            """Note the call.

            Args:
                name: The function asked for.

            Returns:
                It, counted.
            """
            function = getattr(real, name)
            return lambda *args: calls.append(name) or function(*args)

    monkeypatch.setattr(fingerprint, "struct", Counted())

    hashed = fingerprint.oshash(video)

    words = [int.from_bytes(video.read_bytes()[i : i + 8], "little") for i in range(0, 65536, 8)]
    tail = [int.from_bytes(video.read_bytes()[-65536:][i : i + 8], "little") for i in range(0, 65536, 8)]
    assert hashed == f"{(video.stat().st_size + sum(words) + sum(tail)) % 2**64:016x}"
    assert len(calls) == 2
