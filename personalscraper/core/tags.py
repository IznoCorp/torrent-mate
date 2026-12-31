"""Centralized tag vocabulary for the triage pipeline (seed-pure feature).

All layers — ``api/torrent``, ``ingest``, ``sorter``, ``process``,
``commands``, and a future Watcher — import tag constants from here
rather than using string literals, so a rename touches one file only.
``core/`` is the bottom layer: this module imports nothing project-internal.

Which tag a reader honours depends on the instance: an unscoped one (the v0
prod) skips :data:`SEED_PURE`; a scoped one (a v1 instance sharing the client)
skips :data:`SEED_ONLY` beside its instance tag. A sandbox triages only the
torrents carrying that tag, production every torrent outside the sandboxes
(``api.torrent._base.triage_skip_reason`` holds the rule). Every instance skips a
torrent whose tag starts with :data:`RATIO_TAG_PREFIX`.
"""

SEED_PURE = "seed-pure"
"""v0 tag: a torrent downloaded only for ratio seeding, never triaged.

The v0 rule, kept while v0 runs in prod: an unscoped instance's triage
(ingest, sort, watcher, cross-seed) skips every torrent carrying it. The tag
is set manually via ``personalscraper seed mark <hash>``, on an unscoped
cross-seed, and — while ``TorrentScope.v0_seed_pure`` is on — on every torrent
a scoped instance adds, so v0 prod leaves it alone. A scoped instance never
reads it.
"""

SEED_ONLY = "seed-only"
"""v1 tag: keep seeding, never triage.

A scoped instance tags its cross-seeds with it beside its instance tag, and
its triage skips any torrent carrying both. ``seed mark`` writes it under
production's scope.
"""

RATIO_TAG_PREFIX = "rwk-"
"""What every ratio torrent's tag starts with (RWK, the Ratio Warm Keeper).

Each environment has a tag of its own (``ratio_tag`` of its scope: ``rwk-prod``,
``rwk-preprod``, ``rwk-dev``). The prefix alone marks a torrent as no medium, so
no environment files another's, and one whose scope names no tag files none.
"""

__all__ = ["RATIO_TAG_PREFIX", "SEED_ONLY", "SEED_PURE"]
