"""Tests for the no-French guard.

THE GUARD HAD NONE. It is the most-invoked check in the project, it is over a
thousand lines, and a single review session found four defects in it by hand:
an empty `french-ok:` reason that granted what the module docstring says it must
refuse, a pragma window that licensed a literal's neighbours, three scopes no
arm read, and two `id=` spellings the markup arm could not see.

`CLAUDE.md` says a rule with no arm is a sentence in a file. The same applies to
the arm itself: a guard whose own correctness nothing holds is a sentence about
correctness.

These test the DECIDING functions rather than driving the whole script over the
repository — the script resolves its scopes from module-level constants, so an
end-to-end test would have to plant violations in the real tree and could leave
them behind if it failed.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check-no-french.py"


def load():
    """Imports the guard as a module, despite its hyphenated filename."""
    spec = importlib.util.spec_from_file_location("check_no_french", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = load()
# Arm 10 lives in `nofrench_dictionary.py` beside the entry point, which imports
# it — so loading the guard puts it in `sys.modules`. The dictionary tests patch
# the module that OWNS the arm's globals: patching the re-export on the entry
# point would rebind a name the arm never reads.
dictionary = sys.modules["nofrench_dictionary"]
aspell = pytest.mark.skipif(shutil.which("aspell") is None, reason="aspell absent — the dictionary arm fail-softs")


class TestPragma:
    """`# french-ok: <reason>` — the one escape hatch, and its exact reach."""

    def test_a_reason_grants(self) -> None:
        """The ordinary case."""
        lines = ['x = "en attente"  # french-ok: a state id, not copy']
        assert guard.pragma_on(lines, 1) == "a state id, not copy"

    def test_an_empty_reason_grants_NOTHING(self) -> None:
        """The module docstring: a pragma citing nothing is itself a violation.

        Two arms asked `is not None`, so a bare `french-ok:` silenced them. The
        function must return something FALSY so a truthiness test refuses it.
        """
        lines = ['x = "en attente"  # french-ok:']

        assert not guard.pragma_on(lines, 1)

    def test_the_line_above_counts(self) -> None:
        """A JSX attribute has no room for a trailing comment."""
        lines = ["// french-ok: the seam's own name", 'label="en attente"']
        assert guard.pragma_on(lines, 2) == "the seam's own name"

    def test_the_line_BELOW_does_not_count(self) -> None:
        """Licensing a neighbour is a bigger hole than the one it closed.

        The docstring once promised the line below, for wrapped literals.
        Implementing it gave every pragma a three-line grant, so a brand-new
        French literal parked beside any existing pragma became invisible.
        """
        lines = ['label="en attente"', "// french-ok: belongs to the NEXT literal"]

        assert guard.pragma_on(lines, 1) is None

    def test_a_pragma_inside_a_string_is_not_a_pragma(self) -> None:
        """One literal reading `"# french-ok: …"` used to license its neighbours."""
        lines = ['message = "# french-ok: not a pragma, just text"']
        assert guard.pragma_on(lines, 1) is None


class TestFrenchStrings:
    """The arm that keeps interface copy out of the code."""

    def test_a_french_sentence_is_refused(self) -> None:
        """A tool message in French is the defect this arm exists for."""
        reason = guard.offending_string("Le fichier est introuvable dans la configuration")
        assert reason

    def test_an_english_sentence_passes(self) -> None:
        """And the same sentence in English is not."""
        assert not guard.offending_string("The file is missing from the configuration")

    def test_quoted_ui_copy_is_stripped_before_judging(self) -> None:
        """French inside « … » quotes the app's own output and is allowed."""
        assert not guard.offending_string("the card prints « Prochaine recherche » here")


class TestSplitIdentifier:
    """Names are judged by the words they are built from."""

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("followStatus", ["follow", "Status"]),
            ("follow_status", ["follow", "status"]),
            ("FollowStatus", ["Follow", "Status"]),
            ("data-follow-status", ["data", "follow", "status"]),
        ],
    )
    def test_splits(self, name: str, expected: list[str]) -> None:
        """camelCase, snake_case, PascalCase and kebab all decompose."""
        assert list(guard.split_identifier(name)) == expected


