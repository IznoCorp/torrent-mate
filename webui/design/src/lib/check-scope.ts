// What « Vérifier maintenant » does for the account that taps it, said on the two surfaces that offer it: Système's
// block and the « ⋮ » sheet of Acquisitions. Two features, so it lives here (invariant 7).
//
// THE SERVER DECIDES, FROM THE RIGHTS IT CHECKS: the check needs `pipeline.control`; the search and the grab it
// chains need what a manual search needs. The sentence is derived from the same rights, so the screen never announces
// a download the tap will not start, nor hides one it will.
import type { Rights } from "./rights";

/** What a tap does: check, search and take for every follow or the account's own, detect alone, or nothing. */
export type CheckScope = "any" | "own" | "detects" | "refused";

/**
 * Whether the « ⋮ » sheet of Acquisitions has anything for an account: the check's button, or its schedule.
 *
 * NO RIGHT, NOT VISIBLE: a member opened it on « indisponible » and nothing else (2027-01-01).
 *
 * @param rights What the account may do.
 * @returns True when the button that opens it is drawn.
 */
export function seesCheck(rights: Rights): boolean {
  return rights.holds("pipeline.control") || rights.holds("system.view");
}

/**
 * What the check does for an account.
 *
 * @param rights What the account may do.
 * @returns The scope; null while the account has not been read, when nothing can be said of it.
 */
export function checkScope(rights: Rights): CheckScope | null {
  if (!rights.known) return null;
  if (!rights.holds("pipeline.control")) return "refused";
  if (rights.holds("acquisition.pilot.any")) return "any";
  return rights.holds("acquisition.pilot.own") ? "own" : "detects";
}
