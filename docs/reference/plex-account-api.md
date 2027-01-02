# plex.tv Account API — Reference

> plex.tv's account side — reference for `api/plex_account.py` (`PlexAccountClient`) and
> `PlexClient.machine_identifier()` in `api/plex.py`.
> Scope: the Plex sign-in (a PIN, the identity behind a token, its access to THIS server), the account's
> watchlist, the owner's Plex Home, and how a person of the server is matched to an account.
> The server side (library refresh, match guard) is [`plex-api.md`](plex-api.md).
> Last updated: 2027-01-02

---

## Table of Contents

- [What this client is for](#what-this-client-is-for)
- [Sources and what is inferred](#sources-and-what-is-inferred)
- [Application identity](#application-identity)
- [Endpoints](#endpoints)
- [Access to this server](#access-to-this-server)
- [Errors — only a 401 refuses](#errors--only-a-401-refuses)
- [The user's token](#the-users-token)
- [The watchlist](#the-watchlist)
- [People of the server and accounts](#people-of-the-server-and-accounts)
- [The server's identifier](#the-servers-identifier)
- [Captures](#captures)
- [Manual probe](#manual-probe)
- [The Plex door on v1](#the-plex-door-on-v1)

---

## What this client is for

A person signs in with their Plex account (`docs/reference/product-intent.md` § 17). The client
creates a PIN on plex.tv, builds the page where the person confirms it, checks the PIN once per
call, reads the identity behind the token the PIN yields, and tells whether that identity owns
this server, belongs to its owner's Plex Home, is a user the server is shared with, or none of
these. What the application does with the answer (create, link, refuse an account; keep the
token; open a session) is not this client's: it is stateless.

It also reads an account's watchlist and the owner's Plex Home (below), outside any sign-in.

Design: `docs/features/backend-bricks/plex-sso/DESIGN.md@b657c5957`.

---

## Sources and what is inferred

| Fact | Source |
| --- | --- |
| PIN create / check, sign-in URL, client identifier generated once, 1 s polling | Plex's article « Authenticating with Plex » (`forums.plex.tv/t/authenticating-with-plex/609370`) |
| `GET /api/v2/user`: 200 valid, 401 invalid, anything else proves nothing | the same article |
| `resources` carries `clientIdentifier` (= a server's `machineIdentifier`), `owned` | python-plexapi `MyPlexResource`; the operator's capture |
| Answer shapes (`expiresIn` 1800 s on a fresh PIN, 10 s once claimed; the 401 envelope code 1001) | the operator's captures, 2026-10-04 |
| **A check of an expired PIN answers 404 (410 handled the same)** | **INFERRED** — no capture; the probe's fake and python-plexapi point at a 404 with plex.tv's error envelope (code 1020). Approved by the orchestrator 2026-10-04 |
| **`home: true` on a not-owned resource = a member of the owner's Plex Home** | **INFERRED, to confirm with a real Home member's capture** — the operator's account is in no Home; the test fixture `resources-home-derived.json` is derived from his own capture. Approved by the orchestrator 2026-10-04 |
| `GET /api/v2/home/users` with the owner's token answers the Home's members (`users[].id`, `users[].admin`) | read on the real server, 2027-01-01, field names only (`PlexAccountClient.home_users`) |

---

## Application identity

Every request carries three headers:

| Header | Value |
| --- | --- |
| `Accept` | `application/json` |
| `X-Plex-Product` | the product name, one per environment — what plex.tv lists under « Authorized Devices » |
| `X-Plex-Client-Identifier` | generated ONCE per environment and re-used (Plex's article); the caller persists it and passes it in |

plex.tv requires no application registration.

---

## Endpoints

Host `https://plex.tv`. Timeouts `(3.0, 10.0)`, one attempt (a person waits at the sign-in),
`allow_redirects=False`.

| Method | Call | Request | Answer → result |
| --- | --- | --- | --- |
| `create_pin()` | `POST /api/v2/pins?strong=true` | no token | 200/201 `{id, code, expiresAt, …}` → `PlexPin(id, code, expires_at)` (epoch from `expiresAt`, else `None`) |
| `sign_in_url(pin, forward_url=None)` | — (pure) | — | `https://app.plex.tv/auth#?clientID=…&code=…&context%5Bdevice%5D%5Bproduct%5D=…[&forwardUrl=…]` |
| `check_pin(pin_id, code)` | `GET /api/v2/pins/{id}?code=…` | no token | 200 with `authToken` → the token; 200 with `authToken: null` → `None` (pending); 404/410 → `PlexPinExpired` |
| `account(token)` | `GET /api/v2/user` | `X-Plex-Token` | 200 → `PlexAccount(plex_id, uuid, username, title, email, thumb, confirmed)`; 401 → `PlexTokenRefused` |
| `server_access(token, machine_identifier)` | `GET /api/v2/resources?includeHttps=1` | `X-Plex-Token` (the USER's) | 200 list → `PlexServerAccess`; 401 → `PlexTokenRefused` |
| `home_users(token)` | `GET /api/v2/home/users` | `X-Plex-Token` (the owner's) | 200 `users[]` → plex.tv id → administers the Home; nothing else kept (the answer also holds e-mails and PINs) |
| `watchlist(token)` | `GET https://discover.provider.plex.tv/library/sections/watchlist/all` | `X-Plex-Token` (the account's) | every page → titles with their ids; a list not read to its end is « unreachable » |

`check_pin` makes ONE call; the caller owns the cadence (at most once a second, Plex's own
figure — NE-DOIT-PAS-8).

An identity answer without an integer `id` or a non-empty `email` is « outside the protocol »
(`PlexAccountUnreachable`): the e-mail is what links a local account, the id is the key.
`confirmed` is true only when plex.tv answers the boolean `true` (the capture redacts it): an
e-mail plex.tv has not confirmed links nothing.

---

## Access to this server

`server_access` reads the account's resources with **the account's own token**, and looks for the
resource whose `clientIdentifier` equals this server's `machineIdentifier`:

| Resource | Result |
| --- | --- |
| present, `owned` | `OWNER` |
| present, not `owned`, `home` | `HOME` (inferred — see above) |
| present, neither | `SHARED` |
| absent, or the list is empty | `NONE` |

Why not Overseerr's way (`GET /api/users` with the OWNER's token): it would make the server hold
the owner's plex.tv token for every sign-in, a second long-lived secret for nothing. `owned`
names the owner just as well. plex.tv sends these booleans as JSON booleans; `1` / `"1"` are
read as true too.

---

## Errors — only a 401 refuses

| Error | When |
| --- | --- |
| `PlexTokenRefused` | plex.tv answered **401** to `account` or `server_access` |
| `PlexPinExpired` | `check_pin` got 404 / 410 |
| `PlexAccountUnreachable` | no answer, a timeout, any other status (5xx, 403, 429…), a body that is not JSON or not the expected shape |

Plex's article: only a 401 proves a token invalid. Every other failure is « unreachable », so a
person is never told « refused » because plex.tv was slow, and the sign-in page can open the
password fallback instead.

---

## The user's token

The token is the return value of `check_pin` and the argument of `account` / `server_access` —
nothing else. The server client's three rules (`plex-api.md` § « Three rules that keep the header
out of the output ») hold here too:

1. failures log `error=type(exc).__name__` and a path TEMPLATE (`/api/v2/pins/{id}`), never the
   exception and never `exc_info`;
2. every call catches `Exception` and raises a `PlexAccountError` outside the `except` block —
   **neither its cause nor its context** — whose text names the path and the status or exception
   type only;
3. no redirect is followed.

`PlexPin.code` and `PlexAccount.email` are kept out of their `repr`; `repr(PlexAccountClient)`
names the product only. `tests/unit/test_plex_account.py::TestNoLeak` plants a token, a PIN code
and an e-mail in every failure path and asserts none reaches a log record, the console
renderer's output, an exception text or a `repr`.

---

## The watchlist

`GET https://discover.provider.plex.tv/library/sections/watchlist/all` with the account's own token. Plex publishes no
documentation of it: its applications and python-plexapi read it. Paged by `X-Plex-Container-Start` / `-Size`, sorted
`watchlistedAt:desc`; with `includeGuids=1` each entry carries its TMDB, TVDB and IMDb ids in `Guid` (read once on the
preprod, 2026-12-31: every entry carried the three). The answer bears an `ETag` and no rate header; no limit is published.

The hourly `plex-watchlist-refresh` job (`app/acquisition/plex_watchlist.py`) reads it for every account with a kept
token into `app.db` (`plex_watchlist`, migration 054). It is a list of its own beside the suggestions, read by its account
alone: none of its titles is a suggestion and the deck leaves them out; a title the library holds or a follow asks for is
said so and served last. Nothing is written to Plex, followed nor downloaded. A 401, a cut account or a forgotten token
empties the list; no answer keeps the last one. A 401 is also told to its account in the application, once for that token
(`account.plex.refused`): signing in again by Plex repairs it. An environment with no `PLEX_TOKEN_KEYS` keeps no token and reads none.

## People of the server and accounts

The server names who watches by its own number: `accountID` in `GET /status/sessions/history/all`, `id` in
`GET /accounts` (both with the operator's server token). `1` is the server's owner, `0` no account, and any other number
is the person's plex.tv id. `app/playback/history.py` keeps them in `app.db` (`plex_person`: `server_account_id`,
`plex_id`, `name`, `circle`), the owner's `plex_id` and the Home's members read from `home_users`.

An application account is that person when `plex_link.plex_id` equals `plex_person.plex_id`, or when the link says
`owner` and the person is the owner (`app/playback/service.py`). An account with no `plex_link` (password sign-in) is
nobody of the server: no viewing is its own.

The history (read on the real server, 2027-01-02, field names only):

| Fact | Detail |
| --- | --- |
| `accountID=<n>` as a query parameter | narrows the history to that person; `totalSize` is theirs |
| Fields of a row | `historyKey`, `ratingKey`, `key`, `type`, `title`, `grandparentTitle`, `grandparentKey`, `parentIndex`, `index`, `originallyAvailableAt`, `viewedAt`, `accountID`, `deviceID`, `librarySectionID`, thumbnails |
| A row whose item left the library | no `ratingKey`, no `key`, no `grandparentKey`, no thumbnail: only titles and numbers are left, so no provider id can be read for it |
| Provider ids | none in a row; they are read on the item (`includeGuids=1`), `plex_item_id` |
| What a row says | a viewing past the server's « watched » threshold, or a mark by hand; nothing of a playback given up |

plex.tv's developer page (`developer.plex.tv/pms/`) lists « List Playback History »; its parameters could not be read
there.

---

Apart from the watchlist, the suggestions draw on what the account watched (`app/acquisition/viewed_titles.py`, from
the viewings of its own Plex person): its own alone, none once it is cut or unlinked.

## The server's identifier

`PlexClient.machine_identifier()` — `GET <PLEX_URL>/identity` with the operator's server token →
`MediaContainer.machineIdentifier`. Read once and cached for the process lifetime (a server's
identifier does not change); fail-soft: `None` when the server does not answer, refuses the token
or answers something unparseable, and a failure is not cached. The sign-in never admits anyone
without it.

---

## Captures

`docs/reference/_samples/plex-account/` — the operator's run of
`scripts/plex-signin-probe.py --record` (2026-10-04), redacted by the probe's allow-list:
`server-identity`, `pin-created`, `pin-pending`, `pin-claimed`, `user-200`, `user-401`,
`resources-owner`. Plus `resources-home-derived.json`, **derived, not recorded** (its `derived`
key says how). Not captured: an expired PIN, a shared user's or a Home member's own resources.

---

## Manual probe

His hand only (it calls plex.tv and reads `PLEX_URL` / `PLEX_TOKEN`):

```bash
python scripts/plex-signin-probe.py            # sign in on the phone; prints plex_id, title, access
python scripts/plex-signin-probe.py --record   # also writes the redacted captures
python scripts/plex-signin-probe.py --record --record-expired   # also waits an unclaimed PIN out
```

The probe goes through `PlexAccountClient`; a recording session keeps the raw answers for
`--record`. A run with a household member's account would replace the derived Home fixture.

---

## The Plex door on v1

`personalscraper/app/accounts/plex_sign_in.py` (`PlexSignInService`) is this client's caller for the
sign-in (the watchlist job calls `watchlist`, the playback listener `home_users`), behind `startPlexSignIn` (`POST /api/v1/auth/plex/start`) and `signInWithPlex`
(`POST /api/v1/auth/plex`).

| Step | What happens |
| --- | --- |
| start | the client identifier read from `app_setting` `plex.client_identifier` (created once); `create_pin`; the PINs consumed or expired deleted (at most 100 a start); the PIN stored with the sha256 of a nonce; the nonce handed in the cookie `tm_v1_plex_pin` (HttpOnly, SameSite=Strict, Path=`/api/v1/auth/plex`, until the PIN expires) |
| finish | the PIN bound to the cookie's nonce, else `plex.pin_unknown`; past its expiry `plex.pin_expired`; a check claimed at most once a second (an atomic `UPDATE`), else 202 pending; `check_pin` → `account` → the server's identifier → `server_access` |
| owner | OWNER only when the identity's `plex_id` is the account behind `PLEX_TOKEN` (read once, cached); otherwise refused as no access |
| admit | one transaction: the account by `plex_id`, else a local account by e-mail (linked, only when plex.tv confirmed the e-mail), else a new one; the PIN used; the token sealed in the vault (no vault: not kept, `plex_token.not_kept` — a warning when `PLEX_TOKEN_KEYS` is set but malformed —, and a token sealed before is kept); then the session |

First role, applied at creation or link only: Admin for the owner, `Role.defaultFor` `plexHome` for a
Home member, `plexGuest` for any other user. `plex_link.server_access` stores `shared` for a Home
member (the column allows `owner` and `shared`). A local account linked by e-mail drops its password
and its role to its kind's (`account.demoted_from` keeps the role left, until an Admin gives one);
the owner keeps Admin and his password. A non-owner link also ends every session the dropped
password had opened (`plex_sign_in.password_dropped`, logged once the link is committed).

| Refusal | Code |
| --- | --- |
| no access, lost access, an owned resource under another account, an e-mail another identity holds, an e-mail plex.tv has not confirmed | 401 `auth.refused` |
| plex.tv refused the token the PIN yielded | 401 `plex.token_refused` |
| an account an Admin cut | 403 `auth.access_disabled` |
| plex.tv silent | 503 `plex.unreachable` |
| no Plex server configured (no `PLEX_TOKEN`) | 503 `plex.not_configured` |
| the server silent, its identifier empty, or plex.tv refusing the server's token | 503 `plex.server_unreachable` |

A refusal `auth.refused` or `auth.access_disabled` uses the PIN: polling it again answers
`plex.pin_unknown` without asking plex.tv. A 503 leaves the PIN open.

`web.plex_forward_url` (configuration, absolute `http(s)` address, default none) is where plex.tv
sends the sign-in window once confirmed; it is never derived from a request.
