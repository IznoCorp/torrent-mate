# What TorrentMate reads of the Plex server for its playbacks

PlexRemote's reads (`api/plex_playback.py`, `app/playback/`). Every request below is a GET.

## What is asked, and how often

The supervisor's listener, one per environment, and nothing when `playback.record` is off.

| Request | When |
| --- | --- |
| `/:/eventsource/notifications?filters=playing` | one connection, kept open; reopened after 5, 15 then 60 s |
| `/status/sessions` | after a notification, at most once a second; every 30 s while something plays; every 5 min otherwise |
| `/library/metadata/{key}?includeGuids=1` | once per item that starts |
| `/status/sessions/history/all` | at start and every hour, from where the last reading ended |
| `/accounts`, `/devices`, plex.tv `/api/v2/home/users` | at start, once a day, and on an account or device never met |
| `/library/sections`, section listings, `/allLeaves` | at the import, for the rows that carry no provider id |
| `/:/prefs` | at start: the threshold of « watched » |

The web process asks Plex for one thing: `/library/metadata/{key}/thumb`, when a screen shows a viewing of a medium
the library holds no poster of.

## What is recorded

- A viewing heard live carries its start, the time watched, the delivery and the device. One known by the server's
  history alone carries its end only; `marked` when it was marked as watched by hand (a burst under 20 s apart).
- The history is joined to what was heard (same account, same item, within 10 min), never written twice.
- The whole history the server holds is imported once; nothing is deleted unless `playback.keep_days` is set.

## Who sees what

Own viewings are those of the plex.tv identity the account is linked to (`playback.view`). `playback.see.home` adds
what plays **now** for the owner and the members of the home; `playback.see.all` adds everybody, now and before.
Neither Plex's identifiers, session ids nor tokens are served.

## Not captured

One running session was captured (an Apple TV, direct play, 2027-01-01, field names only): `Player` carries
`machineIdentifier`, `product`, `version`, `platform`, `local`, `relayed`, `state`, `userID`,
`playbackSessionId`; `Session` carries `id`, `bandwidth`, `location`; a direct play has no `TranscodeSession` and
`Part.decision=directplay`; the codecs are on `Media`. A converted playback was not captured: it is read as
python-plexapi names it. An absent field is tolerated. That Apple TV (Plex 2026.24.1) is listed by no
`/clients`: playing and not commandable is the normal case. The shapes of the history, `/accounts`, `/devices` and `/api/v2/home/users` were read on
the real server on 2027-01-01 (field names and types only).
