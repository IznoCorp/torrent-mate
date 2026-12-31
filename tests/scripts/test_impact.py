"""The test impact proofs: what is recorded of a run, and which files a mutation runs again.

A small project of its own is recorded once, by a real pytest under `-p scripts.impact_plugin`;
each mutation is then judged against that record. A mutation that turns a test red must select
that test's file: the run says which files are red, the store which files run again.
"""

from __future__ import annotations

import gzip
import json
import os
import runpy
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import impact
import pytest

ROOT = Path(__file__).resolve().parents[2]

PROJECT = {
    "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = [".", "scripts"]\n',
    "uv.lock": "version = 1\n",
    ".github/workflows/ci.yml": "name: CI\n",
    "personalscraper/__init__.py": "",
    "personalscraper/calc.py": '''"""Numbers."""

LIMIT = 3


def doubled(function):
    """Double what a function answers."""

    def wrapper():
        return function() * 2

    return wrapper


def add(value):
    """Add the limit."""
    return value + LIMIT


@doubled
def one():
    """One, doubled."""
    return 1


def never_called():
    """Nobody calls this."""
    return 41
''',
    "personalscraper/lazy.py": "def value():\n    return 7\n",
    "personalscraper/loader.py": ("def lazily():\n    from personalscraper.lazy import value\n\n    return value()\n"),
    "personalscraper/words.py": (
        "import functools\nimport json\nfrom pathlib import Path\n\n"
        "HERE = Path(__file__).parent\n\n\n"
        "def _read():\n    return json.loads((HERE / 'fr.json').read_text())\n\n\n"
        "@functools.cache\ndef catalogue():\n    return _read()\n"
    ),
    "personalscraper/fr.json": '{"hello": "bonjour"}\n',
    "personalscraper/store.py": (
        "import sqlite3\nfrom pathlib import Path\n\n\n"
        "def migrate():\n    db = sqlite3.connect(':memory:')\n"
        "    for script in sorted((Path(__file__).parent / 'migrations').glob('*.sql')):\n"
        "        db.executescript(script.read_text())\n"
        "    return [row[0] for row in db.execute('select name from sqlite_master order by name')]\n"
    ),
    "personalscraper/migrations/001.sql": "create table films (id integer);\n",
    "personalscraper/table.py": "def _build():\n    return {'size': 2}\n\n\nTABLE = _build()\n",
    "personalscraper/other.py": "def other():\n    return 'other'\n",
    "docs/guide.md": "# Guide\n",
    "scripts/tool.py": (
        '"""A tool run as a program."""\n\nfrom personalscraper.lazy import value\n\n\n'
        "def main():\n    print(value())\n\n\nif __name__ == '__main__':\n    main()\n"
    ),
    "tests/__init__.py": "",
    "tests/_helper.py": "def expected():\n    return 6\n",
    "tests/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef ten():\n    return 10\n",
    "tests/test_calc.py": (
        "from personalscraper.calc import add, one\nfrom tests._helper import expected\n\n\n"
        "def test_add(ten):\n    assert add(ten) == 13\n\n\n"
        "def test_one():\n    assert one() == 2\n\n\n"
        "def test_helper():\n    assert expected() == add(3)\n"
    ),
    "tests/test_lazy.py": (
        "from personalscraper.loader import lazily\n\n\ndef test_lazily():\n    assert lazily() == 7\n"
    ),
    "tests/test_patched.py": (
        "from personalscraper.other import other\n\n\n"
        "def test_patched(monkeypatch):\n"
        "    monkeypatch.setattr('personalscraper.lazy.value', lambda: 0)\n"
        "    assert other() == 'other'\n"
    ),
    "tests/test_words_first.py": (
        "from personalscraper.words import catalogue\n\n\n"
        "def test_first():\n    assert catalogue()['hello'] == 'bonjour'\n"
    ),
    "tests/test_words_second.py": (
        "from personalscraper.words import catalogue\n\n\n"
        "def test_second():\n    assert catalogue()['hello'] == 'bonjour'\n"
    ),
    "tests/test_store.py": (
        "from personalscraper.store import migrate\n\n\ndef test_migrate():\n    assert migrate() == ['films']\n"
    ),
    "tests/test_table.py": (
        "from personalscraper.table import TABLE\n\n\ndef test_size():\n    assert TABLE['size'] == 2\n"
    ),
    "tests/test_table_again.py": (
        "from personalscraper.table import TABLE\n\n\ndef test_size_again():\n    assert TABLE['size'] == 2\n"
    ),
    "tests/test_docs.py": (
        "from pathlib import Path\n\n\n"
        "def test_docs():\n    assert [p.name for p in Path('docs').glob('*.md')] == ['guide.md']\n"
    ),
    "tests/test_exists.py": (
        "from pathlib import Path\n\n\ndef test_absent():\n    assert not Path('docs/absent.txt').exists()\n"
    ),
    "tests/test_child.py": (
        "import subprocess\nimport sys\n\n\n"
        "def test_tool():\n"
        "    env = {**__import__('os').environ}\n"
        "    env['PYTHONPATH'] += ':.'\n"
        "    done = subprocess.run([sys.executable, 'scripts/tool.py'], capture_output=True, text=True, env=env)\n"
        "    assert done.stdout == '7\\n', done.stderr\n"
    ),
    "tests/test_opaque.py": (
        "import subprocess\n\n\ndef test_shell():\n    subprocess.run(['sh', '-c', 'cat docs/guide.md'], check=True)\n"
    ),
}


