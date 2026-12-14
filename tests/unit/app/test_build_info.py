"""The build identity v1 serves: the package version and the commit the process booted with."""

from __future__ import annotations

from pathlib import Path

import pytest

import personalscraper
from personalscraper.app.build_info import BUILD_INFO, BUILD_STAMP_DIR, BuildInfo, read_build_commit

_PACKAGE = Path(personalscraper.__file__).resolve().parent


def test_reads_the_stripped_commit(tmp_path: Path) -> None:
    """A present ``BUILD_COMMIT`` is answered without its surrounding whitespace."""
    (tmp_path / "BUILD_COMMIT").write_text("abc1234\n", encoding="utf-8")

    assert read_build_commit(tmp_path) == "abc1234"


def test_absent_commit_is_dev(tmp_path: Path) -> None:
    """No ``BUILD_COMMIT`` (a development checkout) is answered as ``dev``."""
    assert read_build_commit(tmp_path) == "dev"


def test_unreadable_commit_is_dev(tmp_path: Path) -> None:
    """A ``BUILD_COMMIT`` that cannot be read as a file is answered as ``dev``, never raised."""
    (tmp_path / "BUILD_COMMIT").mkdir()

    assert read_build_commit(tmp_path) == "dev"


def test_undecodable_commit_is_dev(tmp_path: Path) -> None:
    """A ``BUILD_COMMIT`` that is not UTF-8 is answered as ``dev``: the import never raises, the process starts."""
    (tmp_path / "BUILD_COMMIT").write_bytes(b"\xff\xfe")

    assert read_build_commit(tmp_path) == "dev"


def test_boot_value_carries_the_package_version() -> None:
    """The value read at import names this package's version."""
    assert isinstance(BUILD_INFO, BuildInfo)
    assert BUILD_INFO.version == personalscraper.__version__
    assert BUILD_INFO.commit


def test_the_stamp_has_a_folder_of_its_own_outside_v0s() -> None:
    """The stamp is read from the package's own folder, which survives v0's deletion (K9 DESIGN § 2.2)."""
    assert BUILD_STAMP_DIR == _PACKAGE / "build_stamp"
    assert not BUILD_STAMP_DIR.is_relative_to(_PACKAGE / "web")


@pytest.mark.parametrize(
    ("script", "build", "restart"),
    [
        ("deploy.sh", '"$REPO/scripts/build-app.sh" "$VENV" "$local_sha"', "pm2 startOrRestart "),
        (
            "deploy-staging.sh",
            'stamp="$branch @ $sha"\nTM_UV="$UV" "$REPO/scripts/build-app.sh" "$VENV" "$stamp"',
            '"$REPO"/scripts/start-preprod.sh ',
        ),
    ],
)
def test_each_deploy_writes_the_stamp_where_it_is_read(script: str, build: str, restart: str) -> None:
    """Both deploys stamp v1's folder, by the build step they share, before they restart the process.

    Args:
        script: The deploy script.
        build: The deploy's call of the build step, with the text it stamps.
        restart: The start of the first line that restarts a served process.
    """
    scripts = _PACKAGE.parent / "scripts"
    folder = BUILD_STAMP_DIR.relative_to(_PACKAGE.parent).as_posix()
    builder = (scripts / "build-app.sh").read_text(encoding="utf-8")
    text = (scripts / script).read_text(encoding="utf-8")

    assert f'SERVED="{folder}"\n' in builder
    assert 'printf \'%s\\n\' "$STAMP" > "$SERVED/BUILD_COMMIT"\n' in builder
    assert text.index(build) < text.index(restart)
