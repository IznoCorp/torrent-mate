// THE KEY A FOLLOW IS ADDRESSED BY (K3-G1, the operator's ruling O-1 A).
//
// Every operation that names a follow — its pause, its quality, its search, its
// grab, its completeness, a season of it — carries `<provider>:<providerId>` in
// its path: the medium's own identity, TVDB first for a show and TMDB first for
// a film. It names a medium followed or not, and a removed follow; a title does
// neither (two media may share one), and the contract refuses it.
//
// A SURFACE CARRIES THE KEY BESIDE ITS VERB OR IN ITS ADDRESS: a title is never crossed to one, and an act that
// carries none does not leave.
import { mediaRefOf, refKey } from "./membership";
import { asMediaKind, type MediaKind } from "./same-medium";

/**
 * The key one medium is addressed by in a follow's operations.
 *
 * @param medium Anything carrying the medium's provider identifiers and its kind: a follow, a card.
 * @returns `provider:providerId`, or null when the medium names no provider.
 */
export function followKeyOf(medium: { ids?: Record<string, number | string> | null; kind?: string | null }): string | null {
  const ref = mediaRefOf(medium.ids, medium.kind);
  return ref === null ? null : refKey(ref);
}

/**
 * Whether a follow or a card is of the medium a key and a kind name.
 *
 * THE KIND COUNTS: TMDB numbers films and shows apart, so one key can name a film and a show. A kind nobody says,
 * on either side, tells nothing apart: the key alone decides.
 *
 * @param medium Anything carrying the medium's provider identifiers and its kind.
 * @param key The medium's key.
 * @param kind The medium's kind, null where nothing says it.
 * @returns True when the key is the medium's and the kinds do not differ.
 */
export function isOfMedium(medium: Parameters<typeof followKeyOf>[0], key: string, kind: MediaKind | null): boolean {
  const own = asMediaKind(medium.kind);
  return followKeyOf(medium) === key && (own === null || kind === null || own === kind);
}

/**
 * The path segment a key travels in: its colon is encoded, as any reserved character.
 *
 * @param key The follow's key.
 * @returns The encoded segment.
 */
export function followSegment(key: string): string {
  return encodeURIComponent(key);
}