def write(root: Path, files: dict[str, str]) -> None:
    """Write a project.

    Args:
        root: Where.
        files: Path to content.
    """
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def environment() -> dict[str, str]:
    """The environment the project's runs have: this one, without this run's pytest and the CI.

    Returns:
        The variables.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    env.pop("GITHUB_ACTIONS", None)
    return env


def run_pytest(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the project's tests in a process of their own.

    Args:
        root: The project.
        *arguments: pytest's.

    Returns:
        The process.
    """
    env = environment()
    return subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", *arguments],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def record(root: Path, *arguments: str) -> dict[str, object]:
    """Record a run of the project.

    Args:
        root: The project.
        *arguments: More of pytest's.

    Returns:
        The fragment.
    """
    target = root / "impact-fragment.json.gz"
    done = run_pytest(root, "-p", "scripts.impact_plugin", "--impact-record", str(target), *arguments)
    assert done.returncode in (0, 1), done.stdout + done.stderr
    with gzip.open(target, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def project_at(root: Path) -> None:
    """Make the fake project, with this checkout's recorder.

    Args:
        root: Where.
    """
    write(root, PROJECT)
    for name in ("impact.py", "impact_plugin.py", "impact_recorder.py"):
        shutil.copy(ROOT / "scripts" / name, root / "scripts" / name)
    shutil.copytree(ROOT / "tests" / "_stay_home", root / "tests" / "_stay_home")


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, dict[str, object]]]:
    """The project and the record of one run of it.

    Args:
        tmp_path_factory: For the project.

    Yields:
        The project's folder and the store after its run.
    """
    root = tmp_path_factory.mktemp("project")
    project_at(root)
    # One process, so every file after the first finds the modules imported and the memos filled.
    fragment = record(root)
    assert fragment["passed"] is True
    tree = impact.Tree(root)
    store, missed = impact.merge(tree, None, [fragment], str(fragment["global"]))
    assert missed == []
    yield root, store


def selected(root: Path, store: dict[str, object]) -> set[str]:
    """The test files the store no longer proves.

    Args:
        root: The project.
        store: The store.

    Returns:
        Their names under `tests/`.
    """
    tree = impact.Tree(root)
    global_hash = tree.global_hash(environment())
    files = sorted(p.relative_to(root).as_posix() for p in (root / "tests").glob("test_*.py"))
    return {path.removeprefix("tests/") for path in files if impact.state(tree, store, path, global_hash) != "proved"}


ALL = {name.removeprefix("tests/") for name in PROJECT if name.startswith("tests/test_")}
#: Its reads are not known: it runs every time.
OPAQUE = {"test_opaque.py"}


def test_an_unchanged_project_proves_every_file_but_the_opaque_one(recorded: tuple[Path, dict]) -> None:
    """Nothing moved: every file is proved, save the one whose program is not followed."""
    root, store = recorded
    assert selected(root, store) == OPAQUE
    assert store["files"]["tests/test_opaque.py"]["opaque"] == ["starts sh -c cat docs/guide.md"]


