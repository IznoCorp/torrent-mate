"""The tests a pull request runs are the ones in relation with it, and every doubt runs them all.

`scripts/choose-tests.py` plans the `test` job of `.github/workflows/ci.yml`: a pull request
runs the tests its paths map to, a push to develop runs the whole suite in shards. Its map is
tested here as a pure function over lists of paths, then its index over a small tree, its
shards, its own failures (fail-closed on itself), and the destroying modules it forces whole.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "choose-tests.py"


def _load() -> ModuleType:
    """Import the script by path (its file name has dashes).

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("choose_tests", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Its dataclasses look their module up in sys.modules while being built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CHOOSER = _load()


def _reading_the_repository_once() -> Callable[..., dict]:
    """Wrap `build_index` so that the repository's own tree is parsed once for this file.

    Returns:
        The wrapped function: another root, or a tree that does not parse, is read each time.
    """
    build = CHOOSER.build_index
    held: dict[str, object] = {}

    def index(root: Path = CHOOSER.ROOT, *, strict: bool = True) -> dict:
        if root != CHOOSER.ROOT:
            return build(root, strict=strict)
        if not held:
            held.update(build(root))
        return dict(held)

    return index


CHOOSER.build_index = _reading_the_repository_once()
Change = CHOOSER.Change
Reach = CHOOSER.Reach


def _file(*keys: str, strings: tuple[str, ...] = ()) -> object:
    """A test file of the fake index.

    Args:
        *keys: The package keys it imports.
        strings: Its string constants.

    Returns:
        The Reach.
    """
    return Reach(frozenset(keys), frozenset(strings))


INDEX = {
    "tests/indexer/test_scan.py": _file("indexer"),
    "tests/indexer/deep/test_deep.py": _file("indexer"),
    "tests/unit/indexer/test_unit_scan.py": _file(),
    "tests/http_v1/test_media.py": _file("http_v1", "indexer"),
    "tests/http_v1/test_contract_conformance.py": _file("http_v1", strings=("contract",)),
    "tests/scraper/test_patch.py": _file("scraper", "indexer"),
    "tests/scraper/test_other.py": _file("scraper"),
    "tests/unit/app/store/test_repo.py": _file("app.store"),
    "tests/unit/app/supervisor/test_lease.py": _file("app.supervisor"),
    "tests/cli/test_entry.py": _file(),
    "tests/commands/test_command.py": _file("commands"),
    "tests/library/test_through_cli.py": _file("cli"),
    "tests/architecture/test_layering.py": _file(strings=("docs/reference/architecture.md",)),
    "tests/scripts/test_publish.py": _file(strings=("webui",)),
    "tests/test_root_file.py": _file("text_utils"),
}
PINS = {"tests/architecture/test_layering.py", "tests/http_v1/test_contract_conformance.py"}
ENTRY = {"tests/cli/test_entry.py", "tests/commands/test_command.py", "tests/library/test_through_cli.py"}


def _choose(*paths: str, status: str = "M", **kwargs: object) -> object:
    """Plan a diff of paths that all carry one status.

    Args:
        *paths: The touched paths.
        status: Their git status.
        **kwargs: The event, base and labels.

    Returns:
        The plan.
    """
    return CHOOSER.choose([Change(status, path) for path in paths], INDEX, **kwargs)


# ── The map ───────────────────────────────────────────────────────────────────


def test_a_package_runs_its_folders_its_importers_the_entry_tests_and_the_pins() -> None:
    """`personalscraper/indexer` ⇒ tests/indexer, tests/unit/indexer, its importers, CLI tests, pins."""
    plan = _choose("personalscraper/indexer/scanner/walk.py")
    assert plan.mode == "related"
    assert set(plan.files) == {
        "tests/indexer/test_scan.py",
        "tests/indexer/deep/test_deep.py",
        "tests/unit/indexer/test_unit_scan.py",
        "tests/http_v1/test_media.py",
        "tests/scraper/test_patch.py",
        *ENTRY,
        *PINS,
    }
    assert "tests/scraper/test_other.py" not in plan.files
    assert plan.line().startswith("related: tests/architecture (1), tests/cli (1)")
    assert plan.line().endswith("because personalscraper/indexer/scanner/walk.py")


def test_a_namespace_sub_package_is_its_own_key() -> None:
    """`app/store` runs the store's tests, not the supervisor's."""
    plan = _choose("personalscraper/app/store/repo.py")
    assert "tests/unit/app/store/test_repo.py" in plan.files
    assert "tests/unit/app/supervisor/test_lease.py" not in plan.files


def test_a_path_with_a_space_is_mapped_like_any_other() -> None:
    """The diff is read NUL-separated; a space is part of the name."""
    changes = CHOOSER.parse_name_status(b"M\0personalscraper/indexer/a b.py\0A\0tests/indexer/new one/test_x.py\0")
    assert changes == [Change("M", "personalscraper/indexer/a b.py"), Change("A", "tests/indexer/new one/test_x.py")]
    plan = CHOOSER.choose(changes, INDEX)
    assert plan.mode == "related"
    assert "tests/indexer/test_scan.py" in plan.files


def test_a_test_file_alone_runs_its_own_folder() -> None:
    """A test edited alone runs the folder holding it, and the pins; no entry test."""
    plan = _choose("tests/indexer/test_scan.py")
    assert set(plan.files) == {"tests/indexer/test_scan.py", "tests/indexer/deep/test_deep.py", *PINS}


def test_a_root_test_file_runs_itself() -> None:
    """A test file at the root of tests/ is its own folder."""
    assert set(_choose("tests/test_root_file.py").files) == {"tests/test_root_file.py", *PINS}


def test_a_data_file_under_a_test_folder_runs_that_top_folder() -> None:
    """A golden file or helper inside tests/<dir>/ runs tests/<dir>/."""
    plan = _choose("tests/indexer/deep/golden/out.json")
    assert set(plan.files) == {"tests/indexer/test_scan.py", "tests/indexer/deep/test_deep.py", *PINS}


def test_docs_only_run_their_readers_and_the_pins() -> None:
    """A test whose string constants name the document reads it."""
    plan = _choose("docs/reference/architecture.md")
    assert plan.mode == "related"
    assert set(plan.files) == PINS


def test_docs_read_by_no_test_run_nothing() -> None:
    """The one diff that may run nothing: documentation no test reads."""
    plan = _choose("docs/features/x/DESIGN.md", "BUGS.md")
    assert plan.mode == "none"
    assert CHOOSER.shards_for(plan, INDEX, {}) == []


def test_webui_only_runs_the_tests_that_read_webui() -> None:
    """The maquette's own checks are the frontend job's; Python runs what reads `webui/`."""
    plan = _choose("webui/design/src/App.tsx")
    assert set(plan.files) == {"tests/scripts/test_publish.py", *PINS}


def test_the_contract_runs_its_readers() -> None:
    """`contract/openapi.json` is read by the conformance test, which names `contract`."""
    assert "tests/http_v1/test_contract_conformance.py" in _choose("contract/openapi.json").files


# ── Fail-closed: every arm runs the whole suite and names what forced it ─────


@pytest.mark.parametrize(
    ("path", "named"),
    [
        pytest.param("tools/unknown.cfg", "a path the map does not know", id="unknown-path"),
        pytest.param("personalscraper/logger.py", "top-level module", id="top-level-module"),
        pytest.param("personalscraper/__init__.py", "top-level module", id="package-init"),
        pytest.param("personalscraper/core/sqlite/_open.py", "fail-closed: personalscraper/core/", id="core"),
        pytest.param("personalscraper/conf/envfile.py", "fail-closed: personalscraper/conf/", id="conf"),
        pytest.param("personalscraper/i18n/fr/cli_reasons.json", "fail-closed: personalscraper/i18n/", id="i18n"),
        pytest.param("personalscraper/app/torrent_session.py", "fail-closed", id="root-conftest-import"),
        pytest.param("personalscraper/app/__init__.py", "fail-closed", id="namespace-init"),
        pytest.param("tests/conftest.py", "a conftest", id="root-conftest"),
        pytest.param("tests/indexer/conftest.py", "a conftest", id="folder-conftest"),
        pytest.param("tests/_doubles/fake_disk.py", "fail-closed: tests/_doubles/", id="doubles"),
        pytest.param("tests/fixtures/settings_stub.py", "fail-closed: tests/fixtures/", id="fixtures"),
        pytest.param("tests/_media_files.py", "a helper of the whole suite", id="root-helper"),
        pytest.param("pyproject.toml", "fail-closed", id="pyproject"),
        pytest.param("uv.lock", "fail-closed", id="lock"),
        pytest.param(".github/workflows/ci.yml", "fail-closed: .github/", id="github"),
        pytest.param("scripts/promote.sh", "fail-closed: scripts/", id="scripts"),
        pytest.param("config.example/paths.json5", "fail-closed: config.example/", id="config-example"),
        pytest.param("personalscraper/dispatch/_movie.py", "destroys files", id="destroying"),
        pytest.param("personalscraper/indexer/deletion.py", "destroys files", id="destroying-in-a-mapped-package"),
    ],
)
def test_a_path_the_map_cannot_vouch_for_runs_the_whole_suite(path: str, named: str) -> None:
    """The plan says which path forced it, and why."""
    plan = _choose("personalscraper/indexer/x.py", path)
    assert plan.mode == "whole"
    assert path in plan.reason and named in plan.reason
    assert plan.line() == f"whole suite: {plan.reason}"


def test_a_deleted_file_runs_the_whole_suite() -> None:
    """A deletion can break any importer: nothing but the whole suite proves it did not."""
    plan = _choose("personalscraper/indexer/x.py", status="D")
    assert plan.mode == "whole" and "deleted" in plan.reason


def test_a_renamed_file_runs_the_whole_suite() -> None:
    """`--no-renames` gives a rename as its deletion and its addition: the deletion forces it."""
    plan = CHOOSER.choose(
        [Change("D", "personalscraper/indexer/old.py"), Change("A", "personalscraper/indexer/new.py")], INDEX
    )
    assert plan.mode == "whole" and "personalscraper/indexer/old.py" in plan.reason


def test_a_deleted_document_is_still_documentation() -> None:
    """Deleting a doc breaks no import: its readers run."""
    assert _choose("docs/reference/architecture.md", status="D").mode == "related"


def test_an_empty_diff_runs_the_whole_suite() -> None:
    """No path proves nothing changed."""
    plan = CHOOSER.choose([], INDEX)
    assert plan.mode == "whole" and "empty diff" in plan.reason


def test_a_diff_selecting_no_test_runs_the_whole_suite() -> None:
    """Never a green by absence: code touched and zero test file chosen is a doubt."""
    plan = CHOOSER.choose([Change("M", "webui/design/src/App.tsx")], {"tests/x/test_y.py": _file()})
    assert plan.mode == "whole" and "selected no test file" in plan.reason


@pytest.mark.parametrize("base", ["prod", "main"])
def test_a_pull_request_into_prod_or_main_runs_the_whole_suite(base: str) -> None:
    """A hotfix is deployed by its own merge: its own run is the whole run, label or not."""
    plan = _choose("personalscraper/indexer/x.py", base_ref=base)
    assert plan.mode == "whole" and base in plan.reason


def test_the_full_suite_label_runs_the_whole_suite() -> None:
    """The label covers what the map cannot see."""
    plan = _choose("personalscraper/indexer/x.py", labels=["Ready", "full-suite"])
    assert plan.mode == "whole" and "full-suite" in plan.reason


def test_a_push_runs_the_whole_suite() -> None:
    """Develop's push run is the whole run the deployment reads."""
    plan = CHOOSER.choose([], INDEX, event="push")
    assert plan.mode == "whole" and "push" in plan.reason


def _plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **args: str) -> dict[str, str]:
    """Run the `plan` command and read the step outputs it wrote.

    Args:
        tmp_path: The scratch directory.
        monkeypatch: To point GITHUB_OUTPUT at a file.
        **args: Command-line options, without their dashes.

    Returns:
        The outputs.
    """
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    argv = ["plan", "--out", str(tmp_path / "plan")]
    for key, value in args.items():
        argv += [f"--{key.replace('_', '-')}", value]
    assert CHOOSER.main(argv) == 0
    return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())


