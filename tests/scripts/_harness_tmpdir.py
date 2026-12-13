"""Importing a harness module without letting it move the pytest process's temporary directory."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def tmpdir_kept() -> Iterator[None]:
    """Put TMPDIR and ``tempfile``'s directory back when the block ends.

    The harness's ``common`` points both at the scratch volume when it is imported: right for the
    rule that imports it, and wrong for a pytest process that runs every other test after it.

    Yields:
        Nothing; the block does the import.
    """
    variable, directory = os.environ.get("TMPDIR"), tempfile.tempdir
    try:
        yield
    finally:
        if variable is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = variable
        tempfile.tempdir = directory
