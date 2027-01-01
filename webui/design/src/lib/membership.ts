// WHETHER ONE MEDIUM IS HELD, asked by its provider identity — the one read
// every surface that states the fact shares.
//
// A listing is paged, so « is it on a page I hold? » is a narrower question
// than « is it held? », and it answers « no » for a title on page two. This read
// is exact and answered from everything the library holds. It is written here,
// once, because the follow panel and the removal dialog ask it from two features
// that never import each other.
//
// THE WIRE KNOWS ONE IDENTITY, THE PROVIDER'S (operator ruling Q5 A). A medium no identifier names is not asked of
// the library: its title would answer another medium's.
import { read } from "./query-client";
import type { components } from "../contract/types";
import { MEMBERSHIP_KEY } from "./query-keys";

/** What the layer answers about one medium. */
export type Membership = components["schemas"]["LibraryMembership"];

/** A medium named by its provider identity. */
export type MediaRef = components["schemas"]["MediaRef"];

/** The providers an identity is read at, in the order a series names them. */
const SHOW_ORDER = ["tvdb", "tmdb", "imdb"] as const;
/** And a film: TMDB first. */
const MOVIE_ORDER = ["tmdb", "tvdb", "imdb"] as const;

/** What a medium nobody identified answers: the library cannot hold what it cannot name. */
const NOT_HELD: Membership = {
  inLibrary: false,
  rows: 0,
  incomplete: false,
  ids: null,
  kind: null,
};

/**
 * The identity one set of provider identifiers names — TVDB first for a series,
 * TMDB first for a film.
 *
 * @param ids The identifiers, when there are any.
 * @param kind The medium's kind, when known; a series' order otherwise.
 * @returns The identity, or null when no provider is named.
 */
export function mediaRefOf(
  ids: Record<string, number | string> | null | undefined,
  kind?: string | null,
): MediaRef | null {
  if (!ids) return null;
  for (const provider of kind === "movie" ? MOVIE_ORDER : SHOW_ORDER) {
    const held = ids[provider];
    if (held !== undefined && held !== null && String(held) !== "")
      return { provider, providerId: String(held) };
  }
  return null;
}

/**
 * The key one identity is written under — a selection's, a row's attribute.
 *
 * @param ref The identity.
 * @returns `provider:providerId`.
 */
export function refKey(ref: MediaRef): string {
  return `${ref.provider}:${ref.providerId}`;
}

/**
 * The identity one key names — the inverse of `refKey`.
 *
 * @param key The key a row's attribute carries, when it carries one.
 * @returns The identity, or null when the key names none.
 */
export function refOfKey(key: string | null | undefined): MediaRef | null {
  const cut = key?.indexOf(":") ?? -1;
  if (key == null || cut <= 0 || cut === key.length - 1) return null;
  const provider = key.slice(0, cut);
  if (!(SHOW_ORDER as readonly string[]).includes(provider)) return null;
  return { provider: provider as MediaRef["provider"], providerId: key.slice(cut + 1) };
}

/**
 * The membership read for one identity, as a query the cache and a producer share.
 *
 * @param ref The medium's provider identity.
 * @returns The query's key and function.
 */
export function membershipByRefQuery(ref: MediaRef) {
  return {
    queryKey: [
      "/api/v1/library/membership",
      ref.provider,
      ref.providerId,
    ] as const,
    queryFn: () =>
      read<Membership>(
        `/api/v1/library/membership?provider=${encodeURIComponent(ref.provider)}&providerId=${encodeURIComponent(ref.providerId)}`,
      ),
  };
}

/**
 * The membership read of a medium no identifier names: answered without asking, since nothing says which it is.
 *
 * @returns The query's key and function.
 */
export function unidentifiedMembershipQuery() {
  return { queryKey: [...MEMBERSHIP_KEY, "unidentified"] as const, queryFn: async (): Promise<Membership> => NOT_HELD };
}