def test_a_crash_runs_the_whole_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The chooser failing is no plan of zero tests: it plans everything."""

    def crash(*_: object, **__: object) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr(CHOOSER, "choose", crash)
    monkeypatch.setattr(CHOOSER, "read_diff", lambda base, head: [])
    monkeypatch.setattr(CHOOSER, "build_index", lambda root: dict(INDEX))
    outputs = _plan(tmp_path, monkeypatch, base="a", head="b")
    assert outputs["mode"] == "whole"
    assert outputs["line"] == "whole suite: the chooser failed (RuntimeError: boom)"
    assert json.loads(outputs["shards"]) != ["none"]


def test_an_unreadable_diff_runs_the_whole_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A base that is not in the clone is a git failure, and a git failure runs everything."""
    monkeypatch.setattr(CHOOSER, "build_index", lambda root: dict(INDEX))
    outputs = _plan(tmp_path, monkeypatch, base="0" * 40, head="1" * 40)
    assert outputs["mode"] == "whole"
    assert outputs["line"].startswith("whole suite: the chooser failed (CalledProcessError")


def test_an_index_that_cannot_be_built_still_runs_the_whole_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When even the split fails, one shard runs `tests/` as `pytest tests/` would."""

    def crash(root: Path) -> dict[str, object]:
        raise OSError("unreadable")

    monkeypatch.setattr(CHOOSER, "build_index", crash)
    monkeypatch.setattr(CHOOSER, "index_paths", crash)
    outputs = _plan(tmp_path, monkeypatch, base="a", head="b")
    assert outputs["mode"] == "whole" and json.loads(outputs["shards"]) == ["1"]
    assert (tmp_path / "plan" / "shard-1.txt").read_text(encoding="utf-8") == "tests/\n"


def test_a_related_plan_writes_its_shard_and_the_matrix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The step outputs carry the mode, the one line and the matrix; the shard lists the files."""
    monkeypatch.setattr(CHOOSER, "build_index", lambda root: dict(INDEX))
    monkeypatch.setattr(CHOOSER, "read_diff", lambda base, head: [Change("M", "tests/test_root_file.py")])
    outputs = _plan(tmp_path, monkeypatch, base="a", head="b")
    assert outputs["mode"] == "related" and json.loads(outputs["shards"]) == ["1"]
    assert outputs["line"].endswith("because tests/test_root_file.py")
    listed = (tmp_path / "plan" / "shard-1.txt").read_text(encoding="utf-8").splitlines()
    assert set(listed) == {"tests/test_root_file.py", *PINS}


