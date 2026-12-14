"""Migration 015 — ``staging_provenance.kind`` accepts every domain ``WantedKind``.

The founding defect (`docs/features/spine-truth/DESIGN.md` cause A): season-grab (#378)
introduced ``kind='season'`` while the table still declared
``CHECK (kind IN ('movie', 'episode'))``. Every season grab was rejected at write time and
the error was swallowed by the advisory writer — the acquisition never appeared on the spine.

The guard here (G1) is **behavioural, not declarative**: it does not read the ``CHECK`` text
out of ``sqlite_master`` (a store that stopped writing ``kind`` at all would still pass such a
test). It drives the real ``upsert_grab`` for EVERY literal of :data:`WantedKind` against a
real migrated database and demands the row be there afterwards — what the domain can actually
record.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import get_args

import pytest

from personalscraper.acquire.domain import WantedKind
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


class TestKindDomainEquality:
    """G1 — every ``WantedKind`` the domain can produce is storable on the spine."""

    def test_every_wanted_kind_is_accepted_by_upsert_grab(self, store: ConcreteAcquireStore) -> None:
        """A grab of ANY domain kind lands a row — no kind is silently rejected.

        This is the executable form of « un futur ``kind`` ne pourra plus être rejeté en
        silence ». Adding a literal to ``WantedKind`` without widening the table's CHECK
        fails here, loudly, before the write ever reaches production.
        """
        kinds = get_args(WantedKind)
        assert "season" in kinds, "the domain must still carry the kind that broke the spine"

        for index, kind in enumerate(kinds):
            info_hash = f"kind{index}"
            store.provenance.upsert_grab(
                info_hash,
                followed_id=None,
                media_ref=MediaRef(tvdb_id=100 + index),
                kind=kind,
                grabbed_at=1000 + index,
            )
            row = store.provenance.by_hash(info_hash)
            assert row is not None, f"kind={kind!r} was rejected by staging_provenance"
            assert row.kind == kind

    def test_a_kind_outside_the_domain_is_still_refused(self, store: ConcreteAcquireStore) -> None:
        """The CHECK is widened, not dropped: an unknown kind still never lands.

        Without this the migration could 'pass' G1 by removing the constraint entirely,
        which would trade a loud rejection for a silent corruption of the registry.
        """
        store.provenance.upsert_grab("bogus", followed_id=None, media_ref=None, kind="chapter", grabbed_at=1)
        assert store.provenance.by_hash("bogus") is None


class TestRejectedWriteIsNotSilent:
    """A refused provenance write stays advisory, but it stops being invisible."""

    def test_a_refused_write_is_logged_as_an_error_with_its_cause(
        self, store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The rejection that hid the bug four days now logs at ERROR, naming the failure.

        ``log.warning`` is what the pipeline emits for expected, benign degradations; it
        drowns among them. A write the database REFUSES is a defect, and the operator's
        first move on any incident is to grep the logs — so it must stand out there, and
        it must carry the constraint that refused it.
        """
        caplog.set_level(logging.WARNING)
        store.provenance.upsert_grab("refused", followed_id=None, media_ref=None, kind="chapter", grabbed_at=1)

        failures = [r for r in caplog.records if "acquire.provenance.write_failed" in r.getMessage()]
        assert failures, "a refused provenance write must be logged"
        assert all(r.levelno >= logging.ERROR for r in failures), "a refused write is not a warning"
        assert any("CHECK constraint failed" in r.getMessage() for r in failures)

    def test_the_write_is_still_advisory_and_never_raises(self, store: ConcreteAcquireStore) -> None:
        """Louder, not fatal: a provenance write must never break a grab/ingest/dispatch."""
        store.provenance.upsert_grab("refused2", followed_id=None, media_ref=None, kind="chapter", grabbed_at=1)
        store.provenance.record_dispatch_by_path("/nowhere", dispatch_path="/x", dispatched_at=1)
        assert store.provenance.by_hash("refused2") is None


class TestReconstructedJourneysAreMarked:
    """§14.3 — « un parcours n'a pas de trou » : une étape inconnue se DIT inconnue."""

    def test_a_reconstructed_row_carries_its_marker(self, store: ConcreteAcquireStore) -> None:
        """Une ligne reconstruite est reconnaissable en tant que telle.

        Un média rangé est forcément passé par l'ingestion, le tri, l'identification et le
        scraping — c'est le workflow §14.2. Une reconstruction ne connaît pas ces instants
        et les laisse NULL ; sans marqueur, l'interface lit ces NULL comme « étape pas
        faite » et dessine un chemin qui n'a jamais existé. Le marqueur est ce qui permet
        de dire « inconnue » plutôt que « pas faite ».
        """
        conn = store._ensure_open()  # the test reaches the migrated schema
        conn.execute(
            "INSERT INTO staging_provenance (info_hash, kind, grabbed_at, dispatch_path, "
            "dispatched_at, status, reconstructed_at) VALUES ('rec1','episode',10,'/disk/x',20,"
            "'dispatched',999)"
        )
        conn.commit()
        row = store.provenance.by_hash("rec1")
        assert row is not None
        assert row.reconstructed_at == 999
        assert row.ingested_at is None and row.scraped_at is None

    def test_a_normal_journey_carries_no_marker(self, store: ConcreteAcquireStore) -> None:
        """Le chemin nominal n'est jamais étiqueté « reconstruit » — sinon le marqueur ment."""
        store.provenance.upsert_grab(
            "live1", followed_id=None, media_ref=MediaRef(tvdb_id=1), kind="episode", grabbed_at=1
        )
        row = store.provenance.by_hash("live1")
        assert row is not None and row.reconstructed_at is None
