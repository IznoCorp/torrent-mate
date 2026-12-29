"""What a filed medium still misses, tried again by itself where the medium is filed, until it is there.

One mechanism for every kind of thing (migration 041): :mod:`.model` says what a kind is, :mod:`.kinds` lists them,
:mod:`.work` finds what is missing, tries it under the folder's locks and keeps the dates, and :mod:`.reads` answers
the sheet, the maintenance page and the health check. The ``owed-retry`` job runs it every hour.

To add a kind: write its ``obtain`` (and ``lacks`` when the disk shows that it is missing) and add its
:class:`~personalscraper.app.owed.model.OwedKind` to ``KINDS``. What the disk does not show is noted when the medium is
filed, by :func:`personalscraper.owed.note_owed`.
"""
