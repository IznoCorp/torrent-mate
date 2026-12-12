"""Each ``options_json`` byte format of an acquisition run has exactly ONE construction site (m22).

Its readers compare the scope string by EXACT EQUALITY, so a second site typing the same literal is a
latent « the guard silently never matches » bug. Both formats live in ``app/acquisition/runner.py`` and
every other module imports them.
"""

from __future__ import annotations

from personalscraper.app.acquisition import runner as runner_mod


class TestOptionsJsonSingleAuthority:
    """The prime and grab formats, built in one place each."""

    def test_the_two_formats_stay_distinct_scopes(self) -> None:
        """Prime and grab are deliberately DIFFERENT strings — distinct actions.

        A running grab must never refuse a prime, nor the reverse; the guard
        tells them apart by ``command`` AND by these bytes. Pinned because the
        already-deployed rows carry exactly these.
        """
        assert runner_mod.prime_options_json(42) == '{"followed_id": 42}'
        assert runner_mod.grab_options_json(42) == '{"followed_id":42}'

    def test_only_one_construction_site_per_format(self) -> None:
        """Grep-proof: no module re-types an ``options_json`` literal.

        Scans the whole package rather than trusting review discipline — this
        is exactly the drift that produced two hand-typed copies of the grab
        format in the first place.
        """
        from pathlib import Path as _Path

        runner_path = _Path(runner_mod.__file__).resolve()
        package_root = runner_path.parents[2]
        offenders = sorted(
            str(py)
            for py in package_root.rglob("*.py")
            if py.resolve() != runner_path and 'json.dumps({"followed_id"' in py.read_text(encoding="utf-8")
        )
        assert offenders == [], f"options_json must be built in runner.py alone; also built in {offenders}"
