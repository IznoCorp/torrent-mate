// The tunnel's own verbs — « Remettre en file » and « Re-scraper » (B-302).
//
// §20: a blocked tunnel « reprend là où il s'est arrêté, par l'opérateur ». The
// journey sheet IS the tunnel as the operator sees it, and until this file it
// offered one action — « Voir la fiche » — while both operations went uncalled.
//
// A FILE OF ITS OWN beside the producer, never a growth of `panel-journey.ts`:
// a verb is behaviour and a producer is a function from the cache to a
// descriptor. What the producer gains is two entries in its `actions` block.
//
// ⚠ « RE-SCRAPER » IS NOT THE MEDIA SHEET'S METADATA RE-SCRAPE. The resources
// carry « Re-scraper les métadonnées » already, and that is another subject: it
// asks the providers again about a WORK. This one re-runs the tunnel's own
// scrape for one tracked staging item, which is why its sentence names the
// passage and not the metadata.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { HELD, send } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { panel, toast } from "../../lib/shell-doors";
import { journeyAddress, servedCardOfJourney } from "../../lib/queue";
import type { QueueCard } from "../../lib/engine-queue";
import { idOn } from "../../lib/act-ids";
import { watchForReblock } from "./journey-reblock";
import { stoppedAt, stoppedRung } from "./todo-order";
import { stopSaid } from "./card-markup";
import { passed, watchPlexCheck } from "./plex-check-watch";
import { rungName } from "../../lib/current-rung";
import { shortReasonInWords } from "../../lib/reasons";
import { ladderIdOf } from "../../lib/arrival-slots";
import { failureWords, refusalCode } from "../../lib/refusal";
import { FIRST_FILM_YEAR, filmYearOf, lastFilmYear } from "../../lib/film-year";
import { whenSeen } from "../../lib/when-seen";
import { typedFilmYear } from "./panel-film-year";

/** What both journey operations answer, as the contract declares it. */
type JourneyAnswer = {
  queued: boolean;
  runUid: string | null;
};

/** Which sentence a verb says, keyed by what it is. */
type Verb = "requeue" | "rescrape" | "year";

/**
 * What a relaunch that stopped again came to: the same stop, with its cause, or the step it stopped at and why.
 *
 * THE STOP'S DATE SAYS ONLY THAT IT STOPPED: a relaunch can pass the step it was asked for and stop on a later one,
 * which « a échoué de nouveau à la même étape » denied.
 *
 * @param before The card relaunched, if one was served.
 * @param now The card as it is stopped now.
 * @returns The sentence.
 */
function stoppedAgain(before: QueueCard | undefined, now: QueueCard): string {
  // AS ITS CARD NAMES IT NOW: relaunched before it was identified, the card named the release.
  const { title } = now;
  const [was, rung] = [before === undefined ? undefined : stoppedRung(before), stoppedRung(now)];
  const same = rung === undefined
    || (was?.rung === rung.rung && was.reason === rung.reason && before?.failedStep === now.failedStep);
  if (!same)
    return i18next.t("verbs.journey.stoppedThere",
      { title, step: rungName(rung.rung, rung.state), why: stopSaid(now, rung) });
  const reason = now.failedReason ? shortReasonInWords(now.failedReason) : null;
  return i18next.t(reason === null ? "verbs.journey.blockedAgain" : "verbs.journey.blockedAgainFor", { title, reason });
}

/**
 * Asks the backend to resume one tunnel, one way or the other.
 *
 * WHAT IT SAYS COMES FROM WHAT CAME BACK. An ask that arrives while the machine
 * is working is QUEUED — « en file — pipeline en cours », DOIT-4's own words —
 * and never « occupé »; the backend answers 409 for that case and
 * NE-DOIT-PAS-3 forbids the interface showing it, which is why the contract
 * declares a queued 202 and the difference is a demand rather than a shape to
 * reconcile.
 *
 * THE STAGES ARE RE-READ AFTERWARDS, because that is where the operator sees
 * the tunnel resume: the producer takes its stages from the query cache, so an
 * answer nobody invalidates leaves the sheet showing the passage that was
 * blocked. §20's « reprend là où il s'est arrêté » is a thing one WATCHES, not
 * a thing one is told.
 *
 * Args:
 *     verb: Which of the two was asked for.
 *     subject: The acquisition, as this interface names it — for the words of
 *         what is said, never to find the tunnel.
 *     journeyId: The journey's key the tapped act carried — its card's own
 *         (K4b-G1), read off the card, never composed and never found by the
 *         subject's title.
 *     year: The year typed, for the verb that sends one.
 */
