"""Pins the verify fix policy of a ``Verifier`` built with ``fix=True``.

A fixing ``Verifier`` repairs dir_naming, no_empty_dirs and ntfs_safe_names. Only the
standalone ``personalscraper verify`` builds it that way: the pipeline's verify step
and the tunnels' dispatch rung pass ``fix=False`` (since 259799fac), so there an
empty directory blocks the folder instead of being removed.
"""

import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock

from personalscraper.naming_patterns import PATTERNS
from personalscraper.verify.verifier import Verifier
from tests._media_files import write_placeholder_media


def _valid_movie(d: Path) -> None:
    """Create a minimal valid movie directory for fix-policy tests."""
    write_placeholder_media(d / "M.mkv", 200 * 1024 * 1024)
    root = ET.Element("movie")
    ET.SubElement(root, "title").text = "M"
    ET.SubElement(root, "year").text = "2020"
    for t, v in (("tmdb", "1"), ("imdb", "tt1")):
        u = ET.SubElement(root, "uniqueid")
        u.set("type", t)
        u.text = v
    ET.SubElement(root, "genre").text = "Drame"
    ET.ElementTree(root).write(d / "M.nfo", encoding="unicode")
    (d / "M-poster.jpg").write_bytes(b"\xff")
    (d / "M-landscape.jpg").write_bytes(b"\xff")


def test_verify_pipeline_fixes_empty_dirs(tmp_path, test_config):
    """A fixing Verifier (``fix=True``, the standalone verify) removes empty dirs."""
    d = tmp_path / "M (2020)"
    d.mkdir()
    _valid_movie(d)
    (d / "Empty").mkdir()  # empty subdir → no_empty_dirs ERROR (fixable)
    v = Verifier(MagicMock(), PATTERNS, test_config, dry_run=False, fix=True)
    result = v.verify_movie(d)
    assert not (d / "Empty").exists()  # empty dir removed by verify now
    assert result.status in ("valid", "fixed")


def test_verify_pipeline_fixes_ntfs_names(tmp_path, test_config):
    """A fixing Verifier (``fix=True``, the standalone verify) renames NTFS-illegal files."""
    d = tmp_path / "M (2020)"
    d.mkdir()
    _valid_movie(d)
    (d / "bad:name.srt").write_bytes(b"1\n")  # NTFS-illegal → fixable
    v = Verifier(MagicMock(), PATTERNS, test_config, dry_run=False, fix=True)
    result = v.verify_movie(d)
    assert not (d / "bad:name.srt").exists()  # renamed by verify now
    assert result.status in ("valid", "fixed")


def test_verify_multi_fix_threads_dir_rename_forward(tmp_path, test_config):
    """A bad dir name + empty subdir are BOTH fixed in one verify pass.

    Regression for the apply_fixes ordering bug: dir_naming renames the dir
    on disk, but apply_fixes must thread the new path forward so the later
    no_empty_dirs fix rglobs the RENAMED dir (not the now-missing old path).
    Before the fix, no_empty_dirs scanned the stale path → returned [] →
    the empty dir survived and the item ended ``blocked``.
    """
    bad = tmp_path / "BadName"  # malformed → dir_naming ERROR (fixable)
    bad.mkdir()
    _valid_movie(bad)  # NFO declares canonical "M (2020)"
    (bad / "Empty").mkdir()  # empty subdir → no_empty_dirs ERROR (fixable)
    v = Verifier(MagicMock(), PATTERNS, test_config, dry_run=False, fix=True)
    result = v.verify_movie(bad)

    renamed = tmp_path / "M (2020)"
    assert renamed.is_dir()  # dir_naming fix happened
    assert not bad.exists()  # old path gone
    assert not (renamed / "Empty").exists()  # empty dir removed in the SAME pass
    assert result.status in ("valid", "fixed")
    descs = " ".join(result.fixes_applied)
    assert "M (2020)" in descs  # rename recorded
    assert "Empty" in descs  # empty-dir removal recorded


def test_verify_multi_fix_threads_dir_rename_to_ntfs_fix(tmp_path, test_config):
    """A bad dir name + NTFS-illegal file are BOTH fixed in one verify pass.

    Same threading bug as above, exercising the dir_naming → ntfs_safe_names
    ordering: the NTFS fix must scan the renamed dir to find the illegal file.
    """
    bad = tmp_path / "BadName"  # malformed → dir_naming ERROR (fixable)
    bad.mkdir()
    _valid_movie(bad)  # NFO declares canonical "M (2020)"
    (bad / "bad:name.srt").write_bytes(b"1\n")  # NTFS-illegal → fixable
    v = Verifier(MagicMock(), PATTERNS, test_config, dry_run=False, fix=True)
    result = v.verify_movie(bad)

    renamed = tmp_path / "M (2020)"
    assert renamed.is_dir()  # dir_naming fix happened
    assert not (renamed / "bad:name.srt").exists()  # illegal file renamed in same pass
    assert result.status in ("valid", "fixed")
