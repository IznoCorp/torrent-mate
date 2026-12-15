"""The ``app.db`` scripts are one baseline, then migrations numbered after it with no gap and no duplicate.

The migrator skips every script numbered at or below the file's ``user_version`` and
tolerates a gap: a script numbered past a gap, or one sharing its number with another,
is silently never applied to a file already past it. So the numbering is checked here,
read as the migrator reads it (k9 P17b: the chain 001–028 is replaced by ``028_baseline.sql``).
"""

from __future__ import annotations

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.core.sqlite._migrate import _baseline_of, _migration_version


def test_the_scripts_are_the_baseline_then_contiguous_numbers() -> None:
    """Every ``*.sql`` script parses; the first is the baseline, the others follow it one by one."""
    scripts = sorted(path.name for path in _MIGRATIONS_DIR.glob("*.sql"))
    assert scripts, "no migration script found"
    baseline = _baseline_of(_MIGRATIONS_DIR)
    assert baseline is not None, "the directory holds no baseline"
    numbers = [_migration_version(_MIGRATIONS_DIR / name) for name in scripts]
    assert sorted(numbers) == list(range(baseline, baseline + len(scripts))), dict(zip(scripts, numbers, strict=True))
    assert min(numbers) == baseline, "no script may be numbered below the baseline"
