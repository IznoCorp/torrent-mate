# The MCP server

An assistant that speaks the Model Context Protocol does what an account does in TorrentMate, through the
application's own API. The web process serves it at `/mcp`: nothing more to install, no second service.

## Connecting

1. In the profile, « Accès pour un assistant »: name an access, choose what it may do (« Lecture seule », the
   default, or all the account may do) and how long it lasts (7, 30, 90 — the default — or 365 days). The key is
   shown once.
2. In the MCP client, add a server over **Streamable HTTP** at `https://<the interface's address>/mcp`, with the
   header `Authorization: Bearer <the key>`.

A client that only signs in through OAuth cannot connect yet.

## The protocol

Both the revision in force (`2026-07-28`: `server/discover`, each request carrying its version in `_meta` and in
the `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers) and the ones that open with `initialize`
(`2025-11-25`, `2025-06-18`, `2025-03-26`). Methods: `tools/list`, `tools/call`, `ping`. One POST, one JSON
answer: no stream, no protocol session, so a restart loses nothing. `GET` and `DELETE` answer 405.

It is written here (`personalscraper/http_v1/mcp/`) rather than with the `mcp` Python SDK: a stateless server of
tools needs a handful of methods, the authentication, the origin check, the bounds and the dispatch into the
application would have been written around the SDK all the same, and the SDK brings an event-stream server, a
token library and their own dependencies into the process.

## The tools

One per operation of `contract/openapi.json`, named by its `operationId`, its words and input schema the
contract's. `tools/list` pages by 50 and names only what the account may do now; a read-only access is shown the
reads (`GET`). Annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint`. A write takes an optional
`idempotencyKey`, the API's own `Idempotency-Key`.

A call is the operation's own request, made inside the process to the application: the perimeter, the
validation, the instance's ceiling, the admission and the idempotency key apply as they do to the interface. A
refusal is a tool error carrying the API's code. A picture comes back as image content, up to 2 MB; an answer
over 1 MB is refused and asks for the tool's own filters or pages.

**Not tools** (`http_v1/assistant_scope.py`, each with its reason; a test holds that every operation is a tool
or is named there): signing in or out, choosing or resetting a password, creating an account, sharing a Plex
profile with an account, reading or ending the signed-in browsers, creating, listing or revoking accesses,
registering a device for notifications, and writing the secrets. The event stream is not an operation of the
contract and is not served. Reading the secrets is a tool: it answers which are set, never a value.

## Confirmations

An operation that has its own confirmation keeps it (a digest, the state a preview answered, the list of videos).
Where the interface asks a person to confirm a removal or a rewrite, the tool also takes `confirm`: the exact
names of what goes. Without it, or with other names, nothing is done and the names are answered. The names are
read through the API with the caller's rights; one that cannot be read is its identifier.

This guards against a mistake, not against an assistant set on acting: it can read the names and send them. The
rights of the account and « Lecture seule » are the limits.

## Security model

- **The key** is 256 random bits, prefixed `tma_`. Only its SHA-256 is kept in `app.db`, compared in constant
  time. It is answered once, by a write that takes no `Idempotency-Key`, so no stored answer holds it. It is never
  logged.
- **Where it works**: `/mcp` only. No `/api/v1` route reads an `Authorization` header.
- **Who it is**: the account, its role and rights read at each request. A right taken away, a role changed, an
  account cut or deleted stops the next call. A password set, changed or reset, and an access cut, revoke the
  account's accesses with its sessions. An Admin sees and revokes every account's accesses.
- **What it never does**: more than the account; create, list or revoke accesses; sign in or out; set a
  password; link a Plex identity; read a secret.
- **The door**: an `Origin` other than the server's own is refused 403 (DNS rebinding); the body is at most
  1 MB; refused keys are counted per client as failed sign-ins are (5 a minute, then 429); one access makes at
  most 300 requests a minute. Each call is logged with the account, the access and the tool — never its arguments
  nor the key.
- **Off**: `mcp.enabled: false` and `/mcp` answers 404.

## Limits

- What an assistant reads (titles, file names, release names, error texts) comes partly from outside. Treat a
  full access as the account's password: give it to a client you trust, prefer « Lecture seule », and revoke what
  is no longer used.
- A key in a client's settings file is as safe as that file.
- No OAuth, no resources, no prompts, no change notifications.
