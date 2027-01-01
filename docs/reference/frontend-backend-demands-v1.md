# What the interface asks of v1

**COMPUTED, NEVER WRITTEN.** `python3 scripts/compare-contracts.py --write --have v1`
builds this file by diffing `contract/openapi.json` — the contract the
interface REQUIRES — against `contract/openapi.generated.json`, which
`python scripts/export-openapi.py` generates FROM the v1 application.
`--check --have v1` refuses a committed register that differs from the computed one, so
the two cannot separate. Edit the contract or v1, not this file.

**ITS ROW COUNT IS THE MEASURE OF THE BACKEND'S END**: v1 is done when sections 1, 2,
2b, 2c, 4 and 5 read « None. » (section 3 is a demand on the contract's fields, which v1
answers as declared).

**BOTH SIDES ADDRESS EVERY OPERATION UNDER `/api/v1`**: the contract's `servers` URL, and
where the web application mounts v1. Operations are matched on the path below it.

**IT DESCRIBES OPERATIONS, AND A WEBSOCKET IS NOT ONE.** OpenAPI cannot declare
`/api/v1/events`; the stream's demands are written by hand in
`docs/reference/frontend-backend-demands-stream.md`.

**A SERVED OPERATION IS HELD TO MORE THAN THIS.** Names and statuses are what a register
can carry; `tests/http_v1/test_contract_conformance.py` holds every operation v1 serves to
the contract field by field — enums, required sets, request bodies, refusals and rights.

| | |
| --- | ---: |
| operations the interface requires | 165 |
| operations v1 serves | 162 |
| required and not served | 3 |
| served, different response shape | 1 |
| served, path parameter spelled differently | 0 |
| served, answered with a different status | 0 |
| fields carried pre-formatted | 1 |
| v1 serves and the interface does not declare | 0 |
| served, a value v1 cannot give yet | 3 |

---

## 1. Operations the interface requires and v1 does not serve

| operation | operationId | what it is for |
| --- | --- | --- |
| `GET /api/v1/trackers/ratio-keeper/pass` | `readRatioPass` | What RWK's last pass read and took |
| `POST /api/v1/trackers/ratio-keeper/candidates/{candidateId}/take` | `takeRatioCandidate` | RWK: take this one |
| `POST /api/v1/trackers/ratio-keeper/pass` | `runRatioPass` | RWK: look now |

## 2. Operations both declare, whose response carries different property names

| operation | the interface adds | v1 has and the interface does not use |
| --- | --- | --- |
| `GET /api/v1/trackers/ratio-keeper` (`readRatioKeeper`) | `batch`, `enabled`, `engineRunning`, `mode`, `name`, `takenToday`, `trackers` | — |

## 2b. Operations both declare, whose path parameter is spelled differently

None.

## 2c. Operations both declare, answered with a different status

None.

## 3. Fields the interface carries pre-formatted

The demand is the same for every one of them: supply the underlying fact and let the
interface format it.

| where | field |
| --- | --- |
| `QueueCard` | `secondaryLine` |

## 4. Operations v1 serves and the interface does not declare

v1 is written from the contract, so a row here is a defect: the contract declares it, or
v1 drops it.

None.

## 5. Operations v1 serves with a value it cannot give yet

WRITTEN BY HAND in `scripts/compare-contracts.py` (`V1_VALUE_GAPS`), emitted verbatim: both
documents declare these fields, so no diff sees them; only the value differs.

| operation | field | what v1 serves | why |
| --- | --- | --- | --- |
| `GET /api/v1/staging/media` (`readStaging`) | `QueueCard.acquisitionId` | `null` for a staged folder no tunnel carries yet, even when an acquisition asked for it | the staging's folders carry no wanted row: the link from a torrent to its acquisition is row 100 |
| `GET /api/v1/staging/media` (`readStaging`) | `QueueCard.poster`, `QueueCard.withoutPoster` | `null` and `true` on every card | the card read model knows no poster |
| `POST /api/v1/staging/media/{mediaId}/continue` (`continueStagedMedia`) | request `choice` | every outcome resumes the tunnel; a picked title is logged `http_v1.staging.choice_not_applied`, not applied | a title is no identity: the interface applies a pick through `resolveDecision`, and sends `choice` only where no decision waits |
