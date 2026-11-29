# What the interface asks of v1

**COMPUTED, NEVER WRITTEN.** `python3 scripts/compare-contracts.py --write --have v1`
builds this file by diffing `contract/openapi.json` — the contract the
interface REQUIRES — against `contract/openapi.generated.json`, which
`python scripts/export-openapi.py --v1` generates FROM the v1 application.
`--check --have v1` refuses a committed register that differs from the computed one, so
the two cannot separate. Edit the contract or v1, not this file.

**ITS ROW COUNT IS THE MEASURE OF THE BACKEND'S END**: v1 is done when sections 1, 2,
2b, 2c, 4 and 5 read « None. » (section 3 is a demand on the contract's fields, which v1
answers as declared). The v0 register, `docs/reference/frontend-backend-demands.md`,
compares the same contract against today's backend; this one does not replace it.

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
| operations the interface requires | 112 |
| operations v1 serves | 61 |
| required and not served | 51 |
| served, different response shape | 0 |
| served, path parameter spelled differently | 0 |
| served, answered with a different status | 0 |
| fields carried pre-formatted | 15 |
| v1 serves and the interface does not declare | 0 |
| served, a value v1 cannot give yet | 4 |

---

## 1. Operations the interface requires and v1 does not serve

| operation | operationId | what it is for |
| --- | --- | --- |
| `DELETE /api/v1/acquisition/downloads/{infoHash}` | `removeDownload` | Remove one entry from the download client, its files deleted or kept |
| `DELETE /api/v1/torrents/{infoHash}/cross-seed/exclusions` | `undoCrossSeedExclusion` | Lift an exclusion, of one pair or of a whole title |
| `GET /api/v1/acquisition/downloads` | `readDownloads` | Every entry the download client holds, one per tracker it is active on |
| `GET /api/v1/acquisition/journeys/{journeyId}` | `readJourney` | One medium's ladder, rung by rung |
| `GET /api/v1/acquisition/obligations` | `readObligations` | Every seeding obligation, open or ended |
| `GET /api/v1/acquisition/to-handle` | `readAcquisitionQueue` | What the acquisition side is holding, by bucket |
| `GET /api/v1/config/files` | `readConfigurationFiles` | The configuration files, and which have pending edits |
| `GET /api/v1/config/files/{name}` | `readConfigurationFile` | Read one configuration file's content |
| `GET /api/v1/config/schema` | `readSettings` | Every setting, by topic |
| `GET /api/v1/config/secrets` | `readSecrets` | Which secrets are defined — never their values |
| `GET /api/v1/config/status` | `readConfigurationStatus` | Whether a restart is owed |
| `GET /api/v1/decisions/` | `readDecisions` | The decisions awaiting arbitration, and those already settled |
| `GET /api/v1/maintenance/actions` | `readMaintenanceActions` | The maintenance actions, and how risky each is |
| `GET /api/v1/maintenance/destructive-log` | `readDeletionJournal` | What has been deleted, and when |
| `GET /api/v1/maintenance/disks` | `readDisks` | The disks, and how full each is |
| `GET /api/v1/maintenance/index-health` | `readIndexHealth` | The indexer's own figures |
| `GET /api/v1/maintenance/locks` | `readLocks` | What holds the pipeline, whether it is paused, whether the automatic trigger is paused, and what temporary entries a crash left behind |
| `GET /api/v1/maintenance/schedulers` | `readSchedulers` | The schedulers, their cadence and their last pass |
| `GET /api/v1/media/{provider}/{providerId}/cross-seed` | `readMediaCrossSeed` | The medium's cross-seed, tracker by tracker |
| `GET /api/v1/notifications/preferences` | `readNotificationPreferences` | The signed-in account's notification switches, one per type it may receive |
| `GET /api/v1/pipeline/history` | `readPipelineHistory` | The recent runs, a page at a time, and whether the list can be trusted |
| `GET /api/v1/pipeline/history/{runUid}` | `readRun` | One passage: what triggered it, how it ended, its steps with their counts and their reasons, and its raw output |
| `GET /api/v1/pipeline/status` | `readPipeline` | The pipeline, its nine steps, and its last run |
| `GET /api/v1/system/dependencies` | `readDependencies` | The external dependencies, and whether each answers |
| `GET /api/v1/system/errors` | `readErrors` | How many errors, out of how many runs, and the latest |
| `GET /api/v1/system/services` | `readServices` | The services, and whether each answers |
| `GET /api/v1/trackers` | `readTrackers` | Every configured tracker, its ratio, volumes, trend, alert threshold and health |
| `POST /api/v1/acquisition/journeys/{journeyId}/closure/seen` | `dismissClosure` | Mark one closed tunnel seen, for the caller — the seen mark stored per account (BK5); the engine closes the tunnel itself, its medium vanished (BK3) or a later choice in place (BK4) |
| `POST /api/v1/acquisition/journeys/{journeyId}/plex-match` | `resolvePlexMatch` | Confirm or correct the match Plex made for a medium — the Plex match's CORRECTION VERB, OPEN 9's fifth demand; the disagreement is POSED in the maquette (RULINGS 24), the backend compares Plex's real match with the identity held |
| `POST /api/v1/acquisition/journeys/{journeyId}/requeue` | `requeueJourney` | Put one journey back in the queue |
| `POST /api/v1/acquisition/journeys/{journeyId}/rescrape` | `rescrapeJourney` | Re-scrape one journey's tracked item |
| `POST /api/v1/config/restart-web` | `restartWeb` | Restart the web process so a change takes |
| `POST /api/v1/decisions/{decisionId}/dismiss` | `dismissDecision` | Leave the folder as it is |
| `POST /api/v1/decisions/{decisionId}/reopen` | `reopenDecision` | Re-open a settled decision for arbitration, with the candidates a provider search finds |
| `POST /api/v1/decisions/{decisionId}/resolve` | `resolveDecision` | Choose a candidate and re-scrape |
| `POST /api/v1/decisions/{decisionId}/search` | `searchForDecision` | Search the providers by hand for one decision |
| `POST /api/v1/decisions/{decisionId}/unresolve` | `unresolveDecision` | Undo a resolve: the decision waits again, with the candidates it offered |
| `POST /api/v1/maintenance/actions/{actionId}/run` | `runMaintenanceAction` | Run one maintenance action |
| `POST /api/v1/notifications/devices` | `registerPushDevice` | Register this device's push token for the signed-in account (K5) |
| `POST /api/v1/pipeline/kill` | `killPipeline` | Stop every running tunnel and pipeline worker |
| `POST /api/v1/pipeline/pause` | `pausePipeline` | Pause the pipeline: no tunnel admitted, the running ones stop at their next rung |
| `POST /api/v1/pipeline/resume` | `resumePipeline` | Resume the pipeline: tunnels admitted again, the paused ones continue |
| `POST /api/v1/pipeline/watcher` | `setWatcher` | Turn the automatic trigger on or off, and say which it now is |
| `POST /api/v1/torrents/{infoHash}/cross-seed/search` | `searchCrossSeed` | Search a cross-seed for one torrent, on one tracker or on every eligible one |
| `POST /api/v1/torrents/{infoHash}/cross-seed/{tracker}/cut` | `cutCrossSeed` | Cut one torrent's cross-seed on one tracker |
| `POST /api/v1/torrents/{infoHash}/cross-seed/{tracker}/upload` | `uploadCrossSeed` | Create a torrent from one origin's files and publish it on one tracker |
| `POST /api/v1/trackers/{tracker}/broken-obligations/{infoHash}/seen` | `markBrokenObligationSeen` | Mark one broken obligation of a tracker seen |
| `PUT /api/v1/config/files/{name}` | `updateConfigurationFile` | Write one configuration file |
| `PUT /api/v1/config/secrets` | `updateSecrets` | Set secret values |
| `PUT /api/v1/notifications/preferences/{type}` | `updateNotificationPreference` | Switch one notification type on or off for the signed-in account |
| `PUT /api/v1/torrents/{infoHash}/cross-seed/exclusions` | `writeCrossSeedExclusion` | Exclude one pair, or a whole title, from the engine's future cross-seed passes |

