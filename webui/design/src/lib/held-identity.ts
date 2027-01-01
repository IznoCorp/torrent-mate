// WHAT THE CACHE ALREADY KNOWS ABOUT A MEDIUM, and the identity an act carries.
//
// THE SCREEN OF A MEDIUM IS ADDRESSED BY PROVIDER IDENTITY (DOIT-11), and so is every act on it: a card, a
// poster, a panel's button carry the identity their row was drawn with (`identityTarget`). Two media may share a
// title, so a title is never made into an identity where the row serves one.
//
// WHAT STILL HOLDS A TITLE ALONE (a release screen's address, a key asked for a typed title) asks the cache here,
// and is answered only where every medium of that title held is the same one. It names no subject: it walks every
// cached answer, whichever list the item came from.
import type { CarriedIdentity } from "./navigation-entry";
import { sharedQueryClient } from "./query-client";

/* How deep an answer is walked. A list is an array (1), or an array under one
   key of an envelope (2) — `{ items }`, `{ results }`, a bucket of a queue —
   and an item's own nested arrays (a cast, a season list) hold no identity
   worth reaching, so nothing deeper is read. */
const DEPTH = 3;

/**
 * Every record of a cached answer that names a medium and carries its identifiers.
 *
 * Args:
 *     value: A cached answer, or a part of one.
 *     depth: How many more levels may be walked.
 *
 * Yields:
 *     What each record knows of its medium.
 */
function* identified(value: unknown, depth: number): Generator<CarriedIdentity> {
  if (value === null || typeof value !== "object" || depth < 0) return;
  const candidates = Array.isArray(value) ? value : [value];
  for (const candidate of candidates) {
    if (candidate === null || typeof candidate !== "object" || Array.isArray(candidate)) continue;
    const record = candidate as Record<string, unknown>;
    const named = record.t ?? record.title;
    if (typeof named === "string" && record.ids !== null && typeof record.ids === "object") {
      yield {
        title: named,
        poster: typeof record.poster === "string" ? record.poster : null,
        ids: record.ids as CarriedIdentity["ids"],
        kind: asMediaKind(record.kind ?? record.k),
      };
    }
  }
  for (const candidate of candidates) {
    if (candidate === null || typeof candidate !== "object") continue;
    for (const held of Object.values(candidate as Record<string, unknown>)) yield* identified(held, depth - 1);
  }
}

/**
 * Every medium the landed reads carry, in the order they are held.
 *
 * Yields:
 *     What each record knows of its medium; one medium comes once per read that lists it.
 */
function* everyHeld(): Generator<CarriedIdentity> {
  for (const query of sharedQueryClient?.getQueryCache().getAll() ?? []) yield* identified(query.state.data, DEPTH);
}

/** Provider identifiers, as a record serves them. */
type Identifiers = Readonly<Record<string, number | string | null | undefined>> | null | undefined;

/**
 * Whether two records are known to be of two media: a provider numbers them apart, or one is a film and the other
 * a show. Two records that share no provider are told apart by their years, one apart or none said telling nothing:
 * two catalogues may date one premiere on either side of a new year.
 *
 * Args:
 *     left: One record's identifiers, kind and year.
 *     right: The other's.
 *
 * Returns:
 *     True when they cannot be one medium.
 */
export function differentMedia(
  left: { ids?: Identifiers; kind?: unknown; year?: unknown }, right: { ids?: Identifiers; kind?: unknown; year?: unknown },
): boolean {
  const [one, other] = [asMediaKind(left.kind), asMediaKind(right.kind)];
  if (one !== null && other !== null && one !== other) return true;
  const shared = Object.keys(left.ids ?? {}).filter((provider) => left.ids?.[provider] != null && right.ids?.[provider] != null);
  if (shared.length > 0) return shared.some((provider) => String(left.ids?.[provider]) !== String(right.ids?.[provider]));
  const [since, theirs] = [Number(left.year), Number(right.year)];
  return since > 0 && theirs > 0 && Math.abs(since - theirs) > 1;
}

/**
 * What the cache holds about the one medium of a title.
 *
 * Args:
 *     title: The title a surface drew the item under.
 *
 * Returns:
 *     Its title, poster, identifiers and kind, or null when no landed read
 *     carries that title with identifiers, and when two media held share it: the title cannot say which.
 */
export function heldIdentity(title: string): CarriedIdentity | null {
  const asked = title.normalize("NFC");
  let match: CarriedIdentity | null = null;
  for (const held of everyHeld()) {
    if (held.title.normalize("NFC") !== asked) continue;
    if (match === null) match = held;
    else if (differentMedia(match, held)) return null;
  }
  return match;
}

