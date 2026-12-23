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


def test_the_whole_suite_is_four_shards() -> None:
    """The develop split (the auditor, 2026-12-23)."""
    index = {f"tests/f{n}/test_x.py": _file() for n in range(10)}
    shards = CHOOSER.shards_for(CHOOSER.Plan("whole", "push"), index, {})
    assert len(shards) == 4


def test_a_long_related_run_is_split_too() -> None:
    """A related selection measured above a shard's length runs in several."""
    index = {f"tests/f{n}/test_x.py": _file() for n in range(6)}
    plan = CHOOSER.Plan("related", "x", sorted(index))
    durations = dict.fromkeys(index, CHOOSER.SHARD_SECONDS / 2)
    assert len(CHOOSER.shards_for(plan, index, durations)) == 3
    assert len(CHOOSER.shards_for(plan, index, dict.fromkeys(index, 1.0))) == 1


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
    assert plan["mode"] == "whole" and len(plan["shards"]) == 4


# ── A label event at a head that already has its run ──────────────────────────
HEAD = "c" * 40
REPO = "o/r"


def _whole_list(answer: dict, key: str) -> list:
    """The listing's entries (the fake API never pages).

    Args:
        answer: A listing.
        key: Its list's field.

    Returns:
        The entries.
    """
    return answer[key]


def _api(runs: list[dict], jobs: dict[int, list[dict]]) -> object:
    """A fake API reader over runs at HEAD and their jobs.

    Args:
        runs: The workflow runs.
        jobs: Each run's jobs.

    Returns:
        The reader.
    """

    def get(path: str) -> dict:
        if path.startswith(f"repos/{REPO}/actions/workflows/ci.yml/runs?head_sha={HEAD}"):
            return {"workflow_runs": runs}
        run = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": jobs[run]}

    return get


def _run(number: int, status: str = "completed", conclusion: str | None = "success") -> dict:
    """A workflow run at HEAD.

    Args:
        number: Its id.
        status: Its status.
        conclusion: Its conclusion.

    Returns:
        The run.
    """
    return {"id": number, "head_sha": HEAD, "status": status, "conclusion": conclusion, "html_url": f"u/{number}"}


def _jobs(mode: str | None, test: str | None = "success") -> list[dict]:
    """The jobs of a run whose test-plan recorded `mode` and whose `test` concluded `test`.

    Args:
        mode: The recorded plan mode, or None for none recorded.
        test: The `test` job's conclusion (None while it runs).

    Returns:
        The jobs.
    """
    steps = [{"name": f"Plan mode {mode}", "conclusion": "success"}] if mode else []
    return [
        {"name": "test-plan", "conclusion": "success", "steps": steps},
        {"name": "test", "conclusion": test, "status": "completed" if test else "in_progress"},
    ]


@pytest.mark.parametrize(
    ("earlier", "jobs", "mode", "relied"),
    [
        pytest.param(_run(1), _jobs("related"), "related", True, id="same-plan-passed"),
        pytest.param(_run(1, "in_progress", None), _jobs("whole", None), "related", True, id="wider-plan-running"),
        pytest.param(_run(1), _jobs("whole"), "whole", True, id="whole-already-run"),
        pytest.param(_run(1), _jobs("related"), "whole", False, id="full-suite-label-widens"),
        pytest.param(_run(1, "completed", "failure"), _jobs("related", "failure"), "related", False, id="earlier-red"),
        pytest.param(_run(1), _jobs("relied"), "related", False, id="earlier-itself-relied"),
        pytest.param(_run(1), _jobs(None), "related", False, id="no-mode-recorded"),
        pytest.param(_run(1, "in_progress", None), _jobs("related", "failure"), "related", False, id="test-went-red"),
    ],
)
def test_a_label_event_relies_only_on_an_earlier_run_that_covers_it(
    earlier: dict, jobs: list[dict], mode: str, relied: bool
) -> None:
    """Passed or running, with the same or a wider plan: the label runs no test again."""
    get = _api([earlier, _run(2, "in_progress", None)], {1: jobs})
    found = CHOOSER.covering_run(get, _whole_list, REPO, HEAD, 2, mode)
    assert (found is not None) == relied


def test_two_label_events_at_once_never_rely_on_each_other() -> None:
    """Only an EARLIER run counts: the later of two simultaneous label runs is no proof for the first."""
    get = _api([_run(1, "in_progress", None), _run(2, "in_progress", None)], {2: _jobs("whole", None)})
    assert CHOOSER.covering_run(get, _whole_list, REPO, HEAD, 1, "related") is None


def test_a_listing_without_this_run_is_a_doubt() -> None:
    """A stale listing could miss a newer red: it raises, and the caller runs the tests."""
    with pytest.raises(ValueError):
        CHOOSER.covering_run(_api([_run(1)], {1: _jobs("whole")}), _whole_list, REPO, HEAD, 2, "related")


def _args(**values: str) -> object:
    """The `plan` command line a label event passes.

    Args:
        **values: Overrides.

    Returns:
        The namespace.
    """
    import argparse

    base = {"action": "labeled", "repository": REPO, "head": HEAD, "run_id": "2", "attempt": "1"}
    return argparse.Namespace(**(base | values))


