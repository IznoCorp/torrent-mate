// Which of the account's sessions Profil shows at once, and which wait behind « Voir les n autres ».
import type { components } from "../../contract/types";

type OwnSession = components["schemas"]["OwnSession"];

/** How many other devices are shown beside the one in hand. */
const SHOWN = 3;

/**
 * The sessions shown and those folded: the device in hand first, then the others by their last use.
 *
 * @param sessions The live sessions, as served.
 * @returns Both, every session in one of them.
 */
export function shownAndFolded(sessions: readonly OwnSession[]): { shown: OwnSession[]; folded: OwnSession[] } {
  const others = sessions.filter((one) => !one.current).sort((left, right) => right.lastSeenAt - left.lastSeenAt);
  // ONE MORE IS SHOWN, NOT FOLDED: its fold would take the room of the row it hides.
  const drawn = others.length === SHOWN + 1 ? others.length : SHOWN;
  return { shown: [...sessions.filter((one) => one.current), ...others.slice(0, drawn)], folded: others.slice(drawn) };
}
