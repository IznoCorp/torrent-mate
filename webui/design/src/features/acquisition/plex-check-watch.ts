// The outcome of a Plex check a person asked for: « Revérifier » and « Corriger ».
//
// IT IS SAID WHENEVER IT COMES. The check may last a quarter of an hour, and its answer came after the two minutes
// a relaunch is watched for: the card moved without a word. The watch lasts as long as the card is under check.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import type { QueueCard } from "../../lib/engine-queue";
import type { Schemas } from "../../lib/contract-schemas";
import { plexCheckOwed } from "../../lib/arrival-slots";
import { journeyAddress, servedCardOfJourney } from "../../lib/queue";
import { toast } from "../../lib/shell-doors";
import { stopSaid } from "./card-markup";
import { watchForReblock } from "./journey-reblock";
import { stoppedAt, stoppedRung } from "./todo-order";

/** The queue the card is served from. */
const QUEUE = ["/api/v1/acquisition/to-handle"];

/** The ladder's last rung: Plex agreed. */
const VERIFIED = "verified";

/**
 * Whether a journey ended with Plex agreeing, read from its own ladder: a card gone may be an abandoned journey's.
 *
 * @param journeyId The journey's key.
 * @returns True when its last rung is done; false when it is not, or was not read.
 */
async function passed(journeyId: string): Promise<boolean> {
  try {
    const ladder = await read<Schemas["JourneyStage"][]>(journeyAddress(journeyId));
    return ladder.some((rung) => rung.rung === VERIFIED && rung.state === "done");
  } catch {
    return false; // not read: no success is announced
  }
}

/**
 * Watches one Plex check until its outcome, and says it: Plex agreed, or where the card stands and why.
 *
 * @param client The cache the surfaces read.
 * @param journeyId The journey's key.
 * @param after The instant, epoch seconds, a block must be dated after to be the check's answer.
 * @param title The medium, where no card names it any more.
 */
export function watchPlexCheck(client: QueryClient, journeyId: string, after: number, title: string): void {
  let card: QueueCard | undefined;
  watchForReblock({
    key: journeyId,
    after,
    reread: async () => {
      await client.refetchQueries({ queryKey: QUEUE });
      card = await servedCardOfJourney(journeyId);
      return card === undefined || card.closure != null ? null : stoppedAt(card);
    },
    said: () => {
      const rung = card === undefined ? undefined : stoppedRung(card);
      if (card === undefined || rung === undefined) return;
      toast?.show({ message: i18next.t("verbs.journey.plexStopped", { title: card.title, why: stopSaid(card, rung) }) });
    },
    underWay: () => card !== undefined && plexCheckOwed(card),
    ended: async () => {
      if (await passed(journeyId)) toast?.show({ message: i18next.t("verbs.journey.plexPassed", { title }) });
    },
  });
}
