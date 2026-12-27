// THE TARGET OF A PANEL ADDRESSED BY A MEDIUM'S IDS — a library card, a series of « Incomplets », a follow's tile.
//
// The address (`lib/medium-address.ts`) names the medium; its title and its poster are read off the list that drew
// it, and off the medium's sheet where no list is held (a reload).
import { isOfMedium } from "../../lib/follow-key";
import { heldMedium } from "../../lib/held-identity";
import { mediaSheetQuery } from "../../lib/media-sheet";
import { mediumOfSubject } from "../../lib/medium-address";
import type { PanelCache } from "../../ui/panel/contract";
import type { Follow, MediumTarget } from "./follow-facts";

/**
 * The target an address of ids names: the medium held under them, its follow and its cards by its key and its kind.
 *
 * @param subject What the panel was asked about.
 * @param followed The follows held.
 * @param cache What the query cache holds.
 * @returns The target, or null where the subject is a title and where neither a list nor its sheet says the medium.
 */
export function targetOfSubject(subject: string, followed: readonly Follow[] | undefined, cache: PanelCache): MediumTarget | null {
  const named = mediumOfSubject(subject);
  if (named === null) return null;
  const key = `${named.provider}:${named.id}`;
  const answer = heldMedium(named)
    ?? cache.held<{ title?: unknown; ids?: Record<string, string | number> | null; poster?: unknown } | null>(
      mediaSheetQuery(named.provider, named.id, named.kind).queryKey);
  if (typeof answer?.title !== "string" || answer.title === "") return null;
  return {
    title: answer.title,
    own: (card) => isOfMedium(card, key, named.kind),
    follow: followed?.find((one) => isOfMedium(one, key, named.kind)) ?? null,
    identity: {
      ids: answer.ids ?? { [named.provider]: named.id }, kind: named.kind,
      poster: typeof answer.poster === "string" ? answer.poster : null,
    },
  };
}