# ── The index ─────────────────────────────────────────────────────────────────


def _write(root: Path, files: dict[str, str]) -> None:
    """Write a small tree.

    Args:
        root: Where.
        files: Path to content.
    """
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content, encoding="utf-8")


def test_the_index_reads_imports_conftests_helpers_and_patch_targets(tmp_path: Path) -> None:
    """What a test file reaches: its imports, its folder conftests, its helpers, its string targets."""
    _write(
        tmp_path,
        {
            "tests/conftest.py": "import personalscraper.i18n\n",
            "tests/a/conftest.py": "from personalscraper.app.store import repo\n",
            "tests/_doubles/disk.py": "from personalscraper import dispatch\n",
            "tests/a/test_one.py": (
                '"""Mentions personalscraper.verify in a docstring only."""\n'
                "from tests._doubles.disk import thing\n"
                "def test_x(monkeypatch):\n"
                '    monkeypatch.setattr("personalscraper.scraper.x.y", 1)\n'
                '    open("webui/design/x")\n'
            ),
            "tests/a/helper.py": "import personalscraper.sorter\n",
            "tests/.hidden/test_skipped.py": "",
        },
    )
    index = CHOOSER.build_index(tmp_path)
    assert list(index) == ["tests/a/test_one.py"]
    one = index["tests/a/test_one.py"]
    assert one.keys == {"app.store", "dispatch", "scraper"}
    assert "webui/design/x" in one.strings
    assert not any("verify" in text for text in one.strings)