async function resumeJourney(
  client: QueryClient,
  verb: Verb,
  subject: string,
  journeyId: string | null,
  year?: number,
): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.journey.${key}`);
  try {
    // AN ACT THAT CARRIED NO JOURNEY has none to resume: said as a refusal, never sent to a guess.
    if (journeyId === null) throw new Error("no journey answers to that act");
    const address = journeyAddress(journeyId, verb);
    // WHEN THE CARD WAS BLOCKED BEFORE THE ASK, so a step that blocks again is told apart from the one it was;
    // a card that carried no date is told apart by the ask's own time.
    const before = await servedCardOfJourney(journeyId);
    const asked = Math.floor(Date.now() / 1000);
    const after = before === undefined || before.closure != null ? asked : (stoppedAt(before) ?? asked);
    const answered = await send<JourneyAnswer>("POST", address, year === undefined ? undefined : { year });
    if (answered === HELD) {
      toast?.show({ message: say(verb + "Held") });
      return;
    }
    const outcome = answered as JourneyAnswer | undefined;
    const plexCheck = verb === "requeue" && before?.plexMatch !== undefined;
    const said = plexCheck ? i18next.t("verbs.journey.plexCheckBegun", { title: before.title }) : say(verb + "Asked");
    toast?.show({ message: outcome?.queued ? say(verb + "Queued") : said });
    // A STEP THAT BLOCKS AGAIN IS SAID (row 529): the ask answers 202 and the card goes back to what it was. WITH ITS
    // CAUSE, where the card re-read serves one: « a échoué de nouveau » alone left nothing to do but relaunch again.
    let stopped: QueueCard | undefined;
    let title = before?.title ?? subject;
    if (plexCheck) {
      watchPlexCheck(client, journeyId, after, before.title);
      // THE CARD LEAVES « À TRAITER » WITH THE ANSWER, its acts with it, whatever the stream brings and when.
      await client.refetchQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
    } else watchForReblock({
      key: journeyId,
      after,
      reread: async () => {
        await client.refetchQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
        const card = await servedCardOfJourney(journeyId);
        stopped = card;
        title = card?.title ?? title;
        return card === undefined || card.closure != null ? null : stoppedAt(card);
      },
      said: () => {
        const now = stopped;
        if (now !== undefined) whenSeen(() => toast?.show({ message: stoppedAgain(before, now) }));
      },
      // AND ONE THAT GOES THROUGH TO THE END IS SAID TOO: silence after a relaunch read as a failure.
      underWay: () => stopped !== undefined && stopped.closure == null,
      ended: async () => {
        if (await passed(journeyId))
          whenSeen(() => toast?.show({ message: i18next.t("verbs.journey.wentThrough", { title }) }));
      },
    });
    // THE SHEET IS RE-READ, so the stages the operator is looking at move —
    // and it is a REFETCH rather than an invalidation, which is not a
    // preference. A panel producer is a function from the cache to a
    // descriptor, not a component: NOTHING SUBSCRIBES to this key while the
    // panel is open. `invalidateQueries` refetches what is being observed and
    // merely marks the rest stale, so the cache kept the stages the operator
    // was already looking at and the sheet never moved. Measured: the rule read
    // the same five stages before and after a call that had demonstrably
    // happened.
    // BY THE ID ITS SHEET IS ADDRESSED AND CACHED BY (`ladder:<id>`, DESIGN § 3.2): its card's acquisition's,
    // else the journey's own — never the journey's alone, which caches no sheet of a card an acquisition carries.
    const ladderId = before === undefined ? journeyId : (ladderIdOf(before) ?? journeyId);
    await client.refetchQueries({
      queryKey: ["/api/v1/acquisition/journeys", ladderId],
    });
    // AND THE SHEET IS PUT BACK FROM WHAT THE REFETCH BROUGHT. The refetch
    // above moves the CACHE, and the paragraph above says why nothing
    // subscribes to it: the sheet the operator is looking at was produced once,
    // at open, and stays exactly as it was. Measured before this line existed —
    // the strip was byte-identical after a full settle, and closing and
    // reopening the same journey showed the stage that had moved. Re-reading
    // without redrawing tells everyone except the person who acted.
    panel?.redraw();
  } catch (failure) {
    // SAID AS A REFUSAL. Swallowing it would leave the operator watching a
    // tunnel that never resumed, with no reason given. A YEAR REFUSED SAYS WHY, in the server's own cause.
    const why = verb === "year" && refusalCode(failure) !== undefined ? failureWords(failure) : undefined;
    toast?.show({ message: why ?? say(verb + "Refused") });
  }
}

/**
 * Sends the year typed for a film no source dates, once it is one a film can have.
 *
 * @param client The cache the surfaces read.
 * @param subject The film, for the words of what is said.
 * @param journeyId The journey's key the tapped act carried.
 */
async function sendYear(client: QueryClient, subject: string, journeyId: string | null): Promise<void> {
  const year = filmYearOf(journeyId === null ? "" : typedFilmYear(journeyId));
  if (year === null) {
    // SAID BEFORE ANYTHING LEAVES: what was typed stays in the field, to be corrected.
    toast?.show({ message: i18next.t("verbs.journey.yearInvalid", { first: FIRST_FILM_YEAR, last: lastFilmYear() }) });
    return;
  }
  await resumeJourney(client, "year", subject, journeyId, year);
}

/**
 * Declares the two verbs to the tap registry.
 *
 * THE CLIENT IS HANDED IN, exactly as `installFollowActions` takes it: these
 * verbs are called from a tap and not from a component, so there is no hook to
 * read it from, and a module-level singleton would be a second way to reach the
 * cache in an application that already has one.
 *
 * @param client The cache the surfaces read.
 */
export function installJourneyVerbs(client: QueryClient): void {
  // EACH HANDS ITS PROMISE BACK: the control tapped is held until the server answered (`runVerb`).
  registerVerb("journey-requeue", (subject, element) => resumeJourney(client, "requeue", subject, idOn(element, "journeyId")));
  registerVerb("journey-year", (subject, element) => sendYear(client, subject, idOn(element, "journeyId")));
  registerVerb("journey-rescrape", (subject, element) => resumeJourney(client, "rescrape", subject, idOn(element, "journeyId")));
}
