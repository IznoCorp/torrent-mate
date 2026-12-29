// Whether a journey whose card is gone ended with Plex agreeing.
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { journeyAddress } from "../../lib/queue";

/** The ladder's last rung: Plex agreed. */
const VERIFIED = "verified";

/**
 * Whether a journey ended with Plex agreeing, read from its own ladder: a card gone may be an abandoned journey's.
 *
 * @param journeyId The journey's key.
 * @returns True when its last rung is done, false when it is not; null when it could not be read: nothing is known.
 */
export async function passed(journeyId: string): Promise<boolean | null> {
  try {
    const ladder = await read<Schemas["JourneyStage"][]>(journeyAddress(journeyId));
    return ladder.some((rung) => rung.rung === VERIFIED && rung.state === "done");
  } catch {
    return null;
  }
}
