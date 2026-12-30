"""The handover: what the preprod holds that production keeps, carried at the switchover.

One-off code, deleted with the reprise (:mod:`~personalscraper.app.reprise`) once the way back to the previous
version is given up. :mod:`~personalscraper.app.handover.selection` reads the preprod and says what leaves,
writing nothing; :mod:`~personalscraper.app.handover.carry` carries it, and checks it afterwards.
``scripts/switchover_handover.py`` runs both.
"""
