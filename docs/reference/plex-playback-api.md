# What TorrentMate reads of the Plex server for its playbacks

PlexRemote's reads (`api/plex_playback.py`, `app/playback/`) are GETs alone; what acts on a player is
`api/plex_remote.py`'s and nothing else's (`app/remote/`).

## What is asked, and how often

The supervisor's listener, one per environment, and nothing when `playback.record` is off.

| Request | When |
| --- | --- |
| `/:/eventsource/notifications?filters=playing` | one connection, kept open; reopened after 5, 15 then 60 s |
| `/status/sessions` | after a notification, at most once a second; every 30 s while something plays; every 5 min otherwise |
| `/library/metadata/{key}?includeGuids=1&includeChapters=1&includeMarkers=1` | once per item that starts, and when the remote reads it |
| `/status/sessions/history/all` | at start and every hour, from where the last reading ended |
| `/library/all?type=2&includeGuids=1` | every hour: how many episodes of each show the server's owner has watched, marks included |
| `/accounts`, `/devices`, plex.tv `/api/v2/home/users` | at start, once a day, and on an account or device never met |
| `/library/sections`, section listings, `/allLeaves` | at the import, for the rows that carry no provider id |
| `/:/prefs` | at start: the threshold of « watched » |

The web process asks `/library/metadata/{key}/thumb` when a screen shows a viewing of a medium the library holds
no poster of, and what the remote asks (below).

## What is recorded

- A viewing heard live carries its start, the time watched, the delivery and the device. One known by the server's
  history alone carries its end only; `marked` when it was marked as watched by hand (a burst under 20 s apart).
- The history is joined to what was heard (same account, same item, within 10 min), never written twice.
- The whole history the server holds is imported once; nothing is deleted unless `playback.keep_days` is set.

## Who sees what

`playback.view` sees who watches what: what plays now, the history, its filters and pictures, a sheet's « Vu par »,
everybody's; without it none of it is read nor its events relayed. It is the Admin's alone by default, and
everybody's history is recorded whoever may read it. `playback.command` is the remote, the home role's by default:
the devices it may command and what is on the one commanded, through the remote's own reads, which name nobody (no
watcher, no author of the last act, only whether it was the reader's) and list no screen playing away from home, nor
a device never ready here. Own viewings are those of the plex.tv identity
the account is linked to; without `playback.view`, « next episode » is offered only on a device whose last watcher
is the account. `playback.stop` ends a playback, and means nothing without `playback.view`. The account says
`remoteOn`: « Lecture » is drawn for `playback.view`, or for `playback.command` once the remote is on. Neither
Plex's identifiers, session ids nor tokens are served.

A medium's viewings are asked by provider, id and kind (`readViewings`, « Vu par »): matched on the id the viewing
names, or one its Plex item carries (`plex_item_id`, every guid kept when the item is read), a show's being its
episodes'; never on a title. « Vu par » also says the show's aired total, the seasons read's figure.

## The remote

Nothing below was tried on a real device, and nothing was sent to the real server. It is built on python-plexapi's
reading of Plex Companion and on the study's trial script, against a fake server.

- Everything goes through the server, with `X-Plex-Target-Client-Identifier`, TorrentMate's own
  `X-Plex-Client-Identifier` (`torrentmate-remote-<environment>`) and a growing `commandID`.
- `/player/playback/play|pause|stop|skipNext|seekTo|skipTo|setStreams|setParameters|refreshPlayQueue`
  (`type=video`), `/player/timeline/poll?wait=0`, `/player/playback/playMedia` with a temporary token from
  `/security/token` (never the owner's) and the server's address on the route to the device when `PLEX_URL` is a
  loopback, `/playQueues`, `/status/sessions/terminate`.
- `/status/sessions/terminate` is sent as a POST, as developer.plex.tv documents it (`sessionId`, `reason`). Where
  that is refused or unknown it is sent again as a GET, which is what python-plexapi sends. Neither was tried on the
  real server.
- « Continue on » (`POST /remote/devices/{deviceId}/continue`): the new player starts first (`playMedia` at the
  position read just before), its timeline is polled for 15 s at most until it plays the item, its audio and
  subtitle streams are set, and only then is the first playback terminated. A start never seen leaves the first one
  playing; no `stop` is sent to the new one.
- `/clients` at most every 10 s, and only when the remote, its devices or a playback is read by one who commands.
- `conf/remote_scope.may_command` is asked before each request: every announced device, and in development the listed
  ones alone.
- A device Plex does not list in `/clients` is not commanded, and not shown: it is listed as `seen` only when it was
  ready before. Nothing says why it is missing, and it is ready at the first listing that holds it, with no restart.
- Televisions take the same protocol, with no code per brand, model or version (the operator, 2027-01-02: the
  application is generic). Each is what it announces. Phones, tablets and browsers are never commanded.
- `everReady` (`GET /remote/devices`) says whether any television ever took commands here. The page « Lecture »
  is open to who holds `playback.command` as soon as the remote is on: with no player found, it says so, and under the
  remote a note says where they are looked for, the Plex server's local network.

### What the device takes, and what stands if it does not

None of this was tried: each ability stands alone, and the log corrects it.

| Ability | Read from | Without it, or refused |
| --- | --- | --- |
| Play, pause, seek, stop, volume | `controllable` of the timeline | the button leaves |
| Language and subtitles | `audioStream`, `subtitleStream` | the button leaves; a refusal withdraws it for that application version |
| Next, previous | `skipNext`; the play queue; the show's episodes | `skipTo` in the queue, then a new queue started at the neighbour; `skipPrevious` is never sent |
| Start at a time | `offset` of `playMedia` | started at the beginning, then `seekTo` |
| Queue in our order | `/playQueues` | at random, Plex's own `shuffle=1` |
| Change the queue | `playqueues` among `protocolCapabilities` | `queue.editable` false: no handle, no shuffle, no stop-after |
| Chapters, credits | `includeChapters`, `includeMarkers` [field names not verified] | none drawn; an entry that cannot be read is left out |

The log: `plex.remote_answer` (path, status, content type, names of the answer's fields), `remote.command_answer`
(device number, command, outcome, platform, product, version), `remote.device_abilities` (what it announces, once
per change) and `remote.ability_withdrawn`. No title, no device name, no account.

## Not captured

One running session was captured (an Apple TV, direct play, 2027-01-01, field names only): `Player` carries
`machineIdentifier`, `product`, `version`, `platform`, `local`, `relayed`, `state`, `userID`,
`playbackSessionId`; `Session` carries `id`, `bandwidth`, `location`; a direct play has no `TranscodeSession` and
`Part.decision=directplay`; the codecs are on `Media`. A converted playback was not captured: it is read as
python-plexapi names it. An absent field is tolerated. A player may
play and be listed by no `/clients`: playing and not commandable is a normal case. The shapes of the history, `/accounts`, `/devices` and `/api/v2/home/users` were read on
the real server on 2027-01-01 (field names and types only).
