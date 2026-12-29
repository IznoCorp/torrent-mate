// The outcome of a relaunch a person asked for: « Relancer », « Re-scraper », the year typed for a film.
//
// SAID WHENEVER IT COMES, the page loaded again meanwhile or not: the step that stopped again with its cause, or the
// journey gone through to its end. Silence after a relaunch read as a failure.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { rungName } from "../../lib/current-rung";
import type { QueueCard } from "../../lib/engine-queue";
import { servedCardOfJourney } from "../../lib/queue";
import { shortReasonInWords } from "../../lib/reasons";
import { keepAsked, sayAsked, takeAsked, type AskedRelaunch, type StoppedAs } from "../../lib/asked-outcomes";
import { stopSaid } from "./card-markup";
import { passed, titleAtTheEnd } from "./journey-passed";
import { watchForReblock } from "./journey-reblock";
import { stoppedAt, stoppedRung } from "./todo-order";

/** The queue the card is served from. */
const QUEUE = ["/api/v1/acquisition/to-handle"];

/**
 * Where a card stood when it was relaunched: what tells the same stop from another.
 *
 * @param card The card.
 * @returns Its stop; undefined where it stood on none.
 */
export function stopOf(card: QueueCard | undefined): StoppedAs | undefined {
  const rung = card === undefined ? undefined : stoppedRung(card);
  return rung === undefined ? undefined
    : { rung: rung.rung, reason: rung.reason ?? undefined, failedStep: card?.failedStep ?? undefined };
}

/**
 * What a relaunch that stopped again came to: the same stop, with its cause, or the step it stopped at and why.
 *
 * THE STOP'S DATE SAYS ONLY THAT IT STOPPED: a relaunch can pass the step it was asked for and stop on a later one,
 * which « a échoué de nouveau à la même étape » denied.
 *
 * @param was Where the card stood, if it stood on a stop.
 * @param now The card as it is stopped now.
 * @returns The sentence.
 */
export function stoppedAgain(was: StoppedAs | undefined, now: QueueCard): string {
  // AS ITS CARD NAMES IT NOW: relaunched before it was identified, the card named the release.
  const { title } = now;
  const rung = stoppedRung(now);
  const is = stopOf(now);
  const same = is === undefined
    || (was?.rung === is.rung && was.reason === is.reason && was.failedStep === is.failedStep);
  if (rung !== undefined && !same)
    return i18next.t("verbs.journey.stoppedThere",
      { title, step: rungName(rung.rung, rung.state), why: stopSaid(now, rung) });
  const reason = now.failedReason ? shortReasonInWords(now.failedReason) : null;
  return i18next.t(reason === null ? "verbs.journey.blockedAgain" : "verbs.journey.blockedAgainFor", { title, reason });
}

/**
 * Watches one relaunch until its outcome, and says it.
 *
 * @param client The cache the surfaces read.
 * @param journeyId The journey's key.
 * @param after The instant, epoch seconds, a block must be dated after to be a new one.
 * @param title The medium, where no card names it any more.
 * @param before The card relaunched, if one was served.
 */
export function watchRelaunch(
  client: QueryClient, journeyId: string, after: number, title: string, before: QueueCard | undefined,
): void {
  const asked: AskedRelaunch = { kind: "relaunch", after, title, was: stopOf(before) };
  keepAsked(journeyId, asked);
  followRelaunch(client, journeyId, asked, false);
}

/**
 * Watches one relaunch whose outcome is owed.
 *
 * @param client The cache the surfaces read.
 * @param journeyId The journey's key.
 * @param asked The relaunch.
 * @param arrived Whether the page has just loaded, and its outcome may have come before it.
 */
export function followRelaunch(client: QueryClient, journeyId: string, asked: AskedRelaunch, arrived: boolean): void {
  let card: QueueCard | undefined;
  let { title } = asked;
  watchForReblock({
    key: journeyId,
    after: asked.after,
    lookNow: arrived,
    reread: async () => {
      await client.refetchQueries({ queryKey: QUEUE });
      card = await servedCardOfJourney(journeyId);
      title = card?.title ?? title;
      return card === undefined || card.closure != null ? null : stoppedAt(card);
    },
    said: () => {
      const now = card;
      if (now !== undefined) sayAsked(journeyId, () => stoppedAgain(asked.was, now));
    },
    underWay: () => card !== undefined && card.closure == null,
    ended: async () => {
      const through = await passed(journeyId);
      // AS THE MEDIUM IS NAMED AT THE END, which the page loaded again meanwhile may have read on no card.
      if (through === true) title = await titleAtTheEnd(client, journeyId) ?? title;
      if (through === true) sayAsked(journeyId, () => i18next.t("verbs.journey.wentThrough", { title }));
      else if (through === false) takeAsked(journeyId);
    },
  });
}