def test_a_child_python_process_is_recorded_not_opaque(recorded: tuple[Path, dict]) -> None:
    """What a script started by a test executes is the test's input."""
    inputs = recorded[1]["files"]["tests/test_child.py"]["inputs"]
    assert "f:personalscraper/lazy.py::value" in inputs
    assert "f:scripts/tool.py::main" in inputs or "s:scripts/tool.py" in inputs


def test_a_value_memoised_for_one_file_is_an_input_of_the_next(recorded: tuple[Path, dict]) -> None:
    """A memo is emptied between files, so the second one computes and reads again."""
    for name in ("tests/test_words_first.py", "tests/test_words_second.py"):
        inputs = recorded[1]["files"][name]["inputs"]
        assert "s:personalscraper/fr.json" in inputs, name
        assert "f:personalscraper/words.py::_read" in inputs, name


def test_what_ran_at_a_modules_import_is_an_input_of_every_importer(recorded: tuple[Path, dict]) -> None:
    """A module is imported once by a worker: what its import ran joins every importer."""
    for name in ("tests/test_table.py", "tests/test_table_again.py"):
        assert "f:personalscraper/table.py::_build" in recorded[1]["files"][name]["inputs"], name


#: (the path, what it held, what it holds, the files that run again).
MUTATIONS = {
    "a function body executed": ("personalscraper/calc.py", "value + LIMIT", "value - LIMIT", {"test_calc.py"}),
    "a function body never executed": ("personalscraper/calc.py", "return 41", "return 42", set()),
    "a comment": ("personalscraper/calc.py", "# nothing", '"""Numbers."""\n# a comment', set()),
    "a constant": ("personalscraper/calc.py", "LIMIT = 3", "LIMIT = 4", {"test_calc.py"}),
    "a decorator": ("personalscraper/calc.py", "return function() * 2", "return function() * 3", {"test_calc.py"}),
    "a decorator removed": ("personalscraper/calc.py", "@doubled\ndef one", "def one", {"test_calc.py"}),
    "a function run at import": (
        "personalscraper/table.py",
        "{'size': 2}",
        "{'size': 3}",
        {"test_table.py", "test_table_again.py"},
    ),
    "a migration": (
        "personalscraper/migrations/001.sql",
        "create table films",
        "create table shows",
        {"test_store.py"},
    ),
    "a key of a data file": (
        "personalscraper/fr.json",
        "bonjour",
        "salut",
        {"test_words_first.py", "test_words_second.py"},
    ),
    "a memoised reader's callee": (
        "personalscraper/words.py",
        "return json.loads(",
        "return dict(x=1) or json.loads(",
        {"test_words_first.py", "test_words_second.py"},
    ),
    "a helper of tests": ("tests/_helper.py", "return 6", "return 7", {"test_calc.py"}),
    "a conftest": ("tests/conftest.py", "return 10", "return 11", ALL),
    "a monkeypatched target removed": (
        "personalscraper/lazy.py",
        "def value",
        "def renamed",
        {"test_patched.py", "test_lazy.py", "test_child.py"},
    ),
    "a lazily imported function": (
        "personalscraper/lazy.py",
        "return 7",
        "return 8",
        {"test_lazy.py", "test_child.py"},
    ),
    "the lock file": ("uv.lock", "version = 1", "version = 2", ALL),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_a_mutation_runs_again_what_used_it_and_every_test_it_breaks(
    name: str, recorded: tuple[Path, dict], tmp_path: Path
) -> None:
    """The table: the files selected are the expected ones, and every red file is among them."""
    source, store = recorded
    path, before, after, expected = MUTATIONS[name]
    root = tmp_path / "project"
    shutil.copytree(source, root)
    text = (root / path).read_text(encoding="utf-8")
    if name == "a comment":
        text = text.replace('"""Numbers."""', after)
    else:
        assert before in text
        text = text.replace(before, after)
    (root / path).write_text(text, encoding="utf-8")
    again = selected(root, store)
    assert again == expected | OPAQUE
    done = run_pytest(root, "-rf")
    said = [line for line in done.stdout.splitlines() if line.startswith(("FAILED", "ERROR"))]
    red = {line.split()[1].split("::")[0].removeprefix("tests/") for line in said}
    assert red <= again, done.stdout


@pytest.mark.parametrize(
    ("added", "expected"),
    [
        pytest.param("docs/second.md", {"test_docs.py"}, id="a file added to a listed folder"),
        pytest.param("docs/absent.txt", {"test_exists.py", "test_docs.py"}, id="a file whose absence was checked"),
        pytest.param("personalscraper/migrations/002.sql", {"test_store.py"}, id="a migration added"),
        pytest.param("tests/_unrelated.py", set(), id="a file nothing reads"),
    ],
)
def test_a_new_file_runs_again_what_listed_or_asked_for_it(
    added: str, expected: set[str], recorded: tuple[Path, dict], tmp_path: Path
) -> None:
    """A listing and an absence are inputs."""
    source, store = recorded
    root = tmp_path / "project"
    shutil.copytree(source, root)
    (root / added).write_text("create table extra (id integer);\n", encoding="utf-8")
    assert selected(root, store) == expected | OPAQUE


def test_a_program_found_in_the_path_is_not_taken_for_a_file_of_the_project(tmp_path: Path) -> None:
    """A bare program name is no path of the repository."""
    project_at(tmp_path)
    (tmp_path / "tests" / "test_tools.py").write_text(
        "import subprocess\n\n\ndef test_tool():\n    subprocess.run(['true'], check=True)\n", encoding="utf-8"
    )
    fragment = record(tmp_path)
    assert fragment["files"]["tests/test_tools.py"]["opaque"] == []


def test_a_memo_of_the_session_gives_each_file_what_computing_its_value_used(tmp_path: Path) -> None:
    """A memo kept across files says what computing its value used."""
    project_at(tmp_path)
    write(
        tmp_path,
        {
            "personalscraper/kept.py": "def compute():\n    return 5\n",
            "tests/_memo.py": (
                "from personalscraper.kept import compute\n"
                "from scripts.impact_recorder import computing, used\n\n"
                "KEPT = {}\n\n\n"
                "def value():\n"
                "    if 'k' not in KEPT:\n"
                "        with computing('kept', 'k'):\n"
                "            KEPT['k'] = compute()\n"
                "    used('kept', 'k')\n"
                "    return KEPT['k']\n"
            ),
            "tests/test_memo_a.py": "from tests._memo import value\n\n\ndef test_a():\n    assert value() == 5\n",
            "tests/test_memo_b.py": "from tests._memo import value\n\n\ndef test_b():\n    assert value() == 5\n",
        },
    )
    files = record(tmp_path)["files"]
    for name in ("tests/test_memo_a.py", "tests/test_memo_b.py"):
        assert "f:personalscraper/kept.py::compute" in files[name]["inputs"], name


def test_xdist_workers_give_the_same_proofs(tmp_path: Path) -> None:
    """Two workers, one record."""
    project_at(tmp_path)
    fragment = record(tmp_path, "-n", "2")
    files = fragment["files"]
    assert {name.removeprefix("tests/") for name in files} == ALL
    assert all(entry["green"] for entry in files.values())
    assert "s:personalscraper/fr.json" in files["tests/test_words_second.py"]["inputs"]
    assert files["tests/test_opaque.py"]["opaque"]
    # A worker is a process of its own, not a child of a test: what it does is not every file's.
    assert "s:personalscraper/fr.json" not in files["tests/test_calc.py"]["inputs"]
    assert files["tests/test_calc.py"]["opaque"] == []


def test_a_red_file_and_a_partial_run_prove_nothing(tmp_path: Path) -> None:
    """Only a whole file that passed is proved."""
    project_at(tmp_path)
    (tmp_path / "tests" / "_helper.py").write_text("def expected():\n    return 0\n", encoding="utf-8")
    fragment = record(tmp_path)
    assert fragment["files"]["tests/test_calc.py"]["green"] is False
    assert fragment["files"]["tests/test_table.py"]["green"] is True
    narrowed = record(tmp_path, "-k", "test_size")
    assert not any(entry["green"] for entry in narrowed["files"].values())
    named = record(tmp_path, "tests/test_calc.py::test_one")
    assert not any(entry["green"] for entry in named["files"].values())


def test_a_store_that_cannot_be_read_proves_nothing(tmp_path: Path) -> None:
    """Missing, broken or of another format: everything runs."""
    path = tmp_path / "store.json.gz"
    assert impact.load_store(path) is None
    path.write_bytes(b"not gzip")
    assert impact.load_store(path) is None
    with gzip.open(path, "wt") as handle:
        json.dump({"format": impact.FORMAT + 1, "global": "x", "keys": [], "files": {}}, handle)
    assert impact.load_store(path) is None
    write(tmp_path, {"tests/test_x.py": ""})
    assert impact.state(impact.Tree(tmp_path), None, "tests/test_x.py", "x") == "new"


def test_a_store_round_trips_and_a_red_file_that_held_a_proof_is_a_miss(tmp_path: Path) -> None:
    """Saved and read again; a red file that was proved is what the recorder missed."""
    write(tmp_path, {"tests/test_x.py": "1\n", "data.txt": "a"})
    tree = impact.Tree(tmp_path)
    inputs = {"s:data.txt": tree.hash("s:data.txt")}
    passed = {"tests/test_x.py": {"green": True, "opaque": [], "inputs": inputs}}
    green = {"global": "g", "passed": True, "files": passed}
    store, missed = impact.merge(tree, None, [green], "g")
    impact.save_store(tmp_path / "s.gz", store)
    loaded = impact.load_store(tmp_path / "s.gz")
    assert loaded == store and missed == []
    assert impact.state(tree, loaded, "tests/test_x.py", "g") == "proved"
    assert impact.state(tree, loaded, "tests/test_x.py", "other") == "changed"
    failed_job, _ = impact.merge(tree, None, [{**green, "passed": False}], "g")
    assert failed_job["files"] == {}
    red = {"global": "g", "passed": False, "files": {"tests/test_x.py": {"green": False, "opaque": [], "inputs": {}}}}
    after, missed = impact.merge(tree, loaded, [red], "g")
    assert missed == ["tests/test_x.py"] and after["files"] == {}
    foreign, _ = impact.merge(tree, None, [{**green, "global": "elsewhere"}], "g")
    assert foreign["files"] == {}


def test_a_night_keeps_its_seconds_and_names_what_became_slow(tmp_path: Path) -> None:
    """Times outlive the proofs; a slow test is named, and one past the limit needs a listed reason."""
    write(tmp_path, {"tests/test_x.py": ""})
    report = tmp_path / "junit.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_x" name="a" time="70"/>'
        '<testcase classname="tests.test_x.TestIt" name="b" time="31"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    tests = impact.read_junit([report, tmp_path / "missing.xml"], tmp_path)
    assert tests == {"tests/test_x.py::a": 70.0, "tests/test_x.py::TestIt::b": 31.0}
    said, too_slow = impact.slowness(tests, {"tests/test_x.py": 40.0}, {})
    assert too_slow == ["tests/test_x.py::a"]
    assert said[0].startswith("slow test: tests/test_x.py::a took 70 s")
    assert said[-1] == "slower file: tests/test_x.py took 101 s, its mean was 40 s"
    assert impact.slowness(tests, {}, {"tests/test_x.py::a": "a real disk"})[1] == []
    store = {**impact.empty_store("g"), "history": {"tests/test_x.py": [10.0, 20.0]}}
    assert impact.file_means(store) == {"tests/test_x.py": 15.0}
    kept, _ = impact.merge(impact.Tree(tmp_path), store, [], "another global")
    impact.save_store(tmp_path / "s.gz", kept)
    assert impact.load_store(tmp_path / "s.gz")["history"] == store["history"]


def test_the_plan_leaves_out_what_is_proved_and_reads_no_proof_where_the_whole_must_run(
    recorded: tuple[Path, dict], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chooser drops proved files; a whole plan keeps one file so that a shard exists."""
    chooser = runpy.run_path(str(ROOT / "scripts" / "choose-tests.py"))
    source, store = recorded
    root = tmp_path / "project"
    shutil.copytree(source, root)
    for name, value in environment().items():
        monkeypatch.setenv(name, value)
    for name in set(os.environ) - set(environment()):
        monkeypatch.delenv(name)
    impact.save_store(tmp_path / "store.gz", store)
    index = chooser["index_paths"](root)
    whole = chooser["Plan"]("whole", "a push")
    nothing = chooser["apply_proofs"](whole, index, tmp_path / "no-store", root)
    assert nothing.proved == 0 and "no store read" in nothing.proofs
    (root / "personalscraper" / "migrations" / "001.sql").write_text("create table other (id);\n", encoding="utf-8")
    plan = chooser["apply_proofs"](whole, index, tmp_path / "store.gz", root)
    assert plan.files == ["tests/test_opaque.py", "tests/test_store.py"]
    assert plan.proved == len(index) - 2 and "1 changed, 1 opaque, 0 new" in plan.proofs
    assert chooser["shards_for"](plan, index, {}) == [["tests/test_opaque.py", "tests/test_store.py"]]
    related = chooser["Plan"]("related", "x", ["tests/test_calc.py"])
    narrowed = chooser["apply_proofs"](related, index, tmp_path / "store.gz", root)
    assert narrowed.files == [] and chooser["shards_for"](narrowed, index, {}) == []
    for base, labels, switch, event in (
        ("prod", (), "", "pull_request"),
        ("main", (), "", "pull_request"),
        ("develop", ("every-test",), "", "pull_request"),
        ("develop", (), "true", "push"),
        ("", (), "", "schedule"),
    ):
        assert chooser["proofs_refused"](base, labels, switch, event)
    assert chooser["proofs_refused"]("develop", ("full-suite",), "", "pull_request") is None


def test_a_standing_down_push_keeps_the_nights_seconds_of_develop(tmp_path: Path) -> None:
    """The relied run's proofs are taken whole; the seconds measured since on develop are not lost."""
    relied = {**impact.empty_store("g"), "history": {"tests/a.py": [1.0], "tests/b.py": [2.0]}}
    relied["files"] = {"tests/a.py": {"opaque": ["starts x"]}}
    develop = {**impact.empty_store("other"), "history": {"tests/a.py": [1.0, 5.0]}}
    impact.save_store(tmp_path / "relied.gz", relied)
    impact.save_store(tmp_path / "develop.gz", develop)
    assert impact.main(["carry", "--from", str(tmp_path / "develop.gz"), "--into", str(tmp_path / "relied.gz")]) == 0
    kept = impact.load_store(tmp_path / "relied.gz")
    assert kept["global"] == "g" and kept["files"] == relied["files"]
    assert kept["history"] == {"tests/a.py": [1.0, 5.0], "tests/b.py": [2.0]}
    assert impact.main(["carry", "--from", str(tmp_path / "none.gz"), "--into", str(tmp_path / "relied.gz")]) == 0
    assert impact.load_store(tmp_path / "relied.gz")["history"] == kept["history"]


def test_a_module_named_in_a_fixture_is_an_input_only_where_the_fixture_ran(tmp_path: Path) -> None:
    """A string names a module where its function runs; a top-level one or a decorator's names it always."""
    write(
        tmp_path,
        {
            "personalscraper/__init__.py": "",
            "personalscraper/unused.py": "",
            "personalscraper/used.py": "",
            "personalscraper/top.py": "",
            "personalscraper/marked.py": "",
            "tests/__init__.py": "",
            "tests/conftest.py": (
                "import pytest\n\nTOP = 'personalscraper.top'\n\n\n"
                "@pytest.fixture\ndef unused():\n    return 'personalscraper.unused'\n\n\n"
                "@pytest.fixture(name='personalscraper.marked')\ndef used():\n    return 'personalscraper.used'\n"
            ),
            "tests/test_x.py": "",
        },
    )
    tree = impact.Tree(tmp_path)
    ran = tree.units("tests/conftest.py")["used"][0].lineno
    buckets = {"f:tests/test_x.py": {"funcs": [("tests/conftest.py", ran)]}}
    inputs, _ = impact.inputs_of(tree, "tests/test_x.py", buckets, {})
    named = {key for key in inputs if key.startswith("m:personalscraper/") and "__init__" not in key}
    assert named == {"m:personalscraper/used.py", "m:personalscraper/top.py", "m:personalscraper/marked.py"}
