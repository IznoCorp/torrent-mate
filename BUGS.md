# Bug register

## Rules of this file

1. A defect the operator or a tester (TM Bugs) reports is written here the same day, with the reporter's
   own words (a TM Bugs report names its id) and its dispatch row. What sessions find alone stays in the
   dispatch record: it does not enter this file.
2. An entry is closed by its fix and a regression test seen red before the fix; the fix repairs the cause of the family, no instrument is built for it.
3. Status: `open` (diagnosed, not fixed) · `fixing` (a dispatch row is working on it) · `to confirm` (fixed and merged, awaiting the reporter). A row whose fix is merged and confirmed, or that needs no confirmation, LEAVES the file the same day: there is no `fixed` and no `closed` status here.
4. History: a closed entry's full text is in git — cite `BUGS.md@bf159e854` (the register as it stood with its 264 rows and its closed section; `BUGS-CLOSED.md@bf159e854` for the first closures).
5. A row reads `| ID | Defect | Reported | Status | Dispatch |`: the defect in one sentence, `Reported` counts how many times the reporter had to say it (`2×`) or names who found it, `Dispatch` is the dispatch row working on it (`to open` until the orchestrator opens one). A row with no dispatch row is a row nobody works on.
6. Control figures, read at each promotion to `main`: rows under `Open` with a status other than the three above = 0; reports received in TM Bugs since a date = rows entered here since that date.

## Open

| ID    | Defect | Reported | Status | Dispatch |
| ----- | ------ | -------- | ------ | -------- |
| B-154 | `staleTime: Infinity` with no focus or reconnect refetch (`lib/query-client.ts:56-68`): a query that misses its invalidation is stale until the page is reloaded; the relay installed at boot and its replay from the last event seen narrow the case, nothing closes it. | by design | `open` | to open |

## Requested evolutions

| ID | Evolution | His words | State |
| --- | --- | --- | --- |
| E-001 | Médiathèque sort inversion (2026-08-15) | every sort type must be reversible — A→Z and Z→A each way | drawn, `harness/library_sort.py` (R78) |
| E-004 | The 240 ms dead delay on `data-next` (« Passer à la suivante ») (2026-08-16) | flagged to the operator: he may want it dropped | open |
