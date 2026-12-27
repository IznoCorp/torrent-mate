// THE ADDRESS OF A MEDIUM NOBODY FOLLOWS — a library card, a series of « Incomplets ».
//
// A tap still names the medium by the title its card was drawn under; the panel it opens writes an
// address made of SERVED IDS, `media:<kind>:<provider>:<providerId>`, so a reload finds it again. The
// title is no address (served-state P2): two media share one, and nothing says which was meant. It is
// read back off the medium's sheet, the one read the server answers by that identity.
import { followKeyOf, isOfMedium } from "../../lib/follow-key";
import type { MediaKind } from "../../lib/held-identity";
import { mediaSheetQuery } from "../../lib/media-sheet";
import type { PanelCache } from "../../ui/panel/contract";
import type { Follow, MediumTarget } from "./follow-facts";

/** The subject an address of ids carries: the kind, then the provider and its id. */
const BY_ID = /^(movie|show):(tvdb|tmdb):([^:]+)$/;

/**
 * The address of a medium's panel, by the identity a read serves.
 *
 * @param title The title the panel was opened under.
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
 * The sheet a panel's subject is resolved by.
 *
 * @param subject What the panel was asked about.
 * @returns The read and the medium's key, or null where the subject is a title.
 */
export function sheetOfSubject(subject: string): { key: string; kind: MediaKind; sheet: ReturnType<typeof mediaSheetQuery> } | null {
  const named = BY_ID.exec(subject);
  if (named === null) return null;
  const [, kind, provider, id] = named;
  return { key: `${provider}:${id}`, kind: kind as MediaKind, sheet: mediaSheetQuery(provider, id, kind as MediaKind) };
}

/**
 * The target an address of ids names: the medium its sheet says, its follow and its cards by its key and its kind.
 *
 * @param subject What the panel was asked about.
 * @param followed The follows held.
 * @param cache What the query cache holds.
 * @returns The target, or null where the subject is a title and where its sheet has not answered.
 */
export function targetOfSubject(subject: string, followed: readonly Follow[] | undefined, cache: PanelCache): MediumTarget | null {
  const named = sheetOfSubject(subject);
  if (named === null) return null;
  const answer = cache.held<{ title?: unknown; ids?: Record<string, string | number> | null } | null>(named.sheet.queryKey);
  if (typeof answer?.title !== "string" || answer.title === "") return null;
  return {
    title: answer.title,
    own: (card) => isOfMedium(card, named.key, named.kind),
    follow: followed?.find((one) => isOfMedium(one, named.key, named.kind)) ?? null,
    identity: { ids: answer.ids ?? null, kind: named.kind },
  };
}