def test_the_real_tree_indexes_every_test_file_once() -> None:
    """The whole-suite units cover each test file of the repository exactly once."""
    index = CHOOSER.build_index(ROOT)
    weights = CHOOSER._weights(index, {})
    units = CHOOSER.whole_units(weights, CHOOSER.WHOLE_SHARDS)
    for path in index:
        owners = [unit for unit in units if path == unit or (unit.endswith("/") and path.startswith(unit))]
        assert len(owners) == 1, (path, owners)


# ── Shards ────────────────────────────────────────────────────────────────────


def test_the_split_is_balanced_disjoint_and_complete() -> None:
    """Longest first into the lightest shard."""
    weights = {"a": 9.0, "b": 7.0, "c": 5.0, "d": 4.0, "e": 3.0, "f": 2.0}
    shards = CHOOSER.split(weights, 3)
    assert sorted(unit for shard in shards for unit in shard) == sorted(weights)
    totals = sorted(sum(weights[unit] for unit in shard) for shard in shards)
    assert totals == [9.0, 10.0, 11.0]


def test_a_heavy_folder_is_opened_so_the_whole_suite_balances() -> None:
    """A folder heavier than half a shard is split into its own entries."""
    weights = {"tests/unit/app/test_a.py": 50.0, "tests/unit/app/test_b.py": 50.0, "tests/unit/test_c.py": 10.0}
    weights |= {f"tests/small{n}/test_x.py": 10.0 for n in range(4)}
    units = CHOOSER.whole_units(weights, 2)
    assert units == {
        "tests/unit/app/test_a.py": 50.0,
        "tests/unit/app/test_b.py": 50.0,
        "tests/unit/test_c.py": 10.0,
        **{f"tests/small{n}/": 10.0 for n in range(4)},
    }


def test_the_whole_suite_is_split_into_every_shard() -> None:
    """The whole suite is split as many ways as the constant says."""
    index = {f"tests/f{n}/test_x.py": _file() for n in range(10)}
    shards = CHOOSER.shards_for(CHOOSER.Plan("whole", "push"), index, {})
    assert len(shards) == CHOOSER.WHOLE_SHARDS