/**
 * Whether a record is of the medium an identity names: it carries that provider's identifier, whatever others it
 * carries beside it. A kind nobody says, on either side, tells nothing apart.
 *
 * Args:
 *     medium: Anything carrying a medium's identifiers and its kind: a follow, a card, a held record.
 *     address: The medium's provider, its identifier there, and its kind when known.
 *
 * Returns:
 *     True when the record carries the identifier and the kinds do not differ.
 */
export function carriesIdentity(medium: { ids?: Identifiers; kind?: unknown }, address: ProviderAddress): boolean {
  if (String(medium.ids?.[address.provider] ?? "") !== address.id) return false;
  const own = asMediaKind(medium.kind);
  return address.kind === undefined || own === null || own === address.kind;
}

/**
 * What the cache holds about the medium one identity names.
 *
 * Args:
 *     address: The medium's provider, its identifier there, and its kind when known.
 *
 * Returns:
 *     Its title, poster, identifiers and kind, or null when no landed read carries that medium.
 */
export function heldMedium(address: ProviderAddress): CarriedIdentity | null {
  for (const held of everyHeld()) if (carriesIdentity(held, address)) return held;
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

/** The address a link to a medium's sheet carries: its kind is always said. */
export type MediumIdentity = Required<ProviderAddress>;

/**
 * The address one set of provider identifiers is reached at.
 *
 * TVDB first, then TMDB — the order the sheet itself displays, so the address
 * and what it shows cannot drift apart.
 *
 * THE KIND TRAVELS WITH IT (row 533, D14). A film and a show can share one
 * TMDB number, so an address that drops the kind makes the server guess — and it
 * guessed the show. Every card already holds its `kind` beside its `ids`; this is
 * the one place that pairs them, and the kind is asked of every caller, so none can forget it.
 *
 * NO KIND, NO ADDRESS: where nothing says what the medium is, its number may be another title's, and a link to
 * it opened that title. The medium then has no sheet to lead to, as one no provider names.
 *
 * Args:
 *     ids: The provider identifiers, when there are any.
 *     kind: What the medium is, as the record the ids came from says it.
 *
 * Returns:
 *     The provider, its identifier and the kind, or null when neither provider is named or the kind is unknown.
 */
export function providerAddress(
  ids: Record<string, number | string> | null | undefined,
  kind: string | null | undefined,
): MediumIdentity | null {
  if (!ids) return null;
  const known = asMediaKind(kind);
  const named = ids.tvdb ? { provider: "tvdb", id: String(ids.tvdb) } : ids.tmdb ? { provider: "tmdb", id: String(ids.tmdb) } : null;
  return named === null || known === null ? null : { ...named, kind: known };
}

/**
 * The identity an act carries beside its verb, as a poster carries it (`data-provider`, `data-provider-id`,
 * `data-kind`): the medium is addressed by it, never by a title two media may share.
 *
 * Args:
 *     ids: The provider identifiers, when there are any.
 *     kind: What the medium is, as the record the ids came from says it.
 *
 * Returns:
 *     The attributes without their `data-`, or none where the medium has no address (`providerAddress`).
 */
export function identityTarget(
  ids: Record<string, number | string> | null | undefined,
  kind: string | null | undefined,
): Record<string, string> {
  const address = providerAddress(ids, kind);
  if (address === null) return {};
  return { provider: address.provider, "provider-id": address.id, kind: address.kind };
}

/**
 * The same identity written as an element's own attributes.
 *
 * @param ids The provider identifiers, when there are any.
 * @param kind What the medium is, as the record the ids came from says it.
 * @returns `data-provider`, `data-provider-id` and `data-kind`, or none where the medium has no address.
 */
export function identityAttributes(
  ids: Record<string, number | string> | null | undefined, kind: string | null | undefined,
): Record<string, string> {
  return Object.fromEntries(Object.entries(identityTarget(ids, kind)).map(([name, value]) => [`data-${name}`, value]));
}

/**
 * The identity an element carries, as `identityAttributes` wrote it.
 *
 * @param element The element tapped.
 * @returns The medium's address, or null when the element names no provider.
 */
export function identityOn(element: Element | null | undefined): ProviderAddress | null {
  const provider = element?.getAttribute?.("data-provider");
  const id = element?.getAttribute?.("data-provider-id");
  if (!provider || !id) return null;
  const kind = asMediaKind(element?.getAttribute("data-kind"));
  return { provider, id, ...(kind === null ? {} : { kind }) };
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
