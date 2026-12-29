// How many of the account's sessions Profil shows, and the room kept for them while they are read.
//
// THE NUMBER IS KNOWN ONLY BY THE ANSWER, yet the same device draws the same few rows from one visit to the next: what
// it drew last is kept on it, a count and nothing of the sessions.
import type { components } from "../../contract/types";

type OwnSession = components["schemas"]["OwnSession"];

/** How many other devices are shown beside the one in hand. */
const SHOWN = 3;

const STORAGE_KEY = "tm-sessions-room";

/** The room of the list: the other devices shown, and whether a fold holds more. */
type Room = { others: number; folded: boolean };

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

/**
 * The room this device drew last.
 *
 * @returns It; the device in hand alone where nothing readable was kept.
 */
export function keptRoom(): Room {
  try {
    const kept = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Partial<Room> | null;
    const others = Number(kept?.others);
    return { others: Number.isInteger(others) ? Math.min(Math.max(others, 0), SHOWN + 1) : 0, folded: kept?.folded === true };
  } catch {
    return { others: 0, folded: false };
  }
}

/**
 * Keeps the room the list has just drawn.
 *
 * @param room It.
 */
export function keepRoom(room: Room): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(room));
  } catch {
    // A browser that refuses storage keeps the room of one device, as before.
  }
}