def test_a_covered_label_event_plans_reliance_on_the_earlier_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """The plan names the run it mirrors, and runs no shard."""
    monkeypatch.setattr(CHOOSER, "_api", lambda: (None, _whole_list))
    get = _api([_run(1), _run(2, "in_progress", None)], {1: _jobs("whole")})
    plan = CHOOSER.rely_on_earlier_run(CHOOSER.Plan("related", "x", ["tests/a/test_b.py"]), _args(), get)
    assert plan.mode == "relied" and plan.relied_run == "1"
    assert plan.line().startswith("relied: run 1 at this head")
    assert CHOOSER.shards_for(plan, INDEX, {}) == []


@pytest.mark.parametrize(
    "args",
    [
        pytest.param({"action": "synchronize"}, id="not-a-label-event"),
        pytest.param({"attempt": "2"}, id="a-re-run"),
    ],
)
def test_only_a_first_attempt_label_event_looks_for_an_earlier_run(args: dict) -> None:
    """A push replays its plan; « re-run all jobs » asks for a real run."""

    def get(path: str) -> dict:
        raise AssertionError("no API read expected")

    plan = CHOOSER.Plan("related", "x", ["tests/a/test_b.py"])
    assert CHOOSER.rely_on_earlier_run(plan, _args(**args), get) is plan


def test_an_unreadable_api_runs_the_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any doubt keeps the plan."""
    monkeypatch.setattr(CHOOSER, "_api", lambda: (None, _whole_list))

    def get(path: str) -> dict:
        raise OSError("down")

    plan = CHOOSER.Plan("whole", "x")
    assert CHOOSER.rely_on_earlier_run(plan, _args(), get) is plan


def _waiting(answers: list[object]) -> tuple[object, list[float]]:
    """A fake reader answering the relied run's jobs in turn, and the sleeps it saw.

    Args:
        answers: Each read's `test` job, or an exception to raise.

    Returns:
        (get, sleeps).
    """
    queue = list(answers)

    def get(path: str) -> dict:
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return {"jobs": [answer]}

    return get, []


@pytest.mark.parametrize(
    ("answers", "code"),
    [
        pytest.param(
            [
                {"name": "test", "status": "in_progress"},
                {"name": "test", "status": "completed", "conclusion": "success"},
            ],
            0,
            id="mirrors-a-pass",
        ),
        pytest.param([{"name": "test", "status": "completed", "conclusion": "failure"}], 1, id="mirrors-a-red"),
        pytest.param([{"name": "test", "status": "completed", "conclusion": "cancelled"}], 1, id="cancelled-is-red"),
        pytest.param([OSError("down")], 1, id="unreadable-is-red"),
        pytest.param([{"name": "test", "status": "in_progress"}], 1, id="never-finishing-is-red"),
    ],
)
def test_the_label_run_mirrors_the_relied_runs_test(answers: list[object], code: int) -> None:
    """Its `test` is the relied run's verdict; anything but a pass is red."""
    get, sleeps = _waiting(answers)
    clock = iter(range(0, 100000, 30))
    assert CHOOSER.wait_for(get, REPO, "1", sleep=sleeps.append, clock=lambda: next(clock), limit=600) == code


# ── The command line, end to end ───────────────────────────────────────────────
def test_main_wait_mirrors_the_relied_runs_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """`wait --run <id>` reads that run's jobs and exits with its `test` verdict."""
    asked: list[str] = []

    def get(path: str) -> dict:
        asked.append(path)
        return {"jobs": [{"name": "test", "status": "completed", "conclusion": "success"}]}

    monkeypatch.setattr(CHOOSER, "_api", lambda: (get, _whole_list))
    assert CHOOSER.main(["wait", "--run", "1", "--repository", REPO]) == 0
    assert asked == [f"repos/{REPO}/actions/runs/1/jobs?filter=latest&per_page=100"]


def test_main_wait_is_red_on_a_red_relied_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """A red relied `test` exits 1 through the command line too."""
    answer = {"jobs": [{"name": "test", "status": "completed", "conclusion": "failure"}]}
    monkeypatch.setattr(CHOOSER, "_api", lambda: (lambda path: answer, _whole_list))
    assert CHOOSER.main(["wait", "--run", "1", "--repository", REPO]) == 1


def test_main_plan_writes_the_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`plan` on a push writes four shards and the step outputs."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert CHOOSER.main(["plan", "--out", str(tmp_path / "plan"), "--event", "push"]) == 0
    assert sorted(path.name for path in (tmp_path / "plan").iterdir()) == [
        "plan.json",
        "shard-1.txt",
        "shard-2.txt",
        "shard-3.txt",
        "shard-4.txt",
    ]
    assert "mode=whole\n" in output.read_text(encoding="utf-8")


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
    """Through `plan`: the chooser fails closed, and the split still has the four shards."""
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
    assert len(record["shards"]) == 4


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
