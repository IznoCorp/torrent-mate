"""The bodies of the scheduled jobs, one callable per job, shared by the CLI command and the worker.

Each ``run(config, settings, *, event_bus, row)`` does what its command does and answers a
:class:`~personalscraper.app.jobs.base.JobResult`; its further keyword arguments are the command's
options and the collaborators a caller may replace, all with working defaults.
``cross_seed_sweep`` and ``owed_retry`` have no command: ``cross-seed --sweep``, the by-hand run, searches by itself.

``event_bus`` hears what the job emits. A job that opens a context of its own wires that context's
bus as its command does (push relay, tracker health) and repeats its events on ``event_bus``: a
caller attaches no second push relay there. ``row`` is the caller's recorder of the ``pipeline_run``
row, or ``None``: a body writes its counts on it, and the caller opens and finalizes the row, in
error on a non-zero code.

Nothing here prints: a command says what a body hands its callbacks. Nothing imports ``commands``.
"""
