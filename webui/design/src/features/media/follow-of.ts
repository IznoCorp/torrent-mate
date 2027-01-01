// Which follow a media sheet is about, and where that follow stands — read from the
// follows the stores hold, never from the sheet's title alone.
//
// BY IDENTITY. A filed show's title is its folder's, the colon stripped for the
// filesystem (« The Rookie Le Flic de Los Angeles »), while its follow keeps the
// provider's (« The Rookie : Le Flic de Los Angeles »): compared by title, the sheet
// found no follow and said « inactif » for an active one (row 409, D10). The address
// the sheet answers names a provider id, and the follow carries the same ids.
import { ofTheSameMedium, type Medium } from "../../lib/same-medium";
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
 * The follow a medium is followed by, by the interface's one rule (`same-medium.ts`).
 *
 * @param follows The follows the stores hold.
 * @param medium The sheet's medium: its provider ids and kind, its title and year once read.
 * @returns The follow, or undefined where nothing is known to follow the medium.
 */
export function followOf(follows: readonly Follow[], medium: Medium): Follow | undefined {
  return ofTheSameMedium(medium, follows)[0];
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
