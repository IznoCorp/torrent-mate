"""The ``options_json`` of an acquisition run row: one construction site per byte format.

The supervisor's worker records a prime and a grab scoped to one follow with these strings, and the
run history reads them back by exact equality. v0's detached grab runner lived here; it went with v0
(K9 P16), its two builders stay.
"""

from __future__ import annotations

import json


def prime_options_json(followed_id: int) -> str:
    """Canonical ``options_json`` of a ``prime`` run row (stable string).

    Every writer and reader builds the scope string HERE so a reader can never
    miss a row a writer produced — an exact-string comparison is what a guard runs.

    Args:
        followed_id: The followed series the priming run is scoped to.

    Returns:
        ``'{"followed_id": N}'`` — the canonical prime scope string.
    """
    return json.dumps({"followed_id": followed_id})


def grab_options_json(followed_id: int) -> str:
    """Canonical ``options_json`` of a ``grab`` run row (stable string).

    The ``grab`` counterpart of :func:`prime_options_json`, and for the same
    reason: its readers compare the scope string BY EXACT EQUALITY, so it must
    be built in exactly ONE place. It was previously re-typed at each site — three literal
    ``json.dumps`` calls that a single divergent separator would have turned
    into a silent « the guard never matches » bug.

    Note the byte format deliberately differs from the ``prime`` one (compact
    separators + sorted keys, versus the default spacing): the two are distinct
    scopes on purpose — a running grab must never refuse a prime, nor the
    reverse — and the already-deployed rows carry these exact bytes.

    Args:
        followed_id: The followed series the grab run is scoped to.

    Returns:
        ``'{"followed_id":N}'`` — the canonical grab scope string.
    """
    return json.dumps({"followed_id": followed_id}, sort_keys=True, separators=(",", ":"))


def own_check_options_json() -> str:
    """Canonical ``options_json`` of a check held to one account's follows (stable string).

    It names no account: the run's page serves this text to whoever may read the history. What it says is that
    the check was not one of every follow, so it is not read as the detection job's last pass.

    Returns:
        ``'{"scope": "own"}'``.
    """
    return json.dumps({"scope": "own"})
