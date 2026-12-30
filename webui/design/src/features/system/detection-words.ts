// What a detection found, in the operator's words (row 536 D17).
//
// THE SERVER'S `detected` IS EVERYTHING THE PASS CONSIDERED — what it enqueued, what the library already owned,
// the duplicates, the covered — so « 196 détectés » was said of a check that found nothing and met 196 episodes
// it already had. What was FOUND is what the pass enqueued or re-opened; what was MET is owned.
//
// A ROW THAT RECORDED NO SUCH FIGURES (an older build, a mock) keeps `detected` as the found count: that is all
// it knew how to say, and a sentence invented for it would be the claim this file exists to stop.
import type { components } from "../../contract/types";

/** What a detection step carries when it counted something. */
export type DetectionCounts = Partial<Record<
  | "detected" | "enqueued" | "resurrected" | "skipped_owned"
  // WHAT THE LATER PASSES DID with what was found new, read by the server from those very requests.
  | "available" | "grabbed" | "unsearched"
  // WHAT THE CHECK COULD NOT READ: shows whose catalogue answered in part, media the library could not speak for.
  | "skipped_partial" | "ownership_unknown"
  // THE FOLLOWS IT ENDED, finished and held whole.
  | "follows_ended", number
>>;

type Say = (key: string, options?: { count: number }) => string;

/**
 * What a detection step found and what it only met.
 *
 * @param counts The step's counts.
 * @returns How many were found new, and how many were already owned.
 */
export function detectionFigures(counts: DetectionCounts | null | undefined): { found: number; owned: number } {
  const held = counts ?? {};
  if (held.enqueued === undefined && held.skipped_owned === undefined) {
    return { found: held.detected ?? 0, owned: 0 };
  }
  return { found: (held.enqueued ?? 0) + (held.resurrected ?? 0), owned: held.skipped_owned ?? 0 };
}

/**
 * The sentence for a detection's counts.
 *
 * @param counts The step's counts.
 * @param say The translator.
 * @param keys The keys of the three sentences: what was found, nothing but owned, nothing at all.
 * @returns The sentence.
 */
export function detectionWords(
  counts: DetectionCounts | null | undefined,
  say: Say,
  keys: { found: string; owned: string; nothing: string },
): string {
  const { found, owned } = detectionFigures(counts);
  if (found > 0) return foundWords(found, counts ?? {}, say) ?? say(keys.found, { count: found });
  return owned > 0 ? say(keys.owned, { count: owned }) : say(keys.nothing, { count: 0 });
}

/**
 * « X détectés, Y disponibles, Z récupérés » : what was found new, and what the search and the grab did with it.
 *
 * ONLY WHAT IS KNOWN IS SAID (§13). Until a search has reached what was found (the check's own, or the scheduled one
 * after a scheduled detection), « 0 disponible » would be a search nobody ran: the media are said not searched yet. A row that
 * carries no such figures (an older check) answers none.
 *
 * @param found How many were found new.
 * @param counts The step's counts.
 * @param say The translator.
 * @returns The figures; null when the row does not carry them.
 */
function foundWords(found: number, counts: DetectionCounts, say: Say): string | null {
  const { available, grabbed, unsearched = 0 } = counts;
  if (available === undefined || grabbed === undefined) return null;
  const parts = [say("screens.system.watchDetected", { count: found })];
  if (unsearched < found) {
    parts.push(say("screens.system.watchAvailable", { count: available }), say("screens.system.watchGrabbed", { count: grabbed }));
  }
  if (unsearched > 0) {
    parts.push(unsearched < found
      ? say("screens.system.watchUnsearched", { count: unsearched })
      : say("screens.system.watchUnsearchedAll", { count: unsearched }));
  }
  return parts.join(", ");
}

/**
 * The follows a detection ended: fewer follows than the day before, with nothing said of it, read as a loss.
 *
 * A DRY RUN ENDED NONE: « 9 suivis terminés et retirés » was said of a run that had only looked, over nine follows
 * still there. It says how many a real one would remove.
 *
 * @param counts The step's counts.
 * @param say The translator.
 * @param dryRun Whether the run only previewed.
 * @returns The words; null when it ended none.
 */
export function endedWords(counts: DetectionCounts | null | undefined, say: Say, dryRun = false): string | null {
  const ended = counts?.follows_ended ?? 0;
  return ended > 0 ? say(dryRun ? "screens.system.followsWouldEnd" : "screens.system.followsEnded", { count: ended }) : null;
}

/**
 * What a check could not read, one sentence per cause: silence there read as « nothing new ».
 *
 * @param counts The step's counts.
 * @param say The translator.
 * @returns The sentences; none when everything answered.
 */
export function unreadWords(counts: DetectionCounts | null | undefined, say: Say): string[] {
  const shows = counts?.skipped_partial ?? 0;
  const unknown = counts?.ownership_unknown ?? 0;
  return [
    ...(shows > 0 ? [say("screens.system.watchShowsUnread", { count: shows })] : []),
    ...(unknown > 0 ? [say("screens.system.watchOwnershipUnknown", { count: unknown })] : []),
  ];
}

/** The detection step of a run, as the history answers it. */
export type DetectionStep = components["schemas"]["StepCounts"] | undefined;
