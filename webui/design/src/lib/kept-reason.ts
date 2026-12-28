// WHY A MEDIUM STAYS IN THE LIBRARY, in the interface's words: said by the deletion that kept it, by the folders
// held twice, and by a deletion that waited its turn and kept it then.
import i18next from "i18next";
import { pageNow, timeOfDay } from "./clock";
import type { Schemas } from "./contract-schemas";

/** One sentence of the deletion's own words. */
function said(key: string, options?: Record<string, string | number>): string {
  return i18next.t(`verbs.library.delete.${key}`, options);
}

/**
 * Why one medium was kept, in the interface's words.
 *
 * Args:
 *     medium: The layer's answer for it.
 *
 * Returns:
 *     The reason, with the date the seeding is owed until when the store knows it.
 */
export function keptReason(medium: Pick<Schemas["LibraryDeletion"], "reason" | "owedUntil" | "tracker">): string {
  if (medium.reason === "disk_unreachable") return said("keptDiskUnreachable");
  // Its tracker's seeding rules are not written (rows 832, 862): kept for its seeding, with no date to
  // name, so its own sentence — naming the tracker the server serves, « its tracker » when it serves none —
  // and never the undated « seed owed » of a tracker whose rules are known.
  if (medium.reason === "seed_rules_unwritten") {
    return said("keptRulesUnwritten", { tracker: medium.tracker ?? said("keptRulesTrackerUnnamed") });
  }
  // A torrent filed in it has no recorded seeding state (row 873): what it owes is unknown, and the
  // seed-obligation pass reads it again; never « owed » nor « deleted ».
  if (medium.reason === "seed_state_unrecorded") return said("keptSeedStateUnrecorded");
  // A torrent still owed its seeding may have its files here: nothing recorded says where it was filed.
  if (medium.reason === "seed_filing_unknown") return said("keptSeedFilingUnknown");
  // A SANDBOX'S GUARD REFUSED IT (row 718): its own words, never « a folder failed » — nothing was tried.
  if (medium.reason === "outside_sandbox") return said("keptOutsideSandbox");
  // ITS NFO NAMES ANOTHER MEDIUM: the index files it here until the library is indexed, and that is what to do.
  if (medium.reason === "another_medium") return said("keptAnotherMedium");
  if (medium.reason === "seed_owed") {
    if (medium.owedUntil === null) return said("keptSeedOwedUndated");
    // THE DATE HAS PASSED AND THE DEBT STILL STANDS: the server closes it at its next reading, and a date already
    // behind is no date to wait for.
    if (medium.owedUntil * 1000 <= pageNow().getTime()) return said("keptSeedReached");
    const until = new Date(medium.owedUntil * 1000);
    const day = new Intl.DateTimeFormat(i18next.language, { day: "numeric", month: "long" }).format(until);
    return said("keptSeedOwed", { day, time: timeOfDay(medium.owedUntil) });
  }
  return said("keptFailed");
}
