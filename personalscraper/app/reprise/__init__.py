"""The reprise: what v0 knows and must survive the switchover, read and judged line by line.

One-off code, deleted once the way back to v0 is given up. No store is written here: v0's stores are
copied aside and read there (:mod:`~personalscraper.app.reprise.source`), v1's stores are asked what they
already hold (:mod:`~personalscraper.app.reprise.target`), each line gets one end
(:mod:`~personalscraper.app.reprise.plan`) and the report counts them
(:mod:`~personalscraper.app.reprise.report`).
"""
