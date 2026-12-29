// What a page says of a write it keeps, in the instant it is left.
//
// `localStorage` AND NOT THE OUTBOX'S OWN STORE, because it is SYNCHRONOUS: a page being left does not live to see
// a transaction of IndexedDB commit. Read on the built application (2026-12-29): of five pages reloaded right after a
// choice, not one had written there that it left, and an « Annuler » tapped just before was forgotten with it.

/** What was said of a write: its page left, so any page may send it; or it was undone, so none may. */
export type KeptMark = "leaves" | "undone";

/** Where the marks are kept. */
const STORAGE_KEY = "tm-kept-marks";

/**
 * The marks, by the write's key.
 *
 * @returns Them; none where the device lets nothing be stored.
 */
export function keptMarks(): Record<string, KeptMark> {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<string, KeptMark>;
  } catch {
    return {};
  }
}

/**
 * Marks a write, or takes its mark away.
 *
 * @param key The write's key.
 * @param mark The mark; undefined for none.
 */
export function markKept(key: string, mark?: KeptMark): void {
  const { [key]: _before, ...rest } = keptMarks();
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(mark === undefined ? rest : { ...rest, [key]: mark }));
  } catch {
    // nothing may be stored: the write lives as long as its page
  }
}
