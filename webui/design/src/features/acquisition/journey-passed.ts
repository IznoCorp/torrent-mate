// How a journey whose card is gone ended: whether Plex agreed, and under which title.
import type { QueryClient } from "@tanstack/react-query";
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { numberSaid } from "../../lib/medium-named";
import { journeyAddress } from "../../lib/queue";
import { DECISIONS_QUERY } from "./decision-queries";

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

/**
 * The title of the medium a journey ended as: a relaunch may have identified another one, and no card names it any more.
 *
 * @param client The cache the surfaces read.
 * @param journeyId The journey's key.
 * @returns The title of the identity settled for its folder; undefined where none is known by a title.
 */
export async function titleAtTheEnd(client: QueryClient, journeyId: string): Promise<string | undefined> {
  const { settled } = await client.fetchQuery(DECISIONS_QUERY).catch(() => ({ settled: [] }));
  const choice = settled.find((one) => one.journeyId === journeyId)?.choice;
  // A CHOICE WHOSE TITLE WAS NEVER KEPT is served under its number: that is no title.
  return choice === undefined || choice.title === numberSaid(choice.provider, choice.id) ? undefined : choice.title; // title-ok: a choice whose title is its number has none
}
