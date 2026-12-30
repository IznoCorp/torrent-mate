// The outcome of a Plex check a person asked for: « Revérifier » and « Corriger ».
//
// IT IS SAID WHENEVER IT COMES. The check may last a quarter of an hour, and its answer came after the two minutes
// a relaunch is watched for: the card moved without a word. The watch lasts as long as the card is under check.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import type { QueueCard } from "../../lib/engine-queue";
import { plexCheckOwed } from "../../lib/arrival-slots";
import { servedCardOfJourney } from "../../lib/queue";
import { askedOutcomes, keepAsked, sayAsked, takeAsked, type AskedCheck } from "../../lib/asked-outcomes";
import { stopSaid } from "./card-markup";
import { passed } from "./journey-passed";
import { watchForReblock } from "./journey-reblock";
import { followRelaunch } from "./relaunch-watch";
import { followReplacement } from "./replace-watch";
import { followPick } from "../../lib/pick-end";
import { followSearch } from "../../lib/search-outcome";
import { stoppedAt, stoppedRung } from "./todo-order";

/** The queue the card is served from. */
const QUEUE = ["/api/v1/acquisition/to-handle"];

/**
 * Watches one Plex check until its outcome, and says it: Plex agreed, or where the card stands and why.
 *
 * @param client The cache the surfaces read.
 * @param journeyId The journey's key.
 * @param after The instant, epoch seconds, a block must be dated after to be the check's answer.
 * @param title The medium, where no card names it any more.
 */
export function watchPlexCheck(client: QueryClient, journeyId: string, after: number, title: string): void {
  keepAsked(journeyId, { kind: "plex", after, title });
  follow(client, journeyId, { after, title }, false);
}

/**
 * Takes up again, on arrival, the watch of every check, relaunch, replacement, search and pick asked for on this device whose outcome was
 * not said: the page that watched it was reloaded, or closed. The other kinds are taken up where they are asked.
 *
 * ONE WHOSE OUTCOME CAME MEANWHILE IS SAID AT ONCE: the first look finds its card blocked again, or gone.
 *
 * @param client The cache the surfaces read.
 */
export function resumeAskedOutcomes(client: QueryClient): void {
  for (const [key, asked] of Object.entries(askedOutcomes())) {
    if (asked.kind === "relaunch") followRelaunch(client, key, asked, true);
    else if (asked.kind === "replace") followReplacement(client, key, asked, true);
    else if (asked.kind === "search") void followSearch(key, asked.title);
    else if (asked.kind === "pick") void followPick(key, asked.title);
    else if (asked.kind === undefined || asked.kind === "plex") follow(client, key, asked, true);
  }
}

/**
 * Watches one check whose outcome is owed.
 *
 * SAID ONCE, AND TO SOMEBODY: when the page is seen, by the first tab that takes it out of what is owed.
 *
 * @param client The cache the surfaces read.
 * @param journeyId The journey's key.
 * @param check The check.
 * @param arrived Whether the page has just loaded, and its answer may have come before it.
 */
function follow(client: QueryClient, journeyId: string, { after, title }: AskedCheck, arrived: boolean): void {
  let card: QueueCard | undefined;
  watchForReblock({
    key: journeyId,
    after,
    lookNow: arrived,
    reread: async () => {
      await client.refetchQueries({ queryKey: QUEUE });
      card = await servedCardOfJourney(journeyId);
      return card === undefined || card.closure != null ? null : stoppedAt(card);
    },
    said: () => {
      const now = card;
      const rung = now === undefined ? undefined : stoppedRung(now);
      if (now === undefined || rung === undefined) return;
      sayAsked(journeyId, () => i18next.t("verbs.journey.plexStopped", { title: now.title, why: stopSaid(now, rung) }));
    },
    underWay: () => card !== undefined && plexCheckOwed(card),
    ended: async () => {
      const agreed = await passed(journeyId);
      if (agreed === true) sayAsked(journeyId, () => i18next.t("verbs.journey.plexPassed", { title }));
      else if (agreed === false) takeAsked(journeyId);
    },
  });
}
