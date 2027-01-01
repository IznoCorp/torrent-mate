// THE PANEL ADDRESS OF A MEDIUM, made of SERVED IDS: `media:<kind>:<provider>:<providerId>`.
//
// A card, a tile and a reload name the same medium by it. A title is no address (served-state P2): two media share
// one, and nothing says which was meant.
import { followKeyOf } from "./follow-key";
import type { MediaKind } from "./held-identity";

/** The subject an address of ids carries: the kind, then the provider and its id. */
const BY_ID = /^(movie|show):(tvdb|tmdb):([^:]+)$/;

/** The medium an address of ids names. */
export type NamedMedium = { kind: MediaKind; provider: string; id: string };

/**
 * The address of a medium's panel, by the identity a read serves.
 *
 * @param title The title the medium is drawn under.
 * @param identity The medium's identifiers and kind, null where none is known.
 * @returns `media:<kind>:<provider>:<providerId>`, or `media:<title>` where nothing identifies the medium or
 *     says its kind: that address reopens nothing.
 */
export function mediumAddress(
  title: string,
  identity: { ids?: Record<string, string | number> | null; kind?: string | null } | null | undefined,
): string {
  const subject = identity == null ? "" : `${identity.kind}:${followKeyOf(identity)}`;
  return BY_ID.test(subject) ? `media:${subject}` : `media:${title}`;
}

/**
 * The medium a panel's subject names by its ids.
 *
 * @param subject What follows `media:` in the address.
 * @returns The medium, or null where the subject is a title.
 */
export function mediumOfSubject(subject: string): NamedMedium | null {
  const named = BY_ID.exec(subject);
  return named === null ? null : { kind: named[1] as MediaKind, provider: named[2], id: named[3] };
}

/**
 * The address of the panel of a library folder no sheet stands for: its kind and an identifier of it, else — a
 * folder nothing numbers — its kind, year and title together, which the panel reads only where one row bears them.
 *
 * @param row The folder, as its listing row serves it.
 * @returns `<kind>:<provider>:<providerId>`, or `<kind>:<year>:<title>`.
 */
export function folderSubject(
  row: { title: string; ids?: Record<string, string | number> | null; kind?: string | null; year?: number | null },
): string {
  const key = followKeyOf(row);
  return key === null ? `${row.kind ?? ""}:${row.year ?? ""}:${row.title}` : `${row.kind}:${key}`;
}
