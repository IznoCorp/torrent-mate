"""The old migration chains of ``acquire.db`` and ``app.db``, kept as fixtures (k9 P17b).

The two stores are built by one baseline script each (``acquire/migrations/037_baseline.sql``,
``app/store/migrations/028_baseline.sql``); the chains 001–037 and 001–028 they replaced are git's, and a
copy lives in ``tests/fixtures/store_chains/``. A test that needs a store as an OLD code left it (below
the baseline: v0's acquire store, a store missing a table a later script added) builds it from here, never
from the shipped directory, which no longer holds those scripts.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Final

from personalscraper.core.sqlite._migrate import _migration_version

CHAINS_DIR: Final = Path(__file__).resolve().parent / "fixtures" / "store_chains"
ACQUIRE_CHAIN: Final = CHAINS_DIR / "acquire"
APP_CHAIN: Final = CHAINS_DIR / "app"


def chain_upto(chain: Path, number: int, where: Path) -> Path:
    """Copy the old chain's scripts numbered up to *number* into *where*.

    Args:
        chain: :data:`ACQUIRE_CHAIN` or :data:`APP_CHAIN`.
        number: The last script to keep.
        where: A directory that does not exist yet.

    Returns:
        *where*, holding the scripts ``001`` to *number*.
    """
    where.mkdir()
    for script in sorted(chain.glob("*.sql")):
        if _migration_version(script) <= number:
            shutil.copy(script, where / script.name)
    return where