def test_a_long_related_run_is_split_too() -> None:
    """A related selection measured above a shard's length runs in several."""
    index = {f"tests/f{n}/test_x.py": _file() for n in range(6)}
    plan = CHOOSER.Plan("related", "x", sorted(index))
    durations = dict.fromkeys(index, CHOOSER.SHARD_SECONDS / 2)
    assert len(CHOOSER.shards_for(plan, index, durations)) == 3
    assert len(CHOOSER.shards_for(plan, index, dict.fromkeys(index, 1.0))) == 1


def test_a_browser_test_makes_no_shard_of_its_own() -> None:
    """A night measures it, its own job runs it: a shard that held it alone ran no test, which pytest ends in error."""
    browser = "tests/app_e2e/test_screens_hold_still.py"
    index = {browser: _file(), "tests/a/test_one.py": _file()}
    durations = {browser: 10 * CHOOSER.SHARD_SECONDS, "tests/a/test_one.py": 1.0}
    assert CHOOSER.shards_for(CHOOSER.Plan("related", "x", sorted(index)), index, durations) == [
        ["tests/a/test_one.py"]
    ]
    assert CHOOSER.shards_for(CHOOSER.Plan("related", "x", [browser]), index, durations) == []
    assert browser not in sum(CHOOSER.shards_for(CHOOSER.Plan("whole", "push"), index, durations), [])


def test_the_durations_table_is_read_from_junit_reports(tmp_path: Path) -> None:
    """Seconds per file, summed over its cases, the file found from the dotted class name."""
    _write(tmp_path, {"tests/a/test_one.py": "", "tests/test_two.py": ""})
    report = tmp_path / "junit.xml"
    report.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="tests.a.test_one.TestX" name="t1" time="1.5"/>'
        '<testcase classname="tests.a.test_one" name="t2" time="0.25"/>'
        '<testcase classname="tests.test_two" name="t3" time="2"/>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert CHOOSER.junit_durations([report], tmp_path) == {"tests/a/test_one.py": 1.75, "tests/test_two.py": 2.0}


# ── The destroying modules ────────────────────────────────────────────────────

# The calls that delete, move over or replace a file, the torrent deletion with its data, and
# the emptying of a Plex section's trash.
DESTROYING_CALL = re.compile(
    r"\.unlink\(|os\.remove\(|shutil\.rmtree\(|\.rmdir\(|os\.replace\(|\.rename\(|shutil\.move\("
    r"|deleteFiles|delete_files|delete-local-data|delete_local_data|empty_trash|emptyTrash"
)


def _destroying_files() -> set[str]:
    """Every file of `personalscraper/` holding a destroying call.

    Returns:
        Repository-relative paths.
    """
    found = set()
    for path in (ROOT / "personalscraper").rglob("*.py"):
        if DESTROYING_CALL.search(path.read_text(encoding="utf-8")):
            found.add(path.relative_to(ROOT).as_posix())
    return found


def test_every_destroying_module_is_classified() -> None:
    """A destroying call written somewhere new forces its author to say what it destroys.

    Either the module forces the whole suite (DESTROYING, or already FAIL_CLOSED), or LEFT_OUT
    says why it destroys nothing that matters (its own temp file, a marker, a sentinel).
    """
    unclassified = sorted(
        path
        for path in _destroying_files()
        if not CHOOSER._covered(path, CHOOSER.DESTROYING)
        and not CHOOSER._covered(path, CHOOSER.FAIL_CLOSED)
        and path not in CHOOSER.LEFT_OUT
        and CHOOSER._package_key(path) is not None
    )
    assert not unclassified, (
        "these modules delete, move or replace files and are in no list of scripts/choose-tests.py: "
        f"{unclassified}. Add each to DESTROYING (touched ⇒ whole suite) or to LEFT_OUT with its reason."
    )


def test_every_listed_destroying_path_exists_and_still_destroys() -> None:
    """A renamed module cannot silently empty the list; a cleaned one leaves it."""
    for entry in CHOOSER.DESTROYING:
        assert (ROOT / entry).exists(), entry
    destroying = _destroying_files()
    for path, reason in CHOOSER.LEFT_OUT.items():
        assert reason.strip(), path
        assert path in destroying, f"{path} holds no destroying call any more: remove it from LEFT_OUT"


