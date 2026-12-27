// WHAT THE CACHE ALREADY KNOWS ABOUT AN ITEM, by the title a surface drew it under.
//
// A tap names a TITLE — a card's markup carries nothing else — and the screen it
// opens is addressed by PROVIDER IDENTITY (DOIT-11). Every card is drawn from a
// read that landed, and the list schemas declare `ids` and `poster`, so that read
// already holds the identity the tap needs. The crossing asks the cache, which is
// literally what the tap knew, rather than a table keyed by title.
//
// IT NAMES NO SUBJECT. It walks every cached answer for an object whose title is
// the one asked and which carries identifiers, and takes the first: the frame
// does not know which list the item came from, and must not.
import type { CarriedIdentity } from "./navigation-entry";
import { sharedQueryClient } from "./query-client";

/* How deep an answer is walked. A list is an array (1), or an array under one
   key of an envelope (2) — `{ items }`, `{ results }`, a bucket of a queue —
   and an item's own nested arrays (a cast, a season list) hold no identity
   worth reaching, so nothing deeper is read. */
const DEPTH = 3;

/**
 * Finds the first object under a value that is the titled item and carries ids.
 *
 * Args:
 *     value: A cached answer, or a part of one.
 *     title: The title asked, NFC-normalised.
 *     depth: How many more levels may be walked.
 *
 * Returns:
 *     What that object knows, or null.
 */
function found(value: unknown, title: string, depth: number): CarriedIdentity | null {
  if (value === null || typeof value !== "object" || depth < 0) return null;
  const candidates = Array.isArray(value) ? value : [value];
  for (const candidate of candidates) {
    if (candidate === null || typeof candidate !== "object" || Array.isArray(candidate)) continue;
    const record = candidate as Record<string, unknown>;
    const named = record.t ?? record.title;
    if (
      typeof named === "string" &&
      named.normalize("NFC") === title &&
      record.ids !== null &&
      typeof record.ids === "object"
    ) {
      return {
        title: named,
        poster: typeof record.poster === "string" ? record.poster : null,
        ids: record.ids as CarriedIdentity["ids"],
        kind: asMediaKind(record.kind ?? record.k),
      };
    }
  }
  for (const candidate of candidates) {
    if (candidate === null || typeof candidate !== "object") continue;
    for (const held of Object.values(candidate as Record<string, unknown>)) {
      if (held === null || typeof held !== "object") continue;
      const match = found(held, title, depth - 1);
      if (match !== null) return match;
    }
  }
  return null;
}

/**
 * What the cache holds about the item drawn under one title.
 *
 * Args:
 *     title: The title a surface drew the item under.
 *
 * Returns:
 *     Its title, poster, identifiers and kind, or null when no landed read carries an
 *     item of that title with identifiers — §11's explicit case, a medium
 *     nobody has identified.
 */
export function heldIdentity(title: string): CarriedIdentity | null {
  if (sharedQueryClient === undefined) return null;
  const asked = title.normalize("NFC");
  for (const query of sharedQueryClient.getQueryCache().getAll()) {
    const match = found(query.state.data, asked, DEPTH);
    if (match !== null) return match;
  }
  return null;
}

/** What a medium is. TMDB and TVDB number films and shows apart: `tmdb/53565` names a film AND a TV show. */
export type MediaKind = "movie" | "show";

/**
 * The kind a read, a card or a follow says, in the contract's two words.
 *
 * A download's `episode` and `season` are a show's; anything else says nothing.
 *
 * Args:
 *     raw: A `kind` as a record carries it.
 *
 * Returns:
 *     `movie`, `show`, or null when the value names no kind.
 */
export function asMediaKind(raw: unknown): MediaKind | null {
  if (raw === "movie") return "movie";
  return raw === "show" || raw === "episode" || raw === "season" ? "show" : null;
}

/** Where one medium is reached: its provider, its identifier there, and its kind when something knows it. */
export type ProviderAddress = { provider: string; id: string; kind?: MediaKind };

/**
 * The address one set of provider identifiers is reached at.
 *
 * TVDB first, then TMDB — the order the sheet itself displays, so the address
 * and what it shows cannot drift apart.
 *
 * THE KIND TRAVELS WITH IT (row 533, D14). A film and a show can share one
 * TMDB number, so an address that drops the kind makes the server guess — and it
 * guessed the show. Every card already holds its `kind` beside its `ids`; this is
 * the one place that pairs them, so no caller can forget it.
 *
 * Args:
 *     ids: The provider identifiers, when there are any.
 *     kind: What the medium is, when the record the ids came from says it.
 *
 * Returns:
 *     The provider, its identifier and the kind when known, or null when neither provider is named.
 */
export function providerAddress(
  ids: Record<string, number | string> | null | undefined,
  kind?: unknown,
): ProviderAddress | null {
  if (!ids) return null;
  const known = asMediaKind(kind);
  const named = ids.tvdb ? { provider: "tvdb", id: String(ids.tvdb) } : ids.tmdb ? { provider: "tmdb", id: String(ids.tmdb) } : null;
  if (named === null) return null;
  return known === null ? named : { ...named, kind: known };
}

/**
 * The identity an act carries beside its verb, as a poster carries it (`data-provider`, `data-provider-id`,
 * `data-kind`): the medium is addressed by it, never by a title two media may share.
 *
 * Args:
 *     ids: The provider identifiers, when there are any.
 *     kind: What the medium is, when the record the ids came from says it.
 *
 * Returns:
 *     The attributes without their `data-`, or none where the medium names no provider.
 */
export function identityTarget(
  ids: Record<string, number | string> | null | undefined,
  kind?: unknown,
): Record<string, string> {
  const address = providerAddress(ids, kind);
  if (address === null) return {};
  return { provider: address.provider, "provider-id": address.id, ...(address.kind === undefined ? {} : { kind: address.kind }) };
}

/**
 * The search the media route carries for one address: `?kind=`, or nothing.
 *
 * Args:
 *     address: The medium's address.
 *
 * Returns:
 *     `{ kind }` when the address knows its kind, otherwise undefined.
 */
export function kindSearch(address: Pick<ProviderAddress, "kind">): { kind: MediaKind } | undefined {
  return address.kind === undefined ? undefined : { kind: address.kind };
}

/**
 * The path of one `/api/v1/media/{provider}/{providerId}` read, `?kind=` included.
 *
 * Args:
 *     address: The medium's address.
 *     operation: The operation under the identity — `seasons`, `cross-seed`, `rescrape` — or none for the sheet.
 *
 * Returns:
 *     The path to ask.
 */
export function mediaReadPath(address: ProviderAddress, operation = ""): string {
  const base = `/api/v1/media/${encodeURIComponent(address.provider)}/${encodeURIComponent(address.id)}`;
  return `${base}${operation ? `/${operation}` : ""}${address.kind === undefined ? "" : `?kind=${address.kind}`}`;
}

/**
 * The search the media route accepts: `kind` when it is one of the two tokens, nothing otherwise.
 *
 * Args:
 *     raw: The route's search, as parsed from the address.
 *
 * Returns:
 *     `{ kind }`, or an empty search — an address with no kind, or a value that is none, reads as it always did.
 */
export function mediaSearch(raw: Record<string, unknown>): { kind?: MediaKind } {
  return raw.kind === "movie" || raw.kind === "show" ? { kind: raw.kind } : {};
}