## 2. Operations both declare, whose response carries different property names

None.

## 2b. Operations both declare, whose path parameter is spelled differently

None.

## 2c. Operations both declare, answered with a different status

None.

## 3. Fields the interface carries pre-formatted

The demand is the same for every one of them: supply the underlying fact and let the
interface format it.

| where | field |
| --- | --- |
| `CodeErrors` | `latest` |
| `CodeErrors` | `what` |
| `CodeErrors` | `where` |
| `Fact` | `secondaryLine` |
| `Fact` | `value` |
| `JournalRow` | `secondaryLine` |
| `JournalRow` | `value` |
| `PipelineExecution` | `cause` |
| `PipelineExecution` | `result` |
| `PipelineExecution` | `when` |
| `PipelineFact` | `result` |
| `PipelineFact` | `secondaryLine` |
| `PipelineRunSummary` | `duration` |
| `PipelineRunSummary` | `when` |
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
| `GET /api/v1/staging/media` (`readStaging`) | `QueueCard.kind` | `show` for a card whose kind nothing says (a folder of the ingest's or the `other` directory with no acquisition behind it), logged `http_v1.cards.kind_unknown` | `kind` is required and is `movie` or `show`: the contract has no member for an unknown kind (row 106) |
| `GET /api/v1/staging/media` (`readStaging`) | `QueueCard.poster`, `QueueCard.withoutPoster` | `null` and `true` on every card | the card read model knows no poster |
| `POST /api/v1/staging/media/{mediaId}/continue` (`continueStagedMedia`) | request `choice` | every outcome resumes the tunnel; a picked title is logged `http_v1.staging.choice_not_applied`, not applied | no verb applies a picked title to a staged medium yet |