def test_the_script_runs_under_the_runners_bare_python(tmp_path: Path) -> None:
    """The `test-plan` job runs it with the runner's python3, before any install: stdlib only."""
    done = subprocess.run(
        ["python3", "-I", str(SCRIPT), "plan", "--out", str(tmp_path), "--event", "push"],
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("whole suite: a push event runs the whole suite")
    plan = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert plan["mode"] == "whole" and len(plan["shards"]) == CHOOSER.WHOLE_SHARDS


def test_main_plan_writes_the_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`plan` on a push writes every shard and the step outputs."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert CHOOSER.main(["plan", "--out", str(tmp_path / "plan"), "--event", "push"]) == 0
    assert sorted(path.name for path in (tmp_path / "plan").iterdir()) == [
        "plan.json",
        *(f"shard-{number}.txt" for number in range(1, CHOOSER.WHOLE_SHARDS + 1)),
    ]
    assert "mode=whole\n" in output.read_text(encoding="utf-8")


def test_the_durations_of_several_runs_are_averaged(tmp_path: Path) -> None:
    """One slow runner does not weigh a file twice; a file only one run knows keeps its own time."""
    case = '<testcase classname="tests.scripts.{}" name="{}" time="{}"/>'
    reports = []
    for number, cases in enumerate(
        (
            [("test_choose_tests", "a", 1), ("test_choose_tests", "b", 1)],
            [("test_choose_tests", "a", 4), ("test_choose_tests", "b", 2), ("test_ci_label_proof", "c", 5)],
        )
    ):
        reports.append(tmp_path / f"junit-{number}.xml")
        reports[-1].write_text(
            "<testsuites><testsuite>" + "".join(case.format(*one) for one in cases) + "</testsuite></testsuites>",
            encoding="utf-8",
        )
    assert CHOOSER.junit_durations(reports) == {
        "tests/scripts/test_choose_tests.py": 4.0,
        "tests/scripts/test_ci_label_proof.py": 5.0,
    }


def test_main_durations_writes_the_table(tmp_path: Path) -> None:
    """`durations` sums a junit report into the table."""
    report = tmp_path / "junit.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.scripts.test_choose_tests" name="a" time="1.5"/>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    table = tmp_path / "durations.json"
    assert CHOOSER.main(["durations", "--out", str(table), "--source", "run 1", str(report)]) == 0
    assert json.loads(table.read_text(encoding="utf-8")) == {
        "files": {"tests/scripts/test_choose_tests.py": 1.5},
        "source": "run 1",
    }


# ── The auditor's corrections ─────────────────────────────────────────────────
@pytest.mark.parametrize(
    "path",
    [
        pytest.param("tests/fixtures/dev_lots/PLAN.md", id="markdown-in-fixtures"),
        pytest.param(".github/PULL_REQUEST_TEMPLATE.md", id="markdown-in-github"),
        pytest.param("personalscraper/dispatch/README.md", id="markdown-in-a-destroying-package"),
    ],
)
def test_a_markdown_file_under_a_forced_folder_runs_the_whole_suite(path: str) -> None:
    """The lists are asked before the documentation rule: a fixture's PLAN.md is data."""
    plan = CHOOSER.choose([CHOOSER.Change("M", path)], INDEX)
    assert plan.mode == "whole" and path in plan.reason


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    """A repository holding the given files.

    Args:
        tmp_path: Where.
        files: Path to content.

    Returns:
        The root.
    """
    for name, text in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def test_a_relative_import_of_a_sibling_helper_is_followed(tmp_path: Path) -> None:
    """`from .helpers import x` and `from . import shared` reach what those helpers import."""
    root = _tree(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/app/__init__.py": "",
            "tests/app/helpers.py": "from personalscraper.dispatch import mover\n",
            "tests/app/shared.py": "import personalscraper.scraper\n",
            "tests/app/test_one.py": "from .helpers import build\n",
            "tests/app/test_two.py": "from . import shared\n",
        },
    )
    index = CHOOSER.build_index(root)
    assert index["tests/app/test_one.py"].keys == {"dispatch"}
    assert index["tests/app/test_two.py"].keys == {"scraper"}


def test_a_test_file_that_does_not_parse_refuses_the_index(tmp_path: Path) -> None:
    """A file read as reaching nothing would hide its selection: the index refuses it."""
    root = _tree(tmp_path, {"tests/test_broken.py": "def (:\n", "tests/test_fine.py": "x = 1\n"})
    with pytest.raises(ValueError, match="tests/test_broken.py does not parse"):
        CHOOSER.build_index(root)
    assert set(CHOOSER.build_index(root, strict=False)) == {"tests/test_broken.py", "tests/test_fine.py"}


