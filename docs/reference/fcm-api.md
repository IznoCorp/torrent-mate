# Firebase Cloud Messaging (HTTP v1) — Reference

The push channel of the ratio alert (Q10, 2026-10-01): one data-only web-push message to one
browser of one device, Android and iOS (the installed PWA). Client:
`personalscraper/api/notify/fcm.py` (`FcmSender`). Design: `docs/features/backend-bricks/fcm-push/DESIGN.md@b657c5957`.
Nothing here was read from a live call: every fact is Firebase's or WebKit's public documentation,
cited per section; the operator's probe confirms the credential path once the project exists.

## Table of Contents

- [Authentication](#authentication)
- [Send endpoint](#send-endpoint)
- [Message shape](#message-shape)
- [Error handling](#error-handling)
- [What `delivered` proves](#what-delivered-proves)
- [Tokens and their lifetime](#tokens-and-their-lifetime)
- [The web client](#the-web-client)
- [iOS](#ios)
- [The worker](#the-worker)
- [The dispatcher](#the-dispatcher)
- [Setup — the operator's steps](#setup--the-operators-steps)
- [The probe](#the-probe)
- [Test samples](#test-samples)

## Authentication

Source: `https://firebase.google.com/docs/cloud-messaging/send/v1-api` (« Authorize send requests »).

- A **service account** of the Firebase project, as a JSON file (« Project settings → Service
  accounts → Generate new private key »). It is the ONE secret: `FCM_SERVICE_ACCOUNT_FILE` in `.env`
  names its path (`~/.torrentmate/secrets/fcm-service-account.json`, mode 600, outside every checkout).
- An OAuth 2.0 **access token** is minted from it with the scope
  `https://www.googleapis.com/auth/firebase.messaging` — by `google-auth`
  (`service_account.Credentials.from_service_account_file(...).refresh(Request(...))`), valid about an
  hour, reused until it expires. `firebase-admin` is NOT used: it pulls gRPC, Firestore and Storage
  for one HTTP call.
- Sent as `Authorization: Bearer <access token>`.
- The legacy server-key API is gone (2024).

**Secrets never appear anywhere** (the `api/plex.py` discipline): the access token in the header
only, the device token in the JSON body only; failures log the exception TYPE and FCM's
`errorCode`, never the exception, `exc_info` or a body; no redirect followed. google-auth's
`Request` closes its session when collected — the sender holds ONE for its lifetime, else each
refresh would close the session the sends use.

## Send endpoint

```
POST https://fcm.googleapis.com/v1/projects/{projectId}/messages:send
Authorization: Bearer <access token>
Content-Type: application/json

{"message": {...}, "validate_only": true?}
```

`projectId` is read from the service-account file (`project_id`). `validate_only` checks the request
without delivering it (the probe's credential check). 200 answers `{"name": "projects/…/messages/…"}`.

## Message shape

Source: `https://firebase.google.com/docs/reference/fcm/rest/v1/projects.messages`.

The application sends a **data-only** web-push message — the service worker, not the browser,
composes what is shown, from the catalogue of the recipient's language, `fr.json` or `en.json`
(no sentence on the wire):

```json
{
  "message": {
    "token": "<registration token>",
    "webpush": {
      "headers": {"TTL": "86400", "Urgency": "normal"},
      "data": {"code": "tracker.ratio_low", "params": "{\"ratio\": 1.12, \"tracker\": \"c411\"}",
               "link": "/trackers/c411", "tag": "ratio-c411", "language": "fr"}
    }
  }
}
```

- every `data` value is a STRING (FCM's rule) — `params` is JSON-encoded;
- `language` is the RECIPIENT ACCOUNT's language (`Account.language`, `"fr"` or `"en"`), filled by
  the server per account (FG-2 A; the contract's `PushCode`): the worker words the code in it, and in
  English when it is absent or names a language the interface does not speak (OPEN-2 B).
  `PushMessage.language` carries it; the sign-in notice (`account.sign_in.*`,
  `app/accounts/sign_in_notice.py`) fills it from the recipient account. No FCM sender is composed
  yet: the application's push channel is `UnconfiguredPush`, which logs `push.not_configured` and
  sends nothing;
- `link` is a same-origin path (`PushMessage` refuses anything else); the worker's
  `notificationclick` opens or focuses it; `fcm_options.link` is NOT used (it wants an absolute HTTPS
  URL and applies only to notification messages);
- `TTL` (seconds FCM keeps it for an offline device) and `Urgency` (`normal` / `high`) are Web Push
  headers. `urgency_of(code)` (`api/notify/fcm.py`) is the one rule every site that builds a message reads: every
  `system.*` code (`run_failed`, `disk_full` and its variants, `service_down` and its variants, `supervisor_down`, so the
  refused-boot push too) and `account.sign_in.unknown_device` (a security alert) go at `Urgency: high`, because
  Android may hold a `normal` message for an idle phone until a maintenance window; every other code is `normal`;
- `tag` is `tag_of(code, object)`: the code and what the push is about (a torrent and its tracker, a tracker, a
  service, a disk, a step, a disk and the followed download that waits on it; `system.supervisor_down` has no object and carries the code alone). A repeat about the
  same object replaces the notification on screen, another object's stays, and the worker's `showNotification`
  passes `renotify: true` (valid only with a tag) so the repeat still rings;
- `resent` (`"true"`, else absent) says that the push may have reached the device already, its process having died as it
  was sent: the worker passes `renotify: false`, so it takes the former's place in silence, and rings if there was none.

## The night

From 22:00 to 8:30 Europe/Paris only the three emergencies are sent (`system.supervisor_down`, or a
`system.service_down` naming the supervisor; `obligation.breached*`; `account.sign_in*`). The channel of every process
(`app/notifications/quiet_nights.py`, `QuietChannel`) keeps the rest in the push memory, and the supervisor tells it
from 8:30: one thing alone under its own code, link and tag; several as one `night.grouped*` push, tagged by the day.
`PushMessage.proof` says what is read before a thing is told (a service back, a question answered, a medium gone), and
`PushMessage.parts` the things a message that counts several is made of; neither is sent.

## Error handling

Source: `https://firebase.google.com/docs/cloud-messaging/error-codes`,
`https://firebase.google.com/docs/reference/fcm/rest/v1/ErrorCode`.

An error answer is `{"error": {"code", "message", "status", "details": [...]}}`; an FCM-specific
failure carries a detail of `@type` `type.googleapis.com/google.firebase.fcm.v1.FcmError` with
`errorCode`. The sender reads `errorCode`, else `status`, else the HTTP status:

| errorCode / status | HTTP | `PushOutcome` | What the caller does |
| --- | --- | --- | --- |
| — | 200 | `delivered` | — (FCM ACCEPTED it, nothing more: see below) |
| `UNREGISTERED` | 404 | `token_dead` | revoke the subscription |
| `SENDER_ID_MISMATCH` | 403 | `misconfigured` | stop the fan-out, revoke NOTHING — one project serves every environment (F-2), so another sender means our service account is the wrong project, not a dead token |
| `INVALID_ARGUMENT` | 400 | `rejected` | keep it, count it — the payload or the token's format |
| any 429: `QUOTA_EXCEEDED`, `RESOURCE_EXHAUSTED`, no code | 429 | `quota_exceeded` | the PROJECT's quota: stop the fan-out, back off ≥ 60 s (`Retry-After` when longer) |
| `UNAVAILABLE` / `INTERNAL` | 503 / 500 | `retry_later` | re-send after `Retry-After` |
| `THIRD_PARTY_AUTH_ERROR` | 401 | `misconfigured` | the project's web-push credentials (VAPID / APNs) |
| `UNAUTHENTICATED` / `PERMISSION_DENIED` / `NOT_FOUND` (no `errorCode`) | 401 / 403 / 404 | `misconfigured` | OUR credentials or project id — never the device's token |
| a refused token grant (`invalid_grant`), an unreadable file | — | `misconfigured` | Système says the channel is broken |
| no answer, a timeout | — | `unreachable` | the caller decides |

A 404 is a dead TOKEN only when FCM's own `errorCode` says so. The quota is decided once, in
`classify`, on the 429 itself; the dispatcher reads the outcome, never an error string.
`Retry-After` is read as seconds or as an HTTP date; a non-finite value (`inf`, `1e400`, `nan`) is
no answer, and a finite one is clamped to a day (`RETRY_AFTER_CEILING_SECONDS`: the default TTL of
a message — FCM drops it by then, so a longer wait is never useful). The sender retries nothing
(NE-DOIT-PAS-8); the one retry left is google-auth's, on a transient token-grant failure (5xx, 408,
429, `server_error`: 3 attempts with exponential back-off), each attempt bounded by the sender's
`_TIMEOUT` instead of google-auth's 120 s default.

## What `delivered` proves

`PushOutcome.DELIVERED` (logged as `delivered` in `push.dispatched`, stored as the subscription's
`last_outcome`) means **FCM answered HTTP 200**: it accepted the message for the device. HTTP v1 has no
per-message receipt, so a 200 does not prove that the phone received it, nor that its worker showed
it: a phone in Doze, offline or with Chrome battery-restricted holds the message until a window opens
(or until the TTL, 24 h by default, drops it). The stored word is not renamed (no migration for a
word); read it as « accepted ».

**The receipt check**, needing nothing on the phone: when the worker runs `showNotification`, the
browser fetches the notification's `icon` (`/pwa-192.png`) and `badge` (`/maskable-192.png`), both
served `Cache-Control: no-store`, so every display reaches the reverse proxy's access log. A push was
SHOWN when that log holds an Android request of `/pwa-192.png` with `Sec-Fetch-Dest: image` (the
install pre-cache fetches carry `dest=empty`, another signature) within about 2 s of the
`push.dispatched` line. No such request after the line: the worker did not run for it (deferral or
loss after acceptance); the first request that does show up measures the deferral.

## Tokens and their lifetime

Source: `https://firebase.google.com/docs/cloud-messaging/manage-tokens`.

- A registration token identifies ONE browser on ONE device, for ONE origin — dev, staging and prod
  hold different tokens for the same phone (one Firebase project serves the three, F-2 = A).
- A token idle 270 days expires; Firebase recommends a monthly refresh and a timestamp per upload.
  The client re-sends its token at every start; the store upserts it.

## The web client

Source: `https://firebase.google.com/docs/cloud-messaging/js/client`.

- HTTPS only; a « Web Push certificate » (VAPID key pair) generated in the console, its PUBLIC key
  given to the SDK; the web app's `firebaseConfig` and the VAPID public key are public values.
- The SDK registers its own `firebase-messaging-sw.js` by default; the application passes its OWN
  worker registration instead (`serviceWorkerRegistration`) — one worker, no second one.
- The permission is asked from a direct user gesture only.
- **The token API, settled against the pinned SDK** (`firebase` 13.5.1, exact pin in
  `webui/design/package.json`; it carries `@firebase/messaging` 0.13.4, whose `index-public.d.ts` is
  the same file as in 0.13.3, the package of `firebase` 12.19.0 and 13.4.0, and whose ES module
  differs from it by its version string only — the 13.0.0 major's breaking changes are in
  `@firebase/ai`; sources: the firebase-js-sdk releases and the two installed packages, compared). `getToken` and `deleteToken` are both marked deprecated there:
  `getToken` in favour of `register` + `onRegistered`, which deliver a Firebase Installation id (FID),
  the SDK noting that « the backend send API supports FID as a target »; `deleteToken` in favour of
  `onUnregistered`, which reports the FID no longer active. The HTTP v1 reference documents
  `message.token` as an FCM REGISTRATION TOKEN, and that is what `getToken` returns — so the client
  keeps `getToken` and `deleteToken`; `GetTokenOptions` (`vapidKey`, `serviceWorkerRegistration`) is
  unchanged and `RegisterOptions` has the same shape. `onMessage` is not used (the worker's `push`
  listener shows every message). The switch to the FID, once Firebase documents it as a v1 target, is
  confined to `src/lib/push-registration.ts`. The SDK is imported lazily, on the device that turns
  notifications on.
- `webui/design/src/lib/push-registration.ts`: `pushSupport()` (`unsupported`,
  `needs-install` — told BEFORE the API check, since a Safari tab on iOS defines no push API —,
  `available` with the permission), `registerPush(config, submit)` (asks first, before any await),
  `refreshPush(config, submit)` (every start, never asks; it re-sends the token only while this
  device's push subscription exists — `registration.pushManager.getSubscription()` not null — and
  the permission does not read `denied`: `unregisterPush` removes the subscription and leaves the
  permission granted, so a device turned off stays off, and iOS may read `default` with the
  subscription still there), `unregisterPush(config, revoke)` (the server forgets the token, then the SDK deletes it — the
  configuration is needed to reach the SDK's messaging instance, which the DESIGN's signature omitted).
- `deleteToken` takes no registration and, on a messaging instance none is bound to, registers the
  default `firebase-messaging-sw.js`: the client's `forget` first binds the application's registration
  with `getToken` (the SDK's only public way; an existing token is read back, none minted).

## A dead token

A token revoked as `token_dead` is never revived: `registerPushDevice` refuses it 409
`device.token_dead`, whoever presents it. The SDK keeps the token it holds, so the client
(`registerPush`, `refreshPush`) answers that refusal by dropping the push subscription — `getToken`
mints a new token for a new subscription — and posting the new one, once. `deleteToken` is not
used for it: it first asks FCM to delete the dead token and, refused, throws and keeps it.

## iOS

Source: `https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/`,
`https://firebase.blog/posts/2023/08/fcm-for-safari/`.

- iOS / iPadOS ≥ 16.4, ONLY for a web app added to the home screen with `display: standalone`
  (the manifest of `webui/installable.py` declares it); no Apple developer account.
- The permission from a direct user gesture — the opening offer's tap (F-3).
- Every push must SHOW a notification: the worker never stays silent (an unknown code shows the
  catalogue's generic line).
- The permission may read `default` after a reload (`firebase-js-sdk#8269`): the client re-sends its
  token at every start when the device's push subscription exists, unless the permission reads
  `denied` (`default` with a subscription is kept); the server upserts, except a dead token (below).

## The worker

`webui/design/sw.js` — `push` composes the notification from the `push` namespace of
`fr.json` and `en.json` (both written into the worker at build time at `__PUSH_TEXTS__`, by
language; the build refuses a catalogue without `push.generic` and a worker where a placeholder
survived — `worker-source.mjs`): the catalogue the message's `language` names, else English
(`PUSH_DEFAULT_LANGUAGE`); the code looked up in it as a dotted path, `{{param}}` filled from the
JSON-encoded `params`, that language's generic line for anything it cannot word. `notificationclick` focuses an open window of the application and hands it
the message's link, or opens one there; any link that is not a same-origin path opens `/`. The page goes there by its
own router and asks first about what is not saved (`src/app/notification-tap.ts`); a window that says no (the sign-in
screen) or nothing within about two seconds (an older version, a frozen page) is loaded at the link by the worker.

## The dispatcher

`personalscraper/push/dispatch.py` — `PushDispatcher.notify_account(account_id, message)`; its
`DispatchReport` adds `retry_after_seconds` (the longest back-off a deferral asked for) to the
DESIGN's fields, since the re-send is the caller's. A `misconfigured` answer and a
`quota_exceeded` one stop the fan-out; the store is `personalscraper/push/store.py`, its DDL adopted
by K0's `app` baseline.

## Setup — the operator's steps

F-1, his hand (nothing is assumed created): the Firebase project; a Web app (copy `firebaseConfig`);
Cloud Messaging → Web configuration → « Generate key pair » (copy the public key); Service accounts →
« Generate new private key » (the JSON file, mode 600, `FCM_SERVICE_ACCOUNT_FILE`); check that
« Firebase Cloud Messaging API (V1) » is enabled. FCM has no per-message price (to confirm at
`https://firebase.google.com/pricing` when he creates it).

## The probe

`! python scripts/fcm-probe.py --validate-only` — mints an access token from his file and sends a
`validate_only` message to a placeholder token. `INVALID_ARGUMENT` is the EXPECTED answer (a credential
fault answers 401 / 403 before the token is read); `misconfigured: <code>` names what is wrong. It
prints codes only.

## Test samples

`docs/reference/_samples/fcm/` — one file per documented answer (`{status, headers, body}`),
HAND-WRITTEN from the error-code pages above (no project existed); see its `README.md`. Suite:
`tests/unit/test_fcm_sender.py` (every outcome, the request's shape, the grant, the leak suite on the
production console renderer, the probe's verdict).
