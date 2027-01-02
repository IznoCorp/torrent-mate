// THE TARGET OF A PANEL ADDRESSED BY A MEDIUM'S IDS — a library card, a series of « Incomplets », a follow's tile.
//
// The address (`lib/medium-address.ts`) names the medium; its title and its poster are read off the list that drew
// it, and off the medium's sheet where no list is held (a reload).
import { followKeyOf } from "../../lib/follow-key";
import { carriesIdentity, heldMedium, isPossessionUnknown } from "../../lib/held-identity";
import { mediaSheetQuery } from "../../lib/media-sheet";
import { mediumOfSubject } from "../../lib/medium-address";
import type { PanelCache } from "../../ui/panel/contract";
import type { Follow, MediumTarget } from "./follow-facts";

/**
 * The target an address of ids names: the medium held under them, and the follow and the cards that carry them.
 *
 * TWO LISTS MAY SERVE ONE MEDIUM UNDER DIFFERENT IDS: the library a TMDB id alone, a follow its TVDB one beside it.
 * The medium is read by the id its address carries — the one its card was drawn with, the one the library answers
 * under and the one the panel's needs asked — never by one another list puts first.
 *
 * @param subject What the panel was asked about.
 * @param followed The follows held.
 * @param cache What the query cache holds.
 * @returns The target, or null where the subject is a title and where neither a list nor its sheet says the medium.
 */
export function targetOfSubject(subject: string, followed: readonly Follow[] | undefined, cache: PanelCache): MediumTarget | null {
  const named = mediumOfSubject(subject);
  if (named === null) return null;
  const answer = heldMedium(named)
    ?? cache.held<{ title?: unknown; ids?: Record<string, string | number> | null; poster?: unknown } | null>(
      mediaSheetQuery(named.provider, named.id, named.kind).queryKey);
  if (typeof answer?.title !== "string" || answer.title === "") return null;
  const keyed = followKeyOf({ ids: answer.ids, kind: named.kind }) === `${named.provider}:${named.id}`;
  return {
    title: answer.title,
    own: (card) => carriesIdentity(card, named),
    follow: followed?.find((one) => carriesIdentity(one, named)) ?? null,
    ...(isPossessionUnknown(named) ? { possessionUnknown: true } : {}),
    identity: {
      ids: keyed && answer.ids != null ? answer.ids : { [named.provider]: named.id }, kind: named.kind,
      poster: typeof answer.poster === "string" ? answer.poster : null,
    },
  };
}