def test_an_unparsable_test_file_plans_the_whole_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Through `plan`: the chooser fails closed, and the split still has every shard."""
    real = CHOOSER.build_index

    def broken(root: Path = CHOOSER.ROOT, *, strict: bool = True) -> dict:
        if strict:
            raise ValueError("tests/test_broken.py does not parse or cannot be read")
        return real(root, strict=False)

    monkeypatch.setattr(CHOOSER, "build_index", broken)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    assert CHOOSER.main(["plan", "--out", str(tmp_path), "--event", "pull_request", "--base", "a", "--head", "b"]) == 0
    record = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert record["mode"] == "whole" and "does not parse" in record["line"]
    assert len(record["shards"]) == CHOOSER.WHOLE_SHARDS


@pytest.mark.parametrize("value", ["true", "TRUE", " true "])
def test_the_repository_switch_runs_the_whole_suite_everywhere(value: str) -> None:
    """`CI_WHOLE_SUITE=true` overrides every narrowing, without a pull request."""
    plan = CHOOSER.choose([CHOOSER.Change("M", "README.md")], INDEX, switch=value)
    assert plan.mode == "whole" and "CI_WHOLE_SUITE" in plan.reason


def test_the_switch_off_leaves_the_map_alone() -> None:
    """Unset or anything but `true`: the map decides."""
    for value in ("", "false", "0"):
        assert CHOOSER.choose([CHOOSER.Change("M", "README.md")], INDEX, switch=value).mode == "none"


def test_the_switch_reaches_the_plan_through_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`plan` reads the variable ci.yml passes from the repository's variables."""
    monkeypatch.setenv("CI_WHOLE_SUITE", "true")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(CHOOSER, "read_diff", lambda base, head, root=CHOOSER.ROOT: [CHOOSER.Change("M", "README.md")])
    assert CHOOSER.main(["plan", "--out", str(tmp_path), "--base", "a", "--head", "b"]) == 0
    assert "CI_WHOLE_SUITE is true" in json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))["line"]


def test_a_touched_helper_selects_its_importers_in_other_folders(tmp_path: Path) -> None:
    """A helper of tests/e2e imported by tests/integration selects that importer too."""
    root = _tree(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/e2e/__init__.py": "",
            "tests/e2e/_e2e_helpers.py": "VALUE = 1\n",
            "tests/e2e/test_flow.py": "x = 1\n",
            "tests/integration/__init__.py": "",
            "tests/integration/test_uses.py": "from tests.e2e._e2e_helpers import VALUE\n",
            "tests/integration/test_other.py": "x = 1\n",
            "tests/unit/__init__.py": "",
            "tests/unit/helpers.py": "from tests.e2e import _e2e_helpers\n",
            "tests/unit/test_through.py": "from .helpers import _e2e_helpers\n",
        },
    )
    index = CHOOSER.build_index(root)
    plan = CHOOSER.choose([CHOOSER.Change("M", "tests/e2e/_e2e_helpers.py")], index)
    assert {"tests/e2e/test_flow.py", "tests/integration/test_uses.py", "tests/unit/test_through.py"} <= set(plan.files)
    assert "tests/integration/test_other.py" not in plan.files


def test_the_committed_durations_table_reads() -> None:
    """The table the split balances on parses, and names files that exist."""
    table = CHOOSER.load_durations()
    assert table, "scripts/test-durations.json is missing or unreadable"
    assert all((ROOT / path).is_file() for path in list(table)[:50])


# ── Near: the few tests of a diff, for a machine that runs no more ────────────


def test_near_takes_the_changed_tests_and_the_direct_importers_of_each_changed_module() -> None:
    """A changed test is taken, and a test importing the module; a neighbour of the package is not."""
    imports = {
        "tests/indexer/test_walk.py": {"personalscraper.indexer.walk"},
        "tests/indexer/test_other.py": {"personalscraper.indexer.other"},
        "tests/indexer/test_changed.py": set(),
    }
    changes = [Change("M", "personalscraper/indexer/walk.py"), Change("A", "tests/indexer/test_changed.py")]
    found, left = CHOOSER.near(changes, imports)
    assert found == ["tests/indexer/test_changed.py", "tests/indexer/test_walk.py"]
    assert left == {}


def test_near_takes_the_namesake_test_of_a_changed_tool() -> None:
    """A script is loaded by its path: its test is found by its name."""
    imports = {"tests/scripts/test_check_no_french.py": set(), "tests/scripts/test_other.py": set()}
    found, _ = CHOOSER.near([Change("M", "scripts/check-no-french.py")], imports)
    assert found == ["tests/scripts/test_check_no_french.py"]


