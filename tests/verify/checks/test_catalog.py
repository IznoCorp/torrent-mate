"""Tests for the Web-UI enumeration API: catalog.list_checks().

Asserts against the REAL singleton registry (importing
``personalscraper.verify.checks`` triggers plugin registration). These tests
lock the public CheckSpec flags (fixable / indexable).
"""

from __future__ import annotations

import personalscraper.verify.checks  # noqa: F401 — trigger plugin registration
from personalscraper.verify.checks.base import (
    CheckStage,
)
from personalscraper.verify.checks.catalog import list_checks

# DISPATCH-stage checks that MUST be in the registry roster (a representative
# subset of the verify pipeline — not the exhaustive list).
_EXPECTED_DISPATCH = {"nfo_present", "dir_naming", "category", "streamdetails"}

# STAGING-stage checks that MUST be in the registry roster.
_EXPECTED_STAGING = {"sort_process_coherence", "genre_coherence", "nfo_ids"}


def _spec_by(stage: CheckStage, name: str):
    """Return the CheckSpec for a given (stage, name) from the real registry.

    Args:
        stage: CheckStage to look up.
        name: Check name to look up.

    Returns:
        The matching CheckSpec.

    Raises:
        AssertionError: If no spec is registered for (stage, name).
    """
    for spec in list_checks():
        if spec.stage == stage and spec.name == name:
            return spec
    raise AssertionError(f"no spec registered for ({stage!r}, {name!r})")


# ── list_checks() roster ──


def test_list_checks_superset_of_dispatch_and_staging_rosters() -> None:
    """list_checks() names cover the DISPATCH roster and the STAGING names."""
    names = {s.name for s in list_checks()}
    assert _EXPECTED_DISPATCH <= names
    assert _EXPECTED_STAGING <= names


# ── CheckSpec flags ──


def test_dir_naming_spec_flags() -> None:
    """dir_naming (DISPATCH) is fixable but not indexable."""
    spec = _spec_by(CheckStage.DISPATCH, "dir_naming")
    assert spec.fixable is True
    assert spec.indexable is False


def test_nfo_present_spec_is_indexable() -> None:
    """nfo_present (DISPATCH) is indexable."""
    spec = _spec_by(CheckStage.DISPATCH, "nfo_present")
    assert spec.indexable is True


def test_streamdetails_and_category_specs_not_fixable() -> None:
    """Streamdetails and category (DISPATCH) are not fixable."""
    assert _spec_by(CheckStage.DISPATCH, "streamdetails").fixable is False
    assert _spec_by(CheckStage.DISPATCH, "category").fixable is False