class TestDictionaryArm:
    """The oracle from OUTSIDE the repository."""

    @aspell
    def test_a_french_only_word_is_a_suspect(self) -> None:
        """`calcul` is French and not English — the blacklist never knew it."""
        assert "calcul" in dictionary.dictionary_suspects({"calcul"})

    @aspell
    def test_an_english_word_is_not(self) -> None:
        """An ordinary English word must never be a suspect."""
        assert dictionary.dictionary_suspects({"status", "follow", "library"}) == set()

    @aspell
    def test_a_declared_exception_is_not(self) -> None:
        """Every exception carries its reason; none of them may be flagged."""
        assert dictionary.dictionary_suspects(set(dictionary.DICTIONARY_EXCEPTIONS)) == set()

    @aspell
    def test_a_word_BOTH_languages_know_is_invisible_to_this_arm(self) -> None:
        """The arm's own blind spot, pinned so nobody mistakes it for coverage.

        `corps` is French and lives in `frontend/src` today. English knows the
        word too, so no dictionary can see it, and no arm reads an allow-list
        any more. This test exists so that limit is a recorded fact rather than
        a surprise.
        """
        assert dictionary.dictionary_suspects({"corps", "page", "route", "image"}) == set()

    def test_every_exception_carries_a_reason(self) -> None:
        """An exemption nobody can read is indistinguishable from an oversight."""
        empty = [w for w, reason in dictionary.DICTIONARY_EXCEPTIONS.items() if not reason.strip()]
        assert empty == []

    def test_no_dictionaries_measures_nothing_and_says_so(self, monkeypatch, capsys) -> None:
        """Fail SOFT, never silently: absence must not read as cleanliness."""

        def absent(*args, **kwargs):
            raise OSError("aspell not installed")

        monkeypatch.setattr(dictionary.subprocess, "run", absent)

        assert dictionary.dictionary_suspects({"calcul"}) == set()
        assert "measured" in capsys.readouterr().err


class TestTheGuardItself:
    """Its ledger must refuse an empty scope."""

    def test_every_ledger_counter_is_declared(self) -> None:
        """A scope that empties must be visible AS ITSELF, so it needs a key."""
        assert "name words / dictionary" in guard.examined


class TestTheTrackedTree:
    """B-545: what the guard reads is the commit, never the files lying beside it."""

    def test_an_untracked_file_is_neither_read_nor_counted(self, tmp_path: Path, monkeypatch) -> None:
        """A PR body said 372 files where the head tracked 370: the count read the working tree.

        An untracked `.js` under the shell is somebody's scratch, not the commit's
        code — refusing it, or counting it, makes the verdict a property of the
        machine it ran on.
        """
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / "kept.ts").write_text("export const kept = 1;\n", encoding="utf-8")
        (tmp_path / "scratch.js").write_text("const brouillon = 1;\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(tmp_path), "add", "kept.ts"], check=True)
        monkeypatch.setattr(guard, "SHELL", tmp_path)
        monkeypatch.setitem(guard.examined, "unread javascript / shell", 0)
        violations: list[str] = []

        guard.check_unread_javascript(violations)

        assert violations == []
        assert guard.examined["unread javascript / shell"] == 1


class TestNoAllowList:
    """An English word nobody listed is a name like any other (audit 2026-10-03)."""

    @aspell
    def test_an_unlisted_english_word_is_not_refused(self) -> None:
        """`interface`, `dispose`, `folded` and `pretence` each turned CI red; none is French."""
        assert guard.french_only({"interface", "dispose", "folded", "pretence", "landings"}) == set()

    @aspell
    def test_a_french_word_still_is(self) -> None:
        """The dictionary still refuses a French-only word in a name."""
        assert guard.french_only({"suivante", "folded"}) == {"suivante"}


class TestSinceABase:
    """`--base`: the arms read the files changed since it, and nothing else."""

    def test_the_walks_read_only_the_changed_files(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A file outside the diff is read by no arm."""
        lexicon = sys.modules["nofrench_lexicon"]
        monkeypatch.setattr(lexicon, "ONLY", frozenset({"scripts/check-no-french.py"}))
        assert lexicon.walk(lexicon.SCRIPTS, "*.py") == [SCRIPT]
        assert lexicon.tracked_paths() == ["scripts/check-no-french.py"]

    def test_a_change_to_the_guard_itself_reads_the_whole_repository(self) -> None:
        """Its own words changed: every file is judged again."""
        assert guard.narrowed({"scripts/nofrench_lexicon.py", "tests/x.py"}) is None
        assert guard.narrowed({"tests/x.py"}) == {"tests/x.py"}