def test_near_keeps_the_namesake_of_a_module_many_tests_import_and_counts_the_rest() -> None:
    """Past the cap, only the tests named after the module are run; the others are counted for the CI."""
    imports = {f"tests/a/test_{n}.py": {"personalscraper.indexer.walk"} for n in range(CHOOSER.NEAR_CAP)}
    imports["tests/a/test_walk_of_a_disk.py"] = {"personalscraper.indexer.walk"}
    found, left = CHOOSER.near([Change("M", "personalscraper/indexer/walk.py")], imports)
    assert found == ["tests/a/test_walk_of_a_disk.py"]
    assert left == {"personalscraper.indexer.walk": CHOOSER.NEAR_CAP}


def test_the_plan_says_how_many_test_files_have_no_measured_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A table gone stale unbalances the shards without a word: past a tenth unmeasured, a CI warning."""
    monkeypatch.setattr(CHOOSER, "index_paths", lambda root: dict(INDEX))
    monkeypatch.setattr(CHOOSER, "load_durations", lambda: {})
    _plan(tmp_path, monkeypatch, event="push")
    assert f"::warning::{len(INDEX)} of {len(INDEX)} test files have no measured time" in capsys.readouterr().out


# ── The nights' seconds ───────────────────────────────────────────────────────


def _report(path: Path, *cases: tuple[str, str, float]) -> Path:
    """A junit report.

    Args:
        path: Where to write it.
        *cases: (class name, test name, seconds).

    Returns:
        The path.
    """
    body = "".join(f'<testcase classname="{c}" name="{n}" time="{t}"/>' for c, n, t in cases)
    path.write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>", encoding="utf-8")
    return path


def test_a_night_keeps_five_nights_and_is_red_for_an_unlisted_test_over_a_minute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Five nights per file are kept; slow tests and doubled files are said; the list excuses one."""
    history = tmp_path / "test-times.json"
    history.write_text(json.dumps({"files": {"tests/scripts/test_choose_tests.py": [20.0] * 5}}), encoding="utf-8")
    name = "tests.scripts.test_choose_tests"
    report = _report(tmp_path / "junit.xml", (name, "test_a", 70), (name + ".TestIt", "test_b", 31))
    listed = tmp_path / "slow-tests.json"
    listed.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(CHOOSER, "SLOW_TESTS", listed)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    argv = ["times", "--history", str(history), str(report), str(tmp_path / "missing.xml")]

    assert CHOOSER.main([*argv[:3], "--warn", *argv[3:]]) == 0
    assert json.loads(history.read_text())["files"]["tests/scripts/test_choose_tests.py"] == [20.0] * 5
    assert CHOOSER.main(argv) == 1
    said = summary.read_text(encoding="utf-8")
    assert "slow test: tests/scripts/test_choose_tests.py::test_a took 70 s" in said
    assert "tests/scripts/test_choose_tests.py::TestIt::test_b took 31 s" in said
    assert "slower file: tests/scripts/test_choose_tests.py took 101 s, its mean was 20 s" in said
    assert "TOO SLOW: tests/scripts/test_choose_tests.py::test_a" in capsys.readouterr().out
    assert json.loads(history.read_text())["files"]["tests/scripts/test_choose_tests.py"] == [20.0] * 4 + [101.0]
    listed.write_text(json.dumps({"tests/scripts/test_choose_tests.py::test_a": "a real disk"}), encoding="utf-8")
    assert CHOOSER.main(argv) == 0


def test_the_plan_deals_the_files_on_the_nights_mean_the_table_being_the_fallback(tmp_path: Path) -> None:
    """A measured file weighs its mean; another keeps the committed time; no history, the table alone."""
    history = tmp_path / "test-times.json"
    history.write_text(json.dumps({"files": {"tests/a.py": [10.0, 20.0], "tests/b.py": []}}), encoding="utf-8")
    table = CHOOSER.load_durations()
    assert CHOOSER.measured_durations(str(history)) == {**table, "tests/a.py": 15.0}
    assert CHOOSER.measured_durations("") == table
    history.write_text("not json", encoding="utf-8")
    assert CHOOSER.measured_durations(str(history)) == table


def test_a_whole_plan_reads_no_test_file_and_no_diff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a narrowed plan reads imports: a whole one needs the names of the test files alone."""

    def refused(*args: object, **kwargs: object) -> None:
        raise AssertionError("a whole plan read the test files")

    monkeypatch.setattr(CHOOSER, "build_index", refused)
    monkeypatch.setattr(CHOOSER, "read_diff", refused)
    assert CHOOSER.main(["plan", "--out", str(tmp_path), "--event", "schedule"]) == 0
    record = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert record["mode"] == "whole" and "schedule" in record["line"]
    assert len(record["shards"]) == CHOOSER.WHOLE_SHARDS
    assert not any("failed" in path for path in record["line"].split())
