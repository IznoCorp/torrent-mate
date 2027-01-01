// Which follow a media sheet is about, and where that follow stands — read from the
// follows the stores hold, never from the sheet's title alone.
//
// BY IDENTITY FIRST. A filed show's title is its folder's, the colon stripped for the
// filesystem (« The Rookie Le Flic de Los Angeles »), while its follow keeps the
// provider's (« The Rookie : Le Flic de Los Angeles »): compared by title, the sheet
// found no follow and said « inactif » for an active one (row 409, D10). The address
// the sheet answers names a provider id, and the follow carries the same ids.
import { differentMedia } from "../../lib/held-identity";
import { followedAs } from "../../lib/titles";
import type { Follow } from "./sheet-fields";

// The status a paused follow is served with: the token Suivis groups as « en pause ».
const PAUSED_STATUS = "disabled";

/** Where the sheet's « Suivi » row says the follow stands. */
export type FollowStanding = "active" | "paused" | "inactive";

/** The app's on/paused/off words and the tone of their chip, by standing. */
export const STANDING_CHIP: Record<FollowStanding, { word: string; tone: "success" | "neutral" }> = {
  active: { word: "states.active", tone: "success" },
  paused: { word: "states.paused", tone: "neutral" },
  inactive: { word: "states.inactive", tone: "neutral" },
};

/**
 * Whether two id maps name one medium: one provider whose id they both carry, equal.
 *
 * @param left One medium's provider ids.
 * @param right The other's.
 * @returns True when a provider names both with the same id.
 */
function sameIdentity(left: Follow["ids"], right: Follow["ids"]): boolean {
  if (left == null || right == null) return false;
  return Object.entries(left).some(
    ([provider, id]) => right[provider] != null && String(right[provider]) === String(id),
  );
}

/**
 * The follow a medium is followed by: the one carrying its provider identity, else
 * the one its title names (`followedAs`, B-676) — never one a provider numbers apart
 * from the medium: two media may share a title.
 *
 * @param follows The follows the stores hold.
 * @param title The sheet's title.
 * @param ids The sheet's provider ids.
 * @param year The sheet's year, once read.
 * @returns The follow, or undefined when nothing follows the medium.
 */
export function followOf(follows: readonly Follow[], title: string, ids: Follow["ids"], year?: number | null): Follow | undefined {
  const byIdentity = follows.find((follow) => sameIdentity(follow.ids, ids));
  if (byIdentity !== undefined) return byIdentity;
  const possible = follows.filter((follow) => !differentMedia({ ids: follow.ids, year: follow.year }, { ids, year }));
  const named = followedAs(possible.map((follow) => follow.title), title);
  return named === undefined ? undefined : possible.find((follow) => follow.title === named);
}

/**
 * Where a follow stands, as Suivis says it: a paused follow is « en pause », not
 * « actif » (row 409, D12).
 *
 * @param follow The medium's follow, or undefined.
 * @returns Its standing.
 */
export function followStanding(follow: Follow | undefined): FollowStanding {
  if (follow === undefined) return "inactive";
  return follow.status === PAUSED_STATUS ? "paused" : "active";
}
